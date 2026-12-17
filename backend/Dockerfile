# HeadlessSlicer API image: FastAPI on uvicorn (`python -m headlessslicer`), non-root,
# data in /data.
#
#   docker build -t headlessslicer/api backend                          # native arch
#   docker build --platform linux/amd64 -t headlessslicer/api backend   # production arch
#
# The build context is backend/ (CI builds every Dockerfile with its own directory as
# the context). Normally built through the root docker-compose.yml.

ARG PYTHON_IMAGE=python:3.12-slim

# uv is copied from its official image; pinned so builds are reproducible.
FROM ghcr.io/astral-sh/uv:0.11.29 AS uv

# Orca's vendor profiles (HS-16 resolves preset inheritance against them). docker compose
# replaces this stage with the slicer image (additional_contexts), so the profiles always
# match the pinned Orca version; a plain `docker build` gets an empty directory.
FROM ${PYTHON_IMAGE} AS orca
RUN mkdir -p /opt/orca/resources/profiles

# --- Stage 1: resolve and install the locked dependencies into /app/.venv ------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
# Compile .pyc at build time, copy instead of hard-linking out of the cache, and use the
# image's Python instead of downloading one. The venv path is the same in both stages,
# so its scripts' shebangs stay valid.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first (cached until pyproject.toml or uv.lock change), then the project.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src/ src/
# --no-editable installs the package into site-packages, so the runtime needs no src/.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# --- Stage 2: runtime -----------------------------------------------------------------
FROM ${PYTHON_IMAGE}
# FORWARDED_ALLOW_IPS: Caddy is the only client, so uvicorn trusts the
# X-Forwarded-For/-Proto headers it sets (client addresses in the access log).
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FORWARDED_ALLOW_IPS=* \
    HS_DATA_DIR=/data \
    HS_ORCA_RESOURCES_DIR=/opt/orca/resources

# Same UID/GID as the slicer image, so both can share the /data volume.
# /data is created and owned here, so a new named volume inherits the ownership.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --home-dir /app --no-create-home app \
 && mkdir -p /data \
 && chown app:app /data

COPY --from=build /app/.venv /app/.venv
COPY --from=orca /opt/orca/resources/profiles /opt/orca/resources/profiles
COPY docker/healthcheck.py /usr/local/bin/hs-healthcheck

USER app
WORKDIR /app
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "/usr/local/bin/hs-healthcheck"]

# The production entry point: uvicorn on HS_HOST:HS_PORT (default 0.0.0.0:8000) with
# every log line as JSON. Settings come from HS_* variables (backend/README.md).
CMD ["python", "-m", "headlessslicer"]
