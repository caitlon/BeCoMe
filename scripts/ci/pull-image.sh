#!/usr/bin/env bash
set -euo pipefail

# Pulls one image, with retries and a wall-clock limit on each attempt.
#
# A registry connection is sometimes very slow: one layer then takes minutes, while a fresh
# connection a moment later pulls the whole image in seconds. Docker prints no byte
# progress when it is not on a TTY, so "no output for N seconds" cannot detect a stall,
# and a fixed limit per attempt cuts the slow connection and starts a new one. Layers
# an earlier attempt already extracted are reused. The knobs are environment variables:
#   PULL_ATTEMPTS    attempts, default 3
#   PULL_TIMEOUT     seconds per attempt before SIGTERM, default 240
#   PULL_KILL_AFTER  seconds after SIGTERM before SIGKILL, default 10
#   PULL_PAUSE       seconds, the pause after attempt n is n times this, default 10
# The default worst case is 3 x (240 + 10) + 10 + 20 = 780 s, which the timeout of
# the workflow steps that pull must cover (a unit test checks both).
#
# Usage:
#   scripts/ci/pull-image.sh <image>

image="${1:?usage: $0 <image>}"
attempts="${PULL_ATTEMPTS:-3}"
limit="${PULL_TIMEOUT:-240}"
kill_after="${PULL_KILL_AFTER:-10}"
pause="${PULL_PAUSE:-10}"
command -v timeout >/dev/null || {
  echo "ERROR: the pull needs \`timeout\` (GNU coreutils or BSD) on PATH." >&2
  exit 2
}

for ((attempt = 1; attempt <= attempts; attempt++)); do
  echo "Pull attempt $attempt/$attempts of $image, limit ${limit}s"
  started=$SECONDS
  # timeout exits 124 after SIGTERM and 137 when SIGKILL was needed.
  if timeout -k "$kill_after" "$limit" docker pull "$image"; then
    echo "Pull attempt $attempt/$attempts succeeded after $((SECONDS - started))s"
    exit 0
  else
    rc=$?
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
