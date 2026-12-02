# Sales Prospecting Agent — Slices 1–11: Agent 1 + Agent 2 (Live HubSpot CRM + Deals + Webhook + Contacts/Notes) + real-PDF grounding

**[Live demo ↗](https://sales-prospecting-demo.thankfulsmoke-4fe5ce4e.westus3.azurecontainerapps.io)**: the lead-triage dashboard on a fictional trade show and a
fictional client (Brightline Sensor Co.), read-only. The 25 leads are the saved output of
one real pipeline run ([demo/BUILD.md](demo/BUILD.md)); HubSpot and Claude aren't
connected in the demo. Every merge to `main` that touches this project runs the tests and
redeploys it on Azure Container Apps ([DEPLOY_SPEC.md](DEPLOY_SPEC.md)). The first visit
after a quiet spell takes a few seconds while the app wakes up.

**Status: all eleven slices to date are done.** Search/extraction, fit
scoring, salesperson routing (Agent 1), and CRM integration (Agent 2) are
all built. **Agent 2's primary path is a live HubSpot API integration,
not the CSV export** — that reverses the original Slice 4 decision; see
"Slice 5" below for why. **Slice 6 adds grounding straight from a real
trade-show program PDF**, Slice 7 adds a geo-radius search mode, **Slice 8
adds HubSpot Deals + Associations and a live (not static-file)
existing-customer lookup**, **Slice 9 makes the agent event-driven** — it
reacts to a real HubSpot webhook instead of only running from a driver
script — **Slice 10 adds Contacts and an Engagement Note on every
lead**, and **Slice 11 converts the existing-customer lookup's N+1
API-call loops to HubSpot's Batch APIs** (the same conversion attempted
for Company/Deal upsert hit a real HubSpot constraint and was reverted —
see Slice 11 below) — see below. See "Known limitations" before
assuming any of this is bulletproof — live tests surfaced real,
not-yet-fixed accuracy
gaps (entity-name collisions, a domain-vs-name dedup weakness),
documented below rather than hidden.

Genericized, open-source rebuild of a sales-prospecting/lead-routing agent
design originally built in Copilot Studio. The sample client is a fictional
industrial-sensor maker, **Brightline Sensor Co.**, which sells vibration and
temperature sensors for predictive maintenance to manufacturing, food
processing, water, mining, power and paper plants. The agent's core value: triage a large trade-show exhibitor list down to
strong-fit companies so salespeople spend limited floor time on the booths
worth visiting, instead of walking the whole show cold. All company names and
sample data here are **fictional** — generated for testing, never real
employer or customer data (same approach as Project 04).

## Why this exists

Real salespeople were trained on the original tool and asked for a release
date — genuine demand, not a hypothetical. It never shipped because
executives wouldn't approve the Copilot Studio token/licensing budget for the
sales team to use it, not because the tool didn't work. This project rebuilds
the same concept from scratch as open-source Python, unblocked by that
licensing constraint.

## What this slice does

Two input modes feed the same underlying search call:

1. **Trade-show exhibitor list** — `extract_exhibitors.py` pulls company
   names out of a numbered exhibitor-list PDF (`generate_sample_data.py`
   writes a fictional one to test against).
2. **Geo-radius search** — a plain natural-language query like
   `"manufacturing businesses within 10 miles of Dallas, TX"`, no PDF
   required.

Both modes call the same `web_search_agent.search(query)` — it's one
function, not two, since a geo-radius query and a company-name lookup are
just different query text into the same Anthropic web-search tool call.

```bash
python generate_sample_data.py
python -c "from extract_exhibitors import extract_company_names; print(extract_company_names('data/sample_expo_exhibitors.pdf'))"
python -c "from web_search_agent import search; print(search('manufacturing businesses within 10 miles of Dallas, TX'))"
```

### Model and tool version

Uses `claude-haiku-4-5-20251001` (same cost-conscious choice as Projects
01/04/11) with the **basic** `web_search_20250305` tool. Haiku 4.5 isn't in
the model family that supports the newer dynamic-filtering
`web_search_20260209` variant (that needs Opus 4.8/4.7/4.6, Sonnet 5, or
Sonnet 4.6) — using the basic tool avoids a silent capability mismatch.

Server-side web search runs its own internal search loop before returning;
if it hits the internal round limit it comes back with `stop_reason:
"pause_turn"` instead of a final answer. `web_search_agent.search()` handles
this by re-sending the same question plus the paused assistant turn (capped
at `MAX_TOOL_ROUNDS` retries) — it does not append a new "continue" message,
since the trailing tool-use block is what signals the API to resume.

**Important finding from the live smoke test:** with default `tool_choice`
(auto), Haiku 4.5 answered "I don't have a tool to search for that" and
never called `web_search` at all — even with an explicit system-prompt
instruction telling it to always search. Forcing the tool
(`tool_choice={"type": "tool", "name": "web_search"}`) fixed it immediately
and returned real, cited results. `web_search_agent.py` forces the tool for
this reason — it's not a style choice, it's what makes this project's
grounding requirement (every claim traces to an actual search) actually
true rather than just requested in a prompt.

## Slice 2: fit scoring

`client_profile.py` + `score_fit.py` add the piece that turns raw research
text into an auditable fit decision. Any business supplies its own ICP as a
YAML file (`client_profile.yaml` — a fictional example is generated by
`generate_sample_data.py`), structured as industries, each with weighted
signal terms (e.g. `predictive maintenance: 25`, `rotating equipment: 15`).

**The score arithmetic happens in Python, not inside the LLM call.**
`score_fit()` asks Claude to do exactly one constrained thing — given the
research text already gathered by `web_search_agent.search()`, which signal
terms actually have evidence *in that text*, with a supporting quote
(enforced via `output_config.format` JSON-schema output, `matches[].term`
constrained to an `enum` of the profile's real terms). Claude has no tools
in this call and cannot search further, so it cannot invent evidence beyond
what's already in the text. Python then deterministically sums the matched
terms' weights (capped at 100) and derives the band — `compute_score` and
`compute_band` are both pure functions, unit-tested with zero mocking.

Bands: **High** (≥70), **Medium** (40–69), **Low** (<40) — all three mean
"fit was judged," they just disagree on the answer. **Unknown** is a
separate case entirely: Claude judged the research text didn't have enough
real company information to evaluate fit at all, regardless of what score a
literal zero-signals-matched result would otherwise imply. This is the
distinction the project's original design called for (Weak/Low ≠ Unknown).

```bash
python -c "from score_fit import evaluate_company; import json; print(json.dumps(evaluate_company('Polytronix Inc, a manufacturer of rugged displays', 'data/sample_client_profile.yaml'), indent=2))"
```

## Slice 3: salesperson/territory routing

`territory_routing.py` + `route_salesperson.py` add the last piece of Agent
1: matching each lead to a salesperson via `territory_routing.csv` (a
fictional example is generated alongside the exhibitor list and client
profile). Same architectural split as Slice 2, applied consistently on
purpose:

- **`route_salesperson.extract_location()`** — one Claude call, no tools,
  reading the *same* research text `score_fit` already used (no second
  search). JSON-schema-constrained output for state/country, with an
  explicit instruction not to infer location from industry or general
  knowledge — only what the text actually states.
- **`territory_routing.route_salesperson()`** — pure Python, no LLM call.
  Matches the extracted state/country against `territory_routing.csv`'s
  rows. Non-domestic companies route to the row with the `INTERNATIONAL`
  coverage sentinel, if one exists. Any case with no covering row —
  unmatched state, non-domestic with no international row, or no location
  determined at all — returns `"Needs Review"` rather than guessing.
  **Never assigns a salesperson not literally present in the CSV** (tested
  directly in `test_territory_routing.py`).
- **`pipeline.evaluate_lead(query, client_profile_path,
  territory_routing_path)`** — the full Agent 1 pipeline so far: one
  search, feeding both fit scoring and location extraction, then routing.
  This is the fullest single-lead output built to date; Agent 2 (CRM
  export) is still a separate piece.

```bash
python -c "from pipeline import evaluate_lead; import json; print(json.dumps(evaluate_lead('Polytronix Inc, a manufacturer of rugged displays based in Richardson, Texas', 'data/sample_client_profile.yaml', 'data/sample_territory_routing.csv'), indent=2))"
```

## Slice 4: Agent 2, CSV export (now the fallback/reference path)

`existing_customers.py` + `crm_export.py` were built as Agent 2 — a
separate, smaller step that formats already-evaluated leads (from
`pipeline.evaluate_lead`) into a CSV a CRM's import feature could consume,
and flags matches against an existing-customers list. **Agent 2 makes zero
LLM calls** — it's pure formatting and lookup, matching what was already
established: Agent 2 is a formatter/dedup step, not a reasoning agent.

**This code is still here and still works, but Slice 5 (below) replaced
it as the primary path** — Alan asked for a live CRM API integration
instead. `crm_export.build_crm_row()` remains the single source of truth
for lead → flat-field-value logic; the HubSpot integration reuses it
directly rather than recomputing the same decisions twice (see Slice 5).

**The CSV/field layout is invented, not copied from anywhere.** No real
CRM import format was available to reference for the original internal
workflow, so `CSV_FIELDNAMES` in `crm_export.py` is a generic layout
loosely following common CRM lead-import conventions (company, fit rating,
lead source/status, owner), adapted to what this pipeline actually gathers.
`Lead Status` only ever auto-assigns `"New"` or `"Needs Review"` on
generation — the other states from the original Lead Status design
(`Contacted`, `Qualified`, `Follow Up Later`, `Not A Fit`) are things a
human sets later, not something this step invents.

Dedup against `existing_customers.py` is a case-insensitive **exact** name
match only — deliberately no fuzzy matching, since a fuzzy match risks
flagging a similarly-named but different company as an existing customer,
a worse mistake than under-flagging.

`load_existing_customers()` accepts either a CSV (`company_name` header,
exact) or an `.xlsx`/`.xlsm` workbook (first sheet, header matched
case/whitespace-insensitively since a hand-authored real customer list
won't have this project's own tidy CSV header) — pass whichever file you
already have.

```bash
python -c "
from pipeline import evaluate_lead
from crm_export import export_leads_to_csv
from existing_customers import load_existing_customers

companies = ['Keystone Precision Machining', 'Clearwater Treatment Systems', 'Copperline Retail Displays']
leads = [evaluate_lead(name, 'data/sample_client_profile.yaml', 'data/sample_territory_routing.csv') for name in companies]
existing = load_existing_customers('data/sample_existing_customers.csv')
export_leads_to_csv(leads, existing, 'data/demo_leads.csv')
"
```

## Slice 5: live HubSpot CRM integration (now the primary path)

**This reverses the Slice 4 decision.** The original internal workflow never
called a CRM API — that's why Agent 2 was originally CSV-only — but Alan
asked for a real live integration afterward. There's no real internal CRM
to match anyway, so **HubSpot** was a free choice: it has a free developer
account, a well-documented REST API, and an official Python SDK. Same
"free developer sandbox instead of real employer infrastructure" pattern
already used for Projects 07/08 (MS365 Developer Program, ServiceNow
Developer instance).

`hubspot_crm.py` is the new primary path:

- **Object model: HubSpot Companies, not Contacts** — every lead here is
  company-level; no individual contact name is ever gathered anywhere in
  this pipeline.
- **Idempotent upsert, not blind create.** `find_existing_company_id()`
  searches by the `name` property before creating, so re-running the
  pipeline against the same company updates the existing record instead of
  piling up duplicates. **Known limitation, stated plainly:** HubSpot's own
  canonical dedup key for Companies is `domain`, not `name` — this
  pipeline has never extracted a company website/domain (a Slice 1
  limitation), so name-based matching is a real, weaker substitute for
  proper HubSpot-native dedup, not a claim that this fully replicates it.
- **Custom properties, created once via `ensure_custom_properties()`**, not
  on every run — HubSpot's default Company object has `name`/`state`/
  `country` built in; the other ~9 fields (fit score, band, salesperson,
  territory, lead status, etc.) need custom property definitions created
  via the Properties API first.
- **Reuses `crm_export.build_crm_row()`** for all field-value decisions
  (Not-Found fallbacks, Lead Status logic, Review Notes) —
  `build_hubspot_properties()` only translates the human-readable column
  names into HubSpot's required snake_case internal property names
  (`HUBSPOT_PROPERTY_NAME_MAP`, asserted at import time to cover every
  `crm_export.CSV_FIELDNAMES` entry). One formatting decision lives in one
  place, not two.
- **Per-company error handling.** `upsert_company()` catches the SDK's
  `ApiException` per company rather than letting one bad record crash a
  whole batch — a real external API call can fail independently per
  record, a failure mode CSV writes never had.
- Exact HubSpot SDK class/method names (`hubspot.crm.companies.
  BasicApi.create/update`, `SearchApi.do_search`, `hubspot.crm.properties.
  CoreApi.get_by_name/create`, `PropertyCreate`, `OptionInput`,
  `PublicObjectSearchRequest`/`Filter`/`FilterGroup`) were confirmed by
  installing `hubspot-api-client==12.0.0` and inspecting the real package
  (`inspect.signature(...)`) before writing calls against them — not
  guessed from training data.

### One-time setup Alan needs to do outside this codebase

This is the one piece that genuinely can't be done from inside the
codebase — it requires an account only Alan can create. **Note: HubSpot's
UI has moved past legacy Private Apps** — the current recommended path
(confirmed live, since this changed after this skill's cached knowledge)
is **Service Keys**, a public-beta credential type for exactly this kind
of account-level, data-only, no-webhooks integration:

1. Sign up for a free HubSpot account.
2. **Development → Keys → Service Keys → Create service key.**
3. Grant scopes: `crm.objects.companies.read`, `crm.objects.companies.
   write`, `crm.schemas.companies.write`.
4. Copy the generated key into `.env` at the repo root as
   `HUBSPOT_ACCESS_TOKEN` — it's a Bearer token, same format and same
   `HubSpot(access_token=...)` SDK usage as the older Private App tokens,
   confirmed working live with no code changes needed.

**Confirmed live end to end (2026-07-31):** ran 3 real fictional exhibitor
leads through the full pipeline and into a real HubSpot account via
`export_leads_to_hubspot()`. First run: all 3 created. Re-running the
exact same batch: all 3 came back `"updated"` against the *same* HubSpot
company IDs — the name-based upsert logic works as designed, no
duplicates. One real bug surfaced and fixed in the process: the
`lead_status` custom property's label ("Lead Status") collided with
HubSpot's own built-in `hs_lead_status` property, which uses that exact
label — HubSpot enforces unique labels per object type. Fixed by renaming
the label to "Prospecting Lead Status" (the internal property name,
`lead_status`, was never the problem).

```bash
python -c "
from extract_exhibitors import extract_company_names
from pipeline import evaluate_lead
from hubspot_crm import export_leads_to_hubspot
from existing_customers import load_existing_customers

names = extract_company_names('data/sample_expo_exhibitors.pdf')[:3]
leads = [evaluate_lead(name, 'data/sample_client_profile.yaml', 'data/sample_territory_routing.csv') for name in names]
existing = load_existing_customers('data/sample_existing_customers.csv')
for result in export_leads_to_hubspot(leads, existing):
    print(result)
"
```

> **About the build notes below:** they record what was actually run at the time, against an
> earlier fictional client profile and its signal terms. The sample data was switched to the
> industrial-sensors profile on 2026-12-02; the code and the lessons are the same.

## Slice 6: grounding straight from a real trade-show program PDF

Every earlier slice was only ever tested against the fictional PDF
`generate_sample_data.py` writes — a flat numbered list of made-up
companies. This slice was tested against a **real** trade-show program PDF
(a real defense-industry expo's exhibitor program, obtained by Alan and
kept local-only — see below), and it surfaced real structural differences
a fictional test PDF could never have shown.

**A real program has two different exhibitor sections, not one:**

1. A **flat index** (what the fictional PDF's numbered list approximates)
   — every exhibitor, name + booth number, no description.
2. **Full profiles** for a subset of exhibitors — name, a real marketing
   description, website, and booth number, straight from the program
   itself.

`extract_exhibitor_profiles.py` (new) parses the profile section directly
into structured records. `pipeline.evaluate_lead()` now takes an optional
`exhibitor_profiles` lookup (`extract_exhibitor_profiles.build_profile_lookup()`):
when a company has a real profile, its description/website is used as
`research_text` directly — **no live web search needed at all** — and the
lead's new `source` field points at the exact PDF page it came from
instead of the opaque `"Web search"` used everywhere else. Companies with
no matching profile still fall back to `web_search_agent.search()`
exactly as before. Confirmed live against the real program: 151 of 159
flat-index companies had a matching profile and used it; nothing in the
pipeline required an API call to reach that grounding text.

```bash
python -c "
from extract_exhibitors import extract_company_names
from extract_exhibitor_profiles import extract_exhibitor_profiles, build_profile_lookup
from pipeline import evaluate_lead

pdf = 'data/your_real_expo_program.pdf'  # not provided -- data/ is gitignored
names = extract_company_names(pdf)
lookup = build_profile_lookup(extract_exhibitor_profiles(pdf))
for name in names[:3]:
    print(evaluate_lead(name, 'data/sample_client_profile.yaml', 'data/sample_territory_routing.csv', exhibitor_profiles=lookup))
"
```

**Why this needed real engineering, not just a new regex:** a real PDF
export (InDesign, in this case) groups text into paragraph-level blocks
with real column layout, floor-plan labels, and logo captions overlapping
the reading order — nothing like the fictional PDF's simple per-line
output. `extract_exhibitor_profiles.py` reads PyMuPDF's block-level
output (not plain text), clusters blocks into columns by x-position, and
**filters stray fragments by alignment to the column's dominant left
edge**, not by text length — an earlier length-based filter was tried and
rejected live once it was caught dropping a genuinely short-but-real block
("313 Industries, Inc.") while also failing to drop a longer real-word
logo-caption artifact that merged two unrelated exhibitors' data together.
Alignment-based filtering fixed both problems at once and is honestly
simpler.

`extract_exhibitors.py`'s flat-index parser also needed a second format:
the real program right-aligns a booth number after each name
(`Name  BoothNum`) instead of the fictional PDF's `N. Name` numbering.
`extract_company_names()` now tries the numbered format first and falls
back to the tab+booth format -- **requiring more than one match** before
trusting the numbered format, because a single coincidental match (a real
PDF's body text contained a `$70.0K`-shaped figure that happened to match
`N. text`) would otherwise have silently short-circuited before the real
parser ever ran.

**This parser was rewritten once already, live.** The first version
worked off plain text and got tripped up by wrapped two-line names, since
plain text linearizes a page into one flat line stream with no way to
tell a genuine new entry from a continuation of the previous one. Instead
of accepting that as a permanent limitation, the fix reads PyMuPDF's
*span-level* geometry (`page.get_text("dict")`): every name+booth entry
turned out to share one exact rule in the real document -- the booth
number always sits on the same row (same y-coordinate) as the name's
*first* line, even when the name continues onto a second row below it
with no booth number of its own. That single geometric fact is what makes
correct merging possible, and it's information plain text extraction
throws away. See "Known limitations" for the before/after.

**The real PDF itself is never committed** — `data/` is gitignored, and a
real trade-show program is the show organizer's copyrighted material, not
something to redistribute. Only the parsing *code*, tested against a
fictional analog (`generate_sample_data.write_exhibitor_profiles_pdf()`,
`data/sample_exhibitor_profiles.pdf`), is part of this repo. The fictional
fixture deliberately includes one entry whose description is split across
a separate block from its name (mirroring a real layout variant found
live) to exercise that accumulation logic without needing the real file.

## Slice 7: geo-radius lead search

The geo-radius query mode (`"manufacturing businesses within 10 miles of
Dallas, TX"`) existed from Slice 1 as a raw `web_search_agent.search()`
capability, but wasn't wired into a full lead pipeline — a geo-radius
search returns one blob of text naming several businesses, and
`pipeline.evaluate_lead()` expects a single company per call. This slice
closes that gap.

`geo_search.py` adds `find_companies_near(location_query)`: runs the
geo-radius search, then a second, tool-free Claude call
(`extract_company_names_from_text()`) pulls the distinct real company
names out of that result text via structured JSON output — same
evidence-detection pattern as `score_fit.py` (Claude only reads text
already gathered, can't invent a company that isn't actually named in
it). Each extracted name is then run through `pipeline.evaluate_lead()`
individually, exactly like a PDF-extracted exhibitor name — this mode
just sources its company list from a live search instead of a PDF.

`run_geo_radius_search.py` is the driver script (mirrors
`run_full_exhibitor_list.py`): runs the whole thing end to end and writes
a CSV + summary to `data/`, viewable in the same `streamlit_app.py`
dashboard.

```bash
python run_geo_radius_search.py "manufacturing businesses within 10 miles of Dallas, TX"
```

Verified live: a real query against Dallas, TX returned 9 real company
names (Texas Instruments, TECO Metal Products, DLT Manufacturing, and
others), each scored, located, and routed correctly through the existing
pipeline with no changes needed there.

## Slice 8: HubSpot Deals + Associations, and a bidirectional existing-customer lookup

Slice 5's HubSpot integration only ever wrote: it upserted a Company
record per lead. This slice adds a second object type and, for the first
time, a read path back out of HubSpot.

`hubspot_deals.py` (new):

- **Deals + Associations API.** `export_leads_to_hubspot()` now creates a
  HubSpot **Deal** — associated to its Company via the Associations v4
  API's `create_default` (the "most generic" association between two
  object types, so no `association_type_id` has to be looked up or
  guessed) — for every lead scored **High or Medium** fit. Low/Unknown
  leads still get a Company record, same as before, but no deal: a real
  sales team doesn't open a pipeline deal for a company that isn't a real
  prospect. Deal creation reuses the same search-by-name-before-create
  idempotency pattern as Company upsert (`find_existing_deal_id`, exact
  `dealname` match), and the pipeline/stage a new deal enters is looked up
  once per run (`get_default_pipeline`, `find_initial_stage_id`), not once
  per lead.
- **Bidirectional read.** `find_existing_customer_names()` replaces the
  static `existing_customers.csv`/`.xlsx` file as the live source of
  "is this company already a customer": it searches HubSpot Deals in a
  **closed-won** pipeline stage (detected from HubSpot's own stage
  `metadata` — `isClosed == "true"` and `probability == "1.0"`, not a
  hardcoded stage name, since a real account can rename stages), reads
  each matching deal's associated Company via the Associations API, and
  returns their names. Deliberately returns the exact same
  `{lowercased name}` shape `existing_customers.is_existing_customer()`
  already expects, so that function needed **zero changes** — only the
  loader changed, not the matching logic. This is the first place in the
  project that reads business data back out of HubSpot instead of only
  writing to it.

All API shapes (`PipelineStage.metadata` as a plain `dict[str, str]`,
`Filter`'s `values` field for `IN` queries vs. `value` for `EQ`,
`associations.v4.basic_api.create_default`/`get_page` signatures) were
confirmed against the actually-installed `hubspot-api-client==12.0.0`
package via `inspect.signature()`/`openapi_types` before being used, same
discipline as Slice 5.

`run_hubspot_export.py` is the driver script: runs the same three
fictional leads (Keystone Precision Machining, Clearwater Treatment
Systems, Granary Line Food Equipment) through the full
pipeline, looks up existing customers from HubSpot first, then exports.
Live verification of the read path requires manually marking a deal
"Closed Won" in the HubSpot UI between two runs — an automated test can't
reproduce that account-state change, so it's not covered by the mocked
suite, same caveat as Slice 5's own live confirmation.

```bash
python run_hubspot_export.py
```

**Known limitation, stated plainly:** `find_existing_customer_names()` is
three sequential API round trips deep (search deals → read each deal's
associations → read each company's name), not a single batched call — the
Deals Search API has no way to expand associated objects in this SDK
version. Fine at this project's scale (a handful of leads per run); a
real production version would use the Associations batch-read endpoint
instead of one `get_page` call per deal.

**Verified live end to end, and a real bug found in the process:** ran
`run_hubspot_export.py` against a real HubSpot sandbox — Deals were
created and correctly associated for High/Medium leads, skipped for
Low/Unknown. Then manually marked one deal "Closed Won" in the HubSpot UI
and re-ran: `find_existing_customer_names()` correctly picked it up
("Found 1 existing customer name(s)"), confirming the read-back path
actually works, not just runs without erroring. Along the way, the first
live run surfaced a real bug the mocked test suite missed:
`find_existing_customer_names()` called
`client.crm.companies.basic_api.get(...)`, but the real SDK method is
`get_by_id(...)` — `MagicMock` silently accepts any method name, so a
wrong name passes a mock test but breaks against the real client. Fixed,
and the test corrected to mock the right method.

## Slice 9: event-driven agent via a HubSpot webhook

Everything above only runs when Alan kicks off a driver script. This
slice makes the agent react to HubSpot on its own: when a Company is
created in HubSpot — by a sales rep adding one by hand, or any other
integration — a webhook fires and the exact same scoring/routing/export
chain Slice 8 already built runs automatically, with no script to run.

**A real platform constraint, found via live docs research, not assumed:**
the `HUBSPOT_ACCESS_TOKEN` used everywhere above is a **Service Key**
(see Slice 5), and **Service Keys don't support webhooks, UI extensions,
or app pages** — confirmed against HubSpot's current developer docs.
Receiving webhooks requires a **Private App** instead. A Private App's
access token is a drop-in replacement for the Service Key everywhere
`HubSpot(access_token=...)` is already called — no code changes needed
for any of the Company/Deal calls above — but webhook *subscriptions* can
only be configured in the Private App's own UI (Settings → Integrations →
Private Apps → Webhooks tab), not via the API, and signature verification
needs a **Client Secret** that only a Private App exposes.

### One-time setup outside this codebase

1. HubSpot → Settings → Integrations → Private Apps → create one with the
   same scopes the Service Key already has (Companies, Deals,
   Associations, Properties, read/write).
2. Auth tab → copy the access token → replace `HUBSPOT_ACCESS_TOKEN` in
   `.env` with it (one credential for everything, simplest option).
3. Auth tab → copy the **Client Secret** → add as `HUBSPOT_CLIENT_SECRET`
   in `.env` (gitignored, same as `HUBSPOT_ACCESS_TOKEN`) — used only to
   verify incoming webhook signatures, never sent to HubSpot.
4. Once the server below is running and tunneled, Webhooks tab → Target
   URL = `https://<tunnel-url>/webhooks/hubspot` → subscribe to
   **"Company created."**

**Why "Company created," not a property-change event:** keeps the
payload simple (just a new object ID), and gives a clean story — external
company creation triggers auto-triage. **Known limitation, not fixed
here:** this project's own driver scripts also create Companies, so
running one while the webhook listener is live causes it to redundantly
re-process those same companies. Harmless (re-scoring is idempotent, same
as every upsert in this project) but wasteful — a real fix would tag
pipeline-created companies and have the handler skip them.

### `webhook_server.py`

A small Flask app (new dependency, `flask==3.1.3`) with one route,
`POST /webhooks/hubspot`:

1. **Verifies the request is really from HubSpot** — HubSpot's v3
   signature scheme: HMAC-SHA256 over
   `method + full absolute URL + raw body + timestamp`, keyed with
   `HUBSPOT_CLIENT_SECRET`, compared against the `X-HubSpot-Signature-v3`
   header, plus a 5-minute freshness check on `X-HubSpot-Request-Timestamp`
   (replay protection). **A subtlety caught before it became a live bug:**
   HubSpot signs the *full absolute URL it actually called* — confirmed
   from HubSpot's own signature examples — not just the path. Because the
   request arrives through a tunnel, Flask's own view of the connection
   is plain HTTP to `localhost`, not the public HTTPS tunnel URL HubSpot
   signed against, so the route reconstructs it from the preserved `Host`
   header instead of trusting `request.url` directly.
2. Parses the event list and, for each `company.*` event, fetches the
   company's name (`get_by_id`, the same call fixed in Slice 8) and runs
   it through the identical reusable chain the driver scripts use:
   ```python
   existing_customers = find_existing_customer_names()
   lead = evaluate_lead(company_name, CLIENT_PROFILE_PATH, TERRITORY_ROUTING_PATH)
   export_leads_to_hubspot([lead], existing_customers)
   ```
   This slice adds zero new pipeline logic — the webhook is purely a new
   *trigger* on top of what Slice 8 already built and tested.
3. Returns `200` immediately — the real scoring/export work
   (`process_company_event`) runs on a background thread
   (`process_company_event_async`), not inline in the request handler.

**Verified live, and a real problem found and fixed in the process:** the
first live test worked — a manually-created Company in HubSpot came back
scored and exported with no driver script run by hand — but the terminal
log showed the *same* `eventId` redelivered six times over about 3.5
minutes, each with an incrementing `attemptNumber`. Root cause: the first
version of this handler did all the real work (a live web search plus
several live HubSpot calls) *before* responding, which was slow enough
that HubSpot's own retry policy kicked in and resent the event, each
retry redoing all that live work from scratch. Nothing was actually
broken by this — Slice 8's idempotent upsert meant every retry landed as
an `updated`, never a duplicate `created` — but it silently burned six
live Claude searches and a dozen-plus HubSpot API calls for one company.
Fixed by acking immediately and moving the real work to a background
thread; this is the live-only class of bug this project keeps finding —
nothing in the mocked test suite exercises real request latency, so nothing
there could have caught it. A new test
(`test_runs_process_company_event_on_a_background_thread_not_inline`)
asserts the wrapper returns near-instantly even when the underlying work
is slow, so this can't silently regress back to blocking.

### Exposing it: `cloudflared`

No account/signup needed for a quick tunnel (unlike ngrok):

```bash
# one-time install (WSL/Ubuntu)
curl -L --output cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i cloudflared.deb

# each time: two terminals
python webhook_server.py
cloudflared tunnel --url http://localhost:5000   # prints the public https:// URL
```

The printed URL + `/webhooks/hubspot` goes into the Private App's Target
URL field. **Known limitation:** quick-tunnel URLs are ephemeral — a new
one is issued every time `cloudflared` restarts, so the Target URL needs
updating each session. A paid/authenticated tunnel would give a stable
hostname; not needed for this project's practice scope.

## Slice 10: Contacts, and an Engagement Note on every lead

Everything so far only ever wrote a Company (and a Deal, for High/Medium
leads). A real sales tool needs a person to call, and a rep needs to see
*why* a record was scored the way it was without leaving HubSpot — this
slice adds both, reusing the same evidence-detection and
association-linking patterns already established in earlier slices.

### Contact extraction — grounding, not invention

This project's core rule since Slice 1 is "never invent a fact without a
cited source." New file `extract_contact.py` follows the exact same shape
as `route_salesperson.extract_location()`: one Claude call, no tool
access, reads only the research text already gathered, returns
`{name, title, email, insufficient_information}`. Wired into
`pipeline.evaluate_lead()` alongside the existing location-extraction
call, reusing the same text — no new search.

**Expect this to return "Not Found" for most leads, honestly** — most
PDF-profile and web-search text describes a *company*, not a named
person, so a low hit rate here is the grounding rule working correctly,
not a bug to chase.

### `hubspot_contacts.py`

`upsert_contact(contact, company_id, deal_id=None)` — **skipped entirely
when no email was grounded**, matching `existing_customers.py`'s
"no fuzzy matching, under-flag rather than risk a wrong match"
precedent. When an email *is* grounded, dedup is by `email` — HubSpot's
actual canonical Contact dedup key, a stronger guarantee than Company
ever had (Company's `name`-based search is a documented weaker
substitute, see Slice 5). On create, associates to the Company via
`associations.v4.create_default`, and to the Deal too if one exists —
same pattern as Slice 8's Deal-to-Company association.

### `hubspot_notes.py`

`create_triage_note(lead, company_id, association_type_ids, deal_id=None)`
logs one Note (`hs_note_body`, `hs_timestamp` — both confirmed live
against Alan's actual account's Notes property schema this session) on
every lead **regardless of fit band** — unlike a Deal, a note documenting
"we checked this company, here's what we found" is useful even on a
Low/Unknown record, so a reviewer never wonders whether it was actually
evaluated.

**A real API-surface gap found and worked around:** unlike Deal-Company
associations, Notes attach their associations at *create* time, and there
is no `create_default` for this path — the actual numeric association
type ID has to be known. Rather than guess or hardcode one from memory,
`get_note_association_type_ids()` looks it up live via the Associations
**Schema Definitions API**
(`associations.v4.schema.definitions_api.get_all()`) — confirmed against
Alan's real account this session: Note→Company is type `190`, Note→Deal
is `214`, both `HUBSPOT_DEFINED`. Looked up once per run (same "resolve
once, not per lead" pattern as pipeline/stage lookup in `hubspot_deals.py`),
not hardcoded, so it can't silently go stale if a portal's association
types ever change.

### Wiring

`hubspot_crm.export_leads_to_hubspot()` gains both steps after the
existing Company/Deal upsert. `webhook_server.py` needed **no changes at
all** — it already calls `export_leads_to_hubspot`, so both land on the
webhook-triggered path automatically.

## Slice 11: converting the N+1 loops to HubSpot's Batch APIs — partially reverted after a real live failure

Slice 8's README documented a real limitation: `find_existing_customer_names()`
and the per-lead Company/Deal upsert loops were N+1 API-call patterns —
one round trip per record instead of one for the whole batch. This slice
set out to fix both with HubSpot's Batch APIs. **One half worked; the
other half hit a real HubSpot platform constraint and was reverted.**

**What stuck — `find_existing_customer_names()`**: the per-deal
association read and per-company name read are now one batch call each,
live-verified. **A real API-surface inconsistency found and worked
around, not assumed:** the Associations **v4** Batch API
(`associations.v4.BatchApi`, used elsewhere in this project for
single-record association creation) has **no batch read at all** — only
`get_page`/`create_default`/`archive`. The batch read that does exist
lives on the older **v3** `associations.BatchApi.read()` instead.
Confirmed live via `inspect.signature()`/`openapi_types` against the real
SDK before writing this.

**What got reverted — Company/Deal upsert**: batching these with
`batch_api.upsert(id_property="name"/"dealname", ...)` seemed to work
against the mocked tests, but the first live run returned a real 400:

```
"Unable to perform update/upsert by non-unique name property in portal ID ..."
```

HubSpot's Batch Upsert endpoint requires its matching `id_property` to be
a **unique-constrained** property, and Company `name`/Deal `dealname`
aren't unique by default — the same underlying gap Slice 5 already
documented for Company (`name` is a weaker dedup key than `domain`), just
surfaced here as a hard blocker instead of a soft weakness. Reverted
`export_leads_to_hubspot`/`upsert_deal` back to the original per-record
search-then-create/update pattern from Slices 8–9, which doesn't have
this requirement (`SearchApi.do_search` isn't restricted to unique
properties the way batch upsert-by-property-value is). `batch_upsert_companies`/
`batch_upsert_deals` and their tests were removed entirely rather than
left in as dead, broken code.

**Two things worth remembering from this slice, both caught before they
became silent long-term problems:**

1. **A correctness gap caught while writing the (later-reverted) batch
   code, not from a live test:** batch upsert has no equivalent to the
   old per-record `create_default` association call — a batch-created
   Deal wouldn't have been associated to its Company by the batch call
   alone. Would have needed a per-record association step regardless of
   whether the batch-upsert approach had survived.
2. **A real test-isolation incident, disclosed rather than glossed over:**
   partway through the batch conversion, running the "mocked" test suite
   actually made live calls to Alan's real HubSpot account — the tests
   for `export_leads_to_hubspot` still mocked the old per-lead functions,
   which the refactored code no longer called, so nothing stood between
   the test run and the real `get_hubspot_client()`/batch API calls once
   `HUBSPOT_ACCESS_TOKEN` had a real value in `.env` (added for Slice 9).
   Caught by the suite's runtime jumping from ~0.4s to multiple seconds.
   Worth remembering generally for this codebase's test style: patching
   the wrong target doesn't fail loudly — it silently falls through to
   whatever real client is configured, so a sudden change in test runtime
   after a refactor is worth investigating, not ignoring.

**Verified live end to end** (`run_hubspot_export.py`, same three
fictional leads as before): all three Companies updated cleanly (no more
"non-unique property" error), the High-fit lead's Deal updated correctly,
and — closing the loop on Slice 10 — every lead got a Note, none grounded
a real Contact (expected, and itself a small confirmation that the
grounding rule is being honestly enforced rather than silently skipped).

## Setup

```bash
pip install -r requirements.txt
```

Requires `ANTHROPIC_API_KEY` in a `.env` file at the repo root. `data/` is
gitignored — regenerate all sample data anytime with `generate_sample_data.py`
(writes both the exhibitor PDF and the sample client profile).

## Dashboard

`streamlit_app.py` is a lead-triage dashboard over whatever CSV a pipeline
run already wrote to `data/` — a sortable, filterable leaderboard (score,
band, fit reason) with a per-lead drill-down dialog showing the full fit
reason, location, salesperson/territory assignment, and grounding source.
Works with either CSV shape this project has produced (`crm_export.py`'s
Title Case columns or `run_full_exhibitor_list.py`'s snake_case columns
with `source`), picking the newest real run by default.

```bash
streamlit run streamlit_app.py
```

If `data/` has no lead CSVs yet, run `generate_sample_data.py` for
fictional sample data or `run_full_exhibitor_list.py` against a real
exhibitor PDF first.

**Demo mode**, the version that goes online, reads only the committed
fictional files in `demo/` and never `data/`. It shows a banner saying the
data is fictional and that HubSpot and Claude aren't connected, and offers
the two fictional input PDFs for download, so visitors can check each
lead's "page N" source against the page itself. How the demo leads were
made, and what that cost: [demo/BUILD.md](demo/BUILD.md).

```bash
PROSPECTING_DEMO=1 streamlit run streamlit_app.py
```

Or as the container the demo deploys (only the dashboard and the demo files
go in; see `.dockerignore`):

```bash
docker build -t sales-prospecting-demo .
docker run --rm -p 8514:8501 sales-prospecting-demo
```

`test_streamlit_app.py` covers it with AppTest: the banner, the 25 demo
leads and band totals, the downloads, filters, opening a lead (its source
page, or the "verify manually" warning for a web-searched one), and a
decoy lead file in the data folder that demo mode must never show.

## Tests

```bash
python -m unittest discover -p "test_*.py" -v
```

None of these hit a live API — every test that would otherwise need Claude
mocks `client.messages.create`, `test_hubspot_crm.py`/`test_hubspot_deals.py`
mock the HubSpot client entirely, `test_webhook_server.py` uses Flask's own
test client plus a real hand-computed HMAC (so the signature algorithm
itself is genuinely exercised, not mocked away), and everything else
(CSV/YAML/PDF parsing, routing, CRM row building) is pure-function or
real-fictional-data testing with no network access. To confirm
search/scoring/routing works end to end against real API calls, run the
Slice 3 command with a real Anthropic API key.

The HubSpot integration (Company/Deal upsert, the bidirectional
existing-customer lookup) has been verified live end to end against a
real (free) HubSpot account — see the confirmation notes under Slices 5
and 8 above, including a real bug the mocked suite missed and the live
run caught. The Slice 9 webhook path additionally can't be proven by any
automated test at all — it depends on a real HubSpot Private App, a real
tunnel, and a real Company being created in the HubSpot UI while
`webhook_server.py` is running; see Slice 9's setup steps for exactly how
to trigger and observe it live. **Slices 10 and 11 have also now been
verified live** (132/132 tests passing) via `run_hubspot_export.py`:
every lead got a Note, the High-fit lead's Deal updated correctly, and
the Batch-API-converted `find_existing_customer_names()` correctly found
an existing customer from a prior run's closed-won deal — this live run
is also what caught Slice 11's Company/Deal batch-upsert failure
(HubSpot's "non-unique property" constraint) and confirmed the fix after
reverting that part.

## Known limitations

- **Fixed:** a generic company-name search returns corporate-overview text,
  not product-spec text — so real defense/aerospace primes were scoring
  surprisingly low. Verified live: searching "Collins Aerospace" and "BAE
  Systems, Inc." returned revenue, headcount, and business-unit
  descriptions, which supported broad signal terms (`avionics`,
  `defense-related`) but never the sample profile's more specific,
  spec-sheet-level terms (`MIL-STD-810`, `rugged`, `field-deployed`,
  `hazardous environment`) — both scored 35/Low despite being real, large
  defense contractors. Surfaced during geo-radius mode (Slice 7) testing
  against a real 20-mile-radius Charleston, SC query, but applied to any
  lead sourced from a bare company-name web search, not just geo-radius
  mode.

  **Fix:** `pipeline.evaluate_lead()` now runs a second, targeted search
  (`_scoring_search_query()`) built from the client profile's own signal
  terms — e.g. "Collins Aerospace products, certifications, and technical
  specifications related to: MIL-STD-810, avionics, ..." — and appends its
  result to the neutral identity search before scoring. The neutral search
  is still what location extraction uses, so this only adds evidence, it
  doesn't change what location/routing sees. Query terms come from
  `client_profile.yaml`, not hardcoded product language, so this stays
  generic across clients. Doubles search-call cost/latency per web-search-
  sourced lead — the tradeoff accepted over the cheaper but riskier option
  of just biasing the single identity search query itself.

  **Re-verified live, same three companies:** Collins Aerospace 35→**100
  High** (6 of 9 signals now matched, including `MIL-STD-810` — the
  targeted search surfaced "Flight2 integrated avionics system is
  qualified to Military Standard 810" and specific field-deployable test
  equipment). BAE Systems 35→**95 High** (6 of 9 matched). Boeing SC
  0→**75/Unknown** (real matches found, but Claude still judged the
  combined text insufficient overall — Unknown, not a fabricated High,
  showing the fix adds evidence without abandoning the "don't invent a
  match" grounding rule). Confirmed the added evidence is real, not
  query-echo: the same live check showed Claude explicitly reporting it
  did *not* find ISO 13485 or hazardous-environment specifics for Collins
  Aerospace, rather than fabricating a match just because those terms were
  in the search query.
- **Fixed:** early geo-radius mode (Slice 7) testing found "Yelp",
  "Google Maps", and "Dallas Chamber of Commerce" coming back as if they
  were lead companies — real names mentioned in the search result, but
  sources the text cited or a trade association, not actual prospects.
  `extract_company_names_from_text()`'s schema now asks Claude to classify
  each extracted name (`is_real_prospect_business`) and Python filters out
  anything flagged false — same "LLM classifies, Python decides" split as
  `score_fit.py`. Re-verified live against the same query: the false
  positives are gone. **Still open:** dedup remains exact-string only — a
  run separately returned "TECO Metal" and "TECO Metal Products" as two
  leads (likely the same company, referenced two ways), same limitation
  `existing_customers.py`'s exact-match design already has, just not yet
  fixed here either.
- `web_search_agent.search()` returns Claude's free-text answer only — no
  structured extraction of company websites, addresses, or a distinct
  per-claim source URL. `score_fit()`'s evidence quotes come from that same
  free text, not from a specific cited URL. (Slice 6's `source` field
  closes this gap for leads sourced from a PDF profile — it points at the
  exact page — but `"Web search"` leads still don't have a specific URL.)
- **Fixed:** `extract_exhibitors.py`'s tab+booth index parser used to merge
  a wrapped two-line company name into the wrong entry (a real program's
  index can render a two-line-wrapped name with the booth number
  positioned after the *first* line, not after both -- e.g. "Diversified
  Manufacturing" / booth number / "and Assembly, LLC" as what looks like
  three separate lines in plain text, for one company). A plain-text line
  scan can't tell a continuation line from a new entry; the fix reads
  PyMuPDF's span-level geometry instead -- the booth number always shares
  the *same y-coordinate* as the name's first line, even when the name
  wraps, so a row with no booth number of its own is provably a
  continuation of whatever came before it, and an entry only closes once a
  *following* row proves itself independent by carrying its own booth
  number. Re-verified against the same real 27-page program that surfaced
  the bug: 159 clean names, zero duplicates, zero known merge corruptions
  (previously ~2%, a handful out of 158).
- **Fixed:** a bare number with a K/M/B/% suffix (confirmed live: `"1.0K"`,
  pulled from a dashboard-mockup ad's chart labels on a non-index page)
  could be mistaken for a company name. `extract_company_names()` now
  rejects any candidate matching a generic numeric-label shape
  (`NUMERIC_LABEL_PATTERN`) before returning it.
- **`extract_exhibitor_profiles.py`'s block-merge logic found exactly one
  corruption case in the one real 27-page program tested**: a stylized,
  letter-spaced logo wordmark sitting between two real profile blocks was
  briefly mistaken for real content before the alignment filter was added
  (see Slice 6) — after that fix, a live re-check found zero remaining
  known corruptions in that same document, but this is one data point, not
  a guarantee against every possible real-world layout.
- **Evidence matching can be loose, not strictly literal.** In a live test
  against a real company (Polytronix Inc.), one matched signal
  ("field service equipment") was backed by an evidence quote that didn't
  actually contain that exact phrase — Claude matched on meaning, not exact
  text. The `enum` constraint guarantees the *term* is real; it doesn't
  guarantee the *evidence quote* is a literal substring of the research
  text. A stricter version would verify each evidence string is an actual
  substring of `research_text` before counting the match, and downgrade to
  "Not Found" otherwise — not yet built.
- **No entity disambiguation — fictional company names can collide with
  unrelated real ones.** Found live while testing Slice 4: searching for
  the fictional "Ironclad Avionics Systems" returned real results about an
  unrelated real product called "IronClad" (a secure flight controller for
  unmanned systems) and an unrelated real "Ironclad Technology Services" —
  the pipeline scored the fictional query as a 70/High fit using evidence
  about those different, real, unrelated entities, because nothing in the
  pipeline checks whether the search results actually describe the
  intended company. Searching for the fictional "Meridian Energy Solutions"
  surfaced **four different real companies** all sharing that name
  fragment (a residential solar installer, a Texas systems-design firm, a
  commercial-efficiency firm, and a renewable-energy consultancy) — an
  honestly ambiguous result. On that one, `score_fit`'s
  `insufficient_information` correctly came back `true` (Unknown band), but
  `extract_location`'s separate LLM call still confidently returned a state
  (`TX`, from the one company in the results actually based there) without
  flagging the same ambiguity — the two evidence-detection calls can
  disagree about how much is actually known from the identical text. None
  of this affects genuinely unique real company names (Polytronix Inc.
  scored consistently well across three separate live runs); it's a risk
  specific to made-up names that happen to collide with something real, and
  to companies where third-party search results are ambiguous across
  multiple entities. Not fixed here — a real fix would need an explicit
  entity-confirmation step (e.g. require a distinguishing detail like city
  or industry, and have the LLM confirm the specific entity before scoring)
  and/or making `extract_location` share the same
  "insufficient_information" judgment as `score_fit` instead of deciding
  independently.
- **A real bug, found and fixed (2026-07-30):** `score_fit()` could report
  the same matched signal multiple times in `fit_reason` (e.g. "Matched 3
  of 9 signals: defense-related, defense-related, defense-related") when
  Claude cited separate evidence for the same term more than once in a
  single response. `compute_score` already deduped internally, so the
  numeric score was always correct — only the human-readable `matched_
  signals`/`fit_reason` display was affected. Fixed by deduping
  `matched_terms` with `dict.fromkeys()` before building the display data,
  with a regression test (`test_duplicate_term_in_matches_is_deduped`) and
  live re-verification on the exact company that surfaced it.
- **Intentional design decision, confirmed 2026-07-30:** a lead's `Fit
  Score` stays visible in the CRM export even when `Fit Band` is
  `"Unknown"` (Claude can return real matched signals *and* flag
  `insufficient_information: true` in the same response — e.g. score 35,
  band Unknown). This can look contradictory at a glance, but the score is
  kept visible on purpose, for audit purposes — a human reviewer can see
  what partially matched even when overall confidence in the research was
  low, rather than that evidence being hidden.
- Dedup in `existing_customers.py` is exact-match only (case-insensitive) —
  no fuzzy matching, so a customer listed with a slightly different name
  (abbreviation, "Inc." vs "Incorporated", a typo) won't be flagged.
- `pipeline.evaluate_lead`'s `company_name` field in its output is whatever
  `query` string was passed in — clean for the PDF-exhibitor path (already
  clean names), but a caller passing a full sentence as the query (as
  happened in an earlier ad hoc test this session) produces a messy
  "Company Name" cell in the CRM CSV. No separate company-name-cleanup step
  exists; this is a caller-discipline expectation, not enforced by the code.
