"""Model scan gate: scan a model, apply the policy, and pass or block the release.

    python gate.py --path samples/unsafe            # a local folder
    python gate.py --hf hf-internal-testing/tiny-random-bert

Exit codes: 0 = PASS or WARN (release may go ahead), 1 = BLOCK, 2 = the gate
itself could not run. Every run writes a JSON record to results/ so findings
live somewhere other than the console, and a Markdown summary that GitHub
Actions shows on the run page.

The gate never loads a model. It reads file headers and pickle opcodes only.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import formats
import scanners

HERE = Path(__file__).resolve().parent
ACTIONS = ("block", "warn", "info")
RULE_TEXT = {
    "dangerous_import": "Would run a dangerous function on load",
    "scan_error": "Could not be scanned",
    "invalid_safetensors": "Broken or tampered safetensors header",
    "hash_mismatch": "File differs from the published hash",
    "too_large": "Over the size cap, not scanned",
    "license_not_allowed": "License not on the approved list",
    "suspicious_import": "Imports something the scanner doesn't recognize",
    "code_capable_format": "Format can carry code; prefer safetensors",
    "not_scanned": "Code-capable file no scanner examined",
    "unknown_format": "Unrecognized file type",
    "untrusted_author": "Author not on the trusted list",
    "missing_license": "No license declared",
}


def load_policy(path):
    policy = json.loads(Path(path).read_text())
    rules = policy.get("rules", {})
    bad = {k: v for k, v in rules.items() if v not in ACTIONS}
    if bad:
        raise ValueError(f"policy actions must be one of {ACTIONS}: {bad}")
    missing = set(RULE_TEXT) - set(rules)
    if missing:
        raise ValueError(f"policy is missing rules: {sorted(missing)}")
    return policy


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def scan_folder(folder):
    """Classify and scan every file. Returns (files, findings, tool_versions)."""
    folder = Path(folder)
    files, findings = [], []
    for p in sorted(x for x in folder.rglob("*") if x.is_file()):
        rel = p.relative_to(folder).as_posix()
        kind, fmt = formats.classify(p)
        files.append({"file": rel, "kind": kind, "format": fmt, "bytes": p.stat().st_size, "sha256": sha256_file(p)})

    covered = set()
    for f in files:
        if f["kind"] == "data_only" and f["format"] == "safetensors":
            reason = formats.check_safetensors(folder / f["file"])
            if reason:
                findings.append({"file": f["file"], "rule": "invalid_safetensors", "scanner": "gate", "detail": reason})
        elif f["kind"] == "code_capable":
            findings.append({"file": f["file"], "rule": "code_capable_format", "scanner": "gate",
                             "detail": f"{f['format']} files can run code when loaded"})
            if f["format"] == "pickle":
                found, ok = scanners.picklescan_file(folder / f["file"], f["file"])
                findings += found
                if ok:
                    covered.add(f["file"])
        elif f["kind"] == "unknown":
            findings.append({"file": f["file"], "rule": "unknown_format", "scanner": "gate",
                             "detail": f"'{f['format']}' is not a format the gate knows"})

    ms_findings, ms_covered, ms_version = scanners.modelscan_folder(folder)
    findings += ms_findings
    covered |= ms_covered
    for f in files:
        if f["kind"] == "code_capable" and f["file"] not in covered:
            findings.append({"file": f["file"], "rule": "not_scanned", "scanner": "gate",
                             "detail": "neither scanner reported examining this file"})
    return files, findings, {"modelscan": ms_version, "picklescan": scanners.picklescan_version()}


def source_findings(info, policy):
    """Checks on where the model came from: author and license."""
    out = []
    if info["author"] not in policy.get("trusted_authors", []):
        out.append({"file": "*", "rule": "untrusted_author", "scanner": "gate",
                    "detail": f"author '{info['author']}' is not on the trusted list"})
    lic = info.get("license")
    if not lic:
        out.append({"file": "*", "rule": "missing_license", "scanner": "gate", "detail": "model card declares no license"})
    elif lic.lower() not in [x.lower() for x in policy.get("allowed_licenses", [])]:
        out.append({"file": "*", "rule": "license_not_allowed", "scanner": "gate", "detail": f"license '{lic}'"})
    return out


def decide(findings, policy):
    """Attach the policy action to each finding and return the overall decision."""
    for f in findings:
        f["action"] = policy["rules"][f["rule"]]
    actions = {f["action"] for f in findings}
    return "BLOCK" if "block" in actions else "WARN" if "warn" in actions else "PASS"


def dedupe(findings):
    seen, out = set(), []
    for f in findings:
        key = (f["file"], f["rule"], f["scanner"], f["detail"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def run(folder, policy, policy_path, source=None, pre_findings=()):
    files, findings, versions = scan_folder(folder)
    findings = list(pre_findings) + findings
    if source:
        findings += source_findings(source, policy)
    findings = dedupe(findings)
    decision = decide(findings, policy)
    order = {"block": 0, "warn": 1, "info": 2}
    findings.sort(key=lambda f: (order[f["action"]], f["file"], f["rule"]))
    return {
        "decision": decision,
        "scanned_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": source or {"path": str(folder)},
        "policy": {"file": str(policy_path), "sha256": sha256_file(policy_path)},
        "tools": versions,
        "files": files,
        "findings": findings,
    }


def markdown(record):
    icon = {"PASS": "✅", "WARN": "⚠️", "BLOCK": "⛔"}[record["decision"]]
    src = record["source"]
    label = f"{src['repo']} @ {src['sha'][:12]}" if "repo" in src else src["path"]
    lines = [f"## {icon} Model scan: {record['decision']}", "", f"**Model:** `{label}`  ",
             f"**Scanned:** {record['scanned_at']} with ModelScan {record['tools']['modelscan']} "
             f"and picklescan {record['tools']['picklescan']}", ""]
    if record["findings"]:
        lines += ["| Action | File | Finding | Scanner | Detail |", "|---|---|---|---|---|"]
        for f in record["findings"]:
            lines.append(f"| {f['action'].upper()} | `{f['file']}` | {RULE_TEXT[f['rule']]} | {f['scanner']} | {f['detail']} |")
    else:
        lines.append("No findings.")
    lines += ["", "<details><summary>Files examined</summary>", "", "| File | Type | Size | SHA-256 |", "|---|---|---|---|"]
    for f in record["files"]:
        lines.append(f"| `{f['file']}` | {f['format']} ({f['kind']}) | {f['bytes']:,} | `{f['sha256'][:16]}…` |")
    lines += ["", "</details>", ""]
    return "\n".join(lines)


def save(record, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src = record["source"]
    name = src.get("repo") or Path(src["path"]).name
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    stamp = record["scanned_at"].replace(":", "").replace("+0000", "Z")
    path = out_dir / f"{stamp}_{slug}.json"
    path.write_text(json.dumps(record, indent=2))
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--path", help="local folder of model files")
    where.add_argument("--hf", metavar="OWNER/NAME", help="Hugging Face model id")
    ap.add_argument("--revision", help="branch, tag or commit (default: main)")
    ap.add_argument("--policy", default=str(HERE / "policy.json"))
    ap.add_argument("--out", default=str(HERE / "results"), help="folder for JSON records")
    args = ap.parse_args(argv)

    try:
        policy = load_policy(args.policy)
        if args.path:
            folder = Path(args.path)
            if not folder.is_dir():
                raise FileNotFoundError(f"{folder} is not a folder")
            record = run(folder, policy, args.policy)
        else:
            import hf_source
            info = hf_source.model_info(args.hf, args.revision)
            with tempfile.TemporaryDirectory(prefix="modelscan-") as tmp:
                fetched = hf_source.download(info, tmp, policy["max_file_mb"])
                source = {k: info[k] for k in ("repo", "author", "sha", "license")}
                record = run(Path(tmp), policy, args.policy, source=source, pre_findings=fetched)
    except Exception as e:  # the gate failing must never look like a pass
        print(f"gate error: {e.__class__.__name__}: {e}", file=sys.stderr)
        return 2

    path = save(record, args.out)
    md = markdown(record)
    print(md)
    print(f"Record saved: {path}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    return 1 if record["decision"] == "BLOCK" else 0


if __name__ == "__main__":
    sys.exit(main())
