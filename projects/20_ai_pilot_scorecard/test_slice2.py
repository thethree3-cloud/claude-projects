"""Slice 2: the HTML pilot report and portfolio page.

Checks that the pages are safe (escaped, no scripts, no inline styles, no
network loads), that every number matches scorecard.build(), and that each
section appears only when it should.
"""

import io
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

import cli
import db
import demo
import lifecycle as lc
import report
import scorecard
from rules import pct
from test_slice1 import fresh, pilot_round, running_pilot

HOSTILE = '<script>alert(1)</script><img src=x onerror="alert(2)">'


class Tags(HTMLParser):
    """Collects tags and attributes, and checks that elements close in order."""
    VOID = {"meta", "br", "img", "rect", "input", "link"}

    def __init__(self):
        super().__init__()
        self.tags, self.stack, self.errors = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> with open {self.stack[-3:]}")
            return
        self.stack.pop()


def parse(page):
    t = Tags()
    t.feed(page)
    t.close()
    return t


class SafetyMixin:
    def assert_safe(self, page):
        t = parse(page)
        self.assertEqual(t.errors, [])
        self.assertEqual(t.stack, [])
        names = [tag for tag, _ in t.tags]
        self.assertNotIn("script", names)
        self.assertNotIn("img", names)
        for tag, attrs in t.tags:
            self.assertNotIn("style", attrs, f"inline style on <{tag}> would be blocked by the CSP")
            self.assertFalse(any(k.startswith("on") for k in attrs), f"event handler on <{tag}>")
            for key in ("href", "src"):
                if key in attrs:
                    self.assertRegex(attrs[key], r"^pilot_\d+\.html$")   # only links between report pages
        csp = next(a["content"] for tag, a in t.tags if tag == "meta" and a.get("http-equiv") == "Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("script-src", csp)
        nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
        self.assertTrue(any(tag == "style" and a.get("nonce") == nonce for tag, a in t.tags))


class DemoPages(SafetyMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.conn = db.connect(demo.build(Path(cls.dir.name) / "demo.db"))
        cls.ids = {r["title"]: r["id"] for r in cls.conn.execute("SELECT id, title FROM pilots")}

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.dir.cleanup()

    def page(self, title):
        return report.render_pilot(self.conn, self.ids[title])

    def test_every_page_is_safe(self):
        for pid in self.ids.values():
            self.assert_safe(report.render_pilot(self.conn, pid))
        self.assert_safe(report.render_portfolio(self.conn))

    def test_numbers_match_the_scorecard(self):
        pid = self.ids["Estimating takeoff assistant"]
        card = scorecard.build(self.conn, pid)
        page = report.render_pilot(self.conn, pid)
        for text in (f"{card['hours_saved_per_year']:,.0f}", f"${card['value_per_year']:,.0f}",
                     f"${card['cost_one_time']:,.0f}", pct(card["roi"]), "80% better", "31.5", "6.38"):
            self.assertIn(text, page)
        self.assertIn("Rules said: Scale", page)

    def test_recommendation_only_once_there_are_pilot_numbers(self):
        self.assertNotIn("Rules ", self.page("Equipment log reader"))
        self.assertNotIn("Rules ", self.page("Meeting-notes summaries in Teams"))
        self.assertIn("Rules recommend: Measure more", self.page("Submittal spec check"))
        self.assertIn("Rules said: Stop", self.page("RFI first drafts"))

    def test_round_history_only_after_a_change_round(self):
        self.assertIn("Primary metric by round", self.page("Daily safety report summaries"))
        self.assertNotIn("Primary metric by round", self.page("Estimating takeoff assistant"))

    def test_handoff_checklist(self):
        done = self.page("Daily safety report summaries")
        self.assertIn("Handoff checklist <small>complete", done)
        half = self.page("Estimating takeoff assistant")
        self.assertIn("3 still to do", half)
        self.assertEqual(half.count('class="no"'), 3)
        self.assertNotIn("Handoff checklist", self.page("RFI first drafts"))

    def test_rejected_page_shows_the_reason(self):
        self.assertIn("handbook pages need rewriting first", self.page("HR policy chatbot"))

    def test_portfolio(self):
        page = report.render_portfolio(self.conn)
        pf = scorecard.portfolio(self.conn)
        self.assertIn(f"{pf['hours_saved_by_scaled']:,.0f}", page)
        self.assertIn(f"${pf['value_by_scaled']:,.0f}", page)
        self.assertIn("Lessons from stopped pilots", page)
        self.assertIn("Rejected at Gate 1", page)
        self.assertNotIn("Overruled recommendations", page)       # the demo has none
        for pid in self.ids.values():
            self.assertIn(f'href="pilot_{pid}.html"', page)
        # Ordered by stage: the idea comes before the rejected pilot
        self.assertLess(page.index("Equipment log reader"), page.index("HR policy chatbot</a>"))

    def test_save_all_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            paths = report.save_all(self.conn, d)
            self.assertEqual(sorted(p.name for p in paths),
                             sorted([f"pilot_{i}.html" for i in self.ids.values()] + ["portfolio.html"]))
            only = report.save_all(self.conn, Path(d) / "one", [self.ids["RFI first drafts"]])
            self.assertEqual([p.name for p in only], [f"pilot_{self.ids['RFI first drafts']}.html"])
            out = io.StringIO()
            cli.run(["--db", str(Path(self.dir.name) / "demo.db"), "report", "--out", str(Path(d) / "cli")], out=out)
            self.assertIn("portfolio.html", out.getvalue())


class HostileText(SafetyMixin, unittest.TestCase):
    def test_typed_text_is_escaped_everywhere(self):
        conn = fresh()
        pid = running_pilot(conn)
        # Straight into the database, as if typed into a future form.
        conn.execute("UPDATE pilots SET title = ?, problem = ? WHERE id = ?", (HOSTILE, HOSTILE, pid))
        pilot_round(conn, pid, time=30, errors=2)                    # rules: scale
        lc.gate2(conn, pid, "change", HOSTILE, HOSTILE)              # overrule with a hostile reason
        for page in (report.render_pilot(conn, pid), report.render_portfolio(conn)):
            self.assert_safe(page)
            self.assertNotIn("<script>alert", page)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_overrules_are_listed(self):
        conn = fresh()
        pid = running_pilot(conn)
        pilot_round(conn, pid, time=30, errors=2)
        lc.gate2(conn, pid, "change", "Boss", "Crews want one more round")
        page = report.render_pilot(conn, pid)
        self.assertIn('<span class="pill warn">overruled</span>', page)
        portfolio = report.render_portfolio(conn)
        self.assertIn("Overruled recommendations", portfolio)
        self.assertIn("Crews want one more round", portfolio)


class NonTimeMetric(unittest.TestCase):
    def test_count_metric_gets_no_dollar_value_and_says_why(self):
        conn = fresh()
        pid = lc.add_pilot(conn, "Fewer defects", team="QA", problem="p", current_process="c",
                           data_sensitivity="internal", volume_per_week=5)
        lc.add_metric(conn, pid, "defects per batch", "count", "primary", "lower")
        lc.add_metric(conn, pid, "minutes per batch", "minutes", "guardrail", "lower")
        lc.submit(conn, pid)
        lc.gate1(conn, pid, "approve", "A")
        for _ in range(5):
            lc.add_measurement(conn, pid, "defects per batch", "baseline", 10)
            lc.add_measurement(conn, pid, "minutes per batch", "baseline", 30)
        lc.set_baseline(conn, pid)
        lc.start(conn, pid)
        for _ in range(5):
            lc.add_measurement(conn, pid, "defects per batch", "pilot", 6)
            lc.add_measurement(conn, pid, "minutes per batch", "pilot", 30)
        page = report.render_pilot(conn, pid)
        self.assertIn("No hours or dollar value", page)
        self.assertIn("40% better", page)


if __name__ == "__main__":
    unittest.main()
