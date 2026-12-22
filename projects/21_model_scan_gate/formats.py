"""Sort model files by what they can do when loaded.

Nothing here ever loads a model. Files are classed by extension and their
first bytes only.

  data_only     safetensors, ONNX: tensors (and for ONNX a graph) but no
                Python code runs on load.
  code_capable  pickle-based (.pkl, .bin, .pt, .pth, .ckpt, ...) and Keras
                .h5/.keras: loading can run code the author chose.
  not_model     configs, tokenizers, docs: skipped by the scanners.
  unknown       anything else.
"""
import json
import struct
from pathlib import Path

PICKLE_EXTS = {".pkl", ".pickle", ".bin", ".pt", ".pth", ".ckpt", ".joblib", ".dat", ".data", ".npy", ".npz"}
KERAS_EXTS = {".h5", ".hdf5", ".keras"}
DATA_ONLY_EXTS = {".safetensors", ".onnx", ".gguf"}
NOT_MODEL_EXTS = {".json", ".txt", ".md", ".model", ".yaml", ".yml", ".py", ".gitattributes", ".jinja", ".csv", ".png", ".jpg"}
NOT_MODEL_NAMES = {".gitattributes", "LICENSE", "README", "README.md", "NOTICE"}

SAFETENSORS_MAX_HEADER = 100 * 1024 * 1024


def classify(path):
    """Return (kind, fmt) for one file: kind is data_only, code_capable, not_model or unknown."""
    p = Path(path)
    ext = p.suffix.lower()
    if p.name in NOT_MODEL_NAMES or ext in NOT_MODEL_EXTS:
        return "not_model", ext.lstrip(".") or p.name
    if ext in DATA_ONLY_EXTS:
        return "data_only", ext.lstrip(".")
    if ext in KERAS_EXTS:
        return "code_capable", "keras"
    if ext in PICKLE_EXTS:
        return "code_capable", "pickle"
    head = p.read_bytes()[:4] if p.is_file() else b""
    if head[:2] in (b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05") or head == b"PK\x03\x04":
        return "code_capable", "pickle"
    return "unknown", ext.lstrip(".") or "no-extension"


def check_safetensors(path):
    """Validate a safetensors header without loading tensors. Returns None if fine, else a reason."""
    data = Path(path).read_bytes()
    if len(data) < 8:
        return "file shorter than the 8-byte header length"
    (n,) = struct.unpack("<Q", data[:8])
    if n > SAFETENSORS_MAX_HEADER or 8 + n > len(data):
        return f"header length {n} runs past the end of the file"
    try:
        header = json.loads(data[8:8 + n])
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return f"header is not valid JSON ({e.__class__.__name__})"
    if not isinstance(header, dict):
        return "header is not a JSON object"
    body = len(data) - 8 - n
    for name, info in header.items():
        if name == "__metadata__":
            continue
        try:
            start, end = info["data_offsets"]
        except (TypeError, KeyError, ValueError):
            return f"tensor {name!r} has no valid data_offsets"
        if not (0 <= start <= end <= body):
            return f"tensor {name!r} points outside the file"
    return None
