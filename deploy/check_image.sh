#!/usr/bin/env bash
# Image gate for the deploy kit. Fails (exit 1) if a public demo image:
#   - runs as root
#   - doesn't set its demo-mode variable to 1
#   - carries a secret-looking environment variable
#   - has .env files, a data/ folder, database files or private keys in the app folder
#   - has anything that looks like a real API key in the app folder
# Usage: deploy/check_image.sh IMAGE DEMO_ENV_NAME
# Runs in CI on every deploy, before the image is pushed anywhere.
set -euo pipefail

IMAGE="${1:?usage: check_image.sh IMAGE DEMO_ENV_NAME}"
DEMO_ENV="${2:?usage: check_image.sh IMAGE DEMO_ENV_NAME}"
problems=()

user=$(docker image inspect -f '{{.Config.User}}' "$IMAGE")
if [ -z "$user" ] || [ "$user" = "root" ] || [ "$user" = "0" ] || [ "${user%%:*}" = "0" ]; then
  problems+=("runs as root (set USER to a non-root user)")
fi

envs=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE")
if ! grep -qx "${DEMO_ENV}=1" <<<"$envs"; then
  problems+=("demo mode is not on (${DEMO_ENV}=1 missing from the image environment)")
fi
# GPG_KEY is the public key id the official python images use to verify Python itself.
secret_envs=$(grep -iE '^[A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Z0-9_]*=.+' <<<"$envs" | grep -v '^GPG_KEY=' || true)
if [ -n "$secret_envs" ]; then
  problems+=("secret-looking environment variable(s): $(cut -d= -f1 <<<"$secret_envs" | paste -sd, -)")
fi

workdir=$(docker image inspect -f '{{.Config.WorkingDir}}' "$IMAGE")
workdir="${workdir:-/}"
if [ "$workdir" = "/" ]; then
  problems+=("no WORKDIR set, so the app folder can't be checked")
else
  tmp=$(mktemp -d)
  cid=$(docker create "$IMAGE")
  docker cp -q "$cid:$workdir" "$tmp/app" >/dev/null
  docker rm -f "$cid" >/dev/null
  bad_files=$(cd "$tmp/app" && find . \( -name '.env' -o -name '.env.*' -o -name '*.db' -o -name '*.sqlite' \
      -o -name '*.sqlite3' -o -name 'id_rsa*' -o -name '*.pem' -o -name '*.key' \) -print | head -20)
  if [ -n "$bad_files" ]; then
    problems+=("files that don't belong in a public image: $(paste -sd, - <<<"$bad_files")")
  fi
  if [ -n "$(cd "$tmp/app" && find . -type d -name data -print -quit)" ]; then
    problems+=("a data/ folder is in the image (local data must stay out; check .dockerignore)")
  fi
  keys=$(grep -rIlE 'sk-ant-[A-Za-z0-9_-]{20,}|pat-(na|eu)1-[0-9a-f-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}' \
      "$tmp/app" 2>/dev/null | sed "s|$tmp/app/||" | head -10 || true)
  if [ -n "$keys" ]; then
    problems+=("something that looks like a real key in: $(paste -sd, - <<<"$keys")")
  fi
  rm -rf "$tmp"
fi

if [ ${#problems[@]} -gt 0 ]; then
  echo "Image gate FAILED for $IMAGE:"
  printf '  - %s\n' "${problems[@]}"
  exit 1
fi
echo "Image gate passed for $IMAGE (non-root user '$user', ${DEMO_ENV}=1, no secrets or local data in $workdir)."
