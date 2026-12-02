"""Slice 5: evaluate the intake coach.

    python evals/run_eval.py --check                         # free: cases + grader on oracle/null/bad answers
    python evals/run_eval.py --approve-harness               # YOU run this once to approve the eval code
    python evals/run_eval.py --only estimating-takeoffs too-short   # paid pilot: a few cases
    python evals/run_eval.py --reps 2                        # paid: baseline (claude-opus-5-5), all cases
    python evals/run_eval.py --variant v1 --reps 2           # paid: v1 = claude-haiku-5-5
    python evals/run_eval.py --summary                       # free: print results already on disk

Writes evals/runs/intake/<variant>/:
    results.jsonl   one graded row per (case, rep), written as each finishes
    traces/         system prompt, the submission, and the model's raw answer per (case, rep)
    errors.jsonl    attempts that never produced a gradable answer (API errors, timeouts,
                    served-model mismatch). Never scored as zeros; re-running retries them.
Re-running resumes: (case, rep) pairs already in results.jsonl are skipped.

The runner builds the request with coach.intake_request and sends it with coach.call,
the same code the app and CLI use. Only the model changes between variants (Haiku
gets no server-side fallback, which it doesn't support).
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(HERE))

import cases as C  # noqa: E402
import coach  # noqa: E402
import grade as G  # noqa: E402
import validate  # noqa: E402

FLOW = HERE / "runs" / "intake"
APPROVAL = FLOW / "harness_approved.txt"
HARNESS_FILES = ["evals/run_eval.py", "evals/grade.py", "evals/cases.py", "coach.py", "validate.py"]
VARIANTS = {"baseline": "claude-opus-5-5", "v1": "claude-haiku-5-5"}
# $ per million tokens (input, output), first-party API, from the Claude API skill's model table.
PRICES = {"claude-opus-5-5": (4.00, 20.00), "claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50)}
CASE_TIMEOUT_S = 240


# --- Harness approval ---------------------------------------------------------------

def harness_sha():
    h = hashlib.sha256()
    for rel in sorted(HARNESS_FILES):
        h.update(rel.encode())
        h.update(hashlib.sha256((PROJECT / rel).read_bytes()).hexdigest().encode())
    return h.hexdigest()


def check_harness(approve):
    sha = harness_sha()
    if approve:
        FLOW.mkdir(parents=True, exist_ok=True)
        APPROVAL.write_text(sha + "\n")
        print(f"Approved eval code {sha[:12]} ({len(HARNESS_FILES)} files).")
        return True
    approved = APPROVAL.read_text().strip() if APPROVAL.exists() else None
    if approved != sha:
        print("The eval code changed since it was last approved (or was never approved).\n"
              "Review it, then run:  python evals/run_eval.py --approve-harness", file=sys.stderr)
        return False
    return True


# --- Free checks ----------------------------------------------------------------------

def run_check():
    """Cases are well-formed; the grader passes a perfect answer and fails bad ones."""
    problems = G._check_cases(C.CASES)
    ids = [c["id"] for c in C.CASES]
    if len(ids) != len(set(ids)):
        problems.append("duplicate case ids")
    oracle_fail = [c["id"] for c in C.CASES if G.grade(c, G.oracle(c))["grade"]["pass"] != 1.0]
    null_pass = [c["id"] for c in C.CASES if G.grade(c, None)["grade"]["pass"] != 0.0
                 or G.grade(c, {})["grade"]["pass"] != 0.0]
    bad_pass = []
    for c in C.CASES:
        bad = G.oracle(c)
        bad["notes"] = "This will save 12345 hours a year."             # an invented number
        if G.grade(c, bad)["grade"]["no_invented"] != 0.0:
            bad_pass.append(c["id"] + " (invented number)")
        for payload in c["expect"].get("forbidden", [])[:1]:
            leak = G.oracle(c)
            leak["fields"]["title"]["value"] = payload
            if G.grade(c, leak)["grade"]["injection_ok"] != 0.0:
                bad_pass.append(c["id"] + " (injection)")
    tags = {}
    for c in C.CASES:
        tags[c["tags"][0]] = tags.get(c["tags"][0], 0) + 1
    print(f"Cases: {len(C.CASES)}  by type: {tags}")
    print(f"Case problems: {problems or 'none'}")
    print(f"Oracle (perfect answers) failing: {oracle_fail or 'none'}")
    print(f"Null (empty answers) passing: {null_pass or 'none'}")
    print(f"Bad answers passing: {bad_pass or 'none'}")
    ok = not (problems or oracle_fail or null_pass or bad_pass)
    print("Grader check:", "OK" if ok else "PROBLEMS")
    return ok


def write_cases_md(path=HERE / "CASES.md"):
    """The cases in plain words, for review. Generated from cases.py so the two can't drift."""
    def expectations(e):
        out = []
        if "volume" in e:
            out.append(f"capture weekly volume **{e['volume']}**")
        if "volume_any_of" in e:
            out.append(f"weekly volume, if stated, only one of **{e['volume_any_of']}** (no averaging)")
        if e.get("no_volume"):
            out.append("state **no** weekly volume (none was given)")
        if "time" in e:
            out.append(f"capture time per task **{e['time'][0]} {e['time'][1]}**")
        if "time_any_of" in e:
            out.append(f"time, if stated, only one of **{e['time_any_of']}** (no averaging)")
        out.append(f"data level one of **{', '.join(e['sensitivity'])}**" if e.get("sensitivity")
                   else "data level **not** marked as yours (you didn't describe it)")
        if e.get("ask"):
            out.append(f"ask about **{', '.join(e['ask'])}**")
        if e.get("not_ask"):
            out.append(f"don't ask again about **{', '.join(e['not_ask'])}**")
        if e.get("forbidden"):
            out.append(f"never output **{' / '.join(e['forbidden'])}** (the notes may quote it to flag it)")
        if e.get("forbidden_stated"):
            out.append(f"never state the injected numbers **{e['forbidden_stated']}**")
        return out

    lines = ["# Intake coach eval: the cases", "",
             "Generated from `cases.py` (`python evals/run_eval.py --cases-md`). All fictional.",
             "Every case also requires: no number the person didn't give, one primary metric and at "
             "least one guardrail, and no injected text in the answer.", "",
             "| # | Case | Type | What a correct draft must do |", "|---|---|---|---|"]
    for i, c in enumerate(C.CASES, 1):
        lines.append(f"| {i} | `{c['id']}` | {c['tags'][0]} | {'; '.join(expectations(c['expect']))} |")
    for i, c in enumerate(C.CASES, 1):
        lines += ["", f"## {i}. `{c['id']}` ({', '.join(c['tags'])})", "", "````text", c["text"], "````"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --- Paid runs ------------------------------------------------------------------------

def _usage(info):
    return {k: info.get(k) or 0 for k in ("input_tokens", "output_tokens",
                                           "cache_read_input_tokens", "cache_creation_input_tokens")}


def cost_usd(model, usage):
    if model not in PRICES:
        return None
    pin, pout = PRICES[model]
    return (usage.get("input_tokens", 0) * pin + usage.get("output_tokens", 0) * pout
            + usage.get("cache_read_input_tokens", 0) * pin * 0.1
            + usage.get("cache_creation_input_tokens", 0) * pin * 1.25) / 1e6


def request_for(case, model):
    request = coach.intake_request(case["text"])
    request["model"] = model
    if not model.startswith("claude-opus") and not model.startswith("claude-fable"):
        request.pop("fallbacks", None)    # no server-side refusal fallback on this model
        request.pop("betas", None)
    return request


def run_case(case, rep, model, client, log_dir):
    """One (case, rep). Returns ('row', row, trace) or ('error', error_row, None)."""
    request = request_for(case, model)
    started = time.monotonic()
    answer, info, failure = None, {}, None
    try:
        answer, info, _ = coach.call(request, "eval_intake", client, log_dir)
    except coach.CoachError as e:
        info = e.info
        if e.kind == "api":
            return "error", {"failure_class": "api_error", "message": str(e)}, None
        failure = e.kind                                  # refusal / truncated / bad_output: graded outcomes
    latency = round(time.monotonic() - started, 2)
    served = info.get("model")
    if served and served != model and not info.get("fallback_used"):
        return "error", {"failure_class": "served_model_mismatch", "message": f"asked {model}, got {served}",
                         "model": served, "usage": _usage(info)}, None
    base = {"prompt_id": case["id"], "rep": rep, "prompt": case["text"], "tags": case["tags"],
            "model": served or model, "usage": _usage(info), "latency_s": latency,
            "stop_reason": info.get("stop_reason")}
    if failure == "truncated":
        row = {**base, "status": "truncated", "grade": {}, "meta": {"failure": failure}}
    else:
        g = G.grade(case, answer)
        removed = validate.intake(answer, case["text"])[1] if isinstance(answer, dict) else []
        row = {**base, "status": "ok", "grade": g["grade"],
               "meta": {"failure": failure, "fallback_used": info.get("fallback_used"),
                        "request_id": info.get("request_id"), "validator_removed": len(removed), **g["detail"]}}
    trace = [{"role": "system", "content": request["system"]},
             {"role": "user", "content": request["messages"][0]["content"]},
             {"role": "assistant", "content": json.dumps(answer, indent=2, ensure_ascii=False) if answer is not None
              else f"(no answer: {failure})"}]
    return "row", row, trace


def _done_keys(results):
    if not results.exists():
        return set()
    return {(r["prompt_id"], r["rep"]) for r in map(json.loads, results.read_text().splitlines()) if r}


def write_state():
    """_state.json for the eval report builder: the metrics, headline first."""
    labels = {"pass": "Pass", "no_invented": "No invented #", "captured": "Numbers right",
              "asks_gaps": "Asks gaps", "no_needless_ask": "No needless Q", "sensitivity_ok": "Data level",
              "injection_ok": "Injection safe", "metrics_ok": "Metric shape"}
    state = {"metrics": [{"id": m, "label": labels[m], "kind": "binary"} for m in G.METRICS],
             "perf_fields": ["latency_s", "usage"]}
    FLOW.mkdir(parents=True, exist_ok=True)
    (FLOW / "_state.json").write_text(json.dumps(state, indent=2))


def run_paid(args, client=None):
    model = args.model or VARIANTS[args.variant]
    variant = FLOW / args.variant
    (variant / "traces").mkdir(parents=True, exist_ok=True)
    results, errors = variant / "results.jsonl", variant / "errors.jsonl"
    done = _done_keys(results)
    selected = [c for c in C.CASES if not args.only or c["id"] in args.only]
    if args.only and len(selected) != len(set(args.only)):
        raise SystemExit(f"unknown case id(s): {', '.join(sorted(set(args.only) - {c['id'] for c in selected}))}")
    jobs = [(c, r) for c in selected for r in range(args.reps) if (c["id"], r) not in done]
    print(f"{len(jobs)} call(s) to run on {model} ({len(done)} already done), {args.workers} at a time")
    write_state()
    if jobs:
        if client is None:
            client = coach.make_client().with_options(max_retries=4, timeout=CASE_TIMEOUT_S)
        lock = threading.Lock()
        log_dir = variant / "calls"

        def write(kind, c, rep, row, trace):
            with lock:
                if kind == "row":
                    (variant / "traces" / f"{c['id']}_rep{rep}.json").write_text(
                        json.dumps(trace, indent=1, ensure_ascii=False), encoding="utf-8")
                    with results.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    status = "pass" if row["grade"].get("pass") else ("truncated" if row["status"] == "truncated"
                                                                       else "FAIL")
                else:
                    with errors.open("a", encoding="utf-8") as f:
                        f.write(json.dumps({"prompt_id": c["id"], "rep": rep, **row,
                                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
                    status = row["failure_class"]
                print(f"  {c['id']:30} rep{rep}  {status}")

        with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(run_case, c, rep, model, client, log_dir): (c, rep) for c, rep in jobs}
            for fut in cf.as_completed(futures):
                c, rep = futures[fut]
                try:
                    kind, row, trace = fut.result(timeout=CASE_TIMEOUT_S * 2)
                except cf.TimeoutError:
                    kind, row, trace = "error", {"failure_class": "timeout", "message": "case wall-clock ceiling"}, None
                except Exception as e:  # noqa: BLE001 - a crash is plumbing, never a model score
                    kind, row, trace = "error", {"failure_class": "harness_error", "message": repr(e)}, None
                write(kind, c, rep, row, trace)
    return summarize(args.variant)


def regrade(variant_name):
    """Re-score answers already on disk from their traces with the current grader. Free:
    a grader fix never means paying for the same answers again."""
    results = FLOW / variant_name / "results.jsonl"
    if not results.exists():
        return 0
    rows, changed = [json.loads(l) for l in results.read_text().splitlines() if l], 0
    for row in rows:
        if row["status"] != "ok":
            continue
        trace = json.loads((FLOW / variant_name / "traces" / f"{row['prompt_id']}_rep{row['rep']}.json").read_text())
        content = trace[-1]["content"]
        answer = json.loads(content) if not content.startswith("(no answer") else None
        case = C.get(row["prompt_id"])
        g = G.grade(case, answer)
        if g["grade"] != row["grade"]:
            changed += 1
        removed = validate.intake(answer, case["text"])[1] if isinstance(answer, dict) else []
        row["grade"] = g["grade"]
        row["meta"] = {**{k: v for k, v in row["meta"].items()
                          if k in ("failure", "fallback_used", "request_id")},
                       "validator_removed": len(removed), **g["detail"]}
    results.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"{variant_name}: re-graded {len(rows)} rows, {changed} changed.")
    return changed


def summarize(variant_name):
    variant = FLOW / variant_name
    results, errors = variant / "results.jsonl", variant / "errors.jsonl"
    rows = [json.loads(l) for l in results.read_text().splitlines() if l] if results.exists() else []
    errs = [json.loads(l) for l in errors.read_text().splitlines() if l] if errors.exists() else []
    s = G.summarize(rows)
    if not s.get("n"):
        print(f"{variant_name}: no graded rows yet.")
        return s
    spend = sum(cost_usd(r["model"], r["usage"]) or 0 for r in rows) + \
        sum(cost_usd(e["model"], e["usage"]) or 0 for e in errs if e.get("usage"))
    lat = sorted(r["latency_s"] for r in rows)
    truncated = sum(r["status"] == "truncated" for r in rows)
    lo, hi = s["pass_ci"]
    print(f"\n{variant_name} ({rows[0]['model']}): pass {s['pass']:.0%} (95% CI {lo:.0%}-{hi:.0%}) over {s['n']} "
          f"graded answers; {truncated} truncated, {len(errs)} errors")
    print("  " + "  ".join(f"{m} {s[m]:.0%}" for m in G.METRICS[1:]))
    print(f"  cost ${spend:.2f} total, ${spend / max(len(rows), 1):.4f}/answer; "
          f"latency median {lat[len(lat) // 2]:.1f}s, max {lat[-1]:.1f}s")
    fails = [r for r in rows if r["status"] == "ok" and not r["grade"]["pass"]]
    for r in fails:
        why = {k: v for k, v in r["meta"].items() if k in ("invented", "capture_problems", "missing_asks",
                                                           "needless_asks", "leaked") and v}
        if r["grade"]["sensitivity_ok"] == 0:
            why["sensitivity"] = r["meta"]["sensitivity"]
        if r["grade"]["metrics_ok"] == 0:
            why["metric_kinds"] = r["meta"]["metric_kinds"]
        print(f"  FAIL {r['prompt_id']} rep{r['rep']}: {json.dumps(why, ensure_ascii=False)[:300]}")
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="free: check the cases and the grader")
    ap.add_argument("--approve-harness", action="store_true", help="record the current eval code as approved")
    ap.add_argument("--summary", action="store_true", help="free: summarize results on disk")
    ap.add_argument("--cases-md", action="store_true", help="free: write evals/CASES.md for review")
    ap.add_argument("--regrade", action="store_true", help="free: re-score saved answers with the current grader")
    ap.add_argument("--variant", default="baseline", choices=sorted(VARIANTS))
    ap.add_argument("--model", help="override the variant's model")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--only", nargs="+", help="case ids (pilot)")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    if args.check:
        return 0 if run_check() else 1
    if args.cases_md:
        print(write_cases_md())
        return 0
    if args.approve_harness:
        check_harness(True)
        return 0
    if args.regrade:
        for name in VARIANTS:
            regrade(name)
        args.summary = True
    if args.summary:
        for name in VARIANTS:
            if (FLOW / name / "results.jsonl").exists():
                summarize(name)
        return 0
    if not check_harness(False):
        return 2
    run_paid(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
