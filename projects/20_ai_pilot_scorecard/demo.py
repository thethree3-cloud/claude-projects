"""Fictional demo company: Cedar & Stone Builders (made up; any resemblance is chance).

Seven pilots, one for each outcome the tool handles. Built only through
lifecycle.py, so the demo goes through the same checks as real use:
- Estimating takeoff assistant: scaled, handoff checklist half done.
- Daily safety report summaries: a guardrail broke in round 1 (change), held in
  round 2, scaled and handed off.
- RFI first drafts: below target twice, stopped with a lesson learned.
- Submittal spec check: running, not enough data yet.
- HR policy chatbot: rejected at Gate 1.
- Meeting-notes summaries: waiting at Gate 1.
- Equipment log reader: still an idea.
All names and numbers are invented.
"""

from pathlib import Path

import db
import lifecycle as lc

LEAD = "Demo Enablement Lead"


def _pilot(conn, title, metrics, **fields):
    pid = lc.add_pilot(conn, title, actor=fields.get("submitter"), **fields)
    for name, unit, kind, direction in metrics:
        lc.add_metric(conn, pid, name, unit, kind, direction)
    return pid


def _measure(conn, pid, phase, numbers):
    for metric, values in numbers.items():
        for v in values:
            lc.add_measurement(conn, pid, metric, phase, v, source="demo")


def _approve_and_baseline(conn, pid, baseline, costs=()):
    lc.submit(conn, pid, LEAD)
    lc.gate1(conn, pid, "approve", "Ops Director (demo)")
    _measure(conn, pid, "baseline", baseline)
    for c in costs:
        lc.add_cost(conn, pid, *c)
    lc.set_baseline(conn, pid, LEAD)
    lc.start(conn, pid, LEAD)


def build(path):
    path = Path(path)
    if path.exists():
        path.unlink()
    conn = db.connect(path)

    # 1. Scale: estimating
    p = _pilot(conn, "Estimating takeoff assistant",
               [("hours per estimate", "hours", "primary", "lower"),
                ("pricing corrections after review", "count", "guardrail", "lower")],
               team="Estimating", submitter="Senior Estimator (demo)", tool="Claude",
               problem="Quantity takeoffs from multi-sheet drawings take most of a week per bid.",
               current_process="Estimator reads every sheet, counts items by hand into a spreadsheet, then prices them.",
               approach="Agent reads the drawings, lists quantities with sheet references, prices from past purchases; "
                        "the estimator reviews every line.",
               data_sensitivity="internal", volume_per_week=2)
    _approve_and_baseline(conn, p, {"hours per estimate": [30, 34, 29, 33, 31, 32],
                                    "pricing corrections after review": [2, 1, 2, 3, 2, 2]},
                          costs=[("build", 60, "hours", "one_time"), ("training", 10, "hours", "one_time"),
                                 ("api", 480, "usd", "per_year")])
    # Pilot time includes the estimator's review of every line, not just the draft.
    _measure(conn, p, "pilot", {"hours per estimate": [6.5, 5.8, 7.0, 6.2, 6.8, 6.0],
                                "pricing corrections after review": [2, 2, 1, 2, 2, 2]})
    lc.results_in(conn, p, LEAD)
    lc.gate2(conn, p, "scale", "Ops Director (demo)")
    lc.update_handoff(conn, p, owner="Estimating Manager (demo)", user_guide=True)

    # 2. Change, then scale, then handed off: safety reports
    p = _pilot(conn, "Daily safety report summaries",
               [("minutes per report", "minutes", "primary", "lower"),
                ("hazards missed per 10 reports", "count", "guardrail", "lower")],
               team="Safety", submitter="Safety Coordinator (demo)", tool="Microsoft Copilot",
               problem="Foremen spend most of an hour turning field notes into the daily safety report.",
               current_process="Handwritten notes and photos typed into the report template at end of day.",
               approach="Copilot drafts the report from notes and photos; the foreman confirms and signs.",
               data_sensitivity="internal", volume_per_week=25)
    _approve_and_baseline(conn, p, {"minutes per report": [45, 50, 40, 48, 52, 44],
                                    "hazards missed per 10 reports": [1, 0, 1, 1, 0, 1]},
                          costs=[("build", 20, "hours", "one_time"), ("training", 6, "hours", "one_time"),
                                 ("license", 360, "usd", "per_year")])
    _measure(conn, p, "pilot", {"minutes per report": [12, 15, 10, 14, 11, 13],
                                "hazards missed per 10 reports": [2, 1, 2, 1, 2, 2]})
    lc.results_in(conn, p, LEAD)
    lc.gate2(conn, p, "change", "Safety Director (demo)",
             "Faster, but it dropped hazards. Added a hazard checklist to the instructions and the foreman confirms each one.")
    _measure(conn, p, "pilot", {"minutes per report": [16, 18, 15, 17, 14, 16],
                                "hazards missed per 10 reports": [0, 1, 0, 1, 0, 1]})
    lc.results_in(conn, p, LEAD)
    lc.gate2(conn, p, "scale", "Safety Director (demo)")
    lc.update_handoff(conn, p, owner="Safety Manager (demo)", support_contact="IT help desk (demo)",
                      user_guide=True, security_brief=True, training_done=True)
    lc.hand_off(conn, p, LEAD)

    # 3. Stop: RFI drafts
    p = _pilot(conn, "RFI first drafts",
               [("minutes per RFI", "minutes", "primary", "lower"),
                ("RFIs sent back for clarification", "count", "guardrail", "lower")],
               team="Project Management", submitter="Project Engineer (demo)", tool="Claude",
               problem="Writing requests for information to the architect takes too long.",
               current_process="Project engineer finds the drawing detail, writes the question, attaches markups.",
               approach="Draft the RFI text from the engineer's notes and the referenced detail.",
               data_sensitivity="internal", volume_per_week=10)
    _approve_and_baseline(conn, p, {"minutes per RFI": [35, 40, 30, 38, 36, 33],
                                    "RFIs sent back for clarification": [1, 1, 0, 1, 1, 1]},
                          costs=[("build", 12, "hours", "one_time")])
    _measure(conn, p, "pilot", {"minutes per RFI": [31, 30, 29, 32, 28, 30],
                                "RFIs sent back for clarification": [1, 1, 1, 0, 1, 1]})
    lc.results_in(conn, p, LEAD)
    lc.gate2(conn, p, "change", "PM Director (demo)", "Try giving it the spec section as well as the notes.")
    _measure(conn, p, "pilot", {"minutes per RFI": [29, 31, 30, 28, 32, 30],
                                "RFIs sent back for clarification": [1, 0, 1, 1, 1, 1]})
    lc.results_in(conn, p, LEAD)
    lc.gate2(conn, p, "stop", "PM Director (demo)",
             "Most of the time goes into finding the right drawing sheet, not writing. Next idea: drawing search.")

    # 4. Measure more: submittal check
    p = _pilot(conn, "Submittal spec check",
               [("minutes per submittal", "minutes", "primary", "lower"),
                ("spec mismatches missed", "count", "guardrail", "lower")],
               team="Preconstruction", submitter="Preconstruction Manager (demo)", tool="Claude",
               problem="Checking product submittals against the spec is slow and mismatches slip through.",
               current_process="Reviewer reads the product data sheet next to the spec section.",
               approach="Agent lists each spec requirement and whether the data sheet meets it, with page references.",
               data_sensitivity="confidential", volume_per_week=8)
    _approve_and_baseline(conn, p, {"minutes per submittal": [90, 85, 100, 95, 88],
                                    "spec mismatches missed": [1, 0, 1, 0, 1]},
                          costs=[("build", 25, "hours", "one_time")])
    _measure(conn, p, "pilot", {"minutes per submittal": [40, 38, 45],
                                "spec mismatches missed": [0, 1, 0]})

    # 5. Rejected at Gate 1
    p = _pilot(conn, "HR policy chatbot", [],
               team="HR", submitter="HR Generalist (demo)", tool="Microsoft Copilot",
               problem="Employees ask the same policy questions every week.",
               current_process="HR answers by email.", data_sensitivity="internal", volume_per_week=30)
    lc.submit(conn, p, LEAD)
    lc.gate1(conn, p, "reject", "HR Director (demo)",
             "The intranet search already answers these; the handbook pages need rewriting first.")

    # 6. Waiting at Gate 1
    p = _pilot(conn, "Meeting-notes summaries in Teams", [],
               team="Operations", submitter="Operations Coordinator (demo)", tool="Microsoft Copilot",
               problem="Weekly project meetings have no written action items.",
               current_process="Someone takes notes when they remember to.", data_sensitivity="internal",
               volume_per_week=12)
    lc.submit(conn, p, LEAD)

    # 7. Still an idea
    _pilot(conn, "Equipment log reader", [], team="Equipment", submitter="Shop Lead (demo)",
           problem="Maintenance logs are handwritten and nobody can search them.")
    conn.close()
    return path


if __name__ == "__main__":
    print(build(db.DEFAULT_PATH.parent / "demo.db"))
