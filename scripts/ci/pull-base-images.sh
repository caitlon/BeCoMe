#!/usr/bin/env bash
set -euo pipefail

# Pulls the base images of a Dockerfile, so that a following `docker build` finds them on the
# runner and asks no registry for them. Run scripts/ci/docker-mirror.sh before this script.
#
# A base image is small, so an attempt gets 90 seconds unless PULL_TIMEOUT says otherwise. Two
# images then take at most 2 x (3 x (90 + 10) + 30 + 60) = 780 s.
#
# Usage:
#   scripts/ci/pull-base-images.sh <Dockerfile>

dockerfile="${1:?usage: $0 <Dockerfile>}"
images="$(awk '$1 == "FROM" { print $2 }' "$dockerfile" | sort -u)"
[ -n "$images" ] || { echo "ERROR: no base image in $dockerfile." >&2; exit 1; }
export PULL_TIMEOUT="${PULL_TIMEOUT:-90}"
for image in $images; do
  "$(dirname "$0")/pull-image.sh" "$image"
done
