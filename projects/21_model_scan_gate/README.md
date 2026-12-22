# Model Scan Gate

A release gate for AI models. Before a model is allowed into production, the
gate downloads it, scans every file with two open-source scanners, applies a
written policy, and either **passes**, **warns** or **blocks** the release. A
GitHub Actions workflow runs it, and the release job can't start unless the
scan passes.

It never loads a model. It reads file headers and pickle opcodes only, so a
malicious model can't run anything during the scan.

## Why this exists

Downloading a model is closer to downloading a program than a data file. The
most common model format in the Python world, **pickle** (used by `.pkl`,
`.pt`, `.pth`, `.ckpt` and most `pytorch_model.bin` files), is a small
instruction language. One instruction says "import this function", another says
"call it". When you load the file, Python follows the instructions. A model
author can make loading call `os.system`, open a network connection, or
anything else, and the weights still load normally afterwards, so nobody
notices.

**safetensors** was designed to remove that risk. The file is an 8-byte length,
a JSON header listing each tensor's name, type, shape and byte range, then raw
numbers. There is no instruction to import or call anything, so loading one
can't run code. The worst a bad safetensors file can do is be malformed, which
the gate checks for.

Keras `.h5` files sit in between: the weights are data, but a saved model can
include a `Lambda` layer holding Python code. ONNX and GGUF are graphs and
tensors with no Python on load.

## What it checks

| Rule | Default | Why |
|---|---|---|
| `dangerous_import` | **block** | A scanner found a call like `os.system`, `eval`, `subprocess` or `builtins.exec` that would run on load. |
| `scan_error` | **block** | A file couldn't be scanned. An unscannable file is not a clean file, so the gate fails closed. |
| `invalid_safetensors` | **block** | The header doesn't parse or points outside the file: broken or tampered. |
| `hash_mismatch` | **block** | The downloaded file isn't the one Hugging Face published a SHA-256 for. |
| `too_large` | **block** | Over the size cap (100 MB by default), so it wasn't downloaded or scanned. |
| `license_not_allowed` | **block** | The license isn't on the approved list. |
| `suspicious_import` | warn | An import the scanner doesn't recognize, like a custom layer class. Often legitimate, worth a look. |
| `code_capable_format` | warn | Pickle or Keras file. Clean today, but safetensors removes the risk entirely. |
| `not_scanned` | warn | A code-capable file that neither scanner reported examining. |
| `unknown_format` | warn | A file type the gate doesn't recognize. |
| `untrusted_author` | warn | The publisher isn't on the trusted list. |
| `missing_license` | warn | The model card declares no license. |

### Choosing block or warn

All actions live in [policy.json](policy.json), not in code, so tuning is a
reviewable diff and the record of every scan stores the policy's hash.

The defaults follow one test: **block what is either proven harmful or
unverifiable; warn on what is risky but common.** If the gate blocked every
pickle file, it would block most of Hugging Face, teams would start asking for
exceptions, and the gate would lose its credibility. So pickle formats warn, and
the scanners decide whether a specific pickle is dangerous. Errors block,
because "couldn't scan" must never turn into "passed". A stricter team could
flip `code_capable_format` or `not_scanned` to block once their models are on
safetensors. A test confirms that changing the policy changes the decision.

## Two scanners, and why

- **[picklescan](https://github.com/mmaitre314/picklescan)** reads every import in a
  pickle and rates it Dangerous, Suspicious (unknown) or Innocuous.
- **[ModelScan](https://github.com/protectai/modelscan)** rates issues from LOW to
  CRITICAL and also checks Keras files for Lambda layers.

Building this found a real gap. **ModelScan 0.8.8 skipped a plain pickle
renamed `pytorch_model.bin`**: it reads `.bin` files only when they're PyTorch
zip archives, so it reported "nothing scanned" with no warning. picklescan
caught the same file as `os.system`. The gate runs both, and flags any
code-capable file that neither one reports examining (`not_scanned`). A test
locks in that ModelScan behavior, so a scanner upgrade that changes it will
show up in CI.

## Results

| Input | Decision | What happened |
|---|---|---|
| `samples/safe`: safetensors + config | ✅ PASS (exit 0) | No findings |
| `samples/suspicious`: pickle importing an unknown class | ⚠️ WARN (exit 0) | Pickle format + unknown import |
| `samples/unsafe`: pickle that calls `os.system` | ⛔ BLOCK (exit 1) | picklescan: dangerous `os.system` |
| `samples/tampered`: safetensors header claims 1 GB | ⛔ BLOCK (exit 1) | Header runs past the end of the file |
| `hf-internal-testing/tiny-random-bert` (real, pinned to `f171d7baecaf`) | ⚠️ WARN (exit 0) | No license, untrusted author, `pytorch_model.bin` and `tf_model.h5` are code-capable, neither scanner examined the `.h5`. The 3 files Hugging Face publishes a SHA-256 for (`.bin`, `.h5`, `.onnx`) matched it. |

The samples are written by [make_test_models.py](make_test_models.py) at test
time, opcode by opcode, so a known-bad pickle never sits in the repository. The
unsafe one's command is a harmless `echo`, and nothing ever loads it.

## Run it

```bash
pip install -r requirements.txt
python make_test_models.py
python gate.py --path samples/unsafe
python gate.py --hf hf-internal-testing/tiny-random-bert
python -m unittest -v
```

Exit codes: **0** pass or warn, **1** block, **2** the gate itself failed. A
failure is exit 2, never 0, so a broken gate can't wave a model through.

Each run writes a JSON record to `results/`: the model and pinned commit, the
tool versions, the policy file's hash, every file's SHA-256 and type, and every
finding with its action. In CI the same summary appears on the run page and the
record is kept as an artifact.

## The pipeline

[`.github/workflows/project-21-model-scan-gate.yml`](../../.github/workflows/project-21-model-scan-gate.yml):

1. **test**: 20 unit and end-to-end tests (no network; Hugging Face calls are faked).
2. **prove-block**: scans the unsafe and tampered samples and fails if either one is *not* blocked.
3. **scan**: scans the release candidate. By default that's the real Hugging Face
   model above; a manual run can pick any sample, including `sample-unsafe`.
4. **release**: `needs: scan`, so it only runs if the scan didn't block. It's a
   placeholder for a real promotion step.

## How the download is protected

- The model is pinned to an exact commit, and the record names it.
- Each file's SHA-256 is checked against the hash Hugging Face publishes. Hugging Face only publishes one for files stored in Git LFS (usually the large weight files), so small files are recorded but not verified.
- Files over the cap are never downloaded, and a download that grows past the
  cap is stopped and deleted.
- File names that would write outside the download folder (`../evil.pkl`) are refused.
- No token and no extra packages: plain HTTPS to the public API.

## Limits

- **Scanners look for code, not poisoned weights.** A neural backdoor (a model
  trained to misbehave on a trigger phrase) is ordinary numbers in a
  safetensors file and passes this gate. Catching that takes behavioral testing
  or red-teaming.
- Pickle scanning is a deny-list plus "unknown" warnings. A new dangerous
  function that isn't on a scanner's list shows up as `suspicious_import`
  (warn), not block.
- ONNX custom operators and GGUF aren't inspected beyond their file type.
- License and author checks use what the model card declares, which the author controls.
- This is a working miniature of what commercial model-scanning platforms do in
  release pipelines. It isn't a replacement for one.

## Files

| File | Does |
|---|---|
| [gate.py](gate.py) | CLI, policy, decision, record and summary |
| [scanners.py](scanners.py) | Runs picklescan and ModelScan, normalizes their findings |
| [formats.py](formats.py) | Classes files by what they can do on load; validates safetensors headers |
| [hf_source.py](hf_source.py) | Pinned, hash-checked Hugging Face download |
| [make_test_models.py](make_test_models.py) | Writes the four test models |
| [policy.json](policy.json) | Block/warn rules, trusted authors, allowed licenses, size cap |
| [test_gate.py](test_gate.py) | 20 tests |
