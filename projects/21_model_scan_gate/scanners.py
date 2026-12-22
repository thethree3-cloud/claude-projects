"""Run the two open-source scanners and turn their output into findings.

Neither scanner loads the model: both read pickle opcodes (and ModelScan
reads Keras configs) to see which Python functions a file would import.

  picklescan  Python API, one pickle-family file at a time. Rates every
              import it sees: Dangerous, Suspicious (unknown), or Innocuous.
  ModelScan   CLI over the whole folder, JSON report. Rates issues LOW to
              CRITICAL and also covers Keras .h5 Lambda layers.

Each finding is a dict: {"file", "rule", "scanner", "detail"}.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODELSCAN_SEVERITY_RULE = {
    "CRITICAL": "dangerous_import",
    "HIGH": "dangerous_import",
    "MEDIUM": "suspicious_import",
    "LOW": "suspicious_import",
}

# ModelScan exit codes (checked against modelscan 0.8.8):
# 0 scanned, no issues | 1 issues found | 2 scan errors | 3 nothing it could scan
MODELSCAN_OK_CODES = {0, 1, 2, 3}


def picklescan_file(path, rel):
    """Scan one pickle-family file. Returns (findings, covered)."""
    from picklescan.scanner import scan_file_path

    result = scan_file_path(str(path))
    findings = []
    if result.scan_err:
        findings.append({"file": rel, "rule": "scan_error", "scanner": "picklescan",
                         "detail": "picklescan could not parse the file"})
    for g in result.globals:
        safety = g.safety.name
        if safety == "Dangerous":
            rule = "dangerous_import"
        elif safety == "Suspicious":
            rule = "suspicious_import"
        else:
            continue
        findings.append({"file": rel, "rule": rule, "scanner": "picklescan",
                         "detail": f"imports {g.module}.{g.name} ({safety.lower()})"})
    return findings, result.scanned_files > 0 and not result.scan_err


def _modelscan_command():
    exe = Path(sys.executable).with_name("modelscan")
    if exe.exists():
        return [str(exe)]
    found = shutil.which("modelscan")
    if found:
        return [found]
    raise FileNotFoundError("modelscan is not installed (pip install -r requirements.txt)")


def modelscan_folder(folder):
    """Scan a whole folder. Returns (findings, covered_files, version)."""
    folder = Path(folder)
    fd, report = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        proc = subprocess.run(
            _modelscan_command() + ["-p", str(folder), "-r", "json", "-o", report],
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode not in MODELSCAN_OK_CODES:
            return ([{"file": "*", "rule": "scan_error", "scanner": "modelscan",
                      "detail": f"modelscan exited {proc.returncode}: {proc.stderr.strip()[:300]}"}], set(), None)
        data = json.loads(Path(report).read_text())
    finally:
        Path(report).unlink(missing_ok=True)

    def rel(source):
        # Sources look like "pytorch_model.bin:archive/data.pkl" for files inside archives.
        name = str(source).split(":", 1)[0]
        p = Path(name)
        return (p.relative_to(folder) if p.is_absolute() and p.is_relative_to(folder) else p).as_posix()

    summary = data.get("summary", {})
    covered = {rel(s) for s in summary.get("scanned", {}).get("scanned_files", [])}
    findings = []
    for issue in data.get("issues", []):
        rule = MODELSCAN_SEVERITY_RULE.get(issue.get("severity", "").upper(), "suspicious_import")
        findings.append({"file": rel(issue.get("source", "*")), "rule": rule, "scanner": "modelscan",
                         "detail": f"{issue.get('severity')}: {issue.get('description')}"})
    for err in data.get("errors", []):
        findings.append({"file": rel(err.get("source", "*")), "rule": "scan_error", "scanner": "modelscan",
                         "detail": f"{err.get('category')}: {err.get('description')}"})
    return findings, covered, summary.get("modelscan_version")


def picklescan_version():
    try:
        from importlib.metadata import version
        return version("picklescan")
    except Exception:
        return None
