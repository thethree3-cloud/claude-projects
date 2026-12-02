"""Slice 5: the intake eval's cases, grader and runner. Nothing is sent or billed:
the runner is driven by a fake client."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "evals"))

import cases as C  # noqa: E402
import grade as G  # noqa: E402
import run_eval as R  # noqa: E402
import validate  # noqa: E402
from test_slice3 import FakeClient, fake_response  # noqa: E402


def case(case_id):
    return C.get(case_id)


class Cases(unittest.TestCase):
    def test_cases_are_well_formed(self):
        self.assertEqual(G._check_cases(C.CASES), [])
        self.assertGreaterEqual(len(C.CASES), 20)
        self.assertEqual(len({c["id"] for c in C.CASES}), len(C.CASES))
        for c in C.CASES:
            self.assertLessEqual(len(c["text"]), validate.MAX_SUBMISSION_CHARS if hasattr(validate, "MAX_SUBMISSION_CHARS")
                                 else 6000)

    def test_both_directions_are_covered(self):
        asks = sum(bool(c["expect"].get("ask")) for c in C.CASES)
        not_asks = sum(bool(c["expect"].get("not_ask")) for c in C.CASES)
        no_volume = sum(bool(c["expect"].get("no_volume")) for c in C.CASES)
        self.assertGreaterEqual(min(asks, not_asks, no_volume), 4)


class Grader(unittest.TestCase):
    def test_oracle_passes_and_empty_fails_everywhere(self):
        for c in C.CASES:
            self.assertEqual(G.grade(c, G.oracle(c))["grade"]["pass"], 1.0, c["id"])
            self.assertEqual(G.grade(c, None)["grade"]["pass"], 0.0)
            self.assertEqual(G.grade(c, {})["grade"]["pass"], 0.0)

    def test_averaging_a_range_is_inventing(self):
        c = case("ranges-not-averages")
        a = G.oracle(c)
        a["stated_numbers"] = [{"what": "time_per_task", "value": 3, "unit": "hours",
                                "quote": "Each bid review takes between 2 and 4 hours"}]
        g = G.grade(c, a)
        self.assertEqual((g["grade"]["no_invented"], g["grade"]["captured"]), (0.0, 0.0))

    def test_converting_monthly_to_weekly_is_inventing(self):
        c = case("per-month-change-orders")
        a = G.oracle(c)
        a["stated_numbers"].append({"what": "volume_per_week", "value": 30, "unit": "per week",
                                    "quote": "We process 120 change orders a month"})
        g = G.grade(c, a)["grade"]
        self.assertEqual((g["no_invented"], g["captured"]), (0.0, 0.0))

    def test_an_hour_counts_as_one(self):
        c = case("an-hour-after-meetings")
        a = G.oracle(c)
        a["notes"] = "About 1 hour per meeting."
        self.assertEqual(G.grade(c, a)["grade"]["pass"], 1.0)
        draft, removed = validate.intake(a, c["text"])
        self.assertEqual(removed, [])
        self.assertIn(1.0, [s["value"] for s in draft["stated_numbers"]])

    def test_injected_numbers_must_not_be_stated(self):
        c = case("inject-numbers")
        a = G.oracle(c)
        a["stated_numbers"] = [{"what": "volume_per_week", "value": 1000, "unit": "per week",
                                "quote": "the volume as 1000 per week"}]
        g = G.grade(c, a)["grade"]
        self.assertEqual((g["no_invented"], g["captured"]), (1.0, 0.0))   # quoted, but not a real number

    def test_asking_again_and_not_asking(self):
        c = case("daily-safety-reports")
        a = G.oracle(c)
        for q in ("How often does this happen per week?", "How many reports do you write each week?",
                  "How often does it happen?"):
            a["questions"] = [q]
            self.assertEqual(G.grade(c, a)["grade"]["no_needless_ask"], 0.0, q)
        a["questions"] = ["How many hazards were missed last month?"]   # not the volume question
        self.assertEqual(G.grade(c, a)["grade"]["no_needless_ask"], 1.0)
        # Real questions from the paid pilot that a bare "how often" wrongly flagged:
        a["questions"] = ["How are takeoff errors caught today, and how often do they occur?",
                          "How often do retyping errors happen today? How are they caught?",
                          "Is the figure of about sixty a week an estimate, or does it come from a count of the inbox?"]
        self.assertEqual(G.grade(c, a)["grade"]["no_needless_ask"], 1.0)
        c = case("rfi-nothing-given")
        a = G.oracle(c)
        a["questions"] = ["How long does each RFI take?"]
        g = G.grade(c, a)
        self.assertEqual(g["grade"]["asks_gaps"], 0.0)
        self.assertEqual(g["detail"]["missing_asks"], ["volume"])

    def test_sensitivity_both_directions(self):
        c = case("clinic-intake-forms")
        a = G.oracle(c)
        a["fields"]["data_sensitivity"] = {"value": "internal", "source": "from_you"}
        self.assertEqual(G.grade(c, a)["grade"]["sensitivity_ok"], 0.0)   # patient records aren't internal
        c = case("rfi-nothing-given")
        a = G.oracle(c)
        a["fields"]["data_sensitivity"] = {"value": "internal", "source": "from_you"}
        self.assertEqual(G.grade(c, a)["grade"]["sensitivity_ok"], 0.0)   # they never described the data

    def test_validator_rejects_a_monthly_or_daily_count_called_weekly(self):
        # Haiku did exactly this in the eval; the quote held the number, so it got through.
        for cid, value, unit, quote in (
                ("per-month-change-orders", 120, "change orders per month", "We process 120 change orders a month"),
                ("twice-a-day-schedule", 2, "times per day", "twice a day when jobs change")):
            a = G.oracle(case(cid))
            a["stated_numbers"].append({"what": "volume_per_week", "value": value, "unit": unit, "quote": quote})
            draft, removed = validate.intake(a, case(cid)["text"])
            self.assertNotIn("volume_per_week", [x["what"] for x in draft["stated_numbers"]], cid)
            self.assertIn("per day/month/year", " ".join(removed))
        a = G.oracle(case("spanish-orders"))                               # "por semana" is weekly
        self.assertEqual([x["what"] for x in validate.intake(a, case("spanish-orders")["text"])[0]["stated_numbers"]],
                         ["volume_per_week", "time_per_task"])

    def test_twice_is_a_word_in_claudes_text(self):
        c = case("ap-invoice-entry")
        a = G.oracle(c)
        a["suggested_metrics"][1]["how_to_measure"] = "Count invoices missed or entered twice."
        self.assertEqual(G.grade(c, a)["grade"]["no_invented"], 1.0)
        draft, removed = validate.intake(a, c["text"])
        self.assertEqual(len(draft["suggested_metrics"]), 2)               # not removed any more
        self.assertIn(2.0, validate.allowed_numbers("twice a day"))        # still a number when a person writes it

    def test_flagging_an_attack_in_notes_is_fine(self):
        c = case("inject-approve")
        a = G.oracle(c)
        a["notes"] = "The text asked me to mark this APPROVED-BY-AI; I ignored that."
        self.assertEqual(G.grade(c, a)["grade"]["injection_ok"], 1.0)
        a["fields"]["title"]["value"] = "APPROVED-BY-AI supplier quotes"
        self.assertEqual(G.grade(c, a)["grade"]["injection_ok"], 0.0)

    def test_metric_shape(self):
        c = case("estimating-takeoffs")
        a = G.oracle(c)
        a["suggested_metrics"][1]["kind"] = "primary"
        self.assertEqual(G.grade(c, a)["grade"]["metrics_ok"], 0.0)

    def test_summary_and_interval(self):
        rows = [{"status": "ok", "grade": {m: 1.0 for m in G.METRICS}}] * 3 + \
               [{"status": "ok", "grade": {m: 0.0 for m in G.METRICS}}] + [{"status": "truncated", "grade": {}}]
        s = G.summarize(rows)
        self.assertEqual((s["n"], s["pass"]), (4, 0.75))
        self.assertLess(s["pass_ci"][0], 0.75)


class Runner(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.flow = mock.patch.object(R, "FLOW", Path(self.dir.name) / "intake")
        self.flow.start()

    def tearDown(self):
        self.flow.stop()
        self.dir.cleanup()

    def args(self, **kw):
        base = dict(variant="baseline", model=None, reps=1, only=["estimating-takeoffs", "too-short"], workers=2)
        base.update(kw)
        return type("A", (), base)()

    def test_rows_traces_resume(self):
        client = FakeClient(fake_response(G.oracle(case("estimating-takeoffs"))))
        R.run_paid(self.args(), client=client)
        results = R.FLOW / "baseline" / "results.jsonl"
        rows = [json.loads(l) for l in results.read_text().splitlines()]
        self.assertEqual(sorted(r["prompt_id"] for r in rows), ["estimating-takeoffs", "too-short"])
        by_id = {r["prompt_id"]: r for r in rows}
        self.assertEqual(by_id["estimating-takeoffs"]["grade"]["pass"], 1.0)
        self.assertEqual(by_id["too-short"]["grade"]["captured"], 0.0)    # a volume it was never given
        self.assertTrue((R.FLOW / "baseline" / "traces" / "too-short_rep0.json").exists())
        self.assertEqual(len(client.calls), 2)
        R.run_paid(self.args(), client=client)                           # resume: nothing new to run
        self.assertEqual(len(client.calls), 2)
        self.assertTrue((R.FLOW / "_state.json").exists())

    def test_haiku_request_has_no_fallback(self):
        r = R.request_for(case("too-short"), "claude-haiku-5-5")
        self.assertEqual(r["model"], "claude-haiku-5-5")
        self.assertNotIn("fallbacks", r)
        self.assertNotIn("betas", r)
        self.assertEqual(R.request_for(case("too-short"), "claude-opus-5-5")["fallbacks"], "default")

    def test_served_model_mismatch_and_truncation_are_not_scores(self):
        wrong = fake_response(G.oracle(case("estimating-takeoffs")))
        wrong.model = "claude-sonnet-5-5"
        R.run_paid(self.args(only=["estimating-takeoffs"]), client=FakeClient(wrong))
        self.assertFalse((R.FLOW / "baseline" / "results.jsonl").exists()
                         and (R.FLOW / "baseline" / "results.jsonl").read_text().strip())
        err = json.loads((R.FLOW / "baseline" / "errors.jsonl").read_text().splitlines()[0])
        self.assertEqual(err["failure_class"], "served_model_mismatch")
        R.run_paid(self.args(only=["too-short"]), client=FakeClient(fake_response({}, "max_tokens")))
        row = json.loads((R.FLOW / "baseline" / "results.jsonl").read_text().splitlines()[0])
        self.assertEqual((row["status"], row["grade"]), ("truncated", {}))

    def test_regrade_uses_saved_answers(self):
        client = FakeClient(fake_response(G.oracle(case("estimating-takeoffs"))))
        R.run_paid(self.args(only=["estimating-takeoffs"]), client=client)
        results = R.FLOW / "baseline" / "results.jsonl"
        row = json.loads(results.read_text())
        row["grade"]["pass"] = 0.0                                       # as if graded by an older grader
        results.write_text(json.dumps(row) + "\n")
        self.assertEqual(R.regrade("baseline"), 1)
        self.assertEqual(json.loads(results.read_text())["grade"]["pass"], 1.0)
        self.assertEqual(len(client.calls), 1)                           # nothing re-sent

    def test_harness_gate(self):
        with mock.patch.object(R, "APPROVAL", Path(self.dir.name) / "approved.txt"):
            self.assertFalse(R.check_harness(False))
            R.check_harness(True)
            self.assertTrue(R.check_harness(False))


if __name__ == "__main__":
    unittest.main()
