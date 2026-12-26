#!/usr/bin/env bash
# Release the web app: put a tested build online, or update it.
#   TAG=<commit> AZ=/home/t9/azcli/bin/az ./deploy.sh
# Needs: az signed in; the image built by .github/workflows/project-22-webapp.yml and Public on GitHub (it holds
# no keys); the keys in the repository's .env file. The shared list lives in an Azure file share and survives updates.
set -euo pipefail
cd "$(dirname "$0")"; umask 077
AZ="${AZ:-az}" APP=book-scanner RG="${RG:-ai-pilot-scorecard-rg}" ENV_NAME="${ENV_NAME:-ai-pilot-env}" SHARE=scanner-list
export IMAGE="ghcr.io/thethree3-cloud/book-scanner-web:${TAG:?Set TAG to the commit to release}" PHOTO_LIMIT="${PHOTO_LIMIT:-20}" SHARE
ENV_FILE="$(git rev-parse --show-toplevel)/.env"; export ENV_FILE
q() { "$AZ" "$@" --only-show-errors -o tsv | tr -d '\r'; }

ENV_ID=$(q containerapp env show -n "$ENV_NAME" -g "$RG" --query id)
LOCATION=$(q group show -n "$RG" --query location); export ENV_ID
DOMAIN=$(q containerapp env show -n "$ENV_NAME" -g "$RG" --query properties.defaultDomain)
REGION=$(q containerapp env show -n "$ENV_NAME" -g "$RG" --query location); export REGION
STORE="bookscan$(q account show --query id | sha256sum | cut -c1-12)"      # storage names are shared by all of Azure

if ! q storage account list -g "$RG" --query "[].name" | grep -qx "$STORE"; then
  "$AZ" storage account create -n "$STORE" -g "$RG" -l "${REGION:-$LOCATION}" --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 \
    --allow-blob-public-access false --only-show-errors -o none
fi
"$AZ" storage share-rm create -g "$RG" --storage-account "$STORE" -n "$SHARE" --quota 5 --only-show-errors -o none
"$AZ" containerapp env storage set -n "$ENV_NAME" -g "$RG" --storage-name "$SHARE" --access-mode ReadWrite --azure-file-account-name "$STORE" \
  --azure-file-share-name "$SHARE" --azure-file-account-key "$(q storage account keys list -g "$RG" -n "$STORE" --query '[0].value')" --only-show-errors -o none

SPEC=$(mktemp --suffix=.yaml); trap 'rm -f "$SPEC"' EXIT
python3 - "$SPEC" <<'PY'
import json, os, re, sys, time
env = dict(re.findall(r"^([A-Z_]+)=(.*)$", open(os.environ["ENV_FILE"], encoding="utf-8").read(), re.M))
names = ["GOOGLE_BOOKS_API_KEY", "BOOKSRUN_API_KEY", "SOLDCOMPS_API_KEY", "ANTHROPIC_API_KEY", "SCANNER_WEB_PASSWORD", "SCANNER_WEB_SECRET"]
vals = {n: env.get(n, "").strip().strip("\"'") for n in names}
if missing := [n for n in names if not vals[n]]:
    raise SystemExit("Missing from .env: " + ", ".join(missing))
vals.update({n: env[n].strip().strip("\"'") for n in ("BOOK_ALERT_USER", "BOOK_ALERT_PASSWORD", "BOOK_ALERT_TO") if env.get(n, "").strip("\"' \r")})   # alert emails, if set up
low = lambda n: n.lower().replace("_", "-")
app = {"location": os.environ["REGION"], "type": "Microsoft.App/containerApps", "properties": {
    "environmentId": os.environ["ENV_ID"],
    "configuration": {"activeRevisionsMode": "Single", "ingress": {"external": True, "targetPort": 8000, "transport": "auto", "allowInsecure": False},
                      "secrets": [{"name": low(n), "value": v} for n, v in vals.items()]},
    "template": {
        "containers": [{"name": "book-scanner", "image": os.environ["IMAGE"], "resources": {"cpu": 0.25, "memory": "0.5Gi"},
                        "env": [{"name": n, "secretRef": low(n)} for n in vals] + [{"name": "DATA_DIR", "value": "/data"},
                               {"name": "PHOTO_LIMIT", "value": os.environ["PHOTO_LIMIT"]}, {"name": "DEPLOYED", "value": str(int(time.time()))}],
                        "volumeMounts": [{"volumeName": "list", "mountPath": "/data"}]}],
        "volumes": [{"name": "list", "storageType": "AzureFile", "storageName": os.environ["SHARE"],
                     "mountOptions": "uid=10001,gid=10001,dir_mode=0700,file_mode=0600"}],
        # Asleep unless someone opens it, plus half an hour each morning for the price watch (watch.py).
        "scale": {"minReplicas": 0, "maxReplicas": 1, "rules": [
            {"name": "visits", "http": {"metadata": {"concurrentRequests": "50"}}},
            {"name": "morning", "custom": {"type": "cron", "metadata": {"timezone": "America/Denver", "start": "0 6 * * *", "end": "30 6 * * *", "desiredReplicas": "1"}}}]}}}}
open(sys.argv[1], "w").write(json.dumps(app))
PY
if q containerapp list -g "$RG" --query "[].name" | grep -qx "$APP"; then DO=update; else DO=create; fi
"$AZ" containerapp $DO -n "$APP" -g "$RG" --yaml "$SPEC" --only-show-errors -o none

URL="https://$APP.$DOMAIN"
# The old version keeps answering until the new one is ready, so wait for the switch before checking.
for _ in $(seq 1 30); do
  READY=$(q containerapp show -n "$APP" -g "$RG" --query "properties.latestReadyRevisionName==properties.latestRevisionName")
  [ "$READY" = true ] && break; sleep 5
done
[ "$READY" = true ] || { echo "The new version isn't ready; the old one is still running."; exit 1; }
for _ in $(seq 1 20); do curl -fsS -m 10 "$URL/health" 2>/dev/null | grep -q ok && break; sleep 4; done
curl -fsS -m 10 "$URL/health" >/dev/null || { echo "Not answering yet: $URL/health"; exit 1; }
code=$(curl -s -o /dev/null -w '%{http_code}' -m 10 "$URL/api/data")
[ "$code" = 401 ] || { echo "PROBLEM: $URL/api/data answered $code without the password (expected 401)"; exit 1; }
echo "Online, and closed without the password: $URL"
