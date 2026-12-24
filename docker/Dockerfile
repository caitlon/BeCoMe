# BeCoMe API - Production Dockerfile
# Multi-stage build with uv package manager

# ============================================
# Stage 1: Builder
# ============================================
# CI takes its Python release from the FROM lines of this file, through
# scripts/ci/python-release.sh, so both stages name the same exact release.
FROM python:3.13.18-alpine AS builder

WORKDIR /app

# Install build dependencies for psycopg2 (PostgreSQL adapter), which has no musllinux
# wheel and compiles from source: a C toolchain (build-base) and the libpq headers and
# pg_config (postgresql-dev). The builder is Alpine as well because a venv built against
# glibc does not run on musl.
RUN apk add --no-cache \
    build-base \
    postgresql-dev

# Install uv for fast dependency management
# Pinned to specific digest for supply-chain security.
# To update uv:
#   1. docker pull ghcr.io/astral-sh/uv:latest
#   2. docker inspect --format='{{index .RepoDigests 0}}' ghcr.io/astral-sh/uv:latest
#   3. Replace the sha256 digest below
COPY --from=ghcr.io/astral-sh/uv@sha256:9a23023be68b2ed09750ae636228e903a54a05ea56ed03a934d00fe9fbeded4b /uv /uvx /bin/

# uv optimization settings
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

# Copy dependency files first (better caching)
COPY pyproject.toml uv.lock ./

# The assistant extra ships only in an image built with ASSISTANT_ENABLED set. The
# arg has the runtime setting's name on purpose: Railway passes service variables as
# build args, so the one ASSISTANT_ENABLED=true on a service both installs the extra
# and turns the feature on, while a service that leaves it unset keeps the lean image.
# The truthy words are the ones pydantic reads as true, so a value the app accepts
# never builds an image without the extra.
# Both uv syncs below read the result: sync is exact, and a second sync without the
# extra would uninstall what the first one added. The arg stays in this stage; the
# runtime stage gets only the venv.
ARG ASSISTANT_ENABLED=false
RUN EXTRAS="--extra api" && \
    case "$(printf '%s' "${ASSISTANT_ENABLED}" | tr '[:upper:]' '[:lower:]')" in \
        1|t|true|y|yes|on) EXTRAS="${EXTRAS} --extra assistant" ;; \
    esac && \
    printf '%s' "${EXTRAS}" > /tmp/uv-extras

# Install dependencies first (without project) for better layer caching.
# No BuildKit --mount=type=cache here: Railway's Metal builder rejects custom
# cache mounts (it does its own layer caching), so this relies on Docker's own
# layer cache, so the deps layer is only rebuilt when pyproject.toml or uv.lock change.
RUN uv sync --locked --no-install-project --no-dev $(cat /tmp/uv-extras)

# Copy application code
COPY src/ ./src/
COPY api/ ./api/
COPY README.md ./

# Install project with dependencies
RUN uv sync --locked --no-dev $(cat /tmp/uv-extras)

# ============================================
# Stage 2: Runtime
# ============================================
# Alpine base: the runtime only needs the prebuilt venv plus libpq, so the build
# toolchain stays in the builder above. Alpine rather than Debian slim: slim carried
# about 300 known vulnerabilities with no Debian fix, Alpine none. The cost is musl:
# measured on 2026-11-12, real endpoints ran 5 to 20 percent slower than on glibc,
# a few milliseconds per request, with the same memory. Threads also get a smaller
# stack than on glibc, so very deep C recursion in a worker thread (a sync route, a
# thread pool job) crashes the process instead of raising RecursionError; keep parsing
# of user-controlled nesting on the event loop or bounded by a schema.
FROM python:3.13.18-alpine AS runtime

WORKDIR /app

# Install runtime dependencies for psycopg2, and take the Alpine security fixes
# published since the base image was built: even an exact Python tag is rebuilt only
# from time to time, on its own schedule, and until then the image scan
# (.github/workflows/image-scan.yml) reports CVEs the distribution has already fixed.
RUN apk upgrade --no-cache \
    && apk add --no-cache libpq

# Remove the base image's own pip. The app runs from /app/.venv, which uv builds
# without pip, so nothing at runtime calls it, while the packages pip vendors
# (urllib3, msgpack, setuptools) lag behind their fixed releases.
RUN python -m pip uninstall -y pip

# Create non-root user for security
# Using high UID/GID (10001) to avoid conflicts with host system users
RUN addgroup -S -g 10001 appgroup && \
    adduser -S -D -u 10001 -G appgroup appuser

# Copy virtual environment from builder
COPY --from=builder --chown=appuser:appgroup /app/.venv /app/.venv

# Copy application code
COPY --chown=appuser:appgroup src/ ./src/
COPY --chown=appuser:appgroup api/ ./api/
COPY --chown=appuser:appgroup pyproject.toml ./

# Copy Alembic config and migrations so the pre-deploy command can run them
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup migrations/ ./migrations/

# Switch to non-root user
USER appuser

# Environment variables
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
# Prevent runtime .pyc creation (uv precompiles via UV_COMPILE_BYTECODE=1 at build time)
ENV PYTHONDONTWRITEBYTECODE=1

# Default worker count (can be overridden via environment)
# Railway: 1 is the intended value (scale horizontally via Railway replicas, not
# in-container workers). Each extra worker is a full interpreter holding a copy of
# the app; Redis-backed auth state (throttle/revocation) is shared, so 1 is safe.
# More workers need REDIS_URL: without it the session store is per process
# (docker/docker-compose.yml runs one worker for that reason).
ENV UVICORN_WORKERS=1

# Expose port
EXPOSE 8000

# Health check (docker/docker-compose.yml inherits it)
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')" || exit 1

# Run with uvicorn (worker count configurable via UVICORN_WORKERS env var).
# --proxy-headers + --forwarded-allow-ips='*': trust X-Forwarded-Proto/For from the
# Railway edge (the only path that can reach the container; Cloudflare sits in front
# of it). Without this uvicorn treats the internal hop as http, so request.url.scheme
# is wrong and the HSTS response header is never emitted.
CMD uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS} --proxy-headers --forwarded-allow-ips='*'
