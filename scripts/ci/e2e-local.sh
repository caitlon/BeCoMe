#!/usr/bin/env bash
set -euo pipefail

# Full-stack E2E tests runner for local development.
# Starts PostgreSQL in Docker, runs the API, executes backend and Playwright tests, then cleans up.
#
# Usage:
#   ./scripts/ci/e2e-local.sh              # all E2E tests (backend + Playwright + visual)
#   ./scripts/ci/e2e-local.sh backend      # backend E2E only (pytest + httpx)
#   ./scripts/ci/e2e-local.sh playwright   # Playwright functional tests only
#   ./scripts/ci/e2e-local.sh visual       # Visual regression tests only (Chromium)
#   ./scripts/ci/e2e-local.sh docs         # documentation screenshots into docs/user/img/
#
# Arguments after `playwright` go to Playwright, and after `backend` to pytest:
#   ./scripts/ci/e2e-local.sh playwright --project=firefox --repeat-each=30 e2e/turnstile.spec.ts
# Without a --project of their own, Playwright runs chromium, firefox and webkit.
#
# Each run takes its own app and API ports, and each checkout has its own database container,
# so that two checkouts can run side by side. In one checkout run one at a time: a second run
# removes the database of the first. E2E_PORT and E2E_API_PORT name the ports; unset, free
# ones are picked.

PROJECT_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# Named after this checkout: a run removes what a killed run of this one left, and no other's.
CONTAINER_NAME="become-e2e-db-$(printf '%s' "$PROJECT_ROOT" | cksum | cut -d' ' -f1)"
# The name filter of docker matches substrings unless it is anchored.
CONTAINER_FILTER="name=^${CONTAINER_NAME}\$"
DB_USER="become"
DB_PASS="become"
DB_NAME="become_test"
API_PID=""
MODE="${1:-all}"
if [ "$#" -gt 0 ]; then
  shift
fi

case "$MODE" in
  all|backend|playwright|visual|docs) ;;
  *)
    echo "ERROR: Invalid mode '$MODE'. Use one of: all, backend, playwright, visual, docs."
    exit 2
    ;;
esac

if [ "$#" -gt 0 ] && [ "$MODE" != "playwright" ] && [ "$MODE" != "backend" ]; then
  echo "ERROR: Extra arguments go to the modes 'playwright' and 'backend' only."
  exit 2
fi

# curl exit 7 is "connection refused", i.e. free. `localhost` covers both address families.
port_free() {
  local rc=0
  curl -s -o /dev/null --noproxy "*" --max-time 2 "http://localhost:$1/" || rc=$?
  [ "$rc" -eq 7 ]
}

# A free port other than $1, from below the ports macOS and Linux give to outgoing connections,
# so that the connections of the suite itself cannot take it. Not from $RANDOM: in the bash 3.2 of
# macOS, scripts that start at the same moment often draw the same number.
pick_port() {
  local port
  for _ in $(seq 1 100); do
    port=$((20000 + $(od -An -N4 -tu4 /dev/urandom) % 10000))
    if [ "$port" != "$1" ] && port_free "$port"; then
      echo "$port"
      return
    fi
  done
  echo "ERROR: found no free port" >&2
  return 1
}

if [ -n "${E2E_PORT:-}" ] && [ "${E2E_PORT:-}" = "${E2E_API_PORT:-}" ]; then
  echo "ERROR: E2E_PORT and E2E_API_PORT must differ"
  exit 1
fi
for port in "${E2E_PORT:-}" "${E2E_API_PORT:-}"; do
  if [ -n "$port" ] && ! port_free "$port"; then
    echo "ERROR: port $port is already in use; stop that process first"
    exit 1
  fi
done
E2E_PORT="${E2E_PORT:-$(pick_port "${E2E_API_PORT:-}")}"
E2E_API_PORT="${E2E_API_PORT:-$(pick_port "$E2E_PORT")}"
export E2E_PORT E2E_API_PORT

cleanup() {
  echo ""
  echo "Cleaning up..."
  if [ -n "$API_PID" ] && kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null || true
    wait "$API_PID" 2>/dev/null || true
    echo "  API server stopped"
  fi
  if docker ps -aq -f "$CONTAINER_FILTER" 2>/dev/null | grep -q .; then
    docker rm -f -v "$CONTAINER_NAME" >/dev/null 2>&1 || true # -v: its data volume too
    echo "  PostgreSQL container removed"
  fi
  echo "Done."
}

trap cleanup EXIT

echo "=== BeCoMe Full-Stack E2E Tests (mode: $MODE) ==="
echo "  This run: $PROJECT_ROOT, app https://localhost:$E2E_PORT, API http://localhost:$E2E_API_PORT"
echo ""

# 1. Start PostgreSQL
echo "[1/3] Starting PostgreSQL..."
if docker ps -aq -f "$CONTAINER_FILTER" 2>/dev/null | grep -q .; then
  docker rm -f -v "$CONTAINER_NAME" >/dev/null 2>&1 || true
fi

# Loopback only: the login is a known one, so on a shared network a port published on
# every interface is an open database. docker/docker-compose.yml binds the same way.
docker run -d --name "$CONTAINER_NAME" \
  -p 127.0.0.1::5432 \
  -e POSTGRES_USER="$DB_USER" \
  -e POSTGRES_PASSWORD="$DB_PASS" \
  -e POSTGRES_DB="$DB_NAME" \
  postgres:16-alpine >/dev/null
DB_PORT="$(docker port "$CONTAINER_NAME" 5432/tcp | head -n 1 | sed 's/.*://')"

# Wait for PostgreSQL to be ready
for i in $(seq 1 30); do
  if docker exec "$CONTAINER_NAME" pg_isready -U "$DB_USER" >/dev/null 2>&1; then
    echo "  PostgreSQL ready"
    break
  fi
  if [ "$i" -eq 30 ]; then
    echo "  ERROR: PostgreSQL failed to start"
    exit 1
  fi
  sleep 1
done

# 2. Start API server
echo "[2/3] Starting API server..."
# The shared test environment: APP_ENV=test, TESTING=1, the console mail sender and every
# outside service blanked. A developer's .env points at a live mail provider, and without
# this every E2E signup would attempt a real send to a made-up address. The console sender
# is also what makes the activation link readable below.
. "$PROJECT_ROOT/scripts/ci/test-env.sh"
export DATABASE_URL="postgresql://$DB_USER:$DB_PASS@localhost:$DB_PORT/$DB_NAME"
export SECRET_KEY="e2e-local-test-secret-key"
# E2E signs up under a synthetic domain with no DNS records, so the address policy's
# resolver check is switched off for this run.
export MX_CHECK_ENABLED="false"
# Forced off for the same reason: a developer's .env may switch the assistant on, and its
# routes call the vector database and the model endpoints, which an E2E run must not touch.
export ASSISTANT_ENABLED="false"
# Activation links are built from this, so they point at the app Playwright drives.
export FRONTEND_BASE_URL="https://localhost:$E2E_PORT"
export API_PUBLIC_URL="http://localhost:$E2E_API_PORT"
# The Playwright helper reads each activation link back out of the API's stdout, which
# is the only place one exists, since the flow deliberately keeps it out of the response.
# PYTHONUNBUFFERED because stdout to a file is block-buffered: without it a link can
# sit unwritten in an 8 KiB buffer for the whole run.
export E2E_API_LOG="${E2E_API_LOG:-/tmp/become-e2e-api-$E2E_API_PORT-$$.log}"
export PYTHONUNBUFFERED=1
: > "$E2E_API_LOG"
echo "  API log: $E2E_API_LOG"

# The documentation screenshots photograph the example project, and that project only
# seeds when the demo expert pool exists. The pool is created by a MIGRATION, while the
# test profile builds its schema with `create_all`, which makes tables and no rows. So
# this mode runs migrations first; without them the seed is skipped, the account opens
# on an empty project list, and the failure reads as a missing link rather than as a
# missing pool. Only this mode, so the other three keep the schema they were written
# against.
if [ "$MODE" = "docs" ]; then
  echo "  Running migrations (the example project's expert pool comes from one)..."
  uv run --project "$PROJECT_ROOT" alembic upgrade head >> "$E2E_API_LOG" 2>&1 || {
    echo "  ERROR: migrations failed"; tail -n 20 "$E2E_API_LOG"; exit 1;
  }
fi

# /health answers with the version, so a value of this run tells its API from any other server.
RUN_VERSION="e2e-$$-$RANDOM"
CORS_ORIGINS="[\"https://localhost:$E2E_PORT\"]" \
API_VERSION="$RUN_VERSION" \
DEBUG="false" \
  uv run --project "$PROJECT_ROOT" uvicorn api.main:app \
    --host 127.0.0.1 --port "$E2E_API_PORT" \
    --log-level warning > "$E2E_API_LOG" 2>&1 &
API_PID=$!

# The port may have gone to another server since it was found free, on either loopback address,
# so only an answer with this run's version counts. The tests shorten the wait with E2E_API_TRIES.
tries="${E2E_API_TRIES:-30}"
for i in $(seq 1 "$tries"); do
  body="$(curl -s --noproxy "*" --max-time 2 "http://localhost:$E2E_API_PORT/api/v1/health" || true)"
  case "$body" in
    *"\"$RUN_VERSION\""*)
      echo "  API server ready"
      break
      ;;
  esac
  if ! kill -0 "$API_PID" 2>/dev/null; then
    echo "  ERROR: API server stopped while starting"
    tail -n 40 "$E2E_API_LOG"
    exit 1
  fi
  if [ "$i" -eq "$tries" ]; then
    if [ -n "$body" ]; then
      echo "  ERROR: another server answers on port $E2E_API_PORT; stop that process first"
    else
      echo "  ERROR: API server failed to start"
    fi
    tail -n 40 "$E2E_API_LOG"
    exit 1
  fi
  sleep 2
done

# 3. Run E2E tests
echo "[3/3] Running E2E tests..."
echo ""

BACKEND_EXIT=0
PLAYWRIGHT_EXIT=0
VISUAL_EXIT=0
DOCS_EXIT=0

# Backend E2E (pytest + httpx)
if [ "$MODE" = "all" ] || [ "$MODE" = "backend" ]; then
  echo "--- Backend E2E (httpx) ---"
  cd "$PROJECT_ROOT"
  # -n 0 opts out of the shared -n logical: the workers would share one uvicorn and
  # one Postgres, and the client's 10s timeout in tests/e2e/conftest.py is exceeded.
  uv run pytest tests/e2e/ -v -m e2e --no-cov -n 0 "$@" || BACKEND_EXIT=$?
  echo ""
fi

# Playwright E2E (functional tests: chromium, firefox, webkit)
if [ "$MODE" = "all" ] || [ "$MODE" = "playwright" ]; then
  echo "--- Playwright E2E ---"
  cd "$PROJECT_ROOT/frontend"
  projects="--project=chromium --project=firefox --project=webkit"
  for argument in "$@"; do
    case "$argument" in
      --project|--project=*) projects="" ;;
    esac
  done
  # Unquoted on purpose: three words, or none.
  # shellcheck disable=SC2086
  npx playwright test $projects "$@" || PLAYWRIGHT_EXIT=$?
  echo ""
fi

# Visual regression (Chromium only, requires baseline screenshots)
if [ "$MODE" = "all" ] || [ "$MODE" = "visual" ]; then
  echo "--- Visual Regression ---"
  cd "$PROJECT_ROOT/frontend"
  npx playwright test --project=visual-regression || VISUAL_EXIT=$?
  echo ""
fi

# Documentation screenshots. Never part of `all`: it writes PNGs into docs/user/img/
# rather than checking anything, so it runs only when asked for by name.
if [ "$MODE" = "docs" ]; then
  echo "--- Documentation Screenshots ---"
  cd "$PROJECT_ROOT/frontend"
  npx playwright test --project=docs-screenshots || DOCS_EXIT=$?
  echo ""
fi

# Report
echo "=== Results ==="
if [ "$MODE" = "all" ] || [ "$MODE" = "backend" ]; then
  if [ $BACKEND_EXIT -eq 0 ]; then
    echo "  Backend E2E:      PASSED"
  else
    echo "  Backend E2E:      FAILED (exit code: $BACKEND_EXIT)"
  fi
fi
if [ "$MODE" = "all" ] || [ "$MODE" = "playwright" ]; then
  if [ $PLAYWRIGHT_EXIT -eq 0 ]; then
    echo "  Playwright E2E:   PASSED"
  else
    echo "  Playwright E2E:   FAILED (exit code: $PLAYWRIGHT_EXIT)"
  fi
fi
if [ "$MODE" = "all" ] || [ "$MODE" = "visual" ]; then
  if [ $VISUAL_EXIT -eq 0 ]; then
    echo "  Visual Regression: PASSED"
  else
    echo "  Visual Regression: FAILED (exit code: $VISUAL_EXIT)"
  fi
fi
if [ "$MODE" = "docs" ]; then
  if [ $DOCS_EXIT -eq 0 ]; then
    echo "  Docs screenshots: WRITTEN"
  else
    echo "  Docs screenshots: FAILED (exit code: $DOCS_EXIT)"
  fi
fi

# Exit with failure if any suite failed
# `DOCS_EXIT` belongs in this list even though the docs mode writes files rather than
# checking anything. Left out, a failed screenshot run still printed "All E2E tests
# passed!" and exited 0, which is how a missing picture reaches a pull request.
if [ "$BACKEND_EXIT" -eq 0 ] && [ "$PLAYWRIGHT_EXIT" -eq 0 ] && [ "$VISUAL_EXIT" -eq 0 ] \
   && [ "$DOCS_EXIT" -eq 0 ]; then
  echo ""
  echo "All E2E tests passed!"
  exit 0
fi

exit 1
