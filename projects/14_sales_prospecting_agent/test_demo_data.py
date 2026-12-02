"""Guard for the public demo's committed lead file (demo/demo_leads.csv).

The demo image ships this file to the public internet, so it must contain only the
fictional world from generate_sample_data.py. These checks make a real company, a
real person, a real email, a local path or the real trade-show run impossible to slip
in unnoticed.
"""

import csv
import re
import unittest
from pathlib import Path

import generate_sample_data as sample
from build_demo_leads import FIELDNAMES
from extract_exhibitor_profiles import extract_exhibitor_profiles
from extract_exhibitors import extract_company_names

DEMO = Path(__file__).resolve().parent / "demo"
LEADS = DEMO / "demo_leads.csv"
FICTIONAL_SOURCES = re.compile(r"^(sample_exhibitor_profiles\.pdf page \d+|Web search)$")


class DemoLeadFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = LEADS.read_text(encoding="utf-8")
        with LEADS.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            cls.header = reader.fieldnames
            cls.rows = list(reader)

    def test_exactly_the_fictional_exhibitors_in_order(self):
        self.assertEqual(self.header, FIELDNAMES)
        self.assertEqual([r["company_name"] for r in self.rows], sample.EXHIBITORS)

    def test_only_fictional_reps(self):
        reps = {r["salesperson_name"] for r in sample.TERRITORY_ROUTING_ROWS} | {"Needs Review"}
        self.assertLessEqual({r["salesperson_name"] for r in self.rows}, reps)
        self.assertLessEqual({r["territory"] for r in self.rows} - {""},
                             {r["territory"] for r in sample.TERRITORY_ROUTING_ROWS})

    def test_sources_are_the_fictional_pdf_or_web_search(self):
        for r in self.rows:
            self.assertRegex(r["source"], FICTIONAL_SOURCES, r["company_name"])

    def test_profiled_exhibitors_cite_the_pdf_and_the_rest_web_search(self):
        profiled = {p["name"] for p in sample.EXHIBITOR_PROFILES}
        for r in self.rows:
            want_pdf = r["company_name"] in profiled
            self.assertEqual(r["source"] != "Web search", want_pdf, r["company_name"])

    def test_web_searched_rows_carry_no_real_world_location(self):
        # Their names are invented so a search finds nothing; a location here would mean
        # the search landed on a real business.
        for r in (r for r in self.rows if r["source"] == "Web search"):
            self.assertEqual((r["band"], r["state"], r["country"]), ("Unknown", "", ""), r["company_name"])

    def test_no_emails_urls_paths_or_real_run(self):
        for pattern in (r"[\w.+-]+@[\w-]+\.(com|net|org|io|us)\b", r"https?://", r"/home/|C:\\\\|data/",
                        r"MDEX|full_real_exhibitor"):
            self.assertIsNone(re.search(pattern, self.text), pattern)

    def test_bands_and_scores_are_consistent(self):
        for r in self.rows:
            score = int(r["score"])
            if r["band"] == "Unknown":
                self.assertEqual(score, 0, r["company_name"])   # see score_fit: Unknown drops matches
            else:
                band = "High" if score >= 70 else "Medium" if score >= 40 else "Low"
                self.assertEqual(r["band"], band, r["company_name"])

    def test_downloadable_pdfs_are_the_ones_the_sources_cite(self):
        # The demo offers these PDFs for download, so each "page N" must be that PDF's page.
        self.assertEqual(extract_company_names(str(DEMO / "sample_expo_exhibitors.pdf")), sample.EXHIBITORS)
        pages = {p["name"]: Path(p["source"]).name
                 for p in extract_exhibitor_profiles(str(DEMO / "sample_exhibitor_profiles.pdf"))}
        self.assertEqual(set(pages), {p["name"] for p in sample.EXHIBITOR_PROFILES})
        for r in (r for r in self.rows if r["source"] != "Web search"):
            self.assertEqual(r["source"], pages[r["company_name"]], r["company_name"])

    def test_build_note_exists(self):
        self.assertIn("fictional", (DEMO / "BUILD.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
