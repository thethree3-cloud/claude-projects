# Putting the public demo online

The demo runs on **Azure Container Apps**, from an image on **GitHub Container Registry**.
It uses fictional data, gives each visitor a private copy, and has the Claude features
turned off: there is no API key in the cloud. After the one-time setup below, every merge
to `main` that touches Project 20 runs the tests, builds the image and deploys it
(`.github/workflows/project-20-deploy.yml`). Azure sign-in uses OIDC, so no password or
key is stored anywhere.

## One-time setup

1. **Create a free Azure account** at azure.microsoft.com/free. Use a personal Microsoft
   account, not a work one.
2. **Merge the Project 20 PRs to `main`.** The deploy workflow runs: tests, then the image
   is pushed to `ghcr.io/thethree3-cloud/ai-pilot-scorecard`. The Azure step is skipped
   because Azure isn't set up yet. That's expected.
3. **Make the image public** so Azure can pull it without a password: GitHub → your
   profile → **Packages** → `ai-pilot-scorecard` → **Package settings** → **Change
   visibility** → **Public**.
4. **Sign in to Azure** in a WSL window:
   ```bash
   /home/t9/azcli/bin/az login --use-device-code
   ```
5. **Run the setup script** in the same WSL window:
   ```bash
   cd /home/t9/claude-projects/projects/20_ai_pilot_scorecard && AZ=/home/t9/azcli/bin/az deploy/azure_setup.sh
   ```
   It checks everything first, then creates one resource group with the app in it,
   plus a deploy identity that only GitHub runs on `main` can use. It prints the
   public URL. It's safe to run again.
6. **Deploy once by hand** to confirm the pipeline: GitHub → **Actions** → **Project 20
   deploy** → **Run workflow**. The last step opens the public URL and checks that the
   app answers.

## Cost

The app scales to zero when nobody is using it and runs at most one copy. There's no
log workspace (logs are the main surprise cost on Container Apps). Container Apps has a
monthly free grant, which a lightly used demo like this should stay inside. To be sure,
set a **budget alert** in the Azure portal (Cost Management → Budgets, for example $5).

The first visit after a quiet spell takes a few seconds while the app wakes up.

## Removing it

```bash
/home/t9/azcli/bin/az group delete --name ai-pilot-scorecard-rg
```

This deletes everything the script created except the deploy identity: delete the app
registration `ai-pilot-scorecard-github-deploy` in Entra ID too.
