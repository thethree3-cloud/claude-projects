#!/usr/bin/env bash
# Create one more public demo app in the shared Azure setup. Safe to run again.
# Usage: AZ=/home/t9/azcli/bin/az deploy/new_container_app.sh APP_NAME IMAGE_NAME [PORT]
#   e.g.  deploy/new_container_app.sh sales-prospecting-demo sales-prospecting-demo
#
# Needs: `az login` done, and ghcr.io/thethree3-cloud/IMAGE_NAME:latest pushed and made
# Public (deploy/README.md, step 3). Uses the shared resource group and Container Apps
# environment that projects/20_ai_pilot_scorecard/deploy/azure_setup.sh created; the deploy
# identity already has Contributor on that group, so nothing else is needed per app.
set -euo pipefail

APP="${1:?usage: new_container_app.sh APP_NAME IMAGE_NAME [PORT]}"
IMAGE_NAME="${2:?usage: new_container_app.sh APP_NAME IMAGE_NAME [PORT]}"
PORT="${3:-8501}"
AZ="${AZ:-az}"
RG="${RG:-ai-pilot-scorecard-rg}"
ENV_NAME="${ENV_NAME:-ai-pilot-env}"
IMAGE="ghcr.io/thethree3-cloud/$IMAGE_NAME:latest"

echo "== Checking prerequisites"
"$AZ" account show --query name -o tsv >/dev/null || { echo "Not signed in: run  $AZ login --use-device-code"; exit 1; }
"$AZ" containerapp env show --name "$ENV_NAME" --resource-group "$RG" --query name -o tsv >/dev/null \
  || { echo "Shared environment $ENV_NAME not found in $RG (run Project 20's azure_setup.sh first)"; exit 1; }
TOKEN=$(curl -fsS "https://ghcr.io/token?scope=repository:thethree3-cloud/$IMAGE_NAME:pull" | sed -E 's/.*"token":"([^"]+)".*/\1/')
if ! curl -fsS -o /dev/null -H "Authorization: Bearer $TOKEN" \
     -H "Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.v2+json" \
     "https://ghcr.io/v2/thethree3-cloud/$IMAGE_NAME/manifests/latest"; then
  echo "$IMAGE isn't public yet (or hasn't been pushed). See deploy/README.md step 3."; exit 1
fi
echo "Image is public: $IMAGE"

exists() {  # by listing: Azure has answered a plain `show` with InternalServerError for an app that existed
  "$AZ" containerapp list --resource-group "$RG" --query "[?name=='$APP'].name" -o tsv 2>/dev/null | grep -qx "$APP"
}

echo "== Container app $APP (public HTTPS, scale to zero, max 1 replica)"
if exists; then
  echo "Already exists; leaving it as it is."
else
  "$AZ" containerapp create --name "$APP" --resource-group "$RG" --environment "$ENV_NAME" \
    --image "$IMAGE" --target-port "$PORT" --ingress external \
    --min-replicas 0 --max-replicas 1 --cpu 0.5 --memory 1.0Gi --only-show-errors --output none \
    || echo "(create reported an error; checking whether the app was created anyway)"
  for i in $(seq 1 12); do exists && break; sleep 10; done
  exists || { echo "The app was not created. Run this again in a few minutes."; exit 1; }
fi

FQDN=$("$AZ" containerapp list --resource-group "$RG" --query "[?name=='$APP'].properties.configuration.ingress.fqdn" -o tsv)
for i in $(seq 1 30); do
  if curl -fsS -m 10 "https://$FQDN/_stcore/health" 2>/dev/null | grep -q ok; then break; fi
  sleep 10
done
echo
echo "Public URL: https://$FQDN"
echo "From now on its own workflow (container_app: $APP) redeploys it on every merge to main."
echo "To remove just this app:  $AZ containerapp delete --name $APP --resource-group $RG"
