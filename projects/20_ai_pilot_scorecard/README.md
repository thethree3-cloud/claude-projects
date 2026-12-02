# Project 20: AI Pilot Scorecard

**[Live demo ↗](https://ai-pilot-scorecard.thankfulsmoke-4fe5ce4e.westus3.azurecontainerapps.io)**, a fictional construction company. Your changes stay
private to your browser tab. The first visit after a quiet spell takes a few
seconds while the app wakes up.

Run AI pilots the way an enablement team should: an idea goes through a go/no-go
review, the "before" numbers are locked, the pilot runs, and the results earn a
**scale, change, or stop** decision backed by real numbers. Then what works gets
handed off with a checklist.

**The math and the decision rules are plain code, not AI.** Later slices add Claude
to help people write up ideas and summarize results. Claude will never supply a
number or make a decision.

Status: **all 7 slices built and live.** That's the core, HTML reports, Claude's intake coach and plan check, a Streamlit app, an eval, the results write-up and handoff package, and a deploy pipeline. Every merge to `main` that touches this project runs the tests and redeploys the [live demo](https://ai-pilot-scorecard.thankfulsmoke-4fe5ce4e.westus3.azurecontainerapps.io) on Azure Container Apps ([deploy/DEPLOY.md](deploy/DEPLOY.md)). See [SPEC.md](SPEC.md) for the
whole plan.

## The app (Slice 4)

```bash
cd projects/20_ai_pilot_scorecard
pip install -r requirements.txt
streamlit run streamlit_app.py        # http://localhost:8510, on the fictional demo (data/demo.db)
```

| Portfolio | One pilot |
|---|---|
| ![Portfolio page of the Streamlit app with the fictional demo](docs/app_portfolio.png) | ![Pilot page showing the scorecard and the next step](docs/app_pilot.png) |

- **Portfolio:** totals from scaled pilots, pilots by stage, every pilot with its
  change and hours, and lessons from stopped pilots.
- **Pilot:** the scorecard, then **only the step this pilot's stage allows**:
  - intake and submit
  - Gate 1
  - set up metrics, volume, baseline numbers (or a CSV) and costs, then lock the baseline
  - add pilot numbers and close the round
  - Gate 2, with the rules' recommendation preselected
  - the handoff checklist

  Every button calls the same `lifecycle.py` step as the command line, so a refused
  step shows why and changes nothing. Each step records who did it.
- **New idea:** describe it and let Claude draft it, or fill in the form. Claude's
  suggestions are saved only if you tick the box.
- **Plan check:** code checks are free and always shown. Claude's review runs only
  when you click.
- **Settings:** hourly rate and thresholds, plus a button to reset the demo.

Set `PILOT_SCORECARD_DB` to use a database other than the demo. The app uses port 8510
(`.streamlit/config.toml`) so it doesn't collide with other Streamlit apps on 8501.

## Try it

Slices 1–2 use only the standard library. Slice 3 needs the `anthropic` SDK and `python-dotenv`; the app needs `streamlit` (`requirements.txt`).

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

## Measured (Slice 5)

The intake coach was evaluated on 24 fictional pitches × 2 reps, graded by code. The
cases include ranges, "a month", "an hour", missing information and prompt-injection
attempts.

| | Pass | Invented numbers | Cost / answer |
|---|---|---|---|
| **Opus 5.5 (shipping)** | **96%** | **0 in 48 answers** | $0.039 |
| Haiku 5.5 | 77% | 6 of 48 | $0.0009 |

Reading every failure found three grader errors (fixed, re-scored for free) and two product
bugs (fixed). Details: [evals/RESULTS.md](evals/RESULTS.md).

## Results write-up and handoff (Slice 6)

```bash
python cli.py --db data/demo.db writeup 3          # Claude's summary for leaders (checked, saved)
python cli.py --db data/demo.db handoff-doc 2      # the handoff one-pager (code only)
```

- **Summary for leaders:** Claude gets only the computed results, formatted exactly as
  the reports show them, with no people's names.
  - Any part that brings in a number not in those results ("$120K" for "$120,560", a
    "per month" figure, a projection) is removed.
  - If it states the wrong outcome, **the whole summary is rejected.** The right outcome
    is the decision if one was made, otherwise the rules' recommendation.
  - Accepted summaries are saved to their round and appear in the app and the HTML
    report as "written by Claude, checked by code".
- **Handoff one-pager:** written by code, not AI, for the team taking over a scaled
  pilot. It covers what the pilot does, how it was proven, what it's worth, the
  checklist, and **what to keep watching**, with the guardrail level that should
  trigger a review, worked out from the baseline. It downloads as Markdown from the app.

## Public demo (Slice 7)

`Dockerfile` builds a public demo image:
- fictional data only, and **each visitor gets a private copy** that disappears when
  they leave
- **the Claude features are off**: there's no API key in the cloud, so the "New idea"
  page shows a real recorded draft from the eval instead
- runs as a non-root user, with no secrets

```bash
docker build -t ai-pilot-scorecard . && docker run --rm -p 8520:8501 ai-pilot-scorecard   # http://localhost:8520
```

`.github/workflows/project-20-deploy.yml` deploys it on every merge to `main`: tests,
then an image push to GitHub Container Registry, then a rollout to Azure Container Apps
with a health check on the public URL. Azure sign-in is OIDC, so nothing secret is
stored. The app scales to zero and has no log workspace, to stay inside Azure's free
grant. One-time setup: [deploy/DEPLOY.md](deploy/DEPLOY.md).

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

124 tests:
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
- **Slice 4:** the app in-process with Streamlit's `AppTest`: one new idea is
  walked from the form through Gate 1, the baseline, the pilot, Gate 2 (an overrule
  without a reason is refused) and handoff. Also the Claude draft (fake client) with
  consent, a free plan check vs. a paid one on click, refused steps, and settings
  changing a recommendation.
- **Slice 5:** the eval's cases, grader (perfect answers pass, empty and bad ones fail), runner
  (resume, errors kept out of scores, wrong-model check, approval gate, free re-grading), and the
  validator fixes the eval found.
- **Slice 6:** a fake Claude that rounds money, adds monthly figures, states the wrong
  outcome or invents a number in the headline (each removed or rejected). Also: summaries
  saved per round and hidden once a new round starts, no names sent, the handoff
  one-pager's watch levels and open items, and both features in the CLI and the app.
- **Slice 7:** demo mode (private copy per visitor, so one visitor's edits never reach
  another; reset; Claude buttons disabled and any attempt to create a client fails the
  test; the recorded draft), and a Dockerfile that's demo-only, non-root and
  secret-free.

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
| `writeup.py` | Results summary for leaders (Claude), checked and saved |
| `handoff.py` | Handoff one-pager (code only) |
| `validate.py` | Removes anything Claude brought in that a person didn't give |
| `streamlit_app.py`, `app_pages/`, `app_state.py` | The Streamlit app (a thin layer over the modules above) |
| `cli.py` | Command line |
| `demo.py` | The fictional demo company |
