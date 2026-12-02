# How `demo_leads.csv` was made

The public demo's lead file is the output of the **real pipeline**
(`pipeline.evaluate_lead`, run by `build_demo_leads.py`) on **fictional** data from
`generate_sample_data.py`:
- the client: Brightline Sensor Co., an industrial-sensor maker
- the trade show: the Fictional Plant Automation & Reliability Expo 2026
- 25 invented exhibitors and 4 invented reps on `.example` emails

The demo app only reads this file. It makes no Claude or HubSpot calls.

**Result:** 25 leads: 7 High, 4 Medium, 10 Low, 4 Unknown.
- 21 are scored from a page of the fictional exhibitor-profile PDF, and each lead's
  `source` names that page.
- 4 have no profile page, so they went through the web-search path. Their names are
  invented words, so the search found nothing. They're Unknown with no location: an
  honest "not enough information", not a guess.

## Runs (2026-12-02, `claude-haiku-4-5-20251001`)

| Run | What | Calls | Tokens in / out | Web searches | Cost |
|---|---|---|---|---|---|
| Pilot | 3 exhibitors, one of each kind | 11 | 36,725 / 1,332 | 4 | $0.083 |
| Full | all 25 | 89 | 289,262 / 9,080 | 32 | $0.655 |
| Merge | the 21 profiled exhibitors, after two fixes | 63 | 32,846 / 2,488 | 0 | $0.045 |
| | | | | **Total** | **$0.783** |

## What the runs found, and what changed

- **A real bug in `score_fit.py`, found by the pilot.** On the web-search path, Claude
  returned "not enough information" together with signal matches. The targeted search
  query lists every signal term, so the terms came back in the search text. The lead read
  "Unknown" with a score of 70. Now "not enough information" drops any matches (score 0).
  There's a regression test for it: `test_insufficient_information_drops_any_matches`.
- **Three invented names weren't invented enough.** The full run's web search found
  real-world matches for three index-only names and routed them by a real place. Those
  three became profiled companies with ordinary fictional names (Silver Creek Bottling
  Company, Hilltop Hydraulics Supply, Oakridge Facility Services), so they're never
  web-searched.
- **The first spread was too Low-heavy** (1 High, 5 Medium, 12 Low, 7 Unknown), because
  each industry's own signals add up to little. The descriptions of the fictional strong
  prospects now mention more of the signals.
- **All 21 profiled exhibitors were re-run** (`--merge`), not only the changed ones.
  Longer descriptions move companies to different pages of the profile PDF, so the
  sources had to be refreshed too.

To rebuild from scratch (about $0.70): `python build_demo_leads.py`. It runs by hand only,
never in CI.
