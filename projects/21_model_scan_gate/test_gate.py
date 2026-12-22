"""Tests for the model scan gate. Run: python -m unittest -v

No network: Hugging Face calls are faked. The end-to-end tests need the
scanners from requirements.txt and are skipped without them.
"""
import io
import json
import os
import pickletools
import struct
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

import formats
import gate
import hf_source
import make_test_models

HERE = Path(__file__).resolve().parent
POLICY = HERE / "policy.json"

try:
    import picklescan  # noqa: F401
    import scanners
    scanners._modelscan_command()
    HAVE_SCANNERS = True
except Exception:
    HAVE_SCANNERS = False


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class FormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_classify_by_extension(self):
        cases = {"model.safetensors": "data_only", "model.onnx": "data_only", "pytorch_model.bin": "code_capable",
                 "model.pt": "code_capable", "tf_model.h5": "code_capable", "config.json": "not_model",
                 "vocab.txt": "not_model", ".gitattributes": "not_model", "weights.xyz": "unknown"}
        for name, kind in cases.items():
            self.assertEqual(formats.classify(write(self.tmp / name, b"x"))[0], kind, name)

    def test_classify_spots_pickle_by_magic_bytes(self):
        p = write(self.tmp / "weights.xyz", b"\x80\x04K\x01.")
        self.assertEqual(formats.classify(p), ("code_capable", "pickle"))

    def test_valid_safetensors(self):
        p = write(self.tmp / "m.safetensors", make_test_models.safetensors_bytes())
        self.assertIsNone(formats.check_safetensors(p))

    def test_broken_safetensors(self):
        good = make_test_models.safetensors_bytes()
        (n,) = struct.unpack("<Q", good[:8])
        header = json.loads(good[8:8 + n])
        header["weight"]["data_offsets"] = [0, 9999]
        bad_hdr = json.dumps(header).encode()
        cases = {
            "short": b"\x01\x02",
            "overrun": struct.pack("<Q", 10 ** 9) + b"{}",
            "not json": struct.pack("<Q", 3) + b"abc",
            "not object": struct.pack("<Q", 2) + b"[]",
            "offsets outside": struct.pack("<Q", len(bad_hdr)) + bad_hdr + b"\x00" * 16,
        }
        for label, data in cases.items():
            p = write(self.tmp / f"{label}.safetensors", data)
            self.assertIsNotNone(formats.check_safetensors(p), label)


class TestModelTests(unittest.TestCase):
    def test_unsafe_sample_calls_os_system_without_being_loaded(self):
        data = make_test_models.global_call_pickle("os", "system", "echo hi")
        ops = [(op.name, arg) for op, arg, _ in pickletools.genops(data)]
        self.assertIn(("GLOBAL", "os system"), ops)
        self.assertIn(("REDUCE", None), ops)

    def test_writes_four_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(make_test_models.write_samples(tmp), ["safe", "suspicious", "tampered", "unsafe"])


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = gate.load_policy(POLICY)

    def test_policy_covers_every_rule(self):
        self.assertEqual(set(self.policy["rules"]), set(gate.RULE_TEXT))

    def test_rejects_unknown_action(self):
        bad = dict(self.policy, rules=dict(self.policy["rules"], dangerous_import="ignore"))
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(bad, f)
        with self.assertRaises(ValueError):
            gate.load_policy(f.name)
        os.unlink(f.name)

    def test_rejects_missing_rule(self):
        rules = dict(self.policy["rules"])
        del rules["scan_error"]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(dict(self.policy, rules=rules), f)
        with self.assertRaises(ValueError):
            gate.load_policy(f.name)
        os.unlink(f.name)

    def test_decision_takes_the_strictest_action(self):
        f = lambda rule: {"file": "m", "rule": rule, "scanner": "t", "detail": ""}
        self.assertEqual(gate.decide([], self.policy), "PASS")
        self.assertEqual(gate.decide([f("missing_license")], self.policy), "WARN")
        self.assertEqual(gate.decide([f("missing_license"), f("dangerous_import")], self.policy), "BLOCK")

    def test_changing_policy_changes_the_decision(self):
        loose = dict(self.policy, rules=dict(self.policy["rules"], suspicious_import="block"))
        finding = [{"file": "m", "rule": "suspicious_import", "scanner": "t", "detail": ""}]
        self.assertEqual(gate.decide(finding, loose), "BLOCK")

    def test_source_checks(self):
        info = {"author": "someone", "license": None}
        rules = {f["rule"] for f in gate.source_findings(info, self.policy)}
        self.assertEqual(rules, {"untrusted_author", "missing_license"})
        info = {"author": "google", "license": "Apache-2.0"}
        self.assertEqual(gate.source_findings(info, self.policy), [])
        info = {"author": "google", "license": "cc-by-nc-4.0"}
        self.assertEqual([f["rule"] for f in gate.source_findings(info, self.policy)], ["license_not_allowed"])


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class HuggingFaceTests(unittest.TestCase):
    def test_safe_target_refuses_paths_outside_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNotNone(hf_source.safe_target(tmp, "onnx/model.onnx"))
            self.assertIsNone(hf_source.safe_target(tmp, "../evil.pkl"))
            self.assertIsNone(hf_source.safe_target(tmp, "/etc/passwd"))

    def test_model_info_reads_license_from_tags_when_card_has_none(self):
        api = {"id": "org/m", "author": "org", "sha": "abc", "tags": ["license:mit"], "cardData": None,
               "siblings": [{"rfilename": "model.safetensors", "size": 10, "lfs": {"sha256": "f" * 64}}]}
        with mock.patch.object(hf_source, "_get", return_value=FakeResponse(json.dumps(api).encode())):
            info = hf_source.model_info("org/m")
        self.assertEqual((info["license"], info["sha"]), ("mit", "abc"))
        self.assertEqual(info["files"][0]["sha256"], "f" * 64)

    def test_download_checks_hash_size_and_paths(self):
        import hashlib
        good, tampered = b"good bytes", b"swapped bytes"
        info = {"repo": "org/m", "sha": "abc", "files": [
            {"name": "ok.safetensors", "size": len(good), "sha256": hashlib.sha256(good).hexdigest()},
            {"name": "swapped.bin", "size": len(tampered), "sha256": hashlib.sha256(b"original").hexdigest()},
            {"name": "huge.bin", "size": 500 * 1024 * 1024, "sha256": None},
            {"name": "../escape.pkl", "size": 1, "sha256": None},
        ]}
        bodies = {"ok.safetensors": good, "swapped.bin": tampered}

        def fake_get(url, timeout=60):
            return FakeResponse(bodies[url.rsplit("/", 1)[1]])

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(hf_source, "_get", side_effect=fake_get):
            found = hf_source.download(info, tmp, max_file_mb=100)
            self.assertTrue((Path(tmp) / "ok.safetensors").exists())
            self.assertFalse((Path(tmp) / "huge.bin").exists())
        rules = {f["file"]: f["rule"] for f in found}
        self.assertEqual(rules, {"swapped.bin": "hash_mismatch", "huge.bin": "too_large", "../escape.pkl": "scan_error"})


@unittest.skipUnless(HAVE_SCANNERS, "scanners not installed (pip install -r requirements.txt)")
class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        make_test_models.write_samples(cls.tmp / "samples")

    def gate(self, sample, *extra):
        out = self.tmp / "results"
        with redirect_stdout(io.StringIO()) as so, redirect_stderr(io.StringIO()):
            code = gate.main(["--path", str(self.tmp / "samples" / sample), "--out", str(out), *extra])
        return code, so.getvalue()

    def test_each_sample_gets_the_expected_decision(self):
        expected = {"safe": (0, "PASS"), "suspicious": (0, "WARN"), "unsafe": (1, "BLOCK"), "tampered": (1, "BLOCK")}
        for sample, (code, decision) in expected.items():
            got_code, text = self.gate(sample)
            self.assertEqual(got_code, code, sample)
            self.assertIn(f"Model scan: {decision}", text, sample)

    def test_unsafe_record_names_os_system(self):
        policy = gate.load_policy(POLICY)
        record = gate.run(self.tmp / "samples" / "unsafe", policy, POLICY)
        blocks = [f for f in record["findings"] if f["action"] == "block"]
        self.assertTrue(any("os.system" in f["detail"] for f in blocks))
        self.assertEqual(record["findings"][0]["action"], "block")  # blocks listed first

    def test_modelscan_misses_a_raw_pickle_named_bin_and_picklescan_catches_it(self):
        # Why the gate runs two scanners: ModelScan 0.8.8 only reads .bin files that are
        # PyTorch zip archives, so a plain pickle renamed pytorch_model.bin goes unscanned.
        folder = self.tmp / "samples" / "unsafe"
        ms_findings, ms_covered, _ = scanners.modelscan_folder(folder)
        self.assertNotIn("pytorch_model.bin", ms_covered)
        ps_findings, ps_ok = scanners.picklescan_file(folder / "pytorch_model.bin", "pytorch_model.bin")
        self.assertTrue(ps_ok)
        self.assertEqual([f["rule"] for f in ps_findings], ["dangerous_import"])

    def test_record_and_step_summary_are_written(self):
        summary = self.tmp / "summary.md"
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
            self.gate("unsafe")
        self.assertIn("BLOCK", summary.read_text())
        records = sorted((self.tmp / "results").glob("*_unsafe.json"))
        record = json.loads(records[-1].read_text())
        self.assertEqual(record["decision"], "BLOCK")
        self.assertEqual(len(record["policy"]["sha256"]), 64)
        self.assertTrue(all(len(f["sha256"]) == 64 for f in record["files"]))

    def test_gate_error_is_exit_2_not_a_pass(self):
        code, _ = self.gate("does-not-exist")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
