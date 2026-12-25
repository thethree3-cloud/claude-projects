#!/usr/bin/env bash
# Put the price server online, or update it, in the shared Azure Container Apps setup.
#   AZ=/home/t9/azcli/bin/az ./deploy.sh
# Needs: az signed in; the image built by .github/workflows/project-22-server.yml and made Public
# on GitHub (it holds no keys); the keys in the repository's .env file.
set -euo pipefail
cd "$(dirname "$0")"
AZ="${AZ:-az}" APP=book-price-server RG="${RG:-ai-pilot-scorecard-rg}" ENV_NAME="${ENV_NAME:-ai-pilot-env}"
IMAGE="ghcr.io/thethree3-cloud/$APP:${TAG:-latest}"
ENV_FILE="$(git rev-parse --show-toplevel)/.env"
val() { local v; v=$(grep -m1 "^$1=" "$ENV_FILE" | cut -d= -f2-); [ -n "$v" ] || { echo "$1 is missing from .env" >&2; exit 1; }; printf %s "$v"; }

DOMAIN=$("$AZ" containerapp env show -n "$ENV_NAME" -g "$RG" --query properties.defaultDomain -o tsv | tr -d '\r')
[ -n "$DOMAIN" ] || { echo "Shared environment not found"; exit 1; }
URL="https://$APP.$DOMAIN"
G=$(val GOOGLE_BOOKS_API_KEY) B=$(val BOOKSRUN_API_KEY) P=$(val BOOK_SERVER_PASSWORD) S=$(val BOOK_SERVER_SECRET) C=$(val SOLDCOMPS_API_KEY)
SECRETS=("google-key=$G" "booksrun-key=$B" "password=$P" "signing=$S" "soldcomps-key=$C")
VARS=("PUBLIC_URL=$URL" GOOGLE_BOOKS_API_KEY=secretref:google-key BOOKSRUN_API_KEY=secretref:booksrun-key
      BOOK_SERVER_PASSWORD=secretref:password BOOK_SERVER_SECRET=secretref:signing SOLDCOMPS_API_KEY=secretref:soldcomps-key "DEPLOYED=$(date +%s)")

if "$AZ" containerapp list -g "$RG" --query "[?name=='$APP'].name" -o tsv | grep -q "$APP"; then
  "$AZ" containerapp secret set -n "$APP" -g "$RG" --secrets "${SECRETS[@]}" --only-show-errors -o none
  "$AZ" containerapp update -n "$APP" -g "$RG" --image "$IMAGE" --set-env-vars "${VARS[@]}" --only-show-errors -o none
else
  "$AZ" containerapp create -n "$APP" -g "$RG" --environment "$ENV_NAME" --image "$IMAGE" --target-port 8000 --ingress external \
    --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi --secrets "${SECRETS[@]}" --env-vars "${VARS[@]}" --only-show-errors -o none
fi
for _ in $(seq 1 12); do curl -fsS -m 10 "$URL/health" 2>/dev/null | grep -q ok && break; sleep 5; done
curl -fsS -m 10 "$URL/health" >/dev/null || { echo "Not answering yet: $URL/health"; exit 1; }
code=$(curl -s -o /dev/null -w '%{http_code}' -m 10 -X POST "$URL/mcp")
[ "$code" = 401 ] || { echo "PROBLEM: $URL/mcp answered $code without a login (expected 401)"; exit 1; }
echo "Online, and closed without a login. Connector address for Claude: $URL/mcp"
