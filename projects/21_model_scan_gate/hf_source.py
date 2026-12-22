"""Fetch a Hugging Face model for scanning, without loading it.

- Pins the exact commit (sha) so the record says which version was checked.
- Checks every large file's SHA-256 against the hash Hugging Face publishes.
- Skips files over the policy's size cap instead of downloading them.
- Refuses file names that would write outside the download folder.

Uses only the public HTTPS API, so no token and no extra packages.
"""
import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://huggingface.co/api/models/"
FILES = "https://huggingface.co/{repo}/resolve/{sha}/{name}"
UA = {"User-Agent": "model-scan-gate/1.0"}


def _get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout)


def model_info(repo, revision=None):
    """Return the model's metadata: author, pinned sha, license, and files with sizes and hashes."""
    url = API + urllib.parse.quote(repo, safe="/")
    if revision:
        url += "/revision/" + urllib.parse.quote(revision, safe="")
    with _get(url + "?blobs=true") as r:
        data = json.load(r)
    card = data.get("cardData") or {}
    license_ = card.get("license")
    if not license_:
        tags = [t.split(":", 1)[1] for t in data.get("tags", []) if t.startswith("license:")]
        license_ = tags[0] if tags else None
    files = []
    for s in data.get("siblings", []):
        lfs = s.get("lfs") or {}
        files.append({"name": s["rfilename"], "size": s.get("size") or lfs.get("size"), "sha256": lfs.get("sha256")})
    return {"repo": data.get("id", repo), "author": data.get("author") or repo.split("/")[0],
            "sha": data["sha"], "license": license_, "gated": data.get("gated"), "files": files}


def safe_target(root, name):
    """Resolve name under root, or None if it would land outside root."""
    root = Path(root).resolve()
    target = (root / name).resolve()
    return target if target.is_relative_to(root) and target != root else None


def download(info, dest, max_file_mb):
    """Download the model's files into dest. Returns findings for anything skipped or tampered with."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    findings = []
    cap = max_file_mb * 1024 * 1024
    for f in info["files"]:
        name = f["name"]
        target = safe_target(dest, name)
        if target is None:
            findings.append({"file": name, "rule": "scan_error", "scanner": "fetch",
                             "detail": "file name points outside the download folder; not downloaded"})
            continue
        if f["size"] and f["size"] > cap:
            findings.append({"file": name, "rule": "too_large", "scanner": "fetch",
                             "detail": f"{f['size'] / 1e6:.0f} MB is over the {max_file_mb} MB cap; not downloaded or scanned"})
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        url = FILES.format(repo=info["repo"], sha=info["sha"], name=urllib.parse.quote(name))
        h = hashlib.sha256()
        with _get(url, timeout=300) as r, open(target, "wb") as out:
            read = 0
            while chunk := r.read(1 << 20):
                read += len(chunk)
                if read > cap:
                    break
                h.update(chunk)
                out.write(chunk)
        if read > cap:
            target.unlink()
            findings.append({"file": name, "rule": "too_large", "scanner": "fetch",
                             "detail": f"download passed the {max_file_mb} MB cap; stopped and deleted"})
            continue
        if f["sha256"] and h.hexdigest() != f["sha256"]:
            findings.append({"file": name, "rule": "hash_mismatch", "scanner": "fetch",
                             "detail": "SHA-256 does not match the hash Hugging Face publishes"})
    return findings
