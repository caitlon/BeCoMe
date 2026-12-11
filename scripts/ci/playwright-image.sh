#!/usr/bin/env bash
set -euo pipefail

# Runs Playwright inside the official Playwright image, for the CI E2E jobs.
#
# The image has the browsers and their system libraries baked in, so no apt runs
# on the CI runner. `playwright install --with-deps` used to pull WebKit's
# libraries from the runner's Ubuntu mirror, and on a slow mirror that step
# stalled for tens of minutes.
#
# Only Playwright runs in the image. The API, Postgres, Python and `npm ci` stay on
# the runner: psycopg2 ships no wheels and builds from source, which needs gcc and
# libpq-dev, and the image has neither. The container shares the host network, so
# the API on localhost:8000 and the dev server it starts on localhost:8080 are
# reached exactly as they are without a container. The checkout is mounted at the
# same path, so `node_modules`, the reports and the snapshots live on the host.
#
# The image tag is the exact `@playwright/test` version from frontend/package.json,
# which keeps the browsers matched to the library, and a version bump moves both.
#
# `pull` retries the download with a wall-clock limit on each attempt. A registry
# connection is sometimes very slow: one layer then takes minutes, while a fresh
# connection a moment later pulls the whole image in seconds. Docker prints no byte
# progress when it is not on a TTY, so "no output for N seconds" cannot detect a stall,
# and a fixed limit per attempt cuts the slow connection and starts a new one. Layers
# an earlier attempt already extracted are reused. The knobs are environment variables:
#   PLAYWRIGHT_PULL_ATTEMPTS    attempts, default 3
#   PLAYWRIGHT_PULL_TIMEOUT     seconds per attempt before SIGTERM, default 240
#   PLAYWRIGHT_PULL_KILL_AFTER  seconds after SIGTERM before SIGKILL, default 10
#   PLAYWRIGHT_PULL_PAUSE       seconds, the pause after attempt n is n times this, default 10
# The default worst case is 3 x (240 + 10) + 10 + 20 = 780 s, which the timeout of
# the workflow steps that run `pull` must cover (a unit test checks both).
#
# Usage:
#   scripts/ci/playwright-image.sh pull                # docker pull the image, with retries
#   scripts/ci/playwright-image.sh run <args...>       # npx playwright <args...>

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

version="$(node -p "require('$ROOT/frontend/package.json').devDependencies['@playwright/test']")"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "ERROR: @playwright/test must be pinned to an exact X.Y.Z in frontend/package.json, found '$version'." >&2
  exit 1
fi
image="mcr.microsoft.com/playwright:v${version}-noble"

case "${1:-}" in
  pull)
    attempts="${PLAYWRIGHT_PULL_ATTEMPTS:-3}"
    limit="${PLAYWRIGHT_PULL_TIMEOUT:-240}"
    kill_after="${PLAYWRIGHT_PULL_KILL_AFTER:-10}"
    pause="${PLAYWRIGHT_PULL_PAUSE:-10}"
    require() { # name value pattern
      if [[ ! "$2" =~ $3 ]]; then
        echo "ERROR: $1 must match $3, found '$2'." >&2
        exit 2
      fi
    }
    require PLAYWRIGHT_PULL_ATTEMPTS "$attempts" '^[1-9][0-9]*$'
    require PLAYWRIGHT_PULL_TIMEOUT "$limit" '^[1-9][0-9]*$'
    require PLAYWRIGHT_PULL_KILL_AFTER "$kill_after" '^[1-9][0-9]*$'
    require PLAYWRIGHT_PULL_PAUSE "$pause" '^(0|[1-9][0-9]*)$'
    command -v timeout >/dev/null || {
      echo "ERROR: the pull needs \`timeout\` (GNU coreutils or BSD) on PATH." >&2
      exit 2
    }

    # PLANT, reverted before merge: stall the docker daemon's registry connections by
    # dropping root's outgoing packets on every port-443 connection that has received
    # more than 1 MiB, so the auth and manifest requests pass and each layer stalls.
    if [[ -n "${PLANT_STALL:-}" ]]; then docker info --format 'PLANT: docker {{.ServerVersion}}, storage driver {{.Driver}}' || true; fi
    plant_rule=(OUTPUT -p tcp --dport 443 -m owner --uid-owner 0 -m connbytes
      --connbytes 1048576: --connbytes-dir reply --connbytes-mode bytes -j DROP)
    plant_pid=
    for ((attempt = 1; attempt <= attempts; attempt++)); do
      echo "Pull attempt $attempt/$attempts of $image, limit ${limit}s"
      started=$SECONDS
      if [[ "${PLANT_STALL:-}" == all || ("${PLANT_STALL:-}" == first && "$attempt" -eq 1) ]]; then
        sudo iptables -I "${plant_rule[@]}"
        sudo sysctl -qw net.netfilter.nf_conntrack_acct=1
        echo "PLANT: port-443 connections of root stall after their first MiB"
        plant_pid=armed
      fi
      # timeout exits 124 after SIGTERM and 137 when SIGKILL was needed.
      if timeout -k "$kill_after" "$limit" docker pull "$image"; then
        rc=0
      else
        rc=$?
      fi
      if [[ -n "$plant_pid" ]]; then
        plant_pid=
        while sudo iptables -D "${plant_rule[@]}" 2>/dev/null; do
          echo "PLANT: rule removed"
        done
      fi
      if [[ "$rc" -eq 0 ]]; then
        echo "Pull attempt $attempt/$attempts succeeded after $((SECONDS - started))s"
        exit 0
      fi
      if [[ "$rc" -eq 124 || "$rc" -eq 137 ]]; then
        echo "Pull attempt $attempt/$attempts timed out after ${limit}s"
      else
        echo "Pull attempt $attempt/$attempts failed with exit code $rc after $((SECONDS - started))s"
      fi
      if ((attempt < attempts)); then
        echo "Retrying in $((attempt * pause))s"
        sleep "$((attempt * pause))"
      fi
    done
    echo "ERROR: could not pull $image in $attempts attempts." >&2
    exit 1
    ;;
  run)
    shift
    # A bare `-e NAME` passes the variable through only when it is set. /tmp is
    # mounted because the API log the tests read is $E2E_API_LOG under /tmp.
    # PLAYWRIGHT_JSON_OUTPUT_FILE names the file of the json reporter; without it the
    # report goes to stdout and the CI step that reads the file fails.
    exec docker run --rm --network host --ipc host \
      -e CI -e E2E_API_LOG -e SECRET_KEY -e LOG_HASH_KEY -e VITE_ASSISTANT_ENABLED \
      -e PLAYWRIGHT_JSON_OUTPUT_FILE \
      -v "$ROOT:$ROOT" -v /tmp:/tmp \
      -w "$ROOT/frontend" \
      "$image" npx playwright "$@"
    ;;
  *)
    echo "Usage: $0 {pull|run <playwright args...>}" >&2
    exit 2
    ;;
esac
