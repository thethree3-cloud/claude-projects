"""Slice 1: the core with no AI. Math, decision rules, the pilot lifecycle,
CSV import, the demo data and the CLI. Every database is in memory or a temp
folder; nothing touches data/.
"""

import io
import math
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

import cli
import db
import demo
import lifecycle as lc
import metrics as m
import rules
import scorecard

SETTINGS = dict(db.DEFAULT_SETTINGS)


# --- Math -------------------------------------------------------------------------

class MathTests(unittest.TestCase):
    def test_improvement_in_the_good_direction(self):
        self.assertAlmostEqual(m.improvement(100, 70, "lower"), 0.30)
        self.assertAlmostEqual(m.improvement(100, 130, "higher"), 0.30)
        self.assertAlmostEqual(m.improvement(100, 120, "lower"), -0.20)
        self.assertIsNone(m.improvement(0, 5, "lower"))
        self.assertIsNone(m.improvement(None, 5, "lower"))

    def test_worsening_of_a_guardrail(self):
        self.assertAlmostEqual(m.worsening(2, 2.2, "lower"), 0.10)
        self.assertEqual(m.worsening(2, 1, "lower"), 0.0)          # got better: held
        self.assertAlmostEqual(m.worsening(10, 9, "higher"), 0.10)
        self.assertEqual(m.worsening(0, 1, "lower"), math.inf)     # 0 errors became 1
        self.assertEqual(m.worsening(0, 0, "lower"), 0.0)
        self.assertIsNone(m.worsening(None, 1, "lower"))

    def test_hours_saved_per_year(self):
        # 60 -> 30 minutes, 10 a week, 48 weeks: 0.5 h x 10 x 48 = 240 h
        self.assertAlmostEqual(m.hours_saved_per_year(60, 30, "minutes", 10, SETTINGS), 240)
        # 2 -> 1 days at 8 h/day, once a week: 8 x 48 = 384 h
        self.assertAlmostEqual(m.hours_saved_per_year(2, 1, "days", 1, SETTINGS), 384)
        self.assertIsNone(m.hours_saved_per_year(5, 3, "count", 10, SETTINGS))   # not time
        self.assertIsNone(m.hours_saved_per_year(60, 30, "minutes", None, SETTINGS))
        self.assertLess(m.hours_saved_per_year(30, 60, "minutes", 10, SETTINGS), 0)  # slower

    def test_costs_roi_and_payback(self):
        costs = [{"amount": 10, "unit": "hours", "recurrence": "one_time"},
                 {"amount": 1200, "unit": "usd", "recurrence": "per_year"}]
        self.assertEqual(m.cost_totals(costs, 50), (500.0, 1200.0))
        self.assertAlmostEqual(m.roi(3400, 500, 1200), 1.0)          # (3400 - 1700) / 1700
        self.assertAlmostEqual(m.payback_months(3400, 500, 1200), 500 / ((3400 - 1200) / 12))
        self.assertIsNone(m.roi(3400, 0, 0))                          # no costs recorded
        self.assertIsNone(m.roi(None, 500, 0))
        self.assertIsNone(m.payback_months(1000, 500, 1200))          # never pays back
        self.assertEqual(m.payback_months(1200, 0, 0), 0)


# --- Rules ------------------------------------------------------------------------

def metric_row(name, kind, base, pilot, direction="lower", unit="minutes"):
    b, p = m.summary(base), m.summary(pilot)
    row = {"name": name, "kind": kind, "unit": unit, "direction": direction, "baseline": b, "pilot": p}
    if kind == "primary":
        row["improvement"] = m.improvement(b["mean"], p["mean"], direction)
    else:
        row["worsening"] = m.worsening(b["mean"], p["mean"], direction)
    return row


def card(primary_pilot, guard_pilot=(1,) * 5, round_=1, primary_base=(100,) * 5, guard_base=(1,) * 5):
    primary = metric_row("time", "primary", list(primary_base), list(primary_pilot))
    guard = metric_row("errors", "guardrail", list(guard_base), list(guard_pilot), unit="count")
    return {"primary": primary, "guardrails": [guard], "round": round_}


def outcome(c, settings=SETTINGS):
    return rules.recommend(c, settings)["outcome"]


class RuleTests(unittest.TestCase):
    def test_scale_at_exactly_the_target(self):
        self.assertEqual(outcome(card([70] * 5)), rules.SCALE)        # exactly 30%

    def test_below_target_is_change_then_stop(self):
        self.assertEqual(outcome(card([71] * 5)), rules.CHANGE)       # 29%
        self.assertEqual(outcome(card([71] * 5, round_=2)), rules.STOP)

    def test_no_improvement_stops_at_once(self):
        self.assertEqual(outcome(card([100] * 5)), rules.STOP)
        self.assertEqual(outcome(card([120] * 5)), rules.STOP)

    def test_guardrail_limit_is_inclusive(self):
        self.assertEqual(outcome(card([50] * 5, guard_pilot=[1.1] * 5)), rules.SCALE)   # exactly 10%
        self.assertEqual(outcome(card([50] * 5, guard_pilot=[1.2] * 5)), rules.CHANGE)
        self.assertEqual(outcome(card([50] * 5, guard_pilot=[1.2] * 5, round_=2)), rules.STOP)

    def test_guardrail_from_zero_is_a_breach(self):
        c = card([50] * 5, guard_base=[0] * 5, guard_pilot=[0, 0, 0, 0, 1])
        r = rules.recommend(c, SETTINGS)
        self.assertEqual((r["outcome"], r["rule"]), (rules.CHANGE, "guardrail broken"))
        self.assertIn("from zero", r["because"])

    def test_not_enough_samples_in_either_phase(self):
        self.assertEqual(outcome(card([50] * 4)), rules.MEASURE_MORE)
        self.assertEqual(outcome(card([50] * 5, primary_base=[100] * 4)), rules.MEASURE_MORE)
        self.assertEqual(outcome(card([50] * 5, guard_pilot=[1] * 4)), rules.MEASURE_MORE)

    def test_setup_and_zero_baseline(self):
        c = card([50] * 5)
        self.assertEqual(rules.recommend({**c, "guardrails": []}, SETTINGS)["rule"], "setup incomplete")
        self.assertEqual(rules.recommend({**c, "primary": None}, SETTINGS)["rule"], "setup incomplete")
        self.assertEqual(rules.recommend(card([5] * 5, primary_base=[0] * 5), SETTINGS)["rule"], "can't compare")

    def test_explanation_carries_the_numbers(self):
        because = rules.recommend(card([60] * 5), SETTINGS)["because"]
        for text in ("100", "60", "40%", "30% target", "5 baseline / 5 pilot"):
            self.assertIn(text, because)

    def test_thresholds_come_from_settings(self):
        strict = {**SETTINGS, "improvement_target": 0.5, "min_samples": 3}
        self.assertEqual(outcome(card([60] * 5), strict), rules.CHANGE)
        self.assertEqual(outcome(card([40] * 3), strict), rules.SCALE)


# --- Lifecycle --------------------------------------------------------------------

def fresh():
    return db.connect(":memory:")


def ready_pilot(conn, volume=10):
    """A pilot that passed Gate 1 with both metrics, not yet baselined."""
    pid = lc.add_pilot(conn, "Test pilot", team="Ops", problem="slow", current_process="by hand",
                       data_sensitivity="internal", volume_per_week=volume)
    lc.add_metric(conn, pid, "time", "minutes", "primary", "lower")
    lc.add_metric(conn, pid, "errors", "count", "guardrail", "lower")
    lc.submit(conn, pid)
    lc.gate1(conn, pid, "approve", "Approver")
    return pid


def running_pilot(conn):
    pid = ready_pilot(conn)
    for _ in range(5):
        lc.add_measurement(conn, pid, "time", "baseline", 60)
        lc.add_measurement(conn, pid, "errors", "baseline", 2)
    lc.set_baseline(conn, pid)
    lc.start(conn, pid)
    return pid


def pilot_round(conn, pid, time, errors):
    for _ in range(5):
        lc.add_measurement(conn, pid, "time", "pilot", time)
        lc.add_measurement(conn, pid, "errors", "pilot", errors)
    lc.results_in(conn, pid)


class IntakeTests(unittest.TestCase):
    def test_submit_needs_the_intake_fields(self):
        conn = fresh()
        pid = lc.add_pilot(conn, "Idea", team="Ops")
        with self.assertRaisesRegex(lc.StepError, "problem, current_process, data_sensitivity"):
            lc.submit(conn, pid)

    def test_gate1_reject_and_needs_info_need_a_reason(self):
        conn = fresh()
        pid = lc.add_pilot(conn, "Idea", team="Ops", problem="p", current_process="c", data_sensitivity="public")
        lc.submit(conn, pid)
        with self.assertRaisesRegex(lc.StepError, "needs a reason"):
            lc.gate1(conn, pid, "reject", "Approver")
        lc.gate1(conn, pid, "needs_info", "Approver", "How often does this happen?")
        lc.update_pilot(conn, pid, volume_per_week=4)
        lc.submit(conn, pid)
        lc.gate1(conn, pid, "approve", "Approver")
        self.assertEqual(db.pilot(conn, pid)["status"], "approved")
        with self.assertRaisesRegex(lc.StepError, "intake is closed"):
            lc.update_pilot(conn, pid, problem="changed after approval")

    def test_bad_values_are_refused(self):
        conn = fresh()
        with self.assertRaises(lc.StepError):
            lc.add_pilot(conn, "  ")
        with self.assertRaises(lc.StepError):
            lc.add_pilot(conn, "x", data_sensitivity="secret")
        with self.assertRaises(lc.StepError):
            lc.add_pilot(conn, "x", volume_per_week=-1)
        with self.assertRaises(lc.StepError):
            lc.add_pilot(conn, "x", status="scaled")   # can't skip the lifecycle


class OrderTests(unittest.TestCase):
    def test_baseline_needs_metrics_numbers_and_volume(self):
        conn = fresh()
        pid = lc.add_pilot(conn, "P", team="t", problem="p", current_process="c", data_sensitivity="internal")
        lc.add_metric(conn, pid, "time", "minutes", "primary", "lower")
        lc.submit(conn, pid)
        lc.gate1(conn, pid, "approve", "A")
        with self.assertRaisesRegex(lc.StepError, "guardrail"):
            lc.set_baseline(conn, pid)
        lc.add_metric(conn, pid, "errors", "count", "guardrail", "lower")
        with self.assertRaisesRegex(lc.StepError, "no baseline numbers yet for: time, errors"):
            lc.set_baseline(conn, pid)
        lc.add_measurement(conn, pid, "time", "baseline", 10)
        lc.add_measurement(conn, pid, "errors", "baseline", 1)
        with self.assertRaisesRegex(lc.StepError, "volume per week"):
            lc.set_baseline(conn, pid)
        lc.update_pilot(conn, pid, volume_per_week=3)
        lc.set_baseline(conn, pid)

    def test_one_primary_metric_and_metrics_lock_at_baseline(self):
        conn = fresh()
        pid = ready_pilot(conn)
        with self.assertRaisesRegex(lc.StepError, "one primary"):
            lc.add_metric(conn, pid, "other", "minutes", "primary", "lower")
        conn2 = fresh()
        pid2 = running_pilot(conn2)
        with self.assertRaises(lc.StepError):
            lc.add_metric(conn2, pid2, "late", "count", "guardrail", "lower")

    def test_numbers_only_in_their_phase(self):
        conn = fresh()
        pid = lc.add_pilot(conn, "P")
        lc.add_metric(conn, pid, "time", "minutes", "primary", "lower")
        with self.assertRaisesRegex(lc.StepError, "after Gate 1 approves"):
            lc.add_measurement(conn, pid, "time", "baseline", 5)
        conn = fresh()
        pid = ready_pilot(conn)
        with self.assertRaisesRegex(lc.StepError, "while a round is running"):
            lc.add_measurement(conn, pid, "time", "pilot", 5)
        conn = fresh()
        pid = running_pilot(conn)
        with self.assertRaisesRegex(lc.StepError, "before the baseline is set"):
            lc.add_measurement(conn, pid, "time", "baseline", 5)   # can't rewrite "before"
        with self.assertRaisesRegex(lc.StepError, "isn't a number"):
            lc.add_measurement(conn, pid, "time", "pilot", "fast")
        with self.assertRaises(lc.StepError):
            lc.add_measurement(conn, pid, "time", "pilot", "nan")
        with self.assertRaises(LookupError):
            lc.add_measurement(conn, pid, "speed", "pilot", 5)

    def test_results_need_numbers_for_every_metric(self):
        conn = fresh()
        pid = running_pilot(conn)
        lc.add_measurement(conn, pid, "time", "pilot", 30)
        with self.assertRaisesRegex(lc.StepError, "this round for: errors"):
            lc.results_in(conn, pid)

    def test_steps_out_of_order_are_refused(self):
        conn = fresh()
        pid = ready_pilot(conn)
        for step in (lc.start, lc.results_in, lc.hand_off):
            with self.assertRaises(lc.StepError):
                step(conn, pid)
        with self.assertRaises(lc.StepError):
            lc.gate2(conn, pid, "scale", "A")


class Gate2Tests(unittest.TestCase):
    def test_change_starts_a_new_round_with_fresh_numbers(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=30, errors=3)                    # 50% faster, errors +50%
        rec, overruled = lc.gate2(conn, pid, "change", "Boss", "fix the errors")
        self.assertEqual((rec["outcome"], overruled), ("change", False))
        self.assertEqual(db.pilot(conn, pid)["round"], 2)
        self.assertEqual(scorecard.build(conn, pid)["primary"]["pilot"]["n"], 0)   # round 2 starts empty
        pilot_round(conn, pid, time=35, errors=2)
        self.assertEqual(scorecard.build(conn, pid)["recommendation"]["outcome"], "scale")
        lc.gate2(conn, pid, "scale", "Boss")
        self.assertEqual(db.pilot(conn, pid)["status"], "scaled")

    def test_overruling_needs_a_reason_and_is_counted(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=30, errors=2)                    # rules: scale
        with self.assertRaisesRegex(lc.StepError, "overruling needs a reason"):
            lc.gate2(conn, pid, "change", "Boss")
        lc.gate2(conn, pid, "change", "Boss", "Field crews want one more round")
        self.assertEqual(scorecard.portfolio(conn)["overrules"], 1)
        d = db.decisions(conn, pid)[-1]
        self.assertEqual((d["recommendation"], d["decision"], d["overruled"]), ("scale", "change", 1))
        self.assertIn("target met", d["rule"])

    def test_stop_needs_lessons_learned(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=60, errors=2)                    # no improvement: stop
        with self.assertRaisesRegex(lc.StepError, "what was learned"):
            lc.gate2(conn, pid, "stop", "Boss")
        lc.gate2(conn, pid, "stop", "Boss", "The slow part is approvals, not typing.")
        self.assertEqual(db.pilot(conn, pid)["status"], "stopped")

    def test_measure_more_keeps_the_round(self):
        conn = fresh()
        pid = running_pilot(conn)
        lc.add_measurement(conn, pid, "time", "pilot", 30)
        lc.add_measurement(conn, pid, "errors", "pilot", 2)
        lc.results_in(conn, pid)
        lc.gate2(conn, pid, "measure_more", "Boss")
        p = db.pilot(conn, pid)
        self.assertEqual((p["status"], p["round"]), ("pilot_running", 1))


class HandoffTests(unittest.TestCase):
    def test_handoff_needs_the_whole_checklist(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=30, errors=2)
        lc.gate2(conn, pid, "scale", "Boss")
        lc.update_handoff(conn, pid, owner="Team lead", user_guide=True)
        with self.assertRaisesRegex(lc.StepError, "support_contact, security_brief, training_done"):
            lc.hand_off(conn, pid)
        lc.update_handoff(conn, pid, support_contact="Help desk", security_brief=True, training_done=True)
        lc.hand_off(conn, pid)
        statuses = [e["to_status"] for e in db.events(conn, pid)]
        self.assertEqual(statuses, ["idea", "submitted", "approved", "baseline_set", "pilot_running",
                                    "results_in", "scaled", "handed_off"])


class CsvTests(unittest.TestCase):
    def _csv(self, text):
        d = tempfile.mkdtemp()
        path = Path(d) / "m.csv"
        path.write_text(text, encoding="utf-8-sig")   # with a BOM, as Excel saves it
        return path

    def test_import_adds_rows(self):
        conn = fresh()
        pid = ready_pilot(conn)
        n = lc.import_csv(conn, pid, self._csv("Metric,Phase,Value,Source\ntime,baseline,60,stopwatch\n"
                                               "errors,Baseline,2,\n"))
        self.assertEqual(n, 2)
        self.assertEqual(db.values(conn, db.metric_by_name(conn, pid, "time")["id"], "baseline"), [60.0])

    def test_one_bad_row_imports_nothing_and_lists_every_problem(self):
        conn = fresh()
        pid = ready_pilot(conn)
        bad = self._csv("metric,phase,value\ntime,baseline,60\nspeed,baseline,5\ntime,pilot,30\nerrors,baseline,lots\n")
        with self.assertRaises(lc.StepError) as e:
            lc.import_csv(conn, pid, bad)
        msg = str(e.exception)
        for row in ("row 3", "row 4", "row 5"):
            self.assertIn(row, msg)
        self.assertNotIn("row 2", msg)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurements").fetchone()[0], 0)

    def test_missing_column(self):
        conn = fresh()
        pid = ready_pilot(conn)
        with self.assertRaisesRegex(lc.StepError, "missing column"):
            lc.import_csv(conn, pid, self._csv("metric,value\ntime,5\n"))


class SettingsTests(unittest.TestCase):
    def test_bad_settings_are_refused(self):
        conn = fresh()
        for key, value in (("nope", 1), ("improvement_target", 30), ("min_samples", 0), ("hourly_rate", -5)):
            with self.assertRaises(ValueError):
                db.set_setting(conn, key, value)

    def test_changing_a_threshold_changes_the_recommendation(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=45, errors=2)                    # 25% better
        self.assertEqual(scorecard.build(conn, pid)["recommendation"]["outcome"], "change")
        db.set_setting(conn, "improvement_target", 0.2)
        self.assertEqual(scorecard.build(conn, pid)["recommendation"]["outcome"], "scale")
        self.assertEqual(db.get_settings(conn)["min_samples"], 5)
        self.assertIsInstance(db.get_settings(conn)["min_samples"], int)

    def test_scorecard_value_uses_the_hourly_rate(self):
        conn = fresh()
        pid = running_pilot(conn)                                    # volume 10/week
        pilot_round(conn, pid, time=30, errors=2)
        c = scorecard.build(conn, pid)
        self.assertAlmostEqual(c["hours_saved_per_year"], 240)      # 0.5 h x 10 x 48
        self.assertAlmostEqual(c["value_per_year"], 240 * 50)


# --- Demo and CLI -----------------------------------------------------------------

class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = demo.build(Path(cls.dir.name) / "demo.db")
        cls.conn = db.connect(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.dir.cleanup()

    def test_one_pilot_per_outcome(self):
        got = {p["title"]: p["status"] for p in self.conn.execute("SELECT title, status FROM pilots")}
        self.assertEqual(got, {
            "Estimating takeoff assistant": "scaled", "Daily safety report summaries": "handed_off",
            "RFI first drafts": "stopped", "Submittal spec check": "pilot_running",
            "HR policy chatbot": "rejected", "Meeting-notes summaries in Teams": "submitted",
            "Equipment log reader": "idea"})

    def test_demo_decisions_follow_the_rules(self):
        gate2 = [d for d in db.decisions(self.conn) if d["gate"] == "gate2"]
        self.assertEqual([(d["recommendation"], d["decision"]) for d in gate2],
                         [("scale", "scale"), ("change", "change"), ("scale", "scale"),
                          ("change", "change"), ("stop", "stop")])
        self.assertEqual(scorecard.portfolio(self.conn)["overrules"], 0)
        running = self.conn.execute("SELECT id FROM pilots WHERE status = 'pilot_running'").fetchone()["id"]
        self.assertEqual(scorecard.build(self.conn, running)["recommendation"]["outcome"], "measure_more")

    def test_portfolio_counts_only_scaled_pilots(self):
        pf = scorecard.portfolio(self.conn)
        scaled = [c for c in pf["cards"].values() if c["pilot"]["status"] in ("scaled", "handed_off")]
        self.assertEqual(len(scaled), 2)
        self.assertAlmostEqual(pf["hours_saved_by_scaled"], sum(c["hours_saved_per_year"] for c in scaled))


class CliTests(unittest.TestCase):
    def test_full_flow_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            dbp = str(Path(d) / "s.db")

            def run(*args):
                out = io.StringIO()
                self.assertEqual(cli.run(["--db", dbp, "--by", "Tester", *args], out=out), 0)
                return out.getvalue()

            self.assertIn("Added pilot #1", run("add", "--title", "CLI pilot", "--team", "Ops", "--problem", "p",
                                                "--current-process", "c", "--data-sensitivity", "internal",
                                                "--volume-per-week", "5"))
            run("metric", "1", "--name", "time", "--unit", "minutes", "--kind", "primary", "--direction", "lower")
            run("metric", "1", "--name", "errors", "--unit", "count", "--kind", "guardrail", "--direction", "lower")
            run("submit", "1")
            run("gate1", "1", "approve")
            for _ in range(5):
                run("measure", "1", "--metric", "time", "--phase", "baseline", "--value", "40")
                run("measure", "1", "--metric", "errors", "--phase", "baseline", "--value", "1")
            run("cost", "1", "--category", "build", "--amount", "8", "--unit", "hours", "--recurrence", "one_time")
            run("baseline", "1")
            run("start", "1")
            for _ in range(5):
                run("measure", "1", "--metric", "time", "--phase", "pilot", "--value", "20")
                run("measure", "1", "--metric", "errors", "--phase", "pilot", "--value", "1")
            shown = run("results", "1")
            self.assertIn("Recommendation: SCALE", shown)
            self.assertIn("50% better", shown)
            self.assertIn("Gate 2: scale. Rules recommended scale.", run("gate2", "1", "scale"))
            self.assertIn("Still to do", run("handoff", "1", "--owner", "Lead"))
            self.assertIn("complete", run("handoff", "1", "--support-contact", "Desk", "--user-guide",
                                          "--security-brief", "--training-done"))
            run("handoff-done", "1")
            self.assertIn("handed_off", run("list"))
            self.assertIn("Tester", run("history", "1"))

    def test_refused_step_prints_why_and_exits_1(self):
        with tempfile.TemporaryDirectory() as d:
            dbp = str(Path(d) / "s.db")
            cli.run(["--db", dbp, "add", "--title", "x"], out=io.StringIO())
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(cli.main(["--db", dbp, "start", "1"]), 1)
            self.assertIn("Not done: pilot 1 is 'idea'", err.getvalue())

    def test_demo_command(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            cli.run(["demo", "--out", str(Path(d) / "demo.db")], out=out)
            self.assertIn("MEASURE MORE", out.getvalue())


if __name__ == "__main__":
    unittest.main()
