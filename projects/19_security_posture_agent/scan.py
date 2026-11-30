"""Read-only security scan of this Windows machine (run from WSL).

    python scan.py                         # scan, compare with the previous scan, report
    python scan.py --baseline FILE         # compare with a specific (trusted) snapshot
    python scan.py --no-baseline           # skip the comparison
    python scan.py --from-snapshot FILE    # re-check a saved snapshot
    python scan.py --explain               # also ask Claude for a plain-English summary
    python scan.py --explain-dry-run       # save what --explain would send, send nothing
    python scan.py --discover 192.168.1.0/24   # also list devices on YOUR network (opt-in, needs nmap)

Snapshots and reports go under data/ (gitignored): they hold real machine details.
--explain is the only option that sends anything off this computer: the
findings (not the snapshot), with username, computer name and account IDs
replaced. A copy of exactly what was sent is saved under data/llm_input/.
--discover is the only option that sends packets to other machines, and only to
private addresses on a network this PC is connected to (see scope.py).
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import baseline
import checks
import explain
import redact
import report
import report_html
import scope
import snapshot
import validate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from-snapshot", metavar="FILE", help="check a saved snapshot instead of scanning")
    parser.add_argument("--baseline", metavar="FILE", help="snapshot to compare with (default: the previous one)")
    parser.add_argument("--no-baseline", action="store_true", help="don't compare with an earlier scan")
    parser.add_argument("--explain", action="store_true", help="ask Claude to group and explain the findings")
    parser.add_argument("--explain-dry-run", action="store_true",
                        help="save the redacted data --explain would send, without sending it")
    parser.add_argument("--require-admin", action="store_true",
                        help="stop instead of running a partial scan without admin rights")
    parser.add_argument("--discover", nargs="+", metavar="NETWORK",
                        help="also scan these networks of yours for devices and open ports with nmap, "
                             "e.g. 192.168.1.0/24 (private addresses on a connected network only)")
    parser.add_argument("--out", default=None, help="folder for the snapshot and report (default: data/)")
    args = parser.parse_args(argv)
    argv_used = list(sys.argv[1:] if argv is None else argv)
    if args.baseline and args.no_baseline:
        parser.error("--baseline and --no-baseline can't be used together")
    if args.explain and args.explain_dry_run:
        parser.error("--explain and --explain-dry-run can't be used together")
    if args.discover and args.from_snapshot:
        parser.error("--discover scans the network now; it can't be used with --from-snapshot")

    data_dir = Path(args.out) if args.out else snapshot.DEFAULT_DIR.parent
    snap_dir = data_dir / "snapshots"
    report_dir = data_dir / "reports"

    if args.from_snapshot:
        snap_path = Path(args.from_snapshot)
        snap = snapshot.load_snapshot(snap_path)
        snap_dir = snap_path.parent
        print(f"Checking saved snapshot {snap_path}")
    else:
        if args.require_admin and not windows_admin():
            print("Not running as admin, so nothing was scanned (--require-admin).\n"
                  "Open PowerShell as Administrator and run these two lines:\n\n  " + admin_command(argv_used), file=sys.stderr)
            return 2
        networks = None
        if args.discover:
            import collectors
            try:  # refuse a bad target before collecting anything
                networks = scope.validate(args.discover, collectors.collect_network_interfaces()["items"])
            except scope.ScopeError as e:
                print(f"Network discovery refused: {e}", file=sys.stderr)
                return 2
        print("Collecting (read-only)...")
        snap = snapshot.build_snapshot()
        if networks:
            import netscan
            print("Network discovery (opt-in, nmap connect scan, no scripts or logins); "
                  "this PC is judged by its firewall rules instead:")
            snap["sections"]["lan_devices"] = netscan.discover(
                networks, snap["sections"]["network_interfaces"]["items"])
        snap_path = snapshot.save_snapshot(snap, snap_dir)
        print(f"Snapshot: {snap_path}")
    print(snapshot.summarize(snap))

    findings = checks.run_checks(snap)
    changes = None
    if not args.no_baseline:
        base_path = args.baseline or baseline.previous_snapshot_path(
            snap_dir, snap_path, admin=snapshot.is_admin(snap))
        if base_path:
            d, change_findings, label = baseline.compare(snap, base_path)
            findings = checks.sort_findings(findings + change_findings)
            changes = {"diff": d, "label": label}
            print(f"\nCompared with {label}: {len(change_findings)} change finding(s)")
        else:
            changes = {"diff": None}
            print("\nNo earlier scan to compare with yet; the next scan will show what changed.")
        disc = (snap["sections"].get("lan_devices") or {})
        if disc.get("ok"):
            dev_path = baseline.previous_discovery_path(snap_dir, snap_path, disc.get("scope"))
            if dev_path:
                old = snapshot.load_snapshot(dev_path)
                new_devices = baseline.new_device_findings(snap, old, f"{Path(dev_path).name} ({old['collected_at']})")
                findings = checks.sort_findings(findings + new_devices)
                print(f"Devices compared with {Path(dev_path).name}: {len(new_devices)} new")
            else:
                print("First discovery of this network: the next --discover scan will flag new devices.")

    ai = None
    if args.explain or args.explain_dry_run:
        ai = run_explain(snap, findings, changes, data_dir, dry_run=args.explain_dry_run)

    path = report.save_report(report.render(snap, findings, changes, ai), snap, report_dir)
    html_path = report_html.save(report_html.render(snap, findings, changes, ai), snap, report_dir)

    counts = Counter(f["severity"] for f in findings)
    print("\nFindings: " + ", ".join(f"{counts[s]} {s}" for s in checks.SEVERITY_ORDER))
    for f in findings:
        if f["severity"] in ("high", "medium"):
            print(f"  [{f['severity'].upper()}] {report.clean(f['title'], 100)}")
    if snapshot.is_admin(snap) is False:
        print("\nPartial scan: not running as admin, so Defender exclusions, BitLocker, the firewall\n"
              "rules (which ports other devices can reach) and most listening programs couldn't be\n"
              "checked. For a full scan, open PowerShell as Administrator and run these two lines:\n\n  " + admin_command(argv_used))
    lan = scope.suggestion((snap["sections"].get("network_interfaces") or {}).get("items") or [])
    if lan and "lan_devices" not in snap["sections"]:
        print(f"\nTo also list the devices on your network (opt-in, needs nmap): python3 scan.py --discover {lan}")
    print(f"\nReport: {html_path}  (open in a browser)")
    print(f"        {path}")
    print("Snapshot and report hold real machine details. They stay local; don't commit or share them.")

    failed = [n for n, s in snap["sections"].items() if not s["ok"]]
    return 1 if len(failed) == len(snap["sections"]) else 0


def windows_admin():
    """Is the Windows side running elevated? (Admin rights pass through WSL when
    WSL is started from an Administrator terminal.)"""
    import collectors
    host = collectors.collect_host_info()
    return bool(host["ok"] and host["items"][0]["is_admin"])


def admin_command(args):
    """The two lines to paste into an Administrator PowerShell to repeat this scan with admin rights.

    Two steps on purpose: the one-line `wsl -e bash -lc "..."` form printed nothing when tested
    live, while typing `wsl` first and then the command works."""
    import shlex
    here = Path(__file__).resolve().parent
    keep, skip_next = [], False
    for a in args:  # drop options that point at a saved snapshot or ask for admin again
        if skip_next:
            skip_next = False
            continue
        if a in ("--from-snapshot",):
            skip_next = True
            continue
        keep.append(a)
    inner = f"cd {shlex.quote(str(here))} && {shlex.quote(sys.executable)} scan.py {' '.join(map(shlex.quote, keep))}"
    return f"wsl\n  {inner.strip()}"


def prepare_explain(snap, findings, changes_label=None):
    """(redactor, payload, request) for the explain step: what scan.py and the eval send."""
    red = redact.Redactor(snap)
    payload = explain.build_payload(findings, red, changes_label)
    return red, payload, explain.build_request(payload)


def explain_and_validate(snap, findings, changes_label=None, client=None):
    """The whole explain step: redact, call Claude, validate. Shared by scan.py
    and evals/run_eval.py so the eval measures exactly what users run.
    Returns (request, raw, info, validated); raises explain.ExplainError."""
    red, payload, request = prepare_explain(snap, findings, changes_label)
    raw, info = explain.explain(payload, client=client)
    return request, raw, info, validate.validate(raw, findings, red)


def run_explain(snap, findings, changes, data_dir, dry_run=False, client=None):
    """Save the exact payload locally, call Claude, validate.
    Returns the report's `ai` dict; never raises, so the scan always finishes."""
    label = (changes or {}).get("label")
    _, _, request = prepare_explain(snap, findings, label)
    sent_dir = data_dir / "llm_input"
    sent_dir.mkdir(parents=True, exist_ok=True)
    stamp = snap["collected_at"].replace(":", "").replace("-", "").replace("+0000", "Z")
    sent_path = sent_dir / f"llm_input_{stamp}.json"
    sent_path.write_text(json.dumps(request, indent=2, ensure_ascii=False), encoding="utf-8")

    if dry_run:
        print(f"\nDry run: nothing sent. What --explain would send: {sent_path}")
        return {"error": f"dry run, nothing sent (payload saved to {sent_path.name})"}
    if not findings:
        return {"error": "no findings to explain"}

    print(f"\nAsking Claude ({explain.MODEL}) to explain {len(findings)} findings "
          f"(redacted copy of what's sent: {sent_path})...")
    try:
        _, raw, info, v = explain_and_validate(snap, findings, label, client=client)
    except explain.ExplainError as e:
        print(f"  Explanation skipped: {e}")
        return {"error": str(e)}
    # Keep Claude's raw answer next to what was sent: for re-validating and for evals.
    (sent_dir / f"llm_response_{stamp}.json").write_text(
        json.dumps({"answer": raw, "info": info}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  Validator: {len(v['groups'])} group(s), {len(v['rejected'])} item(s) removed")
    if not v["accepted"]:
        return {"error": "Claude's answer didn't pass the checks: " + "; ".join(v["rejected"][:3])}
    return {"validated": v, "info": info}


if __name__ == "__main__":
    sys.exit(main())
