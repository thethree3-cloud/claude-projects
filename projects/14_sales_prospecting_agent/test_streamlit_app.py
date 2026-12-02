"""AppTest checks for the lead-triage dashboard, mainly its public demo mode."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent / "streamlit_app.py")
DECOY = "Decoy Real Exhibitor Inc"


def app_env(demo: bool, data_dir: str):
    """The environment for a run; reruns (widget changes) must happen inside it too."""
    env = patch.dict(os.environ, {"PROSPECTING_DATA_DIR": data_dir})
    env.start()
    os.environ.pop("PROSPECTING_DEMO", None)
    if demo:
        os.environ["PROSPECTING_DEMO"] = "1"
    return env


def run_app() -> AppTest:
    return AppTest.from_file(APP, default_timeout=30).run()


class DemoMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A data/ folder holding a "real" lead file: demo mode must never show it.
        cls.tmp = tempfile.TemporaryDirectory()
        Path(cls.tmp.name, "full_real_exhibitor_run.csv").write_text(
            f"company_name,score,band,fit_reason,source\n{DECOY},90,High,real,Web search\n")
        cls.env = app_env(demo=True, data_dir=cls.tmp.name)
        cls.at = run_app()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_loads_without_error(self):
        self.assertFalse(self.at.exception)

    def test_fictional_client_brand_on_top(self):
        self.assertEqual([e.type for e in self.at.main if e.type != "main"][:2], ["image", "title"])
        self.assertEqual(self.at.title[0].value, "Trade-show lead triage")
        for name in ("brightline_logo.svg", "brightline_mark.svg"):
            self.assertIn("Fictional company", (Path(APP).parent / "demo" / "brand" / name).read_text())

    def test_banner_says_fictional_and_links_the_readme(self):
        banner = self.at.info[0].value
        self.assertIn("Fictional trade show", banner)
        self.assertIn("aren't connected", banner)
        self.assertIn("#readme", banner)

    def test_shows_the_demo_leads_and_never_data_dir(self):
        table = self.at.dataframe[0].value
        self.assertEqual(len(table), 25)
        self.assertNotIn(DECOY, set(table["company_name"]))
        self.assertEqual(self.at.metric[0].value, "25")
        self.assertFalse(self.at.selectbox)   # no file picker: only the demo file exists here

    def test_band_totals_match_the_build_note(self):
        # Labels are colored, e.g. ":green[High fit]".
        counts = {m.label: m.value for m in self.at.metric}
        self.assertEqual(counts["Total leads"], "25")
        self.assertEqual([counts[f":{c}[{b} fit]"] for b, c in
                          (("High", "green"), ("Medium", "orange"), ("Low", "gray"), ("Unknown", "blue"))],
                         ["7", "4", "10", "4"])

    def test_the_fictional_pdfs_are_downloadable(self):
        buttons = self.at.get("download_button")
        self.assertEqual(len(buttons), 2)
        names = " ".join(b.proto.label for b in buttons)
        self.assertIn("Exhibitor list", names)
        self.assertIn("Exhibitor profiles", names)

    def test_rows_carry_their_source(self):
        table = self.at.dataframe[0].value
        top = table.iloc[0]
        self.assertRegex(top["source"], r"^sample_exhibitor_profiles\.pdf page \d+$")
        self.assertEqual(top["confidence"], "📄 PDF-grounded")
        web = table[table["source"] == "Web search"]
        self.assertEqual(len(web), 4)
        self.assertTrue((web["confidence"] == "⚠️ Verify manually").all())

    def open_lead(self, row: int) -> AppTest:
        # AppTest has no click for dataframe rows; setting the selection state is the same
        # thing the browser sends.
        at = run_app()
        at.session_state["leads_table"] = {"selection": {"rows": [row], "columns": [], "cells": []}}
        return at.run()

    def test_opening_a_lead_shows_its_reason_rep_and_source_page(self):
        at = self.open_lead(0)
        self.assertFalse(at.exception)
        text = [m.value for m in at.markdown]
        source = text[next(i for i, t in enumerate(text) if t.endswith("Source**")) + 1]
        self.assertRegex(source, r"^sample_exhibitor_profiles\.pdf page \d+$")
        self.assertIn("**:material/person: Salesperson**", text)
        self.assertFalse(at.warning)   # PDF-grounded: no "verify manually" warning

    def test_opening_a_web_searched_lead_warns_it_is_weaker(self):
        table = self.at.dataframe[0].value
        row = int(table.index[table["source"] == "Web search"][0])
        at = self.open_lead(row)
        self.assertFalse(at.exception)
        self.assertIn("directional only", at.warning[0].value)
        self.assertIn("Web search", [m.value for m in at.markdown])

    def test_filters_narrow_the_table(self):
        at = run_app()
        at.pills[0].set_value(["High"]).run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.dataframe[0].value), 7)
        at.text_input[0].set_value("hydraulics").run()
        self.assertEqual(list(at.dataframe[0].value["company_name"]), [])  # Hilltop is not High
        at.pills[0].set_value(["High", "Medium", "Low", "Unknown"]).run()
        self.assertIn("Hilltop Hydraulics Supply", set(at.dataframe[0].value["company_name"]))


class LocalModeStillReadsData(unittest.TestCase):
    """Proves the decoy test above means something: without demo mode the decoy is shown."""

    def test_local_mode_reads_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "full_real_exhibitor_run.csv").write_text(
                f"company_name,score,band,fit_reason,source\n{DECOY},90,High,real,Web search\n")
            env = app_env(demo=False, data_dir=tmp)
            try:
                at = run_app()
            finally:
                env.stop()
            self.assertFalse(at.exception)
            self.assertFalse(at.info)   # no demo banner
            self.assertNotIn("image", [e.type for e in at.main])   # no fictional brand either
            self.assertEqual(at.title[0].value, "Sales prospecting dashboard")
            self.assertEqual(list(at.dataframe[0].value["company_name"]), [DECOY])

    def test_local_mode_with_no_files_explains_what_to_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = app_env(demo=False, data_dir=tmp)
            try:
                at = run_app()
            finally:
                env.stop()
            self.assertIn("No lead CSVs", at.warning[0].value)


if __name__ == "__main__":
    unittest.main()
