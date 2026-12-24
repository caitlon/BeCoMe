#!/usr/bin/env bash
set -euo pipefail

# Local CI pipeline runner, mirroring .github/workflows/ci.yml
#
# Usage:
#   ./scripts/ci/ci-local.sh              # full pipeline: lint + test + e2e
#   ./scripts/ci/ci-local.sh lint         # linting only
#   ./scripts/ci/ci-local.sh test         # unit + integration tests (no Docker)
#   ./scripts/ci/ci-local.sh e2e          # all E2E tests (backend + Playwright, needs Docker)
#   ./scripts/ci/ci-local.sh e2e-backend  # backend E2E only (pytest + httpx, needs Docker)
#   ./scripts/ci/ci-local.sh e2e-pw       # Playwright E2E only (needs Docker)
#   ./scripts/ci/ci-local.sh fast         # lint + test (no Docker needed)
#   ./scripts/ci/ci-local.sh smoke        # post-deployment smoke test
#   ./scripts/ci/ci-local.sh sonar        # SonarCloud analysis (full project)
#   ./scripts/ci/ci-local.sh sonar src    # SonarCloud analysis (specific module)
#   ./scripts/ci/ci-local.sh mutmut       # mutation testing on src/

PROJECT_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

run_lint() {
  echo "=== Lint ==="
  cd "$PROJECT_ROOT"
  uv run ruff format --check .
  uv run ruff check .
  uv run python scripts/ci/check_ascii_comments.py
  uv run python scripts/ci/check_exact_pins.py
  uv run lint-imports
  uv run bandit -c pyproject.toml -r src api --severity-level medium
  uv run mypy src/ api/
  uv run detect-secrets-hook --baseline .secrets.baseline $(git ls-files -- ':!:migrations' ':!:frontend/src/i18n' ':!:uv.lock' ':!:frontend/package-lock.json')
  cd "$PROJECT_ROOT/frontend"
  npm run lint
  npm run typecheck
  echo ""
  echo "Lint passed."
}

run_test() {
  echo "=== Tests (unit + integration) ==="
  cd "$PROJECT_ROOT"
  # A subshell, so the test environment reaches pytest and not the frontend steps below.
  (
    . "$PROJECT_ROOT/scripts/ci/test-env.sh"
    SECRET_KEY=test-secret-key \
      uv run pytest tests/unit/ tests/integration/ \
        --cov --cov-report=term-missing
  )
  cd "$PROJECT_ROOT/frontend"
  npm run test:run
  env -u VITE_ASSISTANT_ENABLED npm run build
  "$PROJECT_ROOT/scripts/ci/check-assistant-bundle.sh" "$PROJECT_ROOT/frontend/dist" absent
  VITE_ASSISTANT_ENABLED=true npm run build
  "$PROJECT_ROOT/scripts/ci/check-assistant-bundle.sh" "$PROJECT_ROOT/frontend/dist" present
  "$PROJECT_ROOT/scripts/ci/check-prerender.sh"
  npm run size
  echo ""
  echo "Tests passed."
}

run_e2e() {
  echo "=== E2E ==="
  "$PROJECT_ROOT/scripts/ci/e2e-local.sh"
}

run_e2e_backend() {
  echo "=== E2E (backend only) ==="
  "$PROJECT_ROOT/scripts/ci/e2e-local.sh" backend
}

run_e2e_playwright() {
  echo "=== E2E (Playwright only) ==="
  "$PROJECT_ROOT/scripts/ci/e2e-local.sh" playwright
}

cd "$PROJECT_ROOT"

# Bring the environment to uv.lock first. A plain `uv run` syncs the base dependencies only,
# and the test and lint tools live in the `dev` extra, so without this a long-lived checkout
# keeps whatever versions it had at its last full sync. --locked fails on a lock that is
# behind pyproject.toml, as in CI; --inexact keeps packages installed by hand. `smoke` uses
# curl only, and an unknown mode only prints the usage, so neither syncs.
case "${1:-all}" in
  lint | test | e2e | e2e-backend | e2e-pw | fast | sonar | mutmut | all)
    uv sync --locked --all-extras --inexact --quiet
    ;;
esac

case "${1:-all}" in
  lint)        run_lint ;;
  test)        run_test ;;
  e2e)         run_e2e ;;
  e2e-backend) run_e2e_backend ;;
  e2e-pw)      run_e2e_playwright ;;
  fast)        run_lint; run_test ;;
  smoke)       "$PROJECT_ROOT/scripts/ci/smoke-test.sh" "${@:2}" ;;
  sonar)       "$PROJECT_ROOT/scripts/ci/sonar-local.sh" "${@:2}" ;;
  mutmut)      "$PROJECT_ROOT/scripts/ci/mutmut-run.sh" "${@:2}" ;;
  all)         run_lint; run_test; run_e2e ;;
  *)
    echo "Usage: $0 {lint|test|e2e|e2e-backend|e2e-pw|fast|smoke|sonar|mutmut|all}"
    exit 1
    ;;
esac
