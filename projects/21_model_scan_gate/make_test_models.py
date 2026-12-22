"""Write four tiny test models into samples/, one per gate outcome.

    safe/        safetensors only                       -> PASS
    suspicious/  pickle importing an unknown class      -> WARN
    unsafe/      pickle that would run a shell command  -> BLOCK
    tampered/    safetensors with a broken header       -> BLOCK

The unsafe pickle is written opcode by opcode, so this script never builds
or loads the payload as a Python object. Its command is a harmless echo, and
the gate never loads it either: it only reads the opcodes.

The samples are generated, not committed, so a known-bad pickle never sits
in the repository.
"""
import json
import pickle
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def safetensors_bytes(values=(0.5, -1.25, 2.0, 3.5)):
    data = struct.pack(f"<{len(values)}f", *values)
    header = json.dumps({"weight": {"dtype": "F32", "shape": [len(values)], "data_offsets": [0, len(data)]},
                         "__metadata__": {"format": "pt"}}).encode()
    return struct.pack("<Q", len(header)) + header + data


def global_call_pickle(module, name, arg):
    """Pickle opcodes for calling module.name(arg) on load: PROTO 4, GLOBAL, arg, TUPLE1, REDUCE, STOP."""
    a = arg.encode()
    assert len(a) < 256
    return (pickle.PROTO + b"\x04" + pickle.GLOBAL + f"{module}\n{name}\n".encode()
            + pickle.SHORT_BINUNICODE + bytes([len(a)]) + a + pickle.TUPLE1 + pickle.REDUCE + pickle.STOP)


def write_samples(root):
    root = Path(root)
    config = json.dumps({"model_type": "demo", "hidden_size": 4}, indent=2)
    samples = {
        "safe": {"model.safetensors": safetensors_bytes(), "config.json": config.encode()},
        "suspicious": {"model.pkl": global_call_pickle("custom_layers", "DemoLayer", "init"), "config.json": config.encode()},
        "unsafe": {"pytorch_model.bin": global_call_pickle("os", "system", "echo this model just ran code on your machine"),
                   "config.json": config.encode()},
        "tampered": {"model.safetensors": struct.pack("<Q", 10 ** 9) + b'{"weight":', "config.json": config.encode()},
    }
    for folder, files in samples.items():
        d = root / folder
        d.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (d / name).write_bytes(data)
    return sorted(samples)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "samples"
    print("wrote", ", ".join(write_samples(out)), "to", out)
