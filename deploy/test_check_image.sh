#!/usr/bin/env bash
# Self-test for the image gate: one good image must pass, and each image with one
# planted problem must fail for that reason. Uses tiny Alpine images; needs Docker.
# Usage: bash deploy/test_check_image.sh
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
failures=0
FAKE_KEY="sk-ant-api03-$(printf 'x%.0s' {1..40})"   # built at run time so this file holds no key-shaped text

build() {  # build NAME "extra Dockerfile lines" [file to add: name=content]
  local name=$1 extra=$2 file=${3:-}
  mkdir -p "$WORK/$name"
  echo "print('demo')" > "$WORK/$name/app.py"
  if [ -n "$file" ]; then printf '%s\n' "${file#*=}" > "$WORK/$name/${file%%=*}"; fi
  printf 'FROM alpine:3.20\nWORKDIR /app\nCOPY . .\n%b\n' "$extra" > "$WORK/$name/Dockerfile"
  docker build -q -t "gate-test-$name" "$WORK/$name" >/dev/null
}

expect() {  # expect NAME pass|fail "text the output must contain"
  local name=$1 want=$2 text=$3 out code
  out=$(bash "$HERE/check_image.sh" "gate-test-$name" DEMO_MODE 2>&1); code=$?
  if { [ "$want" = pass ] && [ $code -eq 0 ]; } || { [ "$want" = fail ] && [ $code -ne 0 ]; }; then
    if grep -qF "$text" <<<"$out"; then echo "ok    $name ($want)"; return; fi
  fi
  echo "WRONG $name: wanted $want with '$text', got exit $code:"; echo "$out" | sed 's/^/        /'
  failures=$((failures + 1))
}

GOOD='RUN adduser -D -u 10001 app\nUSER app\nENV DEMO_MODE=1'
build good       "$GOOD"
build root       'ENV DEMO_MODE=1'
build no-demo    'RUN adduser -D -u 10001 app\nUSER app'
build secret-env "$GOOD\nENV ANTHROPIC_API_KEY=not-a-real-key"
build dotenv     "$GOOD" ".env=SOMETHING=1"
build data-dir   "$GOOD\nUSER root\nRUN mkdir -p /app/data\nUSER app"
build key-file   "$GOOD" "notes.txt=$FAKE_KEY"

expect good       pass "Image gate passed"
expect root       fail "runs as root"
expect no-demo    fail "demo mode is not on"
expect secret-env fail "ANTHROPIC_API_KEY"
expect dotenv     fail ".env"
expect data-dir   fail "data/ folder"
expect key-file   fail "looks like a real key in: notes.txt"

docker image rm -f gate-test-good gate-test-root gate-test-no-demo gate-test-secret-env gate-test-dotenv \
  gate-test-data-dir gate-test-key-file >/dev/null 2>&1
if [ $failures -eq 0 ]; then echo "Image gate self-test: all 7 cases right."; else echo "Image gate self-test: $failures wrong."; exit 1; fi
