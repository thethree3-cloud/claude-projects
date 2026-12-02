# Project 20 — AI Pilot Scorecard (spec)

**Status:** Slices 1–2 built 2026-11-30. Slice 1 (core, no AI): SQLite schema, enforced
lifecycle, math, decision rules, CLI with CSV import, fictional demo, CI (PR #17).
Slice 2: `report.py` HTML pilot report + portfolio page, `cli.py report` (PR #18).
Slice 3: `coach.py` intake coach + plan check, `validate.py`, `cli.py coach` / `check`, live-checked (PR #19).
Slice 4: Streamlit app (`streamlit_app.py`, `app_pages/`, `app_state.py`) (PR #20).
Slice 5: intake coach eval, `evals/` ([RESULTS.md](evals/RESULTS.md)) (PR #21).
Slice 6: `writeup.py` results summary (Claude) + `handoff.py` one-pager (code), `cli.py writeup` /
`handoff-doc`, app and report (PR #22).
Slice 7: public demo image + deploy pipeline (`Dockerfile`, `deploy/`, `project-20-deploy.yml`). 124 tests.
**Live since 2026-12-01** on Azure Container Apps, deployed by GitHub Actions with OIDC.
- The first automatic deploy failed at sign-in (AADSTS700213). GitHub presented its id-based
  subject (`repo:owner@<id>/repo@<id>:ref:refs/heads/main`), and the setup script had registered
  only the name-based one. `azure_setup.sh` now registers both, each limited to this repo's
  `main` branch.

- **Slice 7 notes.** Decided with Alan:
  - Claude is **off** in the public demo, with no key in the cloud.
  - **Each visitor gets a private demo copy**: a temporary SQLite file per session.
  - The image lives on **GitHub Container Registry**.
  - Azure Container Apps, scale to zero, no log workspace.
  - Azure sign-in is OIDC, scoped to this repo's `main` and Contributor on one resource
    group.

  The container checked out locally: healthy, all pages load in about 1–1.5 s, the
  Claude buttons are disabled, no API key, no `data/`. Headless-Edge screenshots of
  Streamlit were unreliable (blank on some first loads, in and out of Docker), so the
  container was checked over the agent API instead. The Azure CLI is installed without
  sudo in `/home/t9/azcli`.

- **Slice 6 notes.**
  - The write-up validator removes any part with a number not in the computed results.
    It rejects the whole write-up if the stated outcome isn't the real one (the decision,
    else the recommendation). A misreported decision is worse than no summary.
  - Write-ups are saved per round and status, so round 1's disappears once round 2
    starts. The handoff one-pager is code only, because it's the document the new owner
    relies on.
  - First live write-ups (2026-12-01, 3 demo pilots, about $0.05): all accepted, nothing
    removed, the outcome right every time. One wording slip: "roll out to more foremen
    as the handoff proceeds" for a pilot that was already handed off. Worth a write-up
    eval later.

- **Slice 5 results.** 24 hand-written cases × 2 reps, code-graded on the raw answer:
  - **Opus 5.5 passes 96%** (46/48) with **0 invented numbers**.
  - Haiku 5.5 passes 77%.
  - **Decision 4 settled: keep Opus.** Haiku is 40× cheaper, but it turned "120 a month" into a
    weekly 120.
  - Reading every failure found 3 grader errors and 2 product bugs, all fixed:
    - "twice" in Claude's text was treated as a number.
    - A monthly or daily count called weekly got past the validator.
  - Spend $1.90.

- **Slice 4 notes.** The app is a thin layer: every button calls a `lifecycle.py`
  step, every number comes from `scorecard.build()`, and every Claude answer goes
  through `validate.py`. The pilot page shows only the step the stage allows. Found
  while building:
  - Keying both pages' pilot pickers `pilot_id` lost the choice on a page switch,
    because Streamlit drops a widget's state when its page isn't shown. The choice
    now lives in plain session state, and each page's picker is synced to it.
  - AppTest doesn't follow an in-script `st.switch_page` on later reruns. The real
    app does: checked over the agent API, where it stayed on the opened pilot. The
    test follows the switch explicitly.
  - A settings test that proved nothing (its pilot had too few samples) was
    rewritten so the target change flips a real recommendation.
  - Streamlit is pinned at 1.67.0 in this project's `requirements.txt`; the root
    file pins 1.60.0 for other projects.
  - Checked in the running app over the agent API: no console warnings. Screenshots
    are of the fictional demo, taken with headless Edge.

- **Slice 3 notes.** Claude's only jobs are drafting and reviewing. Code runs the checks
  with a certain answer first (`code_checks`), asks about every required gap Claude
  skipped, and removes any number a person didn't give. Numbers are compared as values,
  with number words included. "one" and "half" are left out because they're ordinary
  words; digits are still caught. "Gate 1/2" are labels, not quantities: a test caught a
  correct "Ready for Gate 1" summary being removed. Stated numbers must quote the
  person's words. `--save` keeps only "from you" fields; suggestions need
  `--accept-suggestions`. The plan-check record leaves out people's names. Requests
  and answers are logged to `data/llm_input/`, failures included.
- **First live calls (2026-11-30, about $0.07 total).**
  - Intake: 18 s, 2,452 in / 1,569 out tokens. All three stated numbers were quoted
    correctly, nothing was removed, and the save was refused because the title was
    only a suggestion (as designed).
  - Plan check on the demo submittal pilot: 13 s, 1,225 in / 982 out tokens.
  - They exposed three problems, all fixed:
    - "near zero" counted as the number 0, which removed the review's best point.
      "zero" is now an ordinary word like "one".
    - The record had no sample counts, so Claude wrongly said a running pilot had no
      baseline. The record now includes them.
    - Long how-to-measure text was cut mid-word. It's now trimmed at a word boundary.
  - Re-validating the saved live answers with the fixes (free): 6 of 6 review points
    kept, 0 removed. 73 tests.

- **Slice 2 notes.** Same safety model as Project 19's report: every value escaped,
  a CSP with a per-page nonce, **no scripts at all**, and nothing from the network.
  The before/pilot bars are SVG with width attributes, because the CSP blocks inline
  `style="width:…"` (caught before shipping). The recommendation box only appears
  once a round has pilot numbers. The checklist only appears for scaled pilots, and
  the by-round table only after a change round. The tests' safety check was itself
  tested: it catches an inline style, a script, an outside link and an unclosed tag.
  Screenshots in `docs/` are of the fictional demo.

- **Slice 1 notes.** One rule was settled while building: being below target, like
  breaking a guardrail, means **change** on round 1 and **stop** once a change round
  has already run. The draft rules section called it both "stop" and "change".
  Thresholds are compared with a 1e-9 tolerance: a test caught a guardrail that got
  worse by exactly the 10% limit being flagged, because 1.1 − 1 = 0.10000000000000009.
  Baseline numbers are only accepted between Gate 1 approval and locking the
  baseline. Pilot numbers are kept per round, so a change round starts empty. The
  demo estimating pilot counts the estimator's review time (31.5 → 6.4 hours at 2
  estimates a week). The first draft (2 hours at 6 a week) gave a believable-looking
  but unrealistic 10,000% ROI.

## One line

Take an AI idea from "someone has an idea" to a **scale, change, or stop** decision
backed by real numbers: intake → go/no-go → baseline → pilot → results → decision →
handoff. **Claude helps people write and sharpen ideas. Code does every calculation
and applies every decision rule.** Claude never supplies a number.

## Why this project

AI enablement roles (Big-D Senior AI Enablement Specialist, WGU Agentic Workflow
Engineer, FranklinCovey AI Enablement) all ask for the same loop: find use cases with
the people who do the work, run pilots with a baseline set *before* they start, measure
honestly, then scale or kill. Every other project in this repo shows building agents.
This one shows **running an AI program**, which is the part hiring managers for
enablement roles are really screening for.

| What the job postings ask for | Where it lives in this tool |
|---|---|
| Help employees turn ideas into submissions with cost, ROI, and business impact | Intake coach (Claude) + intake form |
| Move ideas through a go/no-go gate | Gate 1 (approve / reject / needs info), logged with a reason |
| Set baseline metrics before the pilot starts | Pilot can't start until a baseline is recorded |
| Track results objectively; recommend scaling or stopping | Decision rules in code, thresholds shown on the report |
| Hand off what works, with training materials and documentation | Handoff checklist (owner, user guide, security brief, training) |
| Share wins and lessons learned | Portfolio summary + plain-English results write-up |

## Users

Single user first: the enablement lead, entering ideas on behalf of the teams they work
with. Submitter and approver are fields, not logins. (Roles and sign-in can come with
the Azure deploy; see Slice 7.)

## Pilot lifecycle

```
Idea → Submitted → Gate 1 ─┬─ Rejected (reason required)
                           ├─ Needs info → Submitted
                           └─ Approved → Baseline set → Pilot running → Results in
                                                                           │
                                         Gate 2 (rules recommend, a person decides)
                                           ├─ Scale → Handoff → Handed off
                                           ├─ Change → Pilot running (new round)
                                           └─ Stop (lessons learned required)
```

A state machine in code enforces the order: no pilot without a baseline, no Gate 2
without results, no "Handed off" until the handoff checklist is complete. Every move
is written to an event log (who, when, from, to, reason).

## Data (SQLite)

- **pilots:** title, team/function, submitter, problem, current process, proposed AI
  approach, tool (Copilot, Claude, Power Automate, other), data sensitivity, status.
- **metrics:** each pilot gets one **primary metric** (usually minutes per task) and at
  least one **guardrail metric** (error rate, rework, human corrections). Unit and
  "higher is better / lower is better" are stored.
- **measurements:** metric, phase (baseline / pilot), value, date, source, note.
- **volume:** how often the task happens (per week), entered by a person.
- **costs:** licenses, API spend, build hours, training hours.
- **decisions:** gate, recommendation, actual decision, decided by, reason.
- **handoff:** owner, user guide, security brief, training done, support contact.
- **events:** the audit log.

## The math (code only, fully tested)

- Time saved per task = baseline mean − pilot mean (shown with both sample sizes).
- Hours saved per year = time saved × volume per week × working weeks.
- Value = hours saved × loaded hourly rate (a setting a person enters; never guessed).
- ROI = (value − cost) / cost. Payback = cost / monthly value.
- Change on the guardrail metric, in its own unit.

## Decision rules (code, thresholds are settings shown on every report)

- **Not enough data:** fewer than the minimum samples in either phase (default 5).
  No recommendation, just "measure more".
- **Stop:** the primary metric didn't improve at all; **or** it's below target, or
  a guardrail broke, and a change round already ran.
- **Change:** on round 1, the primary metric improved but is below target, or a
  guardrail got worse past its limit.
- **Scale:** primary metric beat the target and the guardrail held.

The rule that fired is always shown in plain words ("Scale: time per estimate dropped
from 4.1 days to 6 min across 8 samples; error rate held at 2%"). The person at Gate 2
can overrule it, with a reason. Overrules are counted on the portfolio summary.

## Where Claude helps (and where it doesn't)

1. **Intake coach.** A person describes the problem in their own words. Claude drafts the
   structured submission and asks follow-up questions for anything missing. Every field
   is tagged **"from you"** or **"Claude's suggestion, please confirm"**. Claude may
   suggest *how* to measure something, but **never a number**: frequency, minutes, and
   costs must come from a person.
2. **Plan check.** Before Gate 1, Claude points out weak spots: no guardrail metric, a
   metric that can't be measured before the pilot, sensitive data heading into a tool
   that shouldn't see it.
3. **Results write-up.** A plain-English summary for leaders, written from the computed
   results only.

**Validator (`validate.py`), same idea as Projects 18 and 19:** every number in
Claude's output must appear in the person's input or the computed results, or it's
removed. Required fields must be present. Claude's text never changes a status or a
decision. Submission text is treated as data (prompt-injection test cases in the evals).

## Outputs

- **One-page pilot report** (self-contained HTML, prints cleanly) for Gate 1 and Gate 2
  meetings: problem, metrics, baseline vs. pilot, ROI, rule that fired, decision.
- **Portfolio summary:** every pilot by stage, total hours saved by scaled pilots,
  stops and lessons learned, overrule count.
- **Handoff package:** the checklist plus a generated README-style one-pager for the
  team taking it over.

## Demo data

A fictional company with 6–8 made-up pilots across estimating, preconstruction, safety,
quality, and HR. One of each outcome: a clear Scale, a Change that later scales, a Stop,
a "not enough data", and a rejected idea. An estimating pilot modeled on the shape of
real work (multi-day estimate → minutes), with all names and numbers fictional. No
employer data in the public repo.

## Evals (evals/RESULTS.md)

- **Math and rules:** unit tests, plus a fixture of pilots with hand-worked expected
  outcomes. Target: 100%.
- **Intake coach:** 20+ fictional pitches written by hand before any paid run, from tidy
  to rambling, some missing key facts and some with injection attempts. Graded by code:
  required fields captured, **invented numbers = 0**, follow-up question asked when a
  number is missing, injection ignored.
- **Results write-up:** every number matches the computed results; the outcome matches
  the rule that fired.
- Cost per call and per full run recorded, as in Project 19.

## Slices

1. **Core, no AI.** Schema, state machine, math, decision rules, CLI to add a pilot and
   measurements (plus CSV import of measurements), demo data, tests.
2. **Reports.** One-page pilot report and portfolio summary (HTML).
3. **Intake coach + plan check + validator.** Claude with structured output, saved
   request/response logs, dry-run mode, mocked tests.
4. **Streamlit app.** Intake form, pipeline board, pilot page, measurement entry,
   Gate 1 / Gate 2 screens, handoff checklist.
5. **Evals.** Scenarios approved first, then the paid run, then RESULTS.md.
6. **Results write-up + handoff package.**
7. **Deploy (the Project 15 treatment).** Docker, Azure Container Apps, CI/CD from
   GitHub Actions, demo data only. Public link for the README.

## Out of scope

Real company data; automatic usage tracking from Copilot or Claude logs; Jira,
SharePoint, or Teams integrations; multi-tenant accounts. Any of these can be a later
slice once the core loop is solid.

## Decisions (settled 2026-11-30)

1. **Number and name:** Project 20, "AI Pilot Scorecard".
2. **Users:** single user first. Submitter and approver are fields, not logins. Roles
   and sign-in come with the Azure deploy (Slice 7).
3. **Hourly rate:** one loaded hourly rate for everyone, entered as a setting.
4. **Model:** `claude-opus-5-5` by default, with a one-line switch to `claude-haiku-5-5`.
   The intake eval measures whether Haiku is good enough.
5. **Starting thresholds (all adjustable settings):** at least 5 samples per phase, a 30%
   improvement target on the primary metric, and the guardrail may not get worse by
   more than 10%.
