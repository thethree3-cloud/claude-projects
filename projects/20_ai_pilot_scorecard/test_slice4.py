"""Slice 4: the Streamlit app, tested in-process with AppTest (no browser, no server).

Each test runs on its own copy of the demo database (PILOT_SCORECARD_DB).
Claude is a fake client; nothing is sent or billed.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import coach
import db
import demo
import scorecard
from test_slice3 import FakeClient, SUBMISSION, fake_response, good_answer

APP = "streamlit_app.py"


def by_label(widgets, label):
    matches = [w for w in widgets if w.label == label]
    assert len(matches) == 1, f"{len(matches)} widgets labelled {label!r}"
    return matches[0]


class AppCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = demo.build(Path(self.dir.name) / "app.db")
        self.env = mock.patch.dict(os.environ, {"PILOT_SCORECARD_DB": str(self.path)})
        self.env.start()
        self.logs = mock.patch.object(coach, "LOG_DIR", Path(self.dir.name) / "logs")
        self.logs.start()

    def tearDown(self):
        self.logs.stop()
        self.env.stop()
        self.dir.cleanup()

    def app(self, page=None):
        at = AppTest.from_file(APP, default_timeout=30).run()
        if page:
            at.switch_page(page).run()
        self.assertFalse(at.exception, at.exception)
        return at

    def ok(self, at):
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at

    def conn(self):
        return db.connect(self.path)


class Portfolio(AppCase):
    def test_numbers_match_the_scorecard(self):
        at = self.app()
        pf = scorecard.portfolio(self.conn())
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["Hours saved per year"], f"{pf['hours_saved_by_scaled']:,.0f}")
        self.assertEqual(metrics["Value per year"], f"${pf['value_by_scaled']:,.0f}")
        self.assertEqual(metrics["Recommendations overruled"], "0")
        self.assertEqual(len(at.dataframe[0].value), 7)
        self.assertIn("Most of the time goes into finding the right drawing sheet", at.info[0].value)

    def test_open_a_pilot(self):
        at = self.app()
        at.selectbox(key="pick_pilot_portfolio").select(3)
        at.button(key="open_pilot").click().run()
        self.ok(at)
        self.assertEqual(at.header[0].value, "RFI first drafts")


class FullLifecycle(AppCase):
    def test_new_idea_to_handed_off_through_the_ui(self):
        at = self.app("app_pages/new_idea.py")
        at.segmented_control(key="idea_mode").set_value("Fill in the form").run()
        by_label(at.text_input, "Title").set_value("Punch list photos")
        by_label(at.text_input, "Team").set_value("Field")
        by_label(at.text_area, "Problem").set_value("Punch lists are typed up from photos.")
        by_label(at.text_area, "How it's done now").set_value("A PM types each item from the photos.")
        by_label(at.selectbox, "Data sensitivity").select("internal")
        by_label(at.number_input, "Times per week").set_value(10.0)
        at.form_submit_button[0].click().run()
        self.ok(at)
        pid = at.session_state["pilot_id"]
        self.assertEqual(at.header[0].value, "Punch list photos")      # switched to the pilot page
        # AppTest doesn't follow an in-script st.switch_page on later reruns (a browser
        # does, through the URL), so follow it explicitly.
        at.switch_page("app_pages/pilot.py").run()

        at.text_input(key="actor").set_value("Ops Director").run()
        at.button(key=f"submit_{pid}").click().run()
        self.assertEqual(self.ok(at) and db.pilot(self.conn(), pid)["status"], "submitted")

        at.form_submit_button[0].click().run()                         # Gate 1, default "approve"
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "approved")

        for name, unit, kind in (("minutes per list", "minutes", "primary"), ("items missed", "count", "guardrail")):
            by_label(at.text_input, "Metric name").set_value(name)
            by_label(at.text_input, "Unit").set_value(unit)
            by_label(at.selectbox, "Kind").select(kind)
            [b for b in at.form_submit_button if b.label == "Add metric"][0].click().run()
            self.ok(at)
        for metric, value in [("minutes per list", 40)] * 5 + [("items missed", 1)] * 5:
            at.selectbox(key=f"m_metric_baseline_{pid}").select(metric)
            at.number_input(key=f"m_value_baseline_{pid}").set_value(float(value))
            [b for b in at.form_submit_button if b.label == "Add baseline number"][0].click().run()
            self.ok(at)
        at.button(key=f"baseline_{pid}").click().run()
        at.button(key=f"start_{pid}").click().run()
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "pilot_running")

        for metric, value in [("minutes per list", 15)] * 5 + [("items missed", 1)] * 5:
            at.selectbox(key=f"m_metric_pilot_{pid}").select(metric)
            at.number_input(key=f"m_value_pilot_{pid}").set_value(float(value))
            [b for b in at.form_submit_button if b.label == "Add pilot number"][0].click().run()
            self.ok(at)
        at.button(key=f"results_{pid}").click().run()
        self.ok(at)
        self.assertIn("Rules recommend: Scale", at.success[0].title)

        at.segmented_control(key=f"g2_{pid}").set_value("change")       # overrule without a reason
        [b for b in at.form_submit_button if b.label == "Record Gate 2 decision"][0].click().run()
        self.assertIn("overruling needs a reason", at.error[0].value)
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "results_in")

        at.segmented_control(key=f"g2_{pid}").set_value("scale")
        [b for b in at.form_submit_button if b.label == "Record Gate 2 decision"][0].click().run()
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "scaled")
        self.assertTrue(at.button(key=f"handoff_{pid}").disabled)      # checklist not done

        by_label(at.text_input, "Owner").set_value("Field lead")
        by_label(at.text_input, "Support contact").set_value("Help desk")
        for box in ("User guide", "Security brief", "Training done"):
            by_label(at.checkbox, box).check()
        [b for b in at.form_submit_button if b.label == "Save checklist"][0].click().run()
        at.button(key=f"handoff_{pid}").click().run()
        self.ok(at)
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "handed_off")
        actors = {e["actor"] for e in db.events(self.conn(), pid)[1:]}
        self.assertEqual(actors, {"Ops Director"})                     # every step recorded who


class Refusals(AppCase):
    def test_refused_step_shows_why(self):
        conn = self.conn()
        import lifecycle as lc
        pid = lc.add_pilot(conn, "Bare", team="t", problem="p", current_process="c", data_sensitivity="public")
        lc.submit(conn, pid)
        lc.gate1(conn, pid, "approve", "A")
        at = self.app("app_pages/pilot.py")
        at.selectbox(key="pick_pilot_pilot").select(pid).run()
        at.button(key=f"baseline_{pid}").click().run()
        self.ok(at)
        self.assertIn("add a primary metric first", at.error[0].value)
        self.assertEqual(db.pilot(self.conn(), pid)["status"], "approved")

    def test_gate1_needs_a_name(self):
        at = self.app("app_pages/pilot.py")
        at.selectbox(key="pick_pilot_pilot").select(6).run()                    # demo pilot waiting at Gate 1
        [b for b in at.form_submit_button if b.label == "Record Gate 1 decision"][0].click().run()
        self.assertIn("needs the name of who decided", at.error[0].value)


class ClaudeInTheApp(AppCase):
    def test_draft_shows_sources_and_save_needs_consent(self):
        client = FakeClient(fake_response(good_answer()))
        with mock.patch.object(coach, "make_client", return_value=client):
            at = self.app("app_pages/new_idea.py")
            by_label(at.text_area, "Your description").set_value(SUBMISSION)
            at.form_submit_button[0].click().run()
            self.ok(at)
            text = " ".join(m.value for m in at.markdown)
            self.assertIn("suggested, please confirm", text)
            self.assertIn("we do six a week", text)
            at.button(key="save_draft").click().run()                  # title is only a suggestion
            self.assertIn("accept-suggestions", at.error[0].value)
            at.checkbox(key="accept_suggestions").check()
            at.button(key="save_draft").click().run()
            self.ok(at)
        pid = at.session_state["pilot_id"]
        self.assertEqual(at.header[0].value, "Takeoff assistant")        # landed on the new pilot
        self.assertEqual(db.pilot(self.conn(), pid)["title"], "Takeoff assistant")
        self.assertEqual(len(db.metrics(self.conn(), pid)), 2)
        self.assertEqual(len(client.calls), 1)

    def test_plan_check_code_is_free_claude_on_click(self):
        client = FakeClient(fake_response({"issues": [{"severity": "tip", "topic": "scope",
                                                        "message": "Start with one team."}],
                                           "summary": "Nearly ready."}))
        with mock.patch.object(coach, "make_client", return_value=client):
            at = self.app("app_pages/pilot.py")
            at.selectbox(key="pick_pilot_pilot").select(6).run()
            self.assertEqual(client.calls, [])                          # nothing sent just by opening
            self.assertIn("No primary metric yet", " ".join(m.value for m in at.markdown))
            at.button(key="check_go_6").click().run()
            self.ok(at)
            self.assertIn("Start with one team.", " ".join(m.value for m in at.markdown))
            self.assertEqual(len(client.calls), 1)


class Settings(AppCase):
    def test_changing_the_target_changes_the_recommendation(self):
        rfi = 3                                                         # 15% better, stopped at a 30% target
        self.assertEqual(scorecard.build(self.conn(), rfi)["recommendation"]["outcome"], "stop")
        at = self.app("app_pages/settings.py")
        by_label(at.slider, "Improvement target").set_value(10)
        at.form_submit_button[0].click().run()
        self.ok(at)
        self.assertAlmostEqual(db.get_settings(self.conn())["improvement_target"], 0.1)
        self.assertEqual(scorecard.build(self.conn(), rfi)["recommendation"]["outcome"], "scale")
        at.switch_page("app_pages/pilot.py").run()
        at.selectbox(key="pick_pilot_pilot").select(rfi).run()
        self.assertIn("Rules said: Scale", at.success[0].title)         # the page reads the new setting

if __name__ == "__main__":
    unittest.main()
