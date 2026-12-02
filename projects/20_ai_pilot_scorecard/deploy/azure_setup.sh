#!/usr/bin/env bash
# One-time Azure setup for the Project 20 public demo. Safe to run again.
#
# Before running:
#   1. Sign in:  az login --use-device-code      (your own Azure account, not an employer's)
#   2. The image must exist and be public on GitHub Container Registry (the deploy
#      workflow pushes it on merge to main; see DEPLOY.md for making it public).
#
# What it creates (all in one resource group, so deleting the group removes everything):
#   - a Container Apps environment with no log workspace (nothing to pay for logs)
#   - the container app: public HTTPS, scales to zero when idle, at most 1 replica
#   - an app registration that trusts ONLY GitHub Actions runs on this repo's main branch
#     (both of GitHub's subject formats: name-based and id-based)
#     (OIDC federated credential: no password or secret anywhere), with Contributor on
#     this resource group only
#   - GitHub repository variables (ids, not secrets) so the deploy workflow can roll out
set -euo pipefail

AZ="${AZ:-az}"
REPO="thethree3-cloud/claude-projects"
IMAGE="ghcr.io/thethree3-cloud/ai-pilot-scorecard:latest"
LOCATION="${LOCATION:-westus3}"
RG="${RG:-ai-pilot-scorecard-rg}"
ENV_NAME="${ENV_NAME:-ai-pilot-env}"
APP="${APP:-ai-pilot-scorecard}"
SP_NAME="${SP_NAME:-ai-pilot-scorecard-github-deploy}"

say() { printf '\n== %s\n' "$*"; }

say "Checking prerequisites"
command -v "$AZ" >/dev/null || { echo "Azure CLI not found (set AZ=/home/t9/azcli/bin/az)"; exit 1; }
command -v gh >/dev/null || { echo "GitHub CLI (gh) not found"; exit 1; }
SUB_ID=$("$AZ" account show --query id -o tsv) || { echo "Not signed in: run  $AZ login --use-device-code"; exit 1; }
TENANT_ID=$("$AZ" account show --query tenantId -o tsv)
echo "Subscription: $("$AZ" account show --query name -o tsv) ($SUB_ID)"
# The image must be pullable without credentials, or the container app can't start.
TOKEN=$(curl -fsS "https://ghcr.io/token?scope=repository:thethree3-cloud/ai-pilot-scorecard:pull" | sed -E 's/.*"token":"([^"]+)".*/\1/')
if ! curl -fsS -o /dev/null -H "Authorization: Bearer $TOKEN" \
     -H "Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.v2+json" \
     "https://ghcr.io/v2/thethree3-cloud/ai-pilot-scorecard/manifests/latest"; then
  echo "The image $IMAGE isn't public yet (or hasn't been pushed). See DEPLOY.md step 2."; exit 1
fi
echo "Image is public: $IMAGE"

say "Registering the Container Apps provider (first time only, can take a minute)"
"$AZ" provider register --namespace Microsoft.App --wait --only-show-errors
"$AZ" extension add --name containerapp --upgrade --only-show-errors

say "Resource group $RG in $LOCATION"
"$AZ" group create --name "$RG" --location "$LOCATION" --only-show-errors --output none

say "Container Apps environment $ENV_NAME (no log workspace)"
if ! "$AZ" containerapp env show --name "$ENV_NAME" --resource-group "$RG" --output none 2>/dev/null; then
  "$AZ" containerapp env create --name "$ENV_NAME" --resource-group "$RG" --location "$LOCATION" \
    --logs-destination none --only-show-errors --output none
fi

say "Container app $APP (public HTTPS, scale to zero, max 1 replica)"
if ! "$AZ" containerapp show --name "$APP" --resource-group "$RG" --output none 2>/dev/null; then
  "$AZ" containerapp create --name "$APP" --resource-group "$RG" --environment "$ENV_NAME" \
    --image "$IMAGE" --target-port 8501 --ingress external \
    --min-replicas 0 --max-replicas 1 --cpu 0.5 --memory 1.0Gi --only-show-errors --output none
fi
FQDN=$("$AZ" containerapp show --name "$APP" --resource-group "$RG" --query properties.configuration.ingress.fqdn -o tsv)

say "GitHub deploy identity $SP_NAME (OIDC, main branch only, Contributor on $RG only)"
APP_ID=$("$AZ" ad app list --display-name "$SP_NAME" --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  APP_ID=$("$AZ" ad app create --display-name "$SP_NAME" --query appId -o tsv)
fi
"$AZ" ad sp show --id "$APP_ID" --output none 2>/dev/null || "$AZ" ad sp create --id "$APP_ID" --output none
# GitHub presents one of two subject formats: the name-based one, or (the newer default)
# one with the owner's and repo's numeric ids, so a renamed or re-created repo can't
# inherit the trust. The first live deploy failed on exactly this (AADSTS700213), so
# both are registered, each limited to this repo's main branch.
IDS=$(gh api "repos/$REPO" --jq '"\(.owner.id) \(.id)"')
OWNER_ID=${IDS% *}; REPO_ID=${IDS#* }
SUBJECT_IDS="repo:${REPO%%/*}@$OWNER_ID/${REPO##*/}@$REPO_ID:ref:refs/heads/main"
for pair in "github-main|repo:$REPO:ref:refs/heads/main" "github-main-ids|$SUBJECT_IDS"; do
  name=${pair%%|*}; subject=${pair#*|}
  if ! "$AZ" ad app federated-credential list --id "$APP_ID" --query "[?name=='$name']" -o tsv | grep -q .; then
    "$AZ" ad app federated-credential create --id "$APP_ID" --parameters "{
      \"name\": \"$name\",
      \"issuer\": \"https://token.actions.githubusercontent.com\",
      \"subject\": \"$subject\",
      \"audiences\": [\"api://AzureADTokenExchange\"]
    }" --output none
  fi
done
"$AZ" role assignment create --assignee "$APP_ID" --role Contributor \
  --scope "/subscriptions/$SUB_ID/resourceGroups/$RG" --only-show-errors --output none 2>/dev/null || true

say "GitHub repository variables (ids, not secrets)"
gh variable set AZURE_CLIENT_ID --body "$APP_ID" --repo "$REPO"
gh variable set AZURE_TENANT_ID --body "$TENANT_ID" --repo "$REPO"
gh variable set AZURE_SUBSCRIPTION_ID --body "$SUB_ID" --repo "$REPO"
gh variable set AZURE_RESOURCE_GROUP --body "$RG" --repo "$REPO"
gh variable set AZURE_CONTAINERAPP --body "$APP" --repo "$REPO"

say "Done"
echo "Public demo: https://$FQDN"
echo "It scales to zero when idle, so the first visit after a quiet spell takes a few seconds."
echo "From now on, every merge to main that touches Project 20 tests, builds and deploys it."
echo "To remove everything:  $AZ group delete --name $RG"
