#!/usr/bin/env bash
set -euo pipefail

# Starts a throwaway PostgreSQL on localhost:5432 for a CI job and waits until it answers.
#
# A step and not a `services:` block: GitHub pulls a service image before the first step,
# from one registry and with three tries within seconds, and nothing in the workflow can
# change that. Run scripts/ci/docker-mirror.sh before this script.
#
# The role and its password are both `become`. The container dies with the runner.
#
# Usage:
#   scripts/ci/start-postgres.sh <image> <database>

image="${1:?usage: $0 <image> <database>}"
database="${2:?usage: $0 <image> <database>}"
container=become-postgres

"$(dirname "$0")/pull-image.sh" "$image"

docker run -d --name "$container" -p 5432:5432 \
  -e POSTGRES_USER=become -e POSTGRES_PASSWORD=become -e POSTGRES_DB="$database" \
  --pull never "${image%@*}" > /dev/null

# Asked over TCP: while the image initialises the database it runs a temporary server that
# listens on the Unix socket only, and that one would pass a check without a host.
for _ in $(seq 1 60); do
  if docker exec "$container" pg_isready -q -h 127.0.0.1 -U become -d "$database"; then
    echo "PostgreSQL is up"
    exit 0
  fi
  sleep 1
done
echo "ERROR: PostgreSQL did not answer within 60 s." >&2
docker logs --tail 40 "$container" >&2
exit 1
