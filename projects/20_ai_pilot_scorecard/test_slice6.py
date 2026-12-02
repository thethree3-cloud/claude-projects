"""Slice 6: Claude's results write-up (checked by code) and the code-only handoff
one-pager. Claude is a fake client; nothing is sent or billed."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cli
import coach
import db
import demo
import handoff
import lifecycle as lc
import report
import validate
import writeup
from test_slice3 import FakeClient, NoCallClient, fake_response
from test_slice4 import AppCase

ESTIMATING, SAFETY, RFI, SUBMITTAL = 1, 2, 3, 4


def good_writeup(**over):
    a = {"headline": "The estimating takeoff assistant cut hours per estimate from 31.5 to 6.38 and was scaled.",
         "what_we_tried": "An agent drafts quantity takeoffs from drawings; estimators review every line.",
         "results": "80% better against a 30% target, worth $120,560 a year at $50 an hour.",
         "guardrail": "Pricing corrections after review held, 2 to 1.83.",
         "decision": "Scale it, as the rules recommended.",
         "next_steps": ["Finish the handoff: support contact, security brief and training are still open."],
         "outcome": "scale"}
    a.update(over)
    return a


class Demo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.conn = db.connect(demo.build(Path(self.dir.name) / "d.db"))
        self.log = Path(self.dir.name) / "logs"

    def tearDown(self):
        self.conn.close()
        self.dir.cleanup()

    def results_text(self, pid=ESTIMATING):
        return json.dumps(writeup.results_payload(self.conn, pid), ensure_ascii=False)


class WriteupValidation(Demo):
    def test_a_faithful_writeup_passes(self):
        content, removed, rejected = validate.writeup(good_writeup(), self.results_text(), "scale")
        self.assertEqual((removed, rejected), ([], None))
        self.assertEqual(content["outcome"], "scale")

    def test_rounded_or_converted_numbers_are_removed(self):
        a = good_writeup(results="80% better, about $120K a year.",
                         guardrail="Corrections held; that's roughly $10,047 a month saved.",
                         next_steps=["Roll out to 5 more teams.", "Finish the handoff checklist."])
        content, removed, rejected = validate.writeup(a, self.results_text(), "scale")
        self.assertIsNone(rejected)
        self.assertEqual((content["results"], content["guardrail"]), ("", ""))
        self.assertEqual(content["next_steps"], ["Finish the handoff checklist."])
        self.assertEqual(len(removed), 3)

    def test_wrong_outcome_rejects_the_whole_writeup(self):
        content, _, rejected = validate.writeup(good_writeup(outcome="stop"), self.results_text(), "scale")
        self.assertIsNone(content)
        self.assertIn("but it is 'scale'", rejected)
        content, _, rejected = validate.writeup(good_writeup(outcome="approved"), self.results_text(), "scale")
        self.assertIsNone(content)

    def test_no_headline_left_rejects(self):
        content, removed, rejected = validate.writeup(good_writeup(headline="Saves 4,000 hours a year."),
                                                      self.results_text(), "scale")
        self.assertIsNone(content)
        self.assertIn("headline", rejected)


class Payload(Demo):
    def test_only_computed_results_no_names(self):
        p = writeup.results_payload(self.conn, ESTIMATING)
        text = json.dumps(p)
        for name in ("Ops Director", "Senior Estimator", "Estimating Manager", "Demo Enablement Lead"):
            self.assertNotIn(name, text)
        self.assertEqual(p["value"]["value_per_year"], "$120,560")       # formatted as the reports show it
        self.assertEqual(p["handoff_still_to_do"], ["support contact", "security brief", "training done"])

    def test_outcome_to_report(self):
        self.assertEqual(writeup.results_payload(self.conn, ESTIMATING)["outcome_to_report"], "scale")
        self.assertEqual(writeup.results_payload(self.conn, RFI)["outcome_to_report"], "stop")
        # A scaled pilot stays "scale" even if a later settings change would make the rules say otherwise.
        db.set_setting(self.conn, "improvement_target", 0.95)
        self.assertEqual(writeup.results_payload(self.conn, ESTIMATING)["outcome_to_report"], "scale")

    def test_needs_a_finished_round(self):
        with self.assertRaisesRegex(ValueError, "finished round"):
            writeup.results_payload(self.conn, SUBMITTAL)                  # still running


class WriteUpCall(Demo):
    def test_accepted_is_saved_and_shown_in_the_report(self):
        client = FakeClient(fake_response(good_writeup(headline="Scaled: 31.5 to 6.38 hours <script>x</script>")))
        result = writeup.write_up(self.conn, ESTIMATING, client=client, log_dir=self.log)
        self.assertTrue(result["accepted"])
        saved = writeup.latest(self.conn, ESTIMATING)
        self.assertEqual(saved["content"]["outcome"], "scale")
        self.assertIn("<results>", client.calls[0]["messages"][0]["content"])
        self.assertNotIn("tools", client.calls[0])
        page = report.render_pilot(self.conn, ESTIMATING)
        self.assertIn("written by Claude, checked by code", page)
        self.assertNotIn("<script>x", page)

    def test_rejected_is_not_saved(self):
        client = FakeClient(fake_response(good_writeup(outcome="change")))
        result = writeup.write_up(self.conn, ESTIMATING, client=client, log_dir=self.log)
        self.assertFalse(result["accepted"])
        self.assertIsNone(writeup.latest(self.conn, ESTIMATING))
        self.assertNotIn("Summary <small>", report.render_pilot(self.conn, ESTIMATING))

    def test_dry_run_sends_nothing(self):
        result = writeup.write_up(self.conn, RFI, client=NoCallClient(), dry_run=True, log_dir=self.log)
        self.assertTrue(result["dry_run"])

    def test_a_writeup_belongs_to_its_round_and_status(self):
        for metric, v in (("minutes per submittal", 42), ("minutes per submittal", 39),
                          ("spec mismatches missed", 0), ("spec mismatches missed", 0)):
            lc.add_measurement(self.conn, SUBMITTAL, metric, "pilot", v)
        lc.results_in(self.conn, SUBMITTAL)
        expected = writeup.results_payload(self.conn, SUBMITTAL)["outcome_to_report"]
        client = FakeClient(fake_response(good_writeup(headline="Round 1 results are in.", results="", guardrail="",
                                                       next_steps=[], outcome=expected)))
        self.assertTrue(writeup.write_up(self.conn, SUBMITTAL, client=client, log_dir=self.log)["accepted"])
        self.assertIsNotNone(writeup.latest(self.conn, SUBMITTAL))
        lc.gate2(self.conn, SUBMITTAL, "change", "Boss", "Try the full spec book")   # round 2 starts
        self.assertIsNone(writeup.latest(self.conn, SUBMITTAL))          # round 1's summary isn't shown

class Handoff(Demo):
    def test_one_pager_for_a_handed_off_pilot(self):
        text = handoff.render(self.conn, SAFETY)
        self.assertIn("# Handoff: Daily safety report summaries", text)
        self.assertIn("handed off on", text)
        self.assertIn("If it goes above **0.73**", text)                  # 0.67 baseline x 1.10
        self.assertIn("Handoff checklist (complete)", text)
        self.assertIn("Gate 2, round 1:** change", text)
        self.assertIn("by code, not AI", text)

    def test_open_items_and_eligibility(self):
        text = handoff.render(self.conn, ESTIMATING)
        self.assertIn("scaled, handoff in progress", text)
        self.assertIn("(3 still to do)", text)
        self.assertIn("- [ ] Security brief", text)
        with self.assertRaisesRegex(ValueError, "scaled pilots"):
            handoff.render(self.conn, RFI)

    def test_watch_level_both_directions(self):
        lower = {"baseline": {"mean": 2.0}, "direction": "lower"}
        higher = {"baseline": {"mean": 50.0}, "direction": "higher"}
        self.assertAlmostEqual(handoff.watch_level(lower, 0.1), 2.2)
        self.assertAlmostEqual(handoff.watch_level(higher, 0.1), 45.0)

    def test_typed_text_cant_break_the_layout(self):
        self.conn.execute("UPDATE pilots SET problem = ? WHERE id = ?", ("line one\n# Fake heading | x", SAFETY))
        text = handoff.render(self.conn, SAFETY)
        self.assertIn("- **Problem:** line one # Fake heading / x", text)
        self.assertNotIn("\n# Fake heading", text)


class Cli(Demo):
    def test_writeup_and_handoff_doc_commands(self):
        path = str(Path(self.dir.name) / "d.db")
        with mock.patch.object(coach, "make_client", return_value=FakeClient(fake_response(good_writeup()))), \
                mock.patch.object(coach, "LOG_DIR", self.log):
            out = io.StringIO()
            cli.run(["--db", path, "writeup", "1"], out=out)
        self.assertIn("checked by code; saved", out.getvalue())
        doc = Path(self.dir.name) / "handoff.md"
        cli.run(["--db", path, "handoff-doc", "2", "--out", str(doc)], out=io.StringIO())
        self.assertIn("Keep watching", doc.read_text())


class InTheApp(AppCase):
    def test_summary_button_and_handoff_download(self):
        client = FakeClient(fake_response(good_writeup()))
        with mock.patch.object(coach, "make_client", return_value=client):
            at = self.app("app_pages/pilot.py")
            at.selectbox(key="pick_pilot_pilot").select(ESTIMATING).run()
            self.assertEqual(client.calls, [])                             # nothing sent by opening the page
            at.button(key=f"writeup_{ESTIMATING}").click().run()
            self.ok(at)
            self.assertEqual(len(client.calls), 1)
        text = " ".join(m.value for m in at.markdown)
        self.assertIn("31.5 to 6.38", text)
        self.assertTrue(any(b.label == "Handoff one-pager (Markdown)" for b in at.get("download_button")))
        at.selectbox(key="pick_pilot_pilot").select(SUBMITTAL).run()        # still running: no summary yet
        self.assertFalse(any(getattr(b, "key", None) == f"writeup_{SUBMITTAL}" for b in at.button))


if __name__ == "__main__":
    unittest.main()
