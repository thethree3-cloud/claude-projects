# Project 20: AI Pilot Scorecard

Run AI pilots the way an enablement team should: an idea goes through a go/no-go
review, the "before" numbers are locked, the pilot runs, and the results earn a
**scale, change, or stop** decision backed by real numbers. Then what works gets
handed off with a checklist.

**The math and the decision rules are plain code, not AI.** Later slices add Claude
to help people write up ideas and summarize results. Claude will never supply a
number or make a decision.

Status: **Slices 1–3 of 7**: the core, the HTML reports, and the first AI help (intake coach and plan check). See [SPEC.md](SPEC.md) for the
whole plan.

## Try it

Slices 1–2 use only the standard library. Slice 3 needs the `anthropic` SDK and `python-dotenv`.

```bash
cd projects/20_ai_pilot_scorecard
python cli.py demo                                  # builds data/demo.db
python cli.py --db data/demo.db list
python cli.py --db data/demo.db show 2
python cli.py --db data/demo.db portfolio
python cli.py --db data/demo.db history 2
python cli.py --db data/demo.db report             # HTML pages in data/reports/
```

`report` writes a one-page report per pilot for Gate 1 and Gate 2 meetings, plus a
portfolio page for leaders. Each one is a single HTML file that opens in any
browser, prints cleanly, and follows the system's light or dark mode. Every value
is escaped, and the page's Content-Security-Policy allows no scripts and nothing
from the network.

| Pilot report | Portfolio |
|---|---|
| ![One-page pilot report for the fictional safety pilot](docs/pilot_report.png) | ![Portfolio page with all seven demo pilots](docs/portfolio.png) |

The demo is a **fictional** construction company with one pilot for each outcome:

| Pilot | What happened |
|---|---|
| Estimating takeoff assistant | 31.5 → 6.4 hours per estimate (review time included), corrections held → **scaled** |
| Daily safety report summaries | Round 1 was faster but missed more hazards → **change**; round 2 held → **scaled, handed off** |
| RFI first drafts | 15% faster twice, target 30% → **stopped**, with the lesson recorded |
| Submittal spec check | Only 3 pilot samples so far → **measure more** |
| HR policy chatbot | **Rejected** at Gate 1, with a reason |
| Meeting-notes summaries | Waiting at Gate 1 |
| Equipment log reader | Still an idea |

## Where Claude helps (Slice 3)

```bash
python cli.py coach --text "Our estimators count items from the drawings by hand. It takes about 30 hours per estimate and we do six a week."
python cli.py coach --file idea.txt --save                       # create the pilot (status: idea)
python cli.py check 6                                            # plan check before Gate 1
python cli.py coach --text "..." --dry-run                       # save the request, send nothing
```

- **Intake coach:** you describe the problem in your own words. Claude drafts the
  submission and asks about what's missing. Every field is tagged **"you said"** or
  **"SUGGESTED, please confirm"**, and every number you gave is shown with your
  exact words. `--save` keeps only what you said. Claude's suggested title, approach
  and metrics are saved only with `--accept-suggestions`.
- **Plan check:** code checks the plan first (missing metrics or volume, sensitive
  data, no costs). Then Claude adds judgment, like a metric that can't be measured the
  same way before and after, or a scope too big to pilot.
- **Claude never supplies a number.** `validate.py` removes any field, question or
  note that brings in a number you didn't give. It compares values, so "1,200" and
  "1200" match and "six" counts as 6. Each number Claude reports from your text must
  quote your words. Every removal is shown.
- **Nothing Claude writes can act.** There are no tools. Claude's draft can't set a
  status, make a decision, or change the math. Code asks a follow-up question for
  any required field Claude left empty.
- **Untrusted input:** submission text is wrapped and treated as data, and an
  injection that "works" is still caught by the number rule. Model:
  `claude-opus-5-5` at medium effort, with server-side refusal fallback. Every
  request and raw answer is saved in `data/llm_input/` (gitignored). Needs
  `ANTHROPIC_API_KEY` in the repo's `.env`.

## What it enforces

- **The baseline comes first.** Metrics are fixed and "before" numbers are taken
  before the pilot starts. Baseline numbers can't be added once it's running, so
  "before" can't be rewritten after the fact.
- **Every pilot has a guardrail metric**, such as errors, rework or missed items,
  so speed can't win by hurting quality.
- **A reason is required** to reject, to stop (what was learned), and to overrule
  the rules' recommendation. Overrules are counted on the portfolio.
- **"Handed off" needs the whole checklist:** an owner, a support contact, a user
  guide, a security brief and completed training.
- **Every move is logged** with who, when and why (`history`).
- **CSV imports are all or nothing.** One bad row means nothing is added, and
  every problem is listed by row number.

## The rules (`rules.py`)

The first rule that matches wins:

1. **Measure more:** fewer than 5 samples in either phase for any metric.
2. **Stop:** the primary metric didn't improve.
3. **A guardrail got more than 10% worse:** change on round 1, stop after that.
4. **Improved, but less than the 30% target:** change on round 1, stop after that.
5. **Scale:** the target was met and every guardrail held.

Thresholds are settings (`python cli.py settings --set improvement_target=0.25`).
Every scorecard prints the rule that fired with its numbers, plus the thresholds
used.

## The math (`metrics.py`)

- **Hours saved per year** = (baseline − pilot time per task) × tasks per week ×
  48 working weeks. This only applies to time metrics (minutes, hours, days); count
  metrics get no dollar value.
- **Value** = hours × the hourly rate (a setting).
- **First-year ROI** = (value − cost) / cost.
- **Payback** = one-time cost ÷ net monthly value.

## Tests

```bash
python -m unittest discover -p "test_slice*.py"
```

73 tests:
- **Slice 1:** hand-worked math, every rule boundary (including a floating-point bug
  they caught at the exact 10% limit), the enforced order, CSV import, the demo
  outcomes and a full command-line run.
- **Slice 2:** page safety (hostile text escaped, no scripts, no inline styles, no
  outside links, valid nesting), numbers matching the scorecard, and each section
  appearing only when it should.
- **Slice 3:** a fake Claude client whose answers misbehave (invented numbers in
  every field, two primary metrics, bad values, an injection that worked) to prove
  the validator and the save rules contain them. Also refusals, truncation, bad JSON,
  dry runs, and logs. Nothing is sent or billed.

CI runs them on every change.

## Files

| File | What it does |
|---|---|
| `db.py` | SQLite schema, settings and queries |
| `lifecycle.py` | Every change to a pilot, with the order enforced |
| `metrics.py` | The math, as pure functions |
| `rules.py` | Scale / change / stop / measure more |
| `scorecard.py` | One pilot's numbers and recommendation; portfolio totals |
| `report.py` | HTML pilot report and portfolio page |
| `coach.py` | Intake coach and plan check (Claude), code checks |
| `validate.py` | Removes anything Claude brought in that a person didn't give |
| `cli.py` | Command line |
| `demo.py` | The fictional demo company |
