# BeCoMe test suite

Tests for the BeCoMe implementation: unit and integration tiers that run by default, plus
end-to-end tests that skip unless a server and PostgreSQL are up. Coverage is 100% on the core
library and 99% overall, and CI fails the run below 98%. The current counts, with the commit and
the machine they were measured on, are in the
[quality report](https://docs.becomify.app/quality-report/).

## Contents

- [Overview](#overview)
- [Running tests](#running-tests)
- [Code coverage](#code-coverage)
- [Test structure](#test-structure)
- [Frontend tests](#frontend-tests)
- [Writing tests](#writing-tests)
- [Keeping tests on this machine](#keeping-tests-on-this-machine)
- [Related documentation](#related-documentation)

## Overview

Unit tests cover models, calculators, interpreters, the loader of the case data, and API components in isolation. A unit test never opens a database, in a test or in its fixtures: `tests/unit/conftest.py` fails a connection checked out of a SQLAlchemy pool or opened with `sqlite3`, `psycopg` or `psycopg2`, and fails the test at teardown when the code under test swallowed the refusal. A unit test may still build an engine, which does not connect. One that needs a database goes in `tests/integration`. Integration tests validate core results against the original Excel implementation (tolerance: 0.001) and drive the API routes against a database. That database is in-memory SQLite. The engine fixture turns on `PRAGMA foreign_keys`, so the `ondelete` rules declared on the models are enforced here too. A broken CASCADE or a missing RESTRICT goes red on this tier rather than waiting for Postgres. A smaller tier runs against a real PostgreSQL and covers what SQLite cannot express: `tests/integration/api/db/test_postgres_integration.py` and, beside it, `test_account_deletion_postgres.py`, `test_migrations.py`, `test_one_redemption_per_link.py`, `test_sanitized_text_length.py` and `test_migration_unescape_stored_text.py`, `test_project_list_cursor.py` and `test_response_timestamps.py` in `tests/integration/api/routes/`, and `test_assistant_store.py`, `test_assistant_pipeline.py` and `test_assistant_retrieval.py` in `tests/integration/api/`, which also need pgvector. They skip when `pg_ctl` is not on `PATH`; in the two route files that holds for the PostgreSQL classes only. They share one server for each test process, started by the fixtures in `tests/integration/api/conftest.py`. A test takes a database of its own from it, empty (`postgresql`) or with the tables of the models (`postgresql_with_schema`). The server stops at the end of the run. A killed run leaves its servers behind, and the next run in the same temp folder stops them before it starts its own. Each test process holds a lock until it ends, which is how `tests/shared/postgres_servers.py` tells a dead run from a live one. The nginx origin-lock tests (`TestOriginLockInNginx` in `tests/integration/test_frontend_origin_lock.py`) run the real nginx image and skip when `docker` is not on `PATH` or no Docker daemon answers. Both skips are expected on a machine without them; in CI the `python-tests` job checks for `pg_ctl`, pgvector and a Docker daemon before the run and fails instead of letting these tests skip. End-to-end tests exercise full API workflows. All tests follow the GIVEN-WHEN-THEN pattern.

## Running tests

```bash
uv run pytest                          # unit + integration (see testpaths)
uv run pytest tests/unit/              # unit tests only
uv run pytest tests/integration/       # integration tests only
uv run pytest tests/e2e/ -n 0          # end-to-end, needs a live server
uv run pytest -v                       # verbose output
uv run pytest -x                       # stop on first failure
uv run pytest -n 0                     # serial, for a readable traceback
```

The suite runs in parallel by default: `-n logical` sits in `addopts`. It reads
`logical` rather than `auto` because xdist resolves `auto` to *physical* cores, and
the CI runner is a hyperthreaded VM with four logical cores over two physical ones,
so `auto` ran the suite on half of it. To use a different worker count on one
machine, set `PYTEST_XDIST_AUTO_NUM_WORKERS`; xdist reads that before it looks at
the hardware, so it overrides `logical` without touching the shared `addopts`.

How many workers is worth measuring rather than guessing, and half the cores is a
tempting guess that does not hold here. On a copy of the tree on local disk, 1,727
tests, two passes agreeing within two seconds: serial 169s, four workers 57s, six
44s, eight 41s, twelve 44s. The curve is flat from six to twelve with a shallow best at eight,
so dropping to six buys nothing. Set `PYTEST_XDIST_AUTO_NUM_WORKERS=8` on a
twelve-core machine and leave `addopts` alone.

**Name the directories, do not pass `tests/`.** xdist hands tests to workers in
collection order, and running the integration tier before the unit tier costs half
again as long: 72s against 48s for the same 1,727 tests on eight workers. Passing
the `tests/` root walks the directories alphabetically, which puts `integration`
first, so `pytest tests/` pays that every time. `testpaths` names the two in the
fast order, which is why a bare `uv run pytest` does not.

A full garbage collection walks every tracked object, and the modules and items of the
whole suite are most of them: 130 ms for one full collection on an M3 Max. The root
`tests/conftest.py` therefore freezes the heap once the tests are collected
(`pytest_collection_finish`), and later collections walk only what was made after that
(`tests/unit/test_frozen_heap.py` checks it).
The growth check (`tests/shared/timing.py`) collects before each timed run and freezes
the heap once more at its start, because the heap grows again while the tests run.
`tests/unit/test_timing.py`, with about 480 timed runs, took 67 s without a freeze and
takes 4 s now.

An API test signs up and signs in, and one bcrypt hash or check at the application's
cost of 12 takes 0.2 s. The root `tests/conftest.py` gives `bcrypt.gensalt` the lowest
cost, 4, as its default (`tests/shared/password_cost.py`), which takes 0.001 s.
`tests/integration/api/test_eval_answers.py` takes 17 s instead of 86 s. A cost that the
code names still counts, and `tests/unit/api/auth/test_password.py` checks that the
application itself hashes at 12. A server started outside pytest, such as
the one the end-to-end tests call, keeps that cost.

Two more things shape these numbers. Nothing is byte-compiled unless you ask:
`uv sync` does not do it, so every worker recompiles all of site-packages on every
run, worth about a tenth of the wall clock (eight workers: 42s against 36s). CI
sets `UV_COMPILE_BYTECODE`, which costs one second there. Locally the cache Python
writes on the first run does the same job, and `PYTHONPYCACHEPREFIX` decides where
it lands: point it outside the tree and the checkout keeps no `__pycache__` of its
own. It buys no speed on a fresh worktree -- the prefix mirrors the absolute source
path, so a new one starts cold either way. And a timing taken while another suite
runs on the same machine measures nothing: check `ps` first.

Use `-n 0` in two cases. The first is reading one failure closely, because worker
output interleaves. The second is any small selection: a single file costs more to
distribute than to run, 5.5 seconds against 3.0 for
`tests/unit/models/test_fuzzy_number.py`.

The end-to-end tests need `-n 0`, which `.github/workflows/ci.yml` and
`scripts/ci/e2e-local.sh` both pass. They share one uvicorn process and one
database, so workers queue behind each other until the client's ten-second timeout
in `tests/e2e/conftest.py` starts firing. At twelve workers a quarter of them
failed that way. At four they all passed.

`scripts/ci/e2e-local.sh` takes a mode: `all`, `backend`, `playwright`, `visual`, or
`docs`. The last one is not a test. It runs the `docs-screenshots` Playwright project,
which photographs the app into `docs/user/img/` for the documentation site, and it is
deliberately outside `all` because it writes files rather than checking anything.

Two things about that mode are worth knowing before changing it. It runs
`alembic upgrade head` first, which the other modes do not: the example project it
photographs only seeds when the demo expert pool exists, and that pool is created by a
migration while the test profile builds its schema with `create_all`. Without the
migration the seed is skipped, and the failure reads as a missing link on an empty
project list rather than as a missing pool. And its screenshots are not the ones in
`visual-regression.spec.ts-snapshots`: those are baselines compared exactly (no allowance)
rendered on Linux, these are illustrations, and keeping them apart stops the
documentation from dictating what the regression suite checks.

Passing `-n 0` in those two places is not enough on its own, because `addopts`
applies to every invocation: a plain `pytest tests/` sweeps the directory in at
full width. So `pytest_collection_modifyitems` in `tests/e2e/conftest.py` skips
these tests outright whenever the run is distributed. Without it that command paid
ten reconnect attempts per worker with the stack down, and a cascade of timeouts
with it up. Anything new that drives the live stack belongs in this directory, or
needs the same guard.

Each run takes its own app and API ports, and each checkout has its own database
container, so two checkouts can run side by side without testing each other's code. In one
checkout run one at a time, because a second run removes the database of the first. The
script picks free ports and prints them with the folder it runs from. `E2E_PORT` (app) and
`E2E_API_PORT` (API) name them instead, and the script stops if a named port is taken.

Arguments after `playwright` go to Playwright, and after `backend` to pytest. Without a
`--project` of your own, Playwright runs chromium, firefox and webkit:

```bash
./scripts/ci/e2e-local.sh playwright --project=firefox --repeat-each=30 --workers=2 e2e/turnstile.spec.ts
./scripts/ci/e2e-local.sh backend -k invitation
```

A bare `npx playwright test` in `frontend/` serves the app on 8080 and refuses to start when
something already answers there. Outside CI it also refuses an API on 8000 that it did not
start. To test against an API you started yourself, set `E2E_API_PORT=8000`.

## Code coverage

```bash
uv run pytest --cov-report=term-missing
uv run pytest --cov-report=html                     # generates htmlcov/
```

Current coverage: 100% on `src/`, and 99% across `src/` and `api/` together. The [quality
report](https://docs.becomify.app/quality-report/#coverage-by-module) counts the uncovered lines by
file, as CI measured them. In `api/auth/revocation_store.py`, the file with the most, they are an
in-memory expiry path, the `clear()` test helper, the retry when a watched key changes and most of
the handlers for a Redis that fails rather than one that works. CI measures over `tests/unit/` and
`tests/integration/` only, because the end-to-end tests drive a separate uvicorn process that
in-process coverage cannot see.

## Test structure

```
tests/
├── unit/
│   ├── conftest.py      # fails a unit test that opens a database connection
│   ├── strategies.py    # Hypothesis strategies for the property tests
│   ├── models/          # FuzzyTriangleNumber, ExpertOpinion, BeCoMeResult
│   ├── calculators/     # arithmetic mean, median, centroid sort, compromise
│   ├── interpreters/    # Likert scale interpreter
│   ├── utilities/       # the loader of the case data
│   ├── docs/            # the table-of-contents generator, the site's redirects, the snippets of src/README.md
│   └── api/             # API unit tests
│       ├── assistant/       # assistant client, rate limit, ingest, views
│       │   ├── agent/           # prompt, tools, answer checks, tracing
│       │   └── rag/             # chunkers, corpus, loaders, retrieval, store
│       ├── auth/            # JWT, password hashing, token blacklist
│       ├── data/            # example project seeding
│       ├── db/              # example columns, error text
│       ├── middleware/      # rate limiting, security headers, exceptions
│       ├── schemas/         # request/response validation
│       ├── services/        # business logic (users, projects, opinions)
│       └── utils/           # sanitization
├── integration/
│   ├── test_excel_reference.py   # validates against Excel (3 case studies)
│   ├── test_data_loading.py      # text file parsing
│   ├── test_reference_levels.py  # the application's confidence level for the 3 cases
│   ├── test_frontend_*.py        # frontend build args, CSP, case-study numbers
│   ├── scripts/assistant/        # the evaluation fixture seeder
│   └── api/                      # API integration tests
│       ├── test_assistant_*.py   # assistant chat, client, config and RAG
│       ├── auth/            # authentication flows
│       ├── db/              # database models, relationships, cascades, migrations
│       ├── middleware/      # request logging wiring
│       ├── routes/          # HTTP endpoint integration tests
│       └── services/        # user cache, account tokens, the example project
├── e2e/                 # end-to-end API workflow tests
├── guards/              # installed by the conftests: sockets and log fields for every test, the rest for the API integration tests
│   ├── api_answer_guard.py   # each answer of a route against the OpenAPI document
│   ├── connection_guard.py   # a worker-thread call that keeps its database connection
│   ├── log_field_guard.py    # the field names of every record of an api logger
│   ├── network_guard.py      # connections, datagrams and name lookups that leave the machine
│   └── store_guard.py        # calls to Redis on the event loop
├── shared/
│   ├── assistant_builders.py # passages, projects, results, opinions and errors for the assistant tests
│   ├── assistant_fakes.py    # scripted chat model for the assistant tests
│   ├── assistant_list_shapes.json # shapes of numbered lines, read by a pytest file and a Vitest file
│   ├── assistant_probe_fakes.py # probes and doubles for the assistant's security tests
│   ├── ast_scopes.py         # reads the nodes of a syntax-tree block without entering nested scopes
│   ├── database.py           # SQLite engine with the tables and foreign keys on
│   ├── database_errors.py    # database errors built the way the engine raises them
│   ├── deploy_settings.py    # settings that satisfy every deploy invariant, as fields and as environment variables
│   ├── embedding_server.py   # local HTTP server that answers like a hosted embeddings endpoint
│   ├── emitted_records.py    # reads log records at the moment they are emitted
│   ├── fake_redis.py         # a fake Redis that several threads can share from the start
│   ├── git_repo.py           # makes a test's tree a git checkout with its files tracked
│   ├── helpers.py            # constants and helpers used across tiers
│   ├── mutmut_support.py     # plugin of the mutation runs, loaded by [tool.mutmut]
│   ├── opinions.py           # builds expert opinions from triples of numbers
│   ├── password_cost.py      # the lowest bcrypt cost, set before api is imported
│   ├── pdf_inspection.py     # reads colours back out of a rendered PDF
│   ├── pgvector.py           # skips a module that needs pgvector before a server starts, and gives the address of a test's database
│   ├── postgres_servers.py   # stops the PostgreSQL servers of test processes that were killed
│   ├── resp_stub.py          # loopback Redis stub that answers like a read-only replica
│   ├── scripts.py            # imports the repository's scripts by path
│   ├── sentry_capture.py     # starts Sentry against a transport that keeps the envelopes, and reads their spans
│   └── timing.py             # fails a reader whose time per character grows with the size of its input
└── reference/
    ├── _case_factory.py  # builds a reference case from its data file
    ├── budget_case.py    # 22 experts, expected results
    ├── floods_case.py    # 13 experts, expected results
    └── pendlers_case.py  # 22 experts, Likert scale
```

**Unit tests** check individual components in isolation, including API auth, schemas,
services, and middleware. **Integration tests** validate core calculations against Excel
results (tolerance: 0.001) and test API routes with a real database. **End-to-end tests**
exercise complete API workflows including auth, projects, and invitations. **Reference data**
contains expected values from the original Excel implementation.

The [quality report](https://docs.becomify.app/quality-report/#test-breakdown) gives the count
of each tier and the commands that regenerate it.

## Frontend tests

The frontend has its own suites, run with npm from `frontend/`. They are not part of
`uv run pytest`.

- **Vitest unit tests** live in `frontend/tests`. Ten directories hold them (`components`,
  `contexts`, `data`, `hooks`, `i18n`, `lib`, `pages`, `public`, `seo` and `ssr`), and
  `App.test.tsx`, `App.assistant.test.tsx`, `network-guard.test.ts` and
  `network-guard.node.test.ts` sit at the top level. `factories` and `support` hold
  support code rather than tests, as do `setup.ts` and `utils.tsx`.
- **Playwright end-to-end specs** live in `frontend/e2e`, in six projects from
  `frontend/playwright.config.ts`. `chromium`, `firefox` and `webkit` run the same functional
  specs, `wcag-audit` runs the accessibility checks, `visual-regression` the screenshot
  comparisons, and `docs-screenshots` photographs the app for the documentation site.

The quality report gives the count of each suite and project. A test that passes only on a retry
does not fail CI, except in `visual-regression`: the run warns about it and keeps its report
(`frontend/README.md`, "Testing").

```bash
npm run test                            # vitest in watch mode
npm run test:run                        # vitest, a single run
npm run test:coverage                   # vitest, a single run with the coverage gate
npm run test:e2e -- --project=chromium  # one Playwright project
```

Playwright needs a live API and database, so run it through `./scripts/ci/e2e-local.sh`
(`playwright` for the three browsers, `visual` for the regression baselines, `docs` for the
screenshots) or name a `--project=`. A bare `npm run test:e2e` runs every project, and
`docs-screenshots` would overwrite the tracked images in `docs/user/img/`.

The coverage gate in `frontend/vitest.config.ts` fails the run below 98% statements, 95%
branches, 97% functions and 98% lines. CI runs it through `test:coverage`, but
`./scripts/ci/ci-local.sh fast` runs `test:run`, which has no gate, so run
`npm run test:coverage` before pushing a frontend change.

## Writing tests

Tests follow GIVEN-WHEN-THEN:

```python
def test_example():
    # GIVEN
    opinions = [ExpertOpinion("E1", FuzzyTriangleNumber(5, 10, 15))]

    # WHEN
    result = calculator.calculate_compromise(opinions)

    # THEN
    assert result.best_compromise.peak == expected_value
```

Drop the colon when the words after it would parse as Python: ruff reports `# THEN: revoked` as commented-out code and accepts `# THEN revoked`.

Each test runs in isolation: no shared state, fresh fixtures, and deterministic outcomes.

A test outside `tests/integration/api` that needs a database opens `sqlite_engine()` from `tests/shared/database.py`.

A test module whose `Settings` must not read the repository's `.env` asks for the fixture `no_dotenv` of `tests/conftest.py` with `pytest.mark.usefixtures`. It moves each test to an empty folder.

A test that builds a deploy profile starts from `set_prod_env` (or `DEPLOY_SETTINGS` for keyword arguments) in `tests/shared/deploy_settings.py` and changes only what it is about. A new deploy invariant gets its value there.

## Keeping tests on this machine

No test may reach another host, and no unit test opens a database. The root `tests/conftest.py` enforces the first with the environment file and the socket guard; `tests/unit/conftest.py` enforces the second.

**The environment.** `tests/test.env` lists the variables every run starts from: the test profile, the console mail sender, blank keys and hosts for Sentry, Better Stack, the bucket, Redis, LangSmith and the hosted model, blank `MIGRATION_DATABASE_URL` and `ASSISTANT_VECTOR_DB_URL`, and the assistant's answer, LLM and embedding providers set to `local` with their base URLs on `127.0.0.1`. The file is read before anything imports `api`, and a process variable beats `.env`, so a developer's `.env` cannot select a live service. A blank value overrides `.env`; a missing one would not. `scripts/ci/test-env.sh` exports the same file for the scripts that start the tests or the API, and the CI jobs append it to `$GITHUB_ENV`. A test of a default that the file blanks removes the variable itself (`monkeypatch.delenv`) and runs from `tmp_path`, as `tests/unit/api/test_config.py` does.

**The socket guard.** `tests/guards/network_guard.py` patches the socket calls that connect, send a datagram or look up a name. Loopback addresses and the names `localhost` and `localhost.` (the only ones every resolver answers locally), the unspecified addresses (`0.0.0.0`, `::`), unix sockets, `bind` and `listen` pass. This machine's own host name does not, because resolving it goes to the system resolver and can send a real DNS query: `socket.getfqdn()` and `email.utils.make_msgid()` are refused, and a test that needs them mocks them. A reverse lookup passes only for what every hosts file maps: `gethostbyaddr` for `localhost`, `127.0.0.1` and `::1`, `getnameinfo` without `NI_NUMERICHOST` for `127.0.0.1` and `::1`, because the resolver may ask an outside DNS server about any other address. Anything else raises `NetworkBlockedError` and is recorded, because several clients swallow their own errors: a test during which a refusal was recorded fails at teardown with `the test tried to leave the machine: <operation> to <host>`, whatever the code did with the error. A refusal swallowed outside any test, in a module or session fixture or its teardown, fails the run when the session ends (exit code 1, or 2 under xdist). The database drivers open their sockets in C, below the guard, so a `DATABASE_URL` (the one an E2E or DAST run sets; `tests/test.env` blanks the other two database URLs) with a host outside this machine, in the authority or in a `host` or `hostaddr` query parameter, or with a `service` parameter, is refused at start-up instead. libpq fills a host the URL leaves out from `PGHOST` and `PGHOSTADDR`, so a non-local value of either stops the run whatever the URL says, and so does a set `PGSERVICE`, because its service file cannot be read here. The guard does not cover C code other than libpq, a module that bound `socket` functions before the root conftest ran, or a subprocess a test starts. A subprocess is covered only when it installs the guard itself. The programs that import application code in a fresh interpreter do: the route-table probe (`tests/unit/api/test_route_table.py`), the two `api.main` import probes (`tests/unit/api/test_main.py`), the probe without psycopg 3 (`tests/unit/api/db/test_error_text.py`), the runs that end on an exception (`tests/unit/api/test_process_end.py`) and those of the operator scripts (`tests/unit/api/assistant/test_script_output.py`). Each calls `network_guard.install()` before it imports the application and fails on any attempt the guard recorded before the program ends, also one the code swallowed.

- A test that needs a server starts a stub on `127.0.0.1`, bound to port 0 so the system picks a free port.
- A test that reaches an outside client (a mail provider, LangSmith, a model host) mocks it. A real client object may be built, but its transport must not connect, as `_CapturingClient` in `tests/unit/api/assistant/agent/test_trace_recording.py` does.
- `NETWORK_GUARD_LOG=<file>` appends every refused attempt to that file as a JSON line with the test, the operation and the target, which is the quick way to find the test behind a failure.
- `tests/unit/test_network_guard.py` triggers the guard on purpose and removes what it recorded.
- The frontend unit tests have a guard of their own over `fetch`, `XMLHttpRequest`, `WebSocket` and `navigator.sendBeacon` (`frontend/tests/support/network-guard.ts`, installed by `frontend/tests/setup.ts`). A test mocks a request with `vi.stubGlobal('fetch', vi.fn(...))` (`vi.spyOn(navigator, 'sendBeacon').mockReturnValue(true)` for sendBeacon); see "Testing" in `frontend/README.md`.

**The answer guard.** `tests/guards/api_answer_guard.py` compares every answer a test client gets from a route of `api/routes` with the app's OpenAPI document. A test of `tests/integration/api/` that got an undeclared status, content type, error body or `code` fails at teardown with `undeclared answer(s)`: declare it on the route with `refusals(...)`.

**The connection guard.** `tests/guards/connection_guard.py` watches every call that goes to a worker thread through anyio. A test of `tests/integration/api/` in which such a call ended with a database connection it took still checked out fails at teardown with `connection(s) kept after a worker-thread call` and the names of the functions: give the connection back in the same call.

**The store guard.** `tests/guards/store_guard.py` watches the public methods of every store class, in memory and in Redis, the assistant's throttles included, and the count of `FallbackLimiter`. A test of `tests/integration/api/` in which a request asked one of them on the event loop fails at teardown with `store(s) asked on the event loop` and the names of the methods: ask it through `run_in_store_thread` or from a worker thread.

**The log field guard.** `tests/guards/log_field_guard.py` reads the fields of every record an `api` logger creates while pytest runs. A test during which a field name holds a credential or a raw identifier, at any depth, fails at teardown with `forbidden log field(s): <logger>: <path>`. A record created before a test, while modules are imported or by a session fixture, fails that test, and one created after the last test fails the run. The module holds the forbidden parts and the allowed names, and the root `tests/conftest.py` keeps the `api` logger at DEBUG so that every record is read.

**The hooks of pytest.** pytest warns about a thread or a finaliser that fails through `threading.excepthook` and `sys.unraisablehook`, and `api.main` replaces both when it is imported. A fixture in the root `tests/conftest.py` puts pytest's own back around every test. A test that needs the application's hooks sets them with `monkeypatch`, or runs in a process of its own.

**The database guard.** `tests/unit/conftest.py` wraps `Pool.connect` (so `Engine.connect`, `raw_connection`, `Session` and `create_all` are caught), `sqlite3.connect`, `sqlite3.dbapi2.connect`, `psycopg.connect`, `psycopg.Connection.connect`, `psycopg.AsyncConnection.connect` and `psycopg2.connect` once, when the file is imported. While an item under `tests/unit` runs, from the setup of its fixtures to their teardown, a wrapper fails with "unit tests use mocks; a test that needs a database belongs in tests/integration"; for every other item it calls the original, which keeps an xdist worker that mixes both tiers correct. The wrappers are never undone, so a fixture or test that mocks one of these functions replaces the wrapper and the mock is honoured. A refusal the code swallowed (a thread, an `except BaseException`) fails the teardown of the item that met it, naming the entry points, and one recorded after that check fails the run when the session ends. Two things are outside it: a connection made while pytest imports or collects a module, and the teardown of the last item of the run, where the guard is off because pytest tears down the session fixtures of every tree there and an integration fixture may close its database (a session fixture of a unit item torn down after a last item outside `tests/unit` is unguarded for the same reason). `create_engine` is not guarded, because settings and config tests build engines without connecting; `tests/unit/test_database_guard.py` shows both sides. A unit test that needs a connection moves to `tests/integration`, where the in-memory SQLite engine fixtures live.

## Related documentation

- [Main README](https://docs.becomify.app/): project overview
- [Core library](https://docs.becomify.app/dev/core/): implementation details
- [Method description](https://docs.becomify.app/method-description/): mathematical foundation
