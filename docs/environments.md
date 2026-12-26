# Environment profiles

The backend runs under one of three profiles, chosen by the `APP_ENV` variable: `dev`, `test`, or `prod`. Dev and prod are the two deployed environments. The `test` profile belongs to the automated test suite. A separate flag, `TESTING`, marks an automated test run and works independently of the profile. This page is the reference for both.

## Contents

- [How selection works](#how-selection-works)
- [The two axes](#the-two-axes)
- [Profiles in detail](#profiles-in-detail)
    - [dev](#dev)
    - [test (the test suite)](#test-the-test-suite)
    - [prod](#prod)
- [Configuration files](#configuration-files)
- [Local use](#local-use)
- [Docker](#docker)
- [CI](#ci)
- [Development workflow](#development-workflow)
- [Railway deployment](#railway-deployment)
- [Database schema and access](#database-schema-and-access)
    - [Assistant corpus database](#assistant-corpus-database)
- [Photo storage](#photo-storage)
- [Email delivery](#email-delivery)
- [Current status](#current-status)
- [Where the code lives](#where-the-code-lives)

## How selection works

Settings read `APP_ENV` from the process environment (shell, Docker, Railway, CI), not from a dotenv file, because that value decides which file to load. The loader then reads `.env` first, then `.env.<APP_ENV>` on top, so a profile value overrides the shared base. When `APP_ENV` is unset, the dev profile applies.

| Profile | `APP_ENV` | Where it runs | Database | Debug | Rate limiting |
|---------|-----------|---------------|----------|-------|---------------|
| dev | unset or `dev` | Local machine and the Railway dev service | Set by `DATABASE_URL`: PostgreSQL in Docker locally (SQLite if unset), PostgreSQL on Railway | off (the `env/.env.dev.example` template turns it on) | on |
| test | `test` | The test suite and CI | In-memory SQLite or PostgreSQL | off | off (`TESTING=1`) |
| prod | `prod` | Railway production | PostgreSQL | off | on |

## The two axes

`APP_ENV` and `TESTING` answer different questions and never substitute for each other.

- **`APP_ENV`** (`dev` / `test` / `prod`) is the deployment profile. It drives debug output, CORS origins, the database it expects, and the deploy startup guard.
- **`TESTING`** (`1`/`true`) marks an automated test run. Only automated test runs set it, all from `tests/test.env`: pytest, the CI jobs, and `scripts/ci/e2e-local.sh`. It disables rate limiting and the deploy startup checks, and is never present on a deployed service.

The pytest suite takes `APP_ENV=test` together with `TESTING=1` from `tests/test.env`, which keeps tests fast. The integration suite mostly builds its own in-memory SQLite engines (the unit suite opens no database), and the end-to-end runs use PostgreSQL. The guard treats a `test` process that runs without `TESTING` as a deploy, so the profile name alone never switches it off.

## Profiles in detail

### dev

The default. Debug off, localhost CORS, and no startup guard on a laptop. `DATABASE_URL`
picks the database: the code defaults to SQLite, and the base `.env` copied from
`env/.env.example` points it at the PostgreSQL in `docker/docker-compose.yml`. It needs no
profile file of its own, but it does need the base `.env`: `SECRET_KEY` has no default and the
application refuses to start without it. The `env/.env.dev.example` template turns debug on, and the same profile on Railway is a deploy, so the guard applies to it.

```bash
uv run uvicorn api.main:app --reload
```

### test (the test suite)

The profile the automated suite and the CI jobs run under. It adds `TESTING=1`, so it turns rate limiting off and skips the startup guard. The integration tests mostly use in-memory SQLite (the unit tests open no database), and the end-to-end runs use PostgreSQL. The root `tests/conftest.py` sets both from `tests/test.env` before any `api` import. No deployed environment uses it: the `test` environment was retired on 2026-11-22, and promotion goes from `dev` straight to `prod`. Without `TESTING` the profile counts as a deploy. It then meets the same startup invariants as production: a strong secret, PostgreSQL, Redis, a privileged `MIGRATION_DATABASE_URL`, the Cloudflare origin secret, non-loopback `CORS_ORIGINS`, a non-loopback `FRONTEND_BASE_URL`, a working email provider, and debug off.

### prod

PostgreSQL, debug off. Every deployed service runs a startup guard (`_validate_deploy_invariants` in `api/config.py`), the Railway dev service included: the guard keys off the deploy, not the profile name. A weak or default `SECRET_KEY`, a `sqlite` `DATABASE_URL`, a missing `REDIS_URL`, or localhost-only `CORS_ORIGINS` fails startup immediately, rather than running with insecure defaults. So does a missing `CLOUDFLARE_ORIGIN_SECRET`, which proves requests came through the Cloudflare edge: the service refuses a request without it with a 403, except the platform's health probe. Each deployed environment needs its own value, paired with a Transform Rule that covers that environment's API and frontend hosts, because the frontend's nginx checks the same header. The frontend container enforces its own rule at start (`frontend/docker-entrypoint.d/40-origin-lock.sh`): on Railway it refuses to start without the secret. The backend's guard also fails startup for a Turnstile bot check switched on without a secret and a hostname list, since every request would then be refused for want of configuration. The check left switched off does not fail startup: it is the kill switch for a Cloudflare siteverify outage, and the check is fail-closed, so taking that switch away would leave a revert as the only way out. A deploy in that state records `turnstile_disabled` at ERROR on startup instead, which puts the four unguarded endpoints in Sentry and the log drain rather than nowhere. Any process that has `REDIS_URL` set, except a test run, also pings Redis once in the background after startup, and a failure is recorded as `redis_check_failed` at ERROR with the error's class as `reason`; it never stops the start, and `/health` is unchanged. With the assistant enabled, its backends are checked the same way (`assistant_backend_check_failed`; see `api/assistant/README.md`). It also logs `assistant_turn_ceiling` once per worker (each worker logs the same numbers), with the worker count (`UVICORN_WORKERS`) and the most turns the container answers at once.

## Configuration files

| File | Role |
|------|------|
| `api/config.py` | Defines the `Environment` enum, resolves `APP_ENV`, builds the dotenv list, and runs the deploy guard |
| `.env` | Shared base values, loaded first (gitignored) |
| `.env.<stage>` | Per-profile overrides, loaded second (gitignored) |
| `env/.env.example`, `env/.env.dev.example`, `env/.env.prod.example` | Tracked templates to copy from |
| `frontend/.env.development`, `.env.production`, `.env.test` | Vite per-mode values, mainly `VITE_API_URL` |

## Local use

Copy the template for the profile you want, then fill in the real values:

```bash
cp env/.env.example .env              # the shared base, always needed
cp env/.env.dev.example .env.dev      # local development
cp env/.env.prod.example .env.prod    # production-like run
```

Pick a profile by exporting `APP_ENV`:

```bash
APP_ENV=dev uv run uvicorn api.main:app --reload
APP_ENV=prod uv run uvicorn api.main:app
```

## Docker

Local Compose runs the dev profile. `APP_ENV=prod` does not start there, because the prod profile needs a Redis and a non-loopback `FRONTEND_BASE_URL`. The production `docker/Dockerfile` does not hardcode it. The value comes from the platform.

The same Dockerfile takes an `ASSISTANT_ENABLED` build arg, `false` by default. When it reads as true (`1`, `true`, `t`, `yes`, `y` or `on`, in any case, the same words pydantic accepts), the builder installs the `assistant` extra on top of `api`; otherwise the image is the lean one. The arg shares the name of the runtime setting so that Railway, which passes service variables as build args, builds and enables the assistant from one variable. Compose forwards it from your shell with `${ASSISTANT_ENABLED:-false}`, but only as a build arg: the `api` container does not receive it, so the assistant stays off in Compose unless you also add `ASSISTANT_ENABLED` and the other `ASSISTANT_*` settings to the service's `environment`.

## CI

`.github/workflows/ci.yml` runs on every push and pull request to `dev` and `prod`, so both deploy branches get the same full pipeline. That pipeline covers lint, Python and frontend tests, backend and Playwright end-to-end tests, and SonarCloud (the last on pull requests and on pushes to `prod`). Those jobs take `APP_ENV=test` from `tests/test.env`, which they append to `$GITHUB_ENV`, so the steps that start a live server get it too. `scripts/ci/e2e-local.sh` takes the same value from that file through `scripts/ci/test-env.sh`.

The last job, `check` (shown as `Check`), waits on every other job in the workflow and fails unless each one succeeded or was skipped, so a failed or cancelled run ends in one red result. It runs even when a job it waits on fails, which a plain `needs` would not. Branch protection on `dev` and `prod` requires `Check`.

On a pull request the checks read in groups, because the name of a job starts with its group: `Quality /`, `Tests /`, `Dependencies /`, `SAST /`, `DAST /` and `PR /`. `Check` has no group, since it collects the others. The checks that CodeQL, Trivy and the SonarCloud app report keep the names those services give them, and a skipped dynamic scan shows as `DAST` alone. Branch protection finds a required check by its full name, so a rename has to change the required checks of both branches as well. `scripts/ci/scan_summary.py` finds the DAST job by its name too.

`.github/workflows/merge-guard.yml` runs on pull requests into `dev` and `prod`, including the `labeled`, `unlabeled` and `edited` events. Its job, shown as `PR / Merge guard`, fails while the pull request carries the `do-not-merge` label. On a pull request into `dev` it also fails while the title breaks the rule in `CONTRIBUTING.md`: the form `<type>: <short description>` and at most 72 characters. Dependabot's titles are exempt, and the title of a promotion into `prod` is not checked. It is a workflow of its own so that setting a label or correcting a title does not rerun the whole pipeline above. It checks nothing out and reads the pull request through the API with a read-only token when the job runs, so re-running a run reports the current labels and title. The runs of the workflow do not cancel each other, because a cancelled run stays on the head commit as a failed required check. Branch protection on `dev` and `prod` also requires `PR / Merge guard`, so the label and the title block the merge.

## Development workflow

Each environment tracks one git branch, and a push to that branch redeploys the environment's Railway services.

| Branch | Environment | Profile | Services |
|--------|-------------|---------|----------|
| `dev` | dev | `APP_ENV=dev` | `dev-backend`, `dev-frontend`, `dev-db`, `dev-photos` |
| `prod` | prod | `APP_ENV=prod` | `prod-backend`, `prod-frontend`, `prod-db`, `prod-photos` |

Work moves in one direction. Cut a feature branch from `dev`, open a pull request back into `dev`, and the merge auto-deploys to dev for a first live check. When a slice is ready to release, promote `dev` to `prod`, which deploys the `prod` profile and serves the public site. Hotfixes travel the same path instead of landing on `prod` directly.

Every pull request into `dev` gets one size label from `.github/workflows/pr-size.yml`, counted over the changed lines without lock files, notebooks and files deleted whole: `size:S` under 300, `size:M` from 300 to 600, `size:L` from 601 to 1000, `size:XL` above that. The target is `size:M` or smaller. The label informs and never blocks a merge. The workflow runs on `pull_request_target`, which reads it from `dev`, so a change to the workflow itself takes effect on a pull request at its next push or edit after the change merges.

Each environment has its own isolated Railway Postgres (`*-db`) and its own Railway Storage Bucket for profile photos (`*-photos`).

## Railway deployment

The build and deploy settings of the backend and frontend services live in `.railway/railway.ts`. For each service it pins the Dockerfile: `docker/Dockerfile` for the API, and `frontend/Dockerfile` through the root directory `/frontend` for the frontend. It also sets the health check (`/api/v1/health` for the API, `/healthz` for the frontend), the pre-deploy migration, one replica in `europe-west4` (Railway key `europe-west4-drams3a`), and a restart on failure up to three times. App Sleep is on for dev only. The service names and the deploy branch come from the environment name. The file owns only those two services per environment and leaves variables alone.

To change the settings, you need Railway CLI 5.64.0 or newer. Run these steps from the repository root:

1. Run `npm ci` in `.railway/`.
2. Run `railway config plan --environment <env>` and read the plan. It must not delete anything.
3. Run `railway config apply --environment <env>`.

Railway does not apply the file on a push, so a change to it reaches an environment only through `apply`. An environment whose frontend still has a Railway Config File path set refuses the plan, and `railway config migrate cutover --service <env>-frontend` clears it once. The cutover acts on the linked environment, so switch to it first with `railway environment <env>`. Apply to an environment before the branch that deleted `railway.toml` and `frontend/railway.json` reaches it: until then those files supplied the settings, and the services' own settings still name the Railpack builder with no Dockerfile, health check or pre-deploy migration.

Everything else that differs between environments lives in per-environment service variables. The one exception that reaches the image is `ASSISTANT_ENABLED`: set to `true` on the dev and prod backends, it also installs the `assistant` extra at build time.

| Variable | dev | prod |
|----------|-----|------|
| `APP_ENV` | `dev` | `prod` |
| `SECRET_KEY` | strong value (`openssl rand -hex 32`) | strong value |
| `DATABASE_URL` | dev `become_app` role | prod `become_app` role |
| `MIGRATION_DATABASE_URL` | privileged role, Alembic only, same TLS rule as `DATABASE_URL` | privileged role, Alembic only, same TLS rule as `DATABASE_URL` |
| `CORS_ORIGINS` | dev origins | prod origins |
| `REDIS_URL` | dev Redis | prod Redis |
| `CLOUDFLARE_ORIGIN_SECRET` | own secret | own secret, each matching that environment's Cloudflare Transform Rule |
| `CLOUDFLARE_ORIGIN_SECRET_PREVIOUS` | absent outside a rotation, which deletes it | absent outside a rotation, which deletes it |
| `CLOUDFLARE_ORIGIN_SECRET` / `CLOUDFLARE_ORIGIN_SECRET_PREVIOUS` (frontend, runtime) | reference to the `dev-backend` variable, the previous one only during a rotation | reference to the `prod-backend` variable, the previous one only during a rotation |
| `TURNSTILE_ENABLED` / `TURNSTILE_SECRET_KEY` / `TURNSTILE_HOSTNAMES` | `false`; the secret and the host stay set for the day it is switched on | `true`, widget secret, prod frontend hosts |
| `DEBUG` | `false` | `false` |
| `LOG_LEVEL` | `DEBUG` | `INFO` |
| `API_PUBLIC_URL` | dev API URL | prod API URL |
| `VITE_API_URL` / `VITE_SENTRY_DSN` / `VITE_APP_ENV` / `VITE_TURNSTILE_SITE_KEY` / `VITE_ASSISTANT_ENABLED` (frontend build args) | dev values | prod values |
| `BUCKET_NAME` / `BUCKET_ENDPOINT` / `BUCKET_ACCESS_KEY_ID` / `BUCKET_SECRET_ACCESS_KEY` | literal values from `dev-photos` | literal values from `prod-photos` |

A deployed service that leaves `APP_ENV` unset falls back to the dev profile. The startup guard still runs there, because it keys off `RAILWAY_ENVIRONMENT_NAME` rather than the profile name, so an unset variable cannot weaken a deploy. Set the profile explicitly anyway (`dev` or `prod`), so that the log level, the log format, and the `.env.<APP_ENV>` overlay are the ones you meant.

`LOG_LEVEL` appears as a service variable even though `api/config.py` already defaults it per profile (`DEBUG` on dev, `INFO` on prod). The default is the safety net for a service whose variable was never set. The variable is what makes the level visible to whoever opens the service without reading the settings module. An explicit value always wins over the profile default.

Log format follows the deploy, not the profile. `api/observability/logging_config.py` emits human-readable text only when the profile is dev *and* `RAILWAY_ENVIRONMENT_NAME` is absent, i.e. on a laptop. The Railway `dev` service is a deploy, so it emits JSON like production and its `extra` fields stay indexable in the drain.

`VITE_TURNSTILE_SITE_KEY` is the sitekey paired with the API's `TURNSTILE_SECRET_KEY` on the same service. Provisioning an environment that sets the three `TURNSTILE_*` variables and omits this one switches the check on with no widget in the bundle: no token reaches the API, and every sign-in, sign-up, password reset and resend answers `403`. On dev the API's check is off and the frontend builds with Cloudflare's test sitekey that always passes (`1x00000000000000000000AA`), so that an automated browser can go through the forms. Cloudflare Access guards both dev hosts, and the check has to be on again before that guard is ever removed. Switching it on also takes the widget's real sitekey back in `VITE_TURNSTILE_SITE_KEY` and a new frontend build, because a real secret refuses the test sitekey's token. Until then only production exercises Cloudflare's real check. The test keys cannot replace the pair on the API side: Cloudflare's answer to a test token names no `action`, which the verifier requires.

In `frontend/Dockerfile`, declare an `ARG` and an `ENV` for every `VITE_*` variable the SPA reads. Railway passes service variables to the build as build args, but Docker only exposes the ones the Dockerfile declares. Vite then inlines `undefined` for anything missing at build time, silently and with no build error. That gap left `VITE_SENTRY_DSN` set on every frontend service while `Sentry.init` was tree-shaken out of every bundle.

`VITE_ASSISTANT_ENABLED` is read only as the exact string `true`. Unset or empty, the assistant code is left out of the bundle. Prod sets it to `true`, as it does the backend's `ASSISTANT_ENABLED`. The API also accepts `1`, `yes`, `on` and the other pydantic spellings, the SPA does not, so set `true` on both services.

The assistant's model ids default to the local llama-server ids in `api/config.py`, which the hosted provider does not serve. The startup guard checks the providers, base URLs, key and model ids of a deployed service. An id left unset (the local default) or outside the reviewed list in `api/config.py` fails start-up instead of the first question, and so does a base URL host outside that file's reviewed list. `ASSISTANT_MODE` must stay unset or `workflow` on a deployed backend; `hybrid` and `agent` fail start-up. Set each model id explicitly on every deployed backend:

- `ASSISTANT_ANSWER_LLM_MODEL`: the model that writes chat answers, `Qwen3.5-9B` on OVHcloud.
- `ASSISTANT_LLM_MODEL`: the query model, `Qwen3.5-9B` on OVHcloud.
- `ASSISTANT_EMBEDDING_MODEL`: the embedding model, `bge-m3` on OVHcloud.

## Database schema and access

**Alembic** versions the schema. Migrations live in `migrations/`. `migrations/env.py` reads its target from `ALEMBIC_DATABASE_URL`, then `MIGRATION_DATABASE_URL`, then `DATABASE_URL`, and treats `SQLModel.metadata` as the source of truth. Its connection takes its TLS mode from the backend's rule (below), with the connect timeout and the TCP keepalives but without the session timeouts, which would cut a long data migration short. Every deploy runs `alembic upgrade head` once as the backend's pre-deploy command set in `.railway/railway.ts`, before the new version goes live, so a failed migration blocks the release instead of starting a broken one. `create_db_and_tables()` still builds the schema directly, but only for SQLite and `TESTING=1` runs, including the end-to-end tests on PostgreSQL. On any other PostgreSQL database, local or deployed, it is a no-op and Alembic stays in charge.

The application connects through a **least-privilege role**, `become_app`. It reads and writes the application tables but cannot create, alter, or drop objects, is not a superuser, and cannot bypass row-level security. Each backend therefore carries two database URLs: `DATABASE_URL` points at `become_app` for the running app, while `MIGRATION_DATABASE_URL` points at the privileged role that Alembic uses for DDL. `api/db/engine.py` hardens the connection: it never connects to a deployed database with less than `sslmode=require`, keeps an `sslmode` set in the URL elsewhere (so `verify-full` with an `sslrootcert` works from a laptop), and without one uses `prefer` only for test runs and a laptop run on a loopback or socket database ([the full rule](security.md#roles-and-least-privilege)), tags each connection with an `application_name`, and sets per-session statement and idle-in-transaction timeouts so one query cannot monopolize the database. The schema also carries domain `CHECK` constraints (fuzzy-number ordering, positive expert counts, scale bounds) so the database rejects invalid rows on its own.

On production the Postgres instance is reachable only over Railway's internal network: the public TCP proxy is gone, so the internet cannot reach that database. No database, dev included, keeps a public TCP proxy. A laptop reaches a database for a dump, an ingest or a one-off session through `scripts/db/tunnel.sh`, an SSH tunnel that verifies the server certificate and closes when the command ends.

### Assistant corpus database

The assistant retrieves from a pgvector database that is separate from the application's. On the Railway `dev` environment it is its own service, created from Railway's standard PostgreSQL template (`postgres-ssl:18`), which serves TLS. Railway's documentation says its default templates carry no extensions, but the image current in October 2026 ships `postgresql-18-pgvector` (0.8.7). If a later image drops it, ingest fails at `CREATE EXTENSION vector` and the assistant answers 503, so check `pg_available_extensions` after every redeploy of the corpus service. Each deployed environment, prod included, has its own such service, reachable over the private network only.

The backend reads the corpus as a read-only role, through `ASSISTANT_VECTOR_DB_URL` with `sslmode=require`. The grants are in [`api/assistant/README.md`](https://github.com/caitlon/BeCoMe/blob/prod/api/assistant/README.md#read-only-role-for-a-deployed-corpus-database). Ingest runs from a developer machine, as the database owner, through the same SSH tunnel (`scripts/db/tunnel.sh`), which closes when the run ends. The order of a refresh after the documentation changes, for each environment, is in the same README under [Refreshing the corpus on a deployed service](https://github.com/caitlon/BeCoMe/blob/prod/api/assistant/README.md#refreshing-the-corpus-on-a-deployed-service).

A deployed service with the assistant enabled refuses to start unless `ASSISTANT_VECTOR_DB_URL` is set, is a `postgresql+psycopg://` URL that names its database and puts host, port and database in the URL itself (a `host`, `hostaddr`, `port`, `dbname` or `service` query parameter is refused, since libpq lets it override the URL), names a different database than `DATABASE_URL` and `MIGRATION_DATABASE_URL` (compared by host, port and database name), and carries `sslmode=require`, `verify-ca` or `verify-full` once. A laptop and a CI runner are not held to this.

## Photo storage

Profile photos live in a per-environment Railway Storage Bucket (`dev-photos`, `prod-photos`), reached over the S3 API. Buckets are private, so the backend serves each image itself through the public proxy `GET /api/v1/users/{id}/photo`. The `users.photo_url` column stores the object key, and responses carry the proxy URL built from `API_PUBLIC_URL`. The backend reads `BUCKET_NAME`, `BUCKET_ENDPOINT`, `BUCKET_ACCESS_KEY_ID` and `BUCKET_SECRET_ACCESS_KEY`, set on the service as literal values copied from the bucket's credentials. When they are absent (plain local runs), photo upload switches off and the rest of the API keeps working.

## Email delivery

Registration and password reset both send mail through `EMAIL_PROVIDER`, which is `http` (a Resend-style API, described in `api/README.md`) or `console`. The console sender sends nothing: it logs each link with any token masked and prints the full link to stdout. Registration now depends on delivery in a way password reset never did: the account is created unverified, and nobody can log in to it until someone opens its activation link. A deployment whose mail provider is broken or misconfigured therefore creates accounts nobody can activate. The deploy guard already required a working provider for password reset (`_validate_deploy_invariants` in `api/config.py` fails startup on a deployed service without one). That same check now also gates whether a fresh signup is usable.

Two settings gate the address checks in `api/services/email_policy.py` that run before a registration reaches the database, both on by default. `DISPOSABLE_EMAIL_BLOCKING_ENABLED` rejects a vendored list of known disposable-mail domains. `MX_CHECK_ENABLED` rejects a domain that does not exist, has no MX, A, or AAAA record, or publishes a null MX (RFC 7505), and a resolver timeout or other inconclusive result fails open rather than rejecting. Either check can be turned off with a Railway variable, with no code change, if it starts rejecting real signups. The value takes effect when the service restarts, which setting the variable triggers. `EMAIL_VERIFICATION_TOKEN_TTL_HOURS` (default `24`) sets how long an activation link stays redeemable. That is longer than the one-hour password-reset window, because people routinely open an activation email the next morning.

## Current status

Both environments run entirely on Railway, each with its own isolated Postgres and photo bucket. The database layer is hardened the same way across them: Alembic owns the schema, the app connects as the least-privilege `become_app` role, and the production database is internal-only.

- **prod** is live: https://www.becomify.app (frontend) and https://api.becomify.app (API), `APP_ENV=prod`. Database is **Railway Postgres** (`prod-db`). Profile photos live in a **Railway Storage Bucket** (`prod-photos`) served through the API photo proxy.
- **dev** deploys from `dev`: https://atelier.becomify.app (frontend) and https://api-atelier.becomify.app (API), on its own Railway Postgres (`dev-db`) and bucket (`dev-photos`). It also runs locally without selecting a profile, since dev is the default, though the base `.env`
with `SECRET_KEY` is still required.

Dev, and the test environment that has since been retired, moved off their generated `*.up.railway.app` hosts on 2026-07-31. They had to. `up.railway.app` is on the Public Suffix List, so a frontend and an API on two of those hosts count as different sites. The browser never sent the `SameSite=Strict` session cookies between them. Login answered `200` and the next request answered `401`, which looked like a broken session rather than a domain-topology problem. Production was never affected, since `www.becomify.app` and `api.becomify.app` share one registrable domain. The dev names avoid the word `dev` so guessing does not find the environment. Certificate Transparency logs publish the certificates anyway, so that is a speed bump rather than access control. Adding a domain, the `_railway-verify` TXT record a proxied CNAME needs, and the cutover order are covered by the `cloudflare-operations` skill.

## Where the code lives

The selector and guard live in `api/config.py`: `Environment` (the enum), `_resolve_environment()` (reads `APP_ENV`), `_env_files_for()` (builds the `.env` plus `.env.<stage>` list), and the `_validate_deploy_invariants` model validator, which guards every deployed service: `prod`, the Railway dev service, and any `test` process that runs without `TESTING`. Rate limiting reads `settings.testing` in `api/middleware/rate_limit.py`.
