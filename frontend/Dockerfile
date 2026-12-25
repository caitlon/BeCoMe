# BeCoMe Frontend - Multi-stage Docker Build
#
# Stage 1: Build the React application
# Stage 2: Serve with nginx
#
# Usage:
#   docker build -t become-frontend .
#   docker run -p 3000:8080 become-frontend

FROM node:22.24.0-alpine AS builder

WORKDIR /app

# Build-time values injected via Railway env vars. Every VITE_* variable the SPA
# reads has to be declared here: Railway passes service variables as build args, and
# Vite only inlines a variable that exists in the builder's environment when
# `npm run build` runs. An undeclared one is simply absent, and the code reading it
# collapses to `undefined`, which is how the Sentry init below went missing from
# all three deployed bundles while VITE_SENTRY_DSN was set on every service.
ARG VITE_API_URL
ENV VITE_API_URL=${VITE_API_URL}
ARG VITE_SENTRY_DSN
ENV VITE_SENTRY_DSN=${VITE_SENTRY_DSN}
ARG VITE_APP_ENV
ENV VITE_APP_ENV=${VITE_APP_ENV}
ARG VITE_TURNSTILE_SITE_KEY
ENV VITE_TURNSTILE_SITE_KEY=${VITE_TURNSTILE_SITE_KEY}
ARG VITE_ASSISTANT_ENABLED
ENV VITE_ASSISTANT_ENABLED=${VITE_ASSISTANT_ENABLED}

# Copy package files first for better caching
COPY package.json package-lock.json ./

# Install dependencies
RUN npm ci

# Copy source files
COPY . .

# Build the application
RUN npm run build

# Bake the API origin into the SPA's Content-Security-Policy. VITE_API_URL is
# cross-origin on the deploys (https://api.<domain>/api/v1) and in
# docker/docker-compose.yml (http://localhost:8000/api/v1); an image built without the
# arg falls back to the relative path, the placeholder collapses to nothing and
# connect-src stays at 'self'. Done here rather than at runtime so the served policy is fixed
# in the image and cannot drift with the container environment.
# The origin is cut with grep -oE and no backslash: Semgrep's Dockerfile parser
# stops where a `#` sits next to a backslash escape inside a quoted command
# substitution (the old sed `s#...\)#\1#p`) and skips the rest of the file.
RUN API_ORIGIN="$(printf '%s' "${VITE_API_URL}" | grep -oE '^https?://[^/]*' || true)" && \
    if [ -n "${API_ORIGIN}" ]; then REPLACEMENT=" ${API_ORIGIN}"; else REPLACEMENT=""; fi && \
    sed -i "s#__API_ORIGIN__#${REPLACEMENT}#g" nginx.conf && \
    ! grep -q '__API_ORIGIN__' nginx.conf

# Production stage
# nginx-unprivileged runs as the non-root "nginx" user (UID 101) and listens on 8080.
# Pinned by digest, with the tag kept so Dependabot's docker entry bumps both together.
FROM nginxinc/nginx-unprivileged:alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e

# Take the Alpine security fixes published since the base image was built (upstream
# refreshes it on its own schedule), then drop back to the image's own user. USER
# takes the numeric UID the base image sets, so a platform that checks for a
# non-root user by number still sees one.
USER root
RUN apk upgrade --no-cache
USER 101

# Copy built files from builder stage (owned by the non-root nginx user)
COPY --from=builder --chown=nginx:nginx /app/dist /usr/share/nginx/html

# nginx answers "not modified" by the date of a file, to the second, and one build writes both languages
# of a page. The Czech file gets a date one second before the English one, so neither passes for the
# other. Here and not in the build, because Docker keeps an old layer when only dates have changed.
RUN find /usr/share/nginx/html -name index.cs.html -exec sh -ec \
    'for page; do touch -d "@$(($(stat -c %Y "${page%.cs.html}.html") - 1))" "$page"; done' sh {} +

# Copy nginx configuration from the builder, where the CSP placeholder was resolved
# (nginx user must be able to read it at startup)
COPY --from=builder --chown=nginx:nginx /app/nginx.conf /etc/nginx/conf.d/default.conf

# The base image runs this before nginx starts: the Cloudflare origin check, see 40-origin-lock.sh.
COPY --chmod=0755 docker-entrypoint.d/40-origin-lock.sh /docker-entrypoint.d/40-origin-lock.sh

# Expose port 8080 (non-root nginx cannot bind privileged port 80)
EXPOSE 8080

# Start nginx
CMD ["nginx", "-g", "daemon off;"]
