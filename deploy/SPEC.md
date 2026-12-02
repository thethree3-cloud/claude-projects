# Deploy kit (spec)

**Status:** built 2026-12-01: the reusable workflow, `check_image.sh` (self-test: 7 of 7 cases right;
the real Project 20 image passes), `new_container_app.sh`, `README.md`, and Project 20 moved onto
the kit. **Acceptance is still pending: Project 20 has to redeploy green through the kit** after
this merges (the merge itself triggers that run).

## One line

Turn what Project 20 proved into a kit, so putting another portfolio project online
takes **a Dockerfile, a demo mode and a 15-line workflow**, not another round of Azure
setup.

## What Project 20 proved (and what to reuse)

Project 20's demo went live on 2026-12-01 through this path. Every piece worked twice
end to end:

```
merge to main → GitHub Actions: tests → build image → push to GitHub Container Registry (public)
             → sign in to Azure with OIDC (no stored secret) → roll out to Azure Container Apps
             → health-check the public URL
```

Things learned the hard way, which the kit has to bake in:
- **OIDC subject format:** GitHub presents an id-based subject
  (`repo:owner@<id>/repo@<id>:ref:refs/heads/main`), not only the name-based one. Both are
  now trusted. That's done once per repo, so new apps inherit it.
- **The GHCR package must be made Public by hand** the first time an image is pushed, or
  Azure can't pull it. GitHub's API can't change package visibility for a user account.
- **Azure can return "InternalServerError" on a create that actually succeeded.** Setup
  must be safe to re-run, and should check by listing, not only by `show`.
- **Headless-browser screenshots of Streamlit are flaky.** Verify with the agent API
  (`--server.enableAgentApi=true`), not screenshots.
- **No log workspace** (`--logs-destination none`), **scale to zero**, **at most one
  replica**: that's what keeps it at about $0. The $5 budget alert covers the whole
  subscription, so new apps are covered too.

## What's shared, and what each app brings

**Shared (already exists, reused as is):**
- Azure: subscription, resource group `ai-pilot-scorecard-rg` (used as the shared portfolio
  group, see decision 2), Container Apps environment `ai-pilot-env`, and the
  deploy identity, which has Contributor on that resource group. **A new app in the same
  group needs no new identity, role or federated credential.**
- GitHub: the `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` and
  `AZURE_RESOURCE_GROUP` repository variables.

**Per app:**
- A `Dockerfile` and `.dockerignore` in the project folder that meet the image rules below
- A demo mode (fictional data, no secrets needed)
- A small caller workflow `.github/workflows/project-NN-deploy.yml`
- One run of `deploy/new_container_app.sh` to create the app

## The pieces to build

1. **`.github/workflows/deploy-container-app.yml`**, a reusable workflow
   (`on: workflow_call`). Inputs:
   - `project_dir`: e.g. `projects/14_sales_prospecting_agent`
   - `image`: e.g. `sales-prospecting-demo`, pushed as `ghcr.io/thethree3-cloud/<image>`
   - `container_app`: the Azure Container App name
   - `test_command`: run in `project_dir`
   - `requirements`: the pip file the tests need

   Jobs:
   - **test:** install the requirements, then run `test_command`
   - **image:** build and push `:<sha>` and `:latest`
   - **scan:** the image gate below
   - **deploy:** OIDC sign-in, then `az containerapp update --image :<sha>`, then a health
     check on the public URL

   Deploy is skipped while `vars.AZURE_CLIENT_ID` is empty, so forks and new setups don't
   fail.
2. **Image gate (`deploy/check_image.sh`)**, run in CI on the built image before it's
   pushed as `:latest`. It fails the build if:
   - the image runs as root
   - it contains `.env`, `data/`, `*.db`, or anything matching an API-key pattern (`sk-ant-`,
     `pat-na1-`, `AKIA`, private-key headers)
   - the demo-mode environment variable isn't set

   This turns Project 20's "checked by hand once" into "checked on every deploy".
3. **`deploy/new_container_app.sh <app-name> <image> [port]`**, a one-time, idempotent
   script that creates a container app in the shared environment: public HTTPS, scale to
   zero, at most one replica, 0.5 CPU / 1 GiB. It checks that the image is public first,
   checks by listing after a create (see the InternalServerError lesson), and prints the
   URL.
4. **`deploy/README.md`**, the checklist for adding an app: image rules, demo-mode rules,
   the GHCR "make it public" step, the cost guardrails, how to remove an app, and where
   the lessons above came from.
5. **Migrate Project 20 to the kit.** Its workflow becomes a caller of the reusable
   workflow. **Acceptance: Project 20 redeploys green through the kit** before any new app
   uses it. That proves the kit on something already known to work.

## Image rules (what `check_image.sh` enforces, and what each app's Dockerfile follows)

- `python:3.12-slim`, a pinned `requirements` file with only what the app needs
  (Project 20's image is 834 MB; a dashboard-only app should be much smaller)
- A non-root user, `EXPOSE 8501`, a `HEALTHCHECK` on `/_stcore/health`
- Streamlit run headless with `--server.fileWatcherType=none`
- A demo-mode environment variable set in the image; no API keys, no `.env`, no `data/`
- The `org.opencontainers.image.source` label links the package to the repo

## Demo-mode rules (each app)

- **Fictional data only.** Nothing from employer work (employer tools stay out entirely), no
  real people, no real customer lists.
- **No paid calls from the public internet.** Either the app makes none (Project 14's
  dashboard), or they're off like Project 20's. A password-gated mode with a spend limit
  is possible later, as its own decision.
- **Visitors can't change what the next visitor sees** (a private copy per session, or
  read-only).
- **A banner that says what it is**, linking to the README and the measured results.

## Out of scope

Persistent storage, databases (Project 11's SQL Server), custom domains, sign-in for
visitors, scheduled jobs (Container Apps Jobs). Each can be its own later decision.

## Decisions (settled 2026-12-01)

1. **Move Project 20 onto the kit first.** The kit only counts as working when Project 20
   redeploys green through it.
2. **Keep `ai-pilot-scorecard-rg` as the shared group.** No renaming or moving; the name is
   never shown to visitors.
3. **The image gate fails the build** on any finding.
