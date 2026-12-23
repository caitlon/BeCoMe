# Code quality report

## Contents

- [Summary](#summary)
- [Running checks](#running-checks)
- [Coverage by module](#coverage-by-module)
- [Test breakdown](#test-breakdown)
- [Mutation testing](#mutation-testing)
    - [Results by module](#results-by-module)
    - [Surviving mutants](#surviving-mutants)
    - [Running](#running)
- [Performance testing](#performance-testing)
- [Production performance](#production-performance)
- [Configuration](#configuration)

## Summary

Measured on 2026-12-23 at `dev` commit `2ec71f0d`. Two machines give the figures, and each row names its own:

- **CI**: run [51316828167](https://github.com/caitlon/BeCoMe/actions/runs/51316828167) of the CI workflow on that commit (2026-12-23). It is the one machine with everything the full backend run needs: `pg_ctl` from PostgreSQL 16, the pgvector extension next to it, and a Docker daemon.
- **Local**: a macOS machine on 2026-12-23, with PostgreSQL 16 and Docker but without pgvector.

| Check | Status | Result | Machine |
|-------|--------|--------|---------|
| mypy (strict) | Pass | No errors in 153 files (`src/` and `api/`) | CI |
| ruff check | Pass | No issues | CI |
| ruff format | Pass | All files formatted | CI |
| pytest, unit and integration | Pass | 14788 collected: 14787 passed, 1 skipped | CI |
| pytest, end-to-end | Pass | 61 collected, 61 passed | CI |
| coverage | Pass | 100% on `src/` (160 statements), and 99.27% on `src/` and `api/` together (11323 statements, 83 uncovered). CI fails the run below 98% | CI |
| Vitest | Pass | 3466 tests in 166 files: 3464 passed, 2 expected to fail | CI |
| Playwright | Listed | 325 tests in six projects (see [Test breakdown](#test-breakdown)) | Local |

The one skip in CI is `test_refuses_an_excluded_page_spelled_in_another_case` in `tests/unit/api/assistant/rag/test_loaders.py`, which skips on a case-sensitive filesystem. On macOS it runs and passes. The two Vitest tests expected to fail are `it.fails` cases in `frontend/tests/network-guard.test.ts` and `frontend/tests/network-guard.node.test.ts`: each makes a request and swallows the refusal, so it passes only while the `afterEach` hook in `frontend/tests/setup.ts` fails it.

With fewer services, more of the backend run skips. Measured locally with the pytest command under [Running checks](#running-checks):

| Missing | Skipped | Passed | Coverage |
|---------|---------|--------|----------|
| pgvector | 22: the three assistant files that need it (`test_assistant_store.py`, `test_assistant_pipeline.py` and `test_assistant_retrieval.py` in `tests/integration/api/`) | 14766 | 99.12% (100 uncovered) |
| pgvector and `pg_ctl` | 101: all seven PostgreSQL files | 14687 | 99.12%, the same uncovered lines |
| a Docker daemon | 7: the `TestOriginLockInNginx` items in `tests/integration/test_frontend_origin_lock.py`, counted with `--collect-only` | not run | not run |

The local machine is macOS, where the loader test that CI skips runs and passes. On a case-sensitive filesystem, as on Linux, it skips too, so each of the first two rows there has one skip more and one pass fewer. To take `pg_ctl` off `PATH`, drop every directory that holds one (Homebrew puts one in `/opt/homebrew/bin` as well), and check that `command -v pg_ctl` prints nothing. Keep `node` on it, which Homebrew installs in the same directory: without it the 12 tests of `tests/unit/scripts/ci/test_check_prerender.py` skip as well.

## Running checks

```bash
uv run mypy src/ api/
uv run ruff check .
uv run ruff format --check .
(. scripts/ci/test-env.sh; SECRET_KEY=test-secret-key-for-ci uv run pytest tests/unit/ tests/integration/ --cov --cov-fail-under=98 --cov-report=term-missing)
```

These are the commands of the `Quality / Lint Python` and `Tests / Python` jobs in `.github/workflows/ci.yml`, and they give the figures above on the machine each row names. `scripts/ci/test-env.sh` exports the variables of `tests/test.env`, the list CI pins, so they keep their pinned values whatever a local `.env` says. `addopts` in `pyproject.toml` adds `--cov` to every run, and `source_dirs` under `[tool.coverage.run]` names the two packages, so a plain `uv run pytest` measures both too. The mypy run of `Quality / Lint Python` leaves `examples/` out. `uv run mypy examples/` passes on its own (12 files, local).

## Coverage by module

`src/`, from CI run 51316828167:

| Module | Statements | Coverage |
|--------|------------|----------|
| calculators/become_calculator.py | 28 | 100% |
| exceptions.py | 4 | 100% |
| interpreters/likert_interpreter.py | 24 | 100% |
| models/become_result.py | 24 | 100% |
| models/expert_opinion.py | 32 | 100% |
| models/fuzzy_number.py | 48 | 100% |
| **Total** | **160** | **100%** |

The four `__init__.py` files of `src/` hold no statements. The 83 lines the same run leaves uncovered all sit in `api/`:

| File | Uncovered lines |
|------|-----------------|
| `api/auth/revocation_store.py` | 18 |
| `api/db/error_text.py` | 9 |
| `api/assistant/agent/list_numbering.py` | 6 |
| `api/assistant/rag/corpus.py` | 6 |
| `api/routes/auth.py` | 5 |
| `api/assistant/agent/checks.py` | 4 |
| `api/assistant/rag/chunkers.py` | 4 |
| `api/services/user_cache.py` | 4 |
| `api/assistant/rag/retrieval.py` | 3 |
| `api/assistant/agent/masking.py` | 2 |
| `api/assistant/rag/loaders.py` | 2 |
| `api/auth/jwt.py` | 2 |
| `api/auth/login_throttle.py` | 2 |
| `api/config.py` | 2 |
| `api/error_hooks.py` | 2 |
| `api/middleware/body_size.py` | 2 |
| 10 other files, one line each | 10 |
| **Total** | **83** |

The line numbers are in the `Missing` column of the run's coverage output, which `--cov-report=term-missing` prints. HTML report: `uv run pytest --cov-report=html` generates `htmlcov/index.html`.

## Test breakdown

An item is one test function, or one case of a parametrized test. Collected locally at `2ec71f0d`, the unit tier holds 13140 items and the integration tier 1648, together the 14788 that CI collects.

Unit tests cover models, calculators, interpreters, utilities, and API components (auth, schemas, services, middleware, logging). Integration tests validate core calculations against Excel reference data for all three case studies and test API routes with a real database. End-to-end tests (61 items) exercise full API workflows. They skip on a machine without a live PostgreSQL and API server, and CI runs them. The frontend adds the Vitest tests in the summary, which CI holds to coverage thresholds of 98% statements, 95% branches, 97% functions and 98% lines (`frontend/vitest.config.ts`), and 325 Playwright tests in six projects: `chromium`, `firefox` and `webkit` run 99 each, `wcag-audit` 16, `visual-regression` 9 and `docs-screenshots` 3. CI runs every project but `docs-screenshots`. The 15 tests of the two assistant specs (`e2e/assistant-*.spec.ts`) need a build with the assistant panel, so CI runs them in chromium in a shard of their own, and they skip in the other shards. Firefox skips one test more, the skip-link focus check in `e2e/accessibility.spec.ts`, because headless Firefox on CI does not focus the page. Edge cases include a single expert, identical opinions, empty lists, and boundary values.

The Tests badge in `README.md` counts passed tests: the backend unit and integration run (14787), the end-to-end tier (61) and Vitest (3464), 18312 in all, from CI run 51316828167. Playwright is not in it. The Coverage badge shows the `src/` and `api/` figure, 99%.

Each count has its command, run from the repository root unless it says `frontend/`:

- A collection counts items and runs nothing: `uv run pytest tests/unit/ --collect-only -q -n 0 --no-cov`, the same for `tests/integration/`, and `uv run pytest tests/e2e/ -m e2e --collect-only -q -n 0 --no-cov`. `-n 0 --no-cov` keeps `addopts` from starting workers and coverage for a listing.
- A run counts passed and skipped tests: the pytest command under [Running checks](#running-checks) for the unit and integration tiers, and `uv run pytest tests/e2e/ -v -m e2e --no-cov -n 0` with the API server and PostgreSQL up for the end-to-end tier.
- `npx vitest run` in `frontend/` runs the Vitest tests and counts passed and expected failures apart.
- `npx playwright test --list` in `frontend/` lists the Playwright tests of every project without running them, and `--project=<name>` lists one.

Logging has its own guard in six parts. `tests/unit/api/test_logging_events.py` asserts that each refusal, external call, and read emits the record it promises, at the level it promises. Several of those tests assert on what is *absent*. A CSRF record must not carry the token it just compared, and a throttle record must not carry the account it throttled. `tests/unit/api/test_logging_pii.py` walks the syntax tree of every module under `api/` and fails on an `extra` field whose name contains one of a list of credential and identifier name parts kept in `tests/log_field_guard.py` (such as `password`, `token`, `email` and `api key`) unless the exact name is allowed there with its reason. A part of several words matches in any spelling (`api_key`, `x-api-key`, `apiKey`), and a few ordinary words that hold `otp` or `phone`, such as `footprint`, pass. It reads the field names written in the call, behind `extra=<name>` or a `**` spread (every binding and constant-key store of the name, an enclosing function's included), in a function of the same module the call or the spread uses, and in the `**kwargs` of a private helper through its calls written as `f(...)`, `self.f(...)` or `cls.f(...)` in the module, where any other reference to the helper fails. It reads the dicts written inside a value the same way, at any depth, in lists, tuples, comprehensions and `dict(...)` calls and behind names. It also fails on an `extra` it cannot read, such as a parameter, an attribute, a call into another module, a computed key at any depth, a name that a loop, an import, an `except` or a `match` binds, or a dict that is aliased, passed to a call or used through any method that is not a known read, unless the expression is listed there with the number of places it stands in and the reason it is safe, and on a listed name or expression that no longer exists. A nested value that it cannot follow to a dict passes this check. The rule in `docs/security.md` therefore does not depend on a reviewer noticing it, within these limits. `tests/log_field_guard.py` adds a third, for what the source does not show: while pytest runs, it reads the fields of every record an `api` logger emits, at every level and at every depth of dicts, other collections, dataclasses and models, and fails the test that emitted a forbidden name. A record that no test emits is not read. `tests/unit/api/test_api_invariants.py` adds a fourth, that every literal `logger.<level>(...)` call under `api/` passes an `event`. It also checks that a route, or a dependency in `api/dependencies.py` or `api/current_user.py`, logs before raising `HTTPException`. `tests/unit/api/assistant/test_logger_calls.py` adds a fifth, for the assistant: every logger call there takes a literal message, and every traceback or stack written into a record carries a comment that says why. `tests/unit/api/test_exception_text_in_logs.py` adds a sixth, for all of `api/`. It lets a caught exception reach a text-writing call only as `exc_info` on a logger call, as its type name, as `raised_at(...)` or through two listed reading functions. It refuses every other use, and the `traceback` and `sys` reads of the current exception. It also refuses the text of a caught exception in the message of a new one, except in a listed call. The lists are in `docs/security.md`.

## Mutation testing

Run date: 2026-11-23, against commit `c17652cc`.

Mutation testing measures test suite quality. mutmut introduces small code changes called mutants, replacing `+` with `-` and `<=` with `<`, and swapping constants. It then checks whether the existing tests detect each change. A "killed" mutant means the tests caught the defect. A "survived" mutant means they did not.

| Metric | Value |
|--------|-------|
| Tool | mutmut 3.8.1 |
| Target | `src/` (core library) |
| Tests run against each mutant | `tests/unit/models`, `tests/unit/calculators`, `tests/unit/interpreters`, `tests/integration/test_excel_reference.py`, `tests/integration/test_data_loading.py` |
| Total mutants | 237 |
| Killed | 204 |
| Survived | 33 |
| Timeout | 0 |
| **Raw mutation score** | **86.1%** |

Raw mutation score = killed / (killed + survived + timeout + suspicious + segfault). Only killed and survived mutants occurred in this run.

### Results by module

| Module | Total | Killed | Survived | Kill rate |
|--------|-------|--------|----------|-----------|
| `models.fuzzy_number` | 58 | 56 | 2 | 97% |
| `models.become_result` | 28 | 26 | 2 | 93% |
| `models.expert_opinion` | 23 | 22 | 1 | 96% |
| `calculators.become_calculator` | 52 | 43 | 9 | 83% |
| `interpreters.likert_interpreter` | 76 | 57 | 19 | 75% |

Only the modules that mutmut generated mutants for are listed. The arithmetic of the calculator and the model classes is covered well: every survivor in `become_calculator` and `fuzzy_number` sits in the operation name of an error message, an error message or a hash function, none in a calculation.

### Surviving mutants

Each of the 33 survivors was read with `mutmut show` and sorted by what the change does:

| Category | Count | Example | Excluded from the effective score? |
|----------|-------|---------|-------------|
| Likert recommendation text values | 15 | `"Policy is recommended with minor adjustments"` becomes upper case, lower case or wrapped in `XX` | Yes |
| Operation name in the empty-opinions error message | 9 | `"arithmetic mean"` becomes `None`, upper case or wrapped in `XX` | Yes |
| `__str__` text of `BeCoMeResult` | 2 | `'even'` and `'odd'` wrapped in `XX` | Yes |
| Error message of `FuzzyTriangleNumber.average` | 1 | `"Cannot average empty list of fuzzy numbers"` | Yes |
| Fallback text for a Likert value outside the decision map | 4 | `f"Unknown ({likert_value})"` becomes `None` | No |
| `__hash__` of `ExpertOpinion` and `FuzzyTriangleNumber` | 2 | `hash((...))` becomes `hash(None)` | No |

27 of 33 survivors are excluded from the effective score. They change a string literal that only appears in a recommendation, an error message or a `__str__` output, and no computed result changes. The 15 recommendation strings are returned by the API, but no test asserts the exact wording (the interpreter test checks one keyword, ignoring case) and the UI shows its own translated copy instead. Writing tests that assert the exact wording would add maintenance cost without improving defect detection.

The other 6 change what the code does, and the tests do not check it:

- The two fallback branches in `LikertDecisionInterpreter` (`_get_decision_text` and `_get_recommendation`) are reached only when a custom Likert scale contains a value that is not in the built-in map. The mutants make them return `None` instead of a string. No test uses such a scale.
- The two `__hash__` mutants make every instance hash to the same value. Equal objects still hash equally, so sets and dictionaries stay correct, but they would degrade to linear lookups. No test compares a hash with the hash of the field tuple.

**Effective mutation score** (excluding the 27 string mutants): 204 / (237 − 27) = 204 / 210 = **97.1%**.

### Running

```bash
./scripts/ci/mutmut-run.sh                # full mutation run, then the summary
./scripts/ci/mutmut-run.sh results        # summary from the existing mutants/ output
./scripts/ci/mutmut-run.sh detail         # surviving mutants, grouped by module
./scripts/ci/mutmut-run.sh detail <name>  # the diff of one surviving mutant
```

The summary lists the mutants by status (killed, survived, timeout and the rest) and the mutation score. mutmut keeps its state in the git-ignored `mutants/` directory, and the settings are in `[tool.mutmut]` in `pyproject.toml`. The same modes are available through `./scripts/ci/ci-local.sh mutmut`. `mutmut run` reuses the results in `mutants/`, so after changing tests delete it with `rm -rf mutants/` for a fresh measurement, or rerun one mutant with `uv run mutmut run <name>`.

## Performance testing

Run date: 2026-02-22. The commit it ran against no longer resolves in this repository's history, so the figures below are a point-in-time measurement rather than something you can reproduce exactly.

| Endpoint | Experts | Avg (ms) | Median (ms) | P95 (ms) | P99 (ms) | RPS |
|----------|---------|----------|-------------|----------|----------|-----|
| /api/v1/calculate | 10 | 2.3 | 2 | 4 | 9 | 16.0 |
| /api/v1/calculate | 100 | 2.8 | 2 | 5 | 8 | 9.9 |
| /api/v1/calculate | 1000 | 7.4 | 7 | 12 | 28 | 2.9 |
| /api/v1/health | - | 1.9 | 1 | 3 | 10 | 3.2 |

Environment: macOS (Apple Silicon), Python 3.13, PostgreSQL 16 (Docker), 10 concurrent users, 60s run.
Tool: Locust 2.43.3, the version `uv.lock` resolved on the run date; `pyproject.toml` pins a newer one now. Total requests: 1863, failures: 0.

```bash
# Start API server
SECRET_KEY=test-key TESTING=1 uv run uvicorn api.main:app --port 8000

# Run benchmark (separate terminal); the route needs a signed-in user, so give the
# run a verified account
export BECOME_LOAD_EMAIL=<email> BECOME_LOAD_PASSWORD=<password>
uv run locust -f tests/performance/locustfile.py \
    --host http://localhost:8000 --headless \
    --users 10 --spawn-rate 2 --run-time 60s --csv results
```

## Production performance

Run date: 2026-02-22 | Environment: Railway (Hobby), europe-west4, Cloudflare proxy

| Endpoint | Avg TTFB (ms) | Min (ms) | Max (ms) |
|----------|---------------|----------|----------|
| /api/v1/health | 417 | 222 | 534 |
| /api/v1/calculate (10 experts) | 437 | 210 | 504 |

Measured from Prague (CZ) via Cloudflare edge (PRG) → Railway (europe-west4, NL). TTFB includes network latency (~20ms round-trip), Cloudflare proxy overhead, and TLS negotiation. Actual compute time remains ~2-3ms per request. The difference from local benchmarks is purely network overhead.

## Configuration

mypy runs in strict mode (`pyproject.toml`). ruff enforces pycodestyle, pyflakes, isort, bugbear, naming conventions, pyupgrade, bandit, flake8-simplify, and its own ruff-specific rules. It also refuses commented-out code, a `type: ignore` or `noqa` that names no rule, and TODO, FIXME, XXX and HACK comments. Line length is 100 characters.
