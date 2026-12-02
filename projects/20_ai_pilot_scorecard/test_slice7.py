"""Slice 7: the public demo mode and the container. In-process (AppTest); no
Docker, no Azure, no API calls."""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import app_state
import coach
import db

HERE = Path(__file__).resolve().parent


class DemoCase(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"PILOT_SCORECARD_DEMO": "1"})
        self.env.start()
        os.environ.pop("PILOT_SCORECARD_DB", None)
        self.no_claude = mock.patch.object(coach, "make_client", side_effect=AssertionError("Claude called in demo"))
        self.no_claude.start()

    def tearDown(self):
        self.no_claude.stop()
        self.env.stop()

    def app(self, page=None):
        at = AppTest.from_file("streamlit_app.py", default_timeout=30).run()
        if page:
            at.switch_page(page).run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at


class PrivateCopies(DemoCase):
    def test_each_visitor_gets_their_own_copy(self):
        a, b = self.app(), self.app()
        path_a, path_b = a.session_state["demo_db"], b.session_state["demo_db"]
        self.assertNotEqual(path_a, path_b)
        self.assertNotEqual(Path(path_a), app_state.DEFAULT_DB)
        db.connect(path_a).execute("UPDATE pilots SET title = 'Vandalized' WHERE id = 1").connection.commit()
        a.run()
        b.run()
        self.assertIn("Vandalized", " ".join(str(v) for v in a.dataframe[0].value["Pilot"]))
        self.assertNotIn("Vandalized", " ".join(str(v) for v in b.dataframe[0].value["Pilot"]))

    def test_banner_says_what_this_is(self):
        at = self.app()
        self.assertEqual(at.info[0].title, "Public demo")
        self.assertIn("only visible to you", at.info[0].value)

    def test_reset_rebuilds_only_your_copy(self):
        at = self.app("app_pages/settings.py")
        path = at.session_state["demo_db"]
        db.connect(path).execute("UPDATE pilots SET title = 'Scribbled on' WHERE id = 7").connection.commit()
        at.button(key="reset_demo").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(db.pilot(db.connect(path), 7)["title"], "Equipment log reader")


class ClaudeIsOff(DemoCase):
    def test_new_idea_shows_a_recorded_draft_and_cant_call_claude(self):
        at = self.app("app_pages/new_idea.py")
        text = " ".join(m.value for m in at.markdown)
        self.assertIn("real draft Claude wrote during the eval", text)
        self.assertIn("you said", text)                                   # rendered like a live draft
        self.assertTrue(at.text_area[0].disabled)
        self.assertTrue([b for b in at.button if b.label == "Draft it with Claude"][0].disabled)
        self.assertIn("Turned off in the public demo", " ".join(i.value for i in at.info))

    def test_pilot_page_claude_buttons_are_disabled(self):
        at = self.app("app_pages/pilot.py")
        at.selectbox(key="pick_pilot_pilot").select(1).run()             # scaled: summary button shown
        self.assertTrue(at.button(key="writeup_1").disabled)
        at.selectbox(key="pick_pilot_pilot").select(6).run()             # at Gate 1: plan check shown
        self.assertTrue(at.button(key="check_go_6").disabled)
        self.assertFalse(at.exception)


class Container(unittest.TestCase):
    def test_dockerfile_is_demo_only_non_root_no_secrets(self):
        text = (HERE / "Dockerfile").read_text()
        self.assertIn("PILOT_SCORECARD_DEMO=1", text)
        self.assertRegex(text, r"(?m)^USER app$")
        self.assertIsNone(re.search(r"(?i)(api_key|anthropic_|secret|token)\s*=", text))
        self.assertIn("--server.fileWatcherType=none", text)

    def test_dockerignore_keeps_private_and_bulk_files_out(self):
        lines = (HERE / ".dockerignore").read_text().splitlines()
        for must in (".env", "**/.env", "data/", "test_*.py", "evals/runs/intake/v1/"):
            self.assertIn(must, lines)
        self.assertIn("!evals/runs/intake/baseline/traces/daily-safety-reports_rep0.json", lines)
        self.assertTrue((HERE / "evals/runs/intake/baseline/traces/daily-safety-reports_rep0.json").exists())


if __name__ == "__main__":
    unittest.main()
