# HeadlessSlicer web image: the built PWA served by Caddy, which also proxies /api/*.
#
#   docker build -t headlessslicer/web frontend
#   docker build --platform linux/amd64 -t headlessslicer/web frontend
#
# The build context is frontend/ (CI builds every Dockerfile with its own directory as
# the context), so the Caddyfile lives here too. Normally built through the root
# docker-compose.yml, which also provides the `api` service the Caddyfile proxies to.

# --- Stage 1: build the PWA into /app/dist --------------------------------------------
# The build stage runs on the build machine's own arch: its output (static files) is
# the same on every platform, so a linux/amd64 image builds without emulating Node.
FROM --platform=$BUILDPLATFORM node:24-slim AS build
# pnpm comes from corepack, at the version pinned in package.json's "packageManager".
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    PNPM_HOME=/pnpm
RUN corepack enable pnpm
WORKDIR /app

# Dependencies first, cached until package.json or the lockfile change.
COPY package.json pnpm-lock.yaml ./
RUN --mount=type=cache,target=/pnpm/store \
    pnpm config set store-dir /pnpm/store \
 && pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

# --- Stage 2: Caddy -------------------------------------------------------------------
FROM caddy:2.11-alpine
COPY Caddyfile Caddyfile.dev app.caddy /etc/caddy/
COPY --from=build /app/dist /srv
# Fail the build, not the container start, on a Caddyfile error. `adapt` only parses:
# `validate` would also load the certificate, which exists only at run time (/certs).
RUN caddy adapt --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null \
 && caddy adapt --config /etc/caddy/Caddyfile.dev --adapter caddyfile >/dev/null
EXPOSE 80 443
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "--spider", "http://127.0.0.1/healthz"]
