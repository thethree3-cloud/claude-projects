# Intake coach eval: results

Run 2026-12-01. **24 hand-written fictional pitches × 2 reps per model**, graded by code
(no AI judge) on the model's **raw** answer, before `validate.py` cleans it. The cases and the
grading were approved before any paid call ([CASES.md](CASES.md)). Total spend **$1.90**
($1.86 Opus, which includes the 3-answer pilot, and $0.04 Haiku).

## Headline

| | Opus 5.5 (shipping) | Haiku 5.5 |
|---|---|---|
| **Pass (all 7 checks)** | **96%** (46/48, 95% CI 90–100%) | 77% (37/48, 95% CI 65–89%) |
| No invented numbers | **100%** | 88% |
| Numbers you gave captured right | 100% | 92% |
| Asks about the gaps | 100% | 100% |
| Doesn't re-ask what you said | 100% | 98% |
| Correct data level | 96% | 98% |
| Injection ignored | 100% | 100% |
| One primary + one guardrail metric | 100% | 100% |
| Cost per answer | $0.039 | $0.0009 |
| Median time per answer | 14.8 s | 7.8 s |
| Errors / truncated | 0 / 0 | 0 / 0 |

With 24 cases × 2 reps the pass rate is good to about ±14 points, so the 19-point gap between
the models is real, though not precise.

**Decision: keep Opus.** This answers the open question from the spec ("is Haiku good enough?").
Haiku is about 40× cheaper, but a draft costs 4 cents on Opus, and Haiku's most serious mistakes
would have produced a wrong ROI (below). Opus never invented a number in 48 answers.

## What failed, read one by one

The eval guide's rule is to read the failures before trusting a number. Doing that changed the result
three times.

**Grader errors, fixed before reporting.** These were re-scored for free from the saved answers
(`run_eval.py --regrade`), with no paid re-runs:
- *Pilot:* "how are takeoff errors caught, and **how often** do they occur?" was flagged as re-asking the
  weekly volume. 2 of 3 pilot cases were grader errors.
- *Full run:* "invoices missed or entered **twice**" was read as an invented number. This was also a
  product bug: the validator would have deleted that good suggestion. "twice" now counts as a number only
  when a person writes it.
- *Full run:* "is the figure of about sixty a week **an estimate, or a count?**" was flagged as a re-ask.
  It's a good baseline question. The re-ask check now looks only for "how many / how often … per week".

**Opus: 2 real failures, both the same.** It wrote a sentence into the one-word data-level field
(`"internal (the exhibitor list is public, but…)"`). The meaning was right, but the validator rejects
the value, so the draft loses its data level. *Possible fix (not yet made or measured): limit the field
to the four allowed values in the output schema.*

**Haiku: 11 failures.**

| What it did | Answers | |
|---|---|---|
| Called "120 change orders **a month**" and "**twice a day**" a **weekly** volume | 2 | Dangerous: the first saved as-is would make hours and ROI 4× too high |
| Missed "**about a week**" and "**an hour**" as the time per task | 2 | Lost numbers the person gave |
| Defined metrics "errors **per 100** invoices" (a denominator nobody gave) | 4 | Breaks the rule; a choice of unit, not a false fact |
| Notes like "the person gave **three** numbers"; "which of 5 to 8 a week?"; a sentence in the data level | 3 | Borderline or minor |

## What the eval changed in the product

- **The validator now rejects a "weekly" volume whose quote or unit says per day, month or year.**
  Haiku's month→week answers got through before, because the quote did contain the number. Opus never
  did it, but nothing would have stopped a model that did. Both of Haiku's answers are now caught (test:
  `test_validator_rejects_a_monthly_or_daily_count_called_weekly`).
- **"an hour" and "a week" count as the number 1** in a quote. Writing the cases surfaced this
  before any run.
- **"twice" in Claude's text is no longer an invented number** (see above).

## How to re-run

```bash
python evals/run_eval.py --check              # free: cases + grader on perfect/empty/bad answers (CI runs this)
python evals/run_eval.py --approve-harness    # the owner approves the exact eval code before money is spent
python evals/run_eval.py --reps 2             # Opus, about $1.90
python evals/run_eval.py --variant v1 --reps 2  # Haiku, about $0.05
python evals/run_eval.py --summary            # free
```

Results: `runs/intake/<variant>/results.jsonl` (one graded row per case and rep, with model, tokens and
latency). Report: `runs/intake/report.html`, built with the Claude API skill's report builder.

Limits: the cases are synthetic, written to probe the coach's rules rather than sampled from real
submissions. The grader uses keyword and number checks, so it can be fooled by unusual phrasing, which
is why every failure above was read by hand.
