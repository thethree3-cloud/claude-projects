# Project 14: public demo of the lead-triage dashboard (spec)

**Status: live** at https://sales-prospecting-demo.thankfulsmoke-4fe5ce4e.westus3.azurecontainerapps.io
(2026-12-02, all four slices done). The deploy kit is done (PR #26, proven on Project 20).
**Slice 1 was built 2026-12-02:**
- the industrial-sensors fictional world
- `demo/demo_leads.csv` from the real pipeline: 25 leads, 7 High / 4 Medium / 10 Low /
  4 Unknown, $0.78 in total ([demo/BUILD.md](demo/BUILD.md))
- a `score_fit` bug fix
- the fictional-data guard (`test_demo_data.py`)

141 tests.

**Slice 2 was built 2026-12-02:** demo mode (`PROSPECTING_DEMO=1`) reads only `demo/`,
with a banner, the two fictional input PDFs to download (committed in `demo/`, the exact
files the build read, checked page by page against the lead sources), and no file picker.
`test_streamlit_app.py` adds 11 AppTest tests, including a decoy lead file in the data folder
that demo mode must not show. Checked in the running app over the agent API, except opening
a lead: the agent API can't select a table row, so the dialog is covered by AppTest only.
153 tests.

**Slice 3 was built 2026-12-02:**
- **A new look:** a locked dark theme in `.streamlit/config.toml`, in the fictional
  client's colors (Brightline gold, signal cyan, night navy). In demo mode the
  Brightline Sensor Co. logo (`demo/brand/`, marked fictional) sits on top. KPI cards
  per band in the band's color, band and confidence shown as colored badges, score
  bars, and a bar chart colored by band.
- **The container:** `Dockerfile`, `.dockerignore`, `requirements-dashboard.txt`
  (Streamlit 1.67.0 only).
  - The `.dockerignore` is an allowlist. The image holds 8 files: the app, its theme,
    the requirements, the three demo files and the two logo files. No pipeline code, no HubSpot client, no
    `data/`.
  - The app runs as a non-root user that can't write to `/app`.
  - Image gate passed. Run locally, it reached ready over the agent API with a clean log.
  - **801 MB,** not the "far smaller" this plan expected. Streamlit's own dependencies
    (pandas, pyarrow, numpy) are most of it.
- **`requirements-ci.txt`** for the deploy workflow's test job. All 154 tests pass in a
  fresh venv built from it, on a copy holding only the files git tracks (no `data/`).

**Slice 4 went live 2026-12-02:**
- `.github/workflows/project-14-deploy.yml`, a 15-line caller for the kit (PR #30).
- The first run did what the kit's README says: tests (154) and the image gate passed
  in CI and the image was pushed, then the deploy step failed because the Azure app
  didn't exist yet.
- After the package was made public, `deploy/new_container_app.sh sales-prospecting-demo
  sales-prospecting-demo` created the app: scale 0–1, 0.5 CPU. Health `ok`, page 200, and
  the agent API is off in the live app (403).
- Then the workflow was run by hand (run 46834615053): **green end to end** (test, image
  with "Image gate passed", deploy, healthy). Azure runs the image built from `main`
  (d6cd4c4).

## One line

Put Project 14's lead-triage dashboard online as a public demo, so a hiring manager can
click through scored, routed, source-backed leads instead of reading about them. This is
the job the original "Project 15" plan was for: it closes the cloud gap on the flagship
with the strongest business story.

## What the dashboard is (as built)

`streamlit_app.py` (226 lines) is **read-only**. It loads a lead CSV from `data/` and
shows:
- totals by fit band (High / Medium / Low / Unknown)
- a filterable leaderboard
- a per-lead dialog with the fit reason, location, salesperson, territory and the
  **source** of the score: a specific PDF page, or a web search, flagged as weaker

**It makes no Claude or HubSpot calls.** The pipeline (`run_full_exhibitor_list.py`)
writes the CSV. The dashboard only reads it. So a public demo needs **no API key and
nothing switched off**, unlike Project 20.

## The one real problem: the data

- `data/` is gitignored, and the dashboard **prefers `full_real_exhibitor_run.csv`, a
  run on a real trade show's exhibitor list.** Real company names and scraped
  descriptions must never go into a public image.
- The project already has a fictional set (`generate_sample_data.py`): an invented expo,
  **10 invented exhibitors** (6 with profile pages), a fictional client profile ("Fictional
  Rugged Cases Co.") and 3 fictional sales reps. That's enough to prove the pipeline, but
  a 10-row leaderboard looks thin.

So the demo needs **a committed, fictional demo lead file**, produced by the **real
pipeline**, so the demo shows real output (PDF-page grounding, web-search flags, the
Unknown band) and not hand-made rows. See decision 1.

## A new fictional industry (decided 2026-12-01)

The fictional client today sells rugged protective cases. That's invented, but it's close to
real work Alan has done, and someone who knows that could connect the two. **The fictional
world moves to industrial sensors, across the whole project, not only the demo.** A demo-only
set would leave the old sample in the public code next to it.

- **Client:** *Brightline Sensor Co.* (fictional). It sells wireless vibration and temperature
  sensors with monitoring software, for predictive maintenance.
- **Fit tiers:**
  - strong: discrete manufacturing plants, water and wastewater utilities, food and
    beverage processing
  - medium: power generation, mining, pulp and paper
  - weak: retail, software, finance
- **Fit signals** (public industry vocabulary, no company's real customer-profile wording):
  predictive maintenance, condition monitoring, vibration analysis, unplanned downtime,
  SCADA, CMMS, OEE, ISO 55000, rotating equipment.
- **Trade show:** *Fictional Plant Automation & Reliability Expo 2026*, about 25 invented
  exhibitors spread across the tiers, most with a profile page. A few have no profile, so
  the web-search path and the Unknown band still appear.
- **Reps:** three or four invented names on `.example` emails, with US regions plus
  International.

**What changes:** `generate_sample_data.py` (all fictional constants), the fictional PDFs
it writes, and the tests that check specific names, terms or scores. The scoring and
routing code doesn't change; it reads whatever profile it's given. That shows the
config-driven design works.

## Plan

**Demo mode** (`PROSPECTING_DEMO=1`, set in the image):
- The dashboard reads **only** `demo/` (committed fictional files), never `data/`. If
  demo mode were somehow off in the container, `data/` doesn't exist there anyway (the
  image gate checks that).
- A banner: "Fictional trade show and fictional client. HubSpot and Claude aren't
  connected in this demo; this is the output of the real pipeline." It links to the
  README.
- The file picker only lists demo files. Read-only, so visitors can't change anything.
- Optional: a download button for the fictional exhibitor PDF, so visitors can see the
  input next to the output.

**Container:**
- `requirements-dashboard.txt` with only `streamlit` (which brings pandas) and `pyyaml` if
  needed. No anthropic, hubspot, flask or pymupdf, so the image should be far smaller than
  Project 20's 834 MB.
- Follows the kit's image rules: non-root, health check, file watching off, no `.env`,
  no `data/`.
- Streamlit pinned to **1.67.0**, the version the venv runs and the tests use. The root
  `requirements.txt` still pins 1.60.0 for other projects.

**Deploy** through the kit: a ~15-line `.github/workflows/project-14-deploy.yml` caller,
plus one run of `deploy/new_container_app.sh sales-prospecting-demo ...`.

## Tests

- **AppTest, demo mode:** the page loads with no exception and the banner shows. The
  leaderboard shows the demo leads. Opening a lead shows its source. Nothing under
  `data/` is read (point `DATA_DIR` at an empty temp folder and assert the demo still
  works).
- **A fictional-data guard:** every company in the demo CSV is in
  `generate_sample_data.EXHIBITORS`, every salesperson in `TERRITORY_ROUTING_ROWS`, and
  every email uses a reserved example domain. A real name can't slip in.
- **The image gate** in CI (the kit), plus the existing 130+ tests.

## Slices

0. **Deploy kit** (deploy/SPEC.md), proven by migrating Project 20. Done first.
1. **New fictional world and demo data:** rewrite the sample set for industrial sensors
   (above) and update the tests that depend on it. Pilot the real pipeline on 3
   exhibitors to measure the cost, then run it once on all of them. Commit
   `demo/demo_leads.csv`, the fictional exhibitor PDF, and a short note on how it was made
   and what it cost. Add the fictional-data guard test.
2. **Demo mode** in `streamlit_app.py`, with AppTest tests.
3. **Container:** `Dockerfile`, `.dockerignore`, `requirements-dashboard.txt`; build and
   check it locally over the agent API.
4. **Go live:** caller workflow, `new_container_app.sh`, make the GHCR package public,
   health check, live link in both READMEs, and a resume line if wanted.

## Out of scope

- The HubSpot webhook server (`webhook_server.py`) as a public API: it needs a HubSpot
  account and signing secret, and it writes to a CRM.
- Running the pipeline from the browser (it would make paid calls).
- Anything built for an employer: employer tools and data stay off personal Azure.

## Decisions (settled 2026-12-01)

1. **Demo data:** expand to about 25 fictional exhibitors in the new industry and run the
   real pipeline once (pilot on 3 first to measure the cost; expected under $1).
2. **App name:** `sales-prospecting-demo`.
3. **The fictional exhibitor PDF is downloadable** in the demo, so visitors see the input
   next to the output.
4. **Fictional industry:** industrial sensors (Brightline Sensor Co.), replacing rugged
   cases across the whole project.
