#!/usr/bin/env bash
set -euo pipefail

# Prints the Python release of the API image, X.Y.Z, as named by the `FROM python:X.Y.Z-alpine`
# lines of docker/Dockerfile. CI installs the same release (.github/actions/setup-python-uv), so
# the Dockerfile is the one place that names it. Fails when there is no python base, when the
# stages name different releases, or when a tag is not an exact release: a rolling tag such as
# 3.13-alpine does not say which release CI should install.
#
# Usage:
#   scripts/ci/python-release.sh [Dockerfile]

dockerfile="${1:-$(dirname "$0")/../../docker/Dockerfile}"
# A base in any other form (a registry in front, a variable, quotes, a line that goes on) counts
# too, so that such a stage is refused and not skipped.
images="$(awk 'toupper($1) == "FROM" {
  i = 2
  while ($i ~ /^--/) i++
  if ($i ~ /(^|\/)python([:@]|$)/ || $i !~ /^[A-Za-z0-9._\/:@-]+$/) print $i
}' "$dockerfile" | sort -u)"
[ -n "$images" ] || { echo "ERROR: no python base image in $dockerfile." >&2; exit 1; }
for image in $images; do
  [[ "$image" =~ ^python:[0-9]+\.[0-9]+\.[0-9]+-alpine$ ]] ||
    { echo "ERROR: $image in $dockerfile is not python:X.Y.Z-alpine." >&2; exit 1; }
done
if [ "$(wc -l <<<"$images")" -gt 1 ]; then
  echo "ERROR: the stages of $dockerfile name different Python releases:" $images >&2
  exit 1
fi
release="${images#python:}"
echo "${release%-alpine}"
