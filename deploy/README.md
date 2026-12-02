# Deploy kit: putting a project online

Every public demo in this repo runs on **Azure Container Apps**, from an image on
**GitHub Container Registry**, deployed by **GitHub Actions** with OIDC (no stored
password or key). Project 20 was the first ([live](https://ai-pilot-scorecard.thankfulsmoke-4fe5ce4e.westus3.azurecontainerapps.io)).
This kit makes each next one a few files instead of another round of setup.
Design and decisions: [SPEC.md](SPEC.md).

| File | What it does |
|---|---|
| `../.github/workflows/deploy-container-app.yml` | Reusable workflow: test → build → **image gate** → push → deploy → health check |
| `check_image.sh` | The image gate. Fails the build on a root user, demo mode off, secret-looking variables, `.env`/`data/`/database/key files, or anything shaped like a real API key |
| `test_check_image.sh` | Self-test for the gate: 1 good and 6 planted-problem images (`bash deploy/test_check_image.sh`) |
| `new_container_app.sh` | Creates one more app in the shared Azure setup (one time per app, safe to re-run) |

## Adding a project

1. **Demo mode.** An environment variable (e.g. `PROSPECTING_DEMO=1`) that makes the app:
   - use **fictional data only**, with nothing from employer work and no real people
   - make **no paid calls**: either the app has none, or they're off with an explanation
   - stop one visitor's changes from reaching the next (a private copy, or read-only)
   - show a banner saying what it is, with a link to the README

   Add AppTest tests for it.
2. **`Dockerfile` and `.dockerignore`** in the project folder, following the image rules
   below. Use `projects/20_ai_pilot_scorecard/Dockerfile` as the model. Build it, then run:
   ```bash
   bash deploy/check_image.sh <image> <DEMO_ENV>
   ```
3. **A caller workflow**, `.github/workflows/project-NN-deploy.yml`, about 15 lines. Copy
   `project-20-deploy.yml` and change the folder, names and test command. Merge it to
   `main`. The first run pushes the image and fails or skips the deploy, because the app
   doesn't exist yet. Then **make the package Public**: GitHub → profile → **Packages** →
   the image → **Package settings** → **Change visibility** → **Public**. GitHub can't do
   this through its API for a personal account, so it's a manual step.
4. **Create the app** (WSL, after `az login`):
   ```bash
   AZ=/home/t9/azcli/bin/az deploy/new_container_app.sh <app-name> <image-name>
   ```
   It prints the public URL. Run the project's workflow once by hand (Actions → Run
   workflow) to prove the pipeline, then put the link in the READMEs.

## Image rules

- `python:3.12-slim`, and a pinned requirements file with **only what the app needs**
- `WORKDIR /app`, a non-root `USER`, `EXPOSE 8501`, and a `HEALTHCHECK` on
  `/_stcore/health`
- Streamlit with `--server.headless=true --server.fileWatcherType=none`
- `ENV <DEMO_ENV>=1`; no API keys, no `.env`, no `data/`, no databases
- `LABEL org.opencontainers.image.source="https://github.com/thethree3-cloud/claude-projects"`

## Cost guardrails

- Each app: **scale to zero**, at most **1 replica**, 0.5 CPU / 1 GiB.
- The shared environment has **no log workspace** (logs are the usual surprise bill).
- A **$5 monthly budget alert** covers the whole subscription.
- Idle apps cost nothing. The first visit after a quiet spell takes a few seconds while
  the app wakes up.

## Lessons this kit already handles

- **OIDC subject format:** GitHub can present an id-based subject
  (`repo:owner@<id>/repo@<id>:ref:refs/heads/main`). Both formats are trusted once, for
  `main` only, so every app inherits that.
- **Azure sometimes answers "InternalServerError" for an app that does exist.** The
  scripts check by listing and are safe to re-run.
- **Headless-browser screenshots of Streamlit are unreliable.** Verify with the agent API
  (`--server.enableAgentApi=true`) instead.

## Removing things

- One app: `az containerapp delete --name <app> --resource-group ai-pilot-scorecard-rg`
- Everything: `az group delete --name ai-pilot-scorecard-rg`, then delete the app
  registration `ai-pilot-scorecard-github-deploy` in Entra ID
