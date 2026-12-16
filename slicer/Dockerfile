# HeadlessSlicer slicer image: the pinned OrcaSlicer CLI, headless, non-root.
#
#   docker build -t headlessslicer/slicer slicer                          # native arch
#   docker build --platform linux/amd64 -t headlessslicer/slicer slicer   # production arch
#   docker build --build-arg ORCA_VERSION=2.5.3 --build-arg ORCA_SHA256=<sha> ...  # other version
#
# Based on the HS-01 spike (spikes/orca-cli/Dockerfile and FINDINGS.md): the official
# Linux AppImage is unpacked at build time with unsquashfs (no FUSE at runtime, works
# cross-arch) and its binary runs without Xvfb. The build context is slicer/.
#
# The container runs the job worker (worker/hs_slicer_worker.py, HS-18): it self-tests on the
# reference cube, then slices the jobs the api queues on the shared /data volume, one at a time.

# --- Stage 1: download, verify and unpack on the build machine's own arch -------------
# `--appimage-extract` fails with "Exec format error" when building linux/amd64 on an
# arm64 Mac, so the squashfs payload appended to the AppImage's runtime ELF is unpacked
# directly with unsquashfs at the ELF's end offset.
FROM --platform=$BUILDPLATFORM ubuntu:24.04 AS fetch
ARG ORCA_VERSION=2.4.2
# SHA-256 of the AppImage for the target arch. Empty: use the pinned sums below, which
# exist only for the pinned version. "skip": no check (only for trying another version).
ARG ORCA_SHA256=
# 1 = drop the resources the CLI does not need for slicing (about 180 MB); see below.
ARG ORCA_SLIM=1
# Set by BuildKit from --platform (amd64 | arm64).
ARG TARGETARCH
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl squashfs-tools \
 && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    # Pinned version and its SHA-256 per arch (the GitHub release API's "digest").
    pinned_version=2.4.2; \
    case "$TARGETARCH" in \
      amd64) asset="OrcaSlicer_Linux_AppImage_Ubuntu2404_V${ORCA_VERSION}.AppImage"; \
             pinned_sum=d12fb8c8eac1aecd2dfb6377acd48f994f8fa439ed5292fa532dd82880f029fd ;; \
      arm64) asset="OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_V${ORCA_VERSION}.AppImage"; \
             pinned_sum=e1a07275a25f176626c55a5df39e91bc4476d8c28ee4a3192ff758e29dd5c3ba ;; \
      *) echo "unsupported TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    if [ -n "$ORCA_SHA256" ]; then sum="$ORCA_SHA256"; \
    elif [ "$ORCA_VERSION" = "$pinned_version" ]; then sum="$pinned_sum"; \
    else echo "ORCA_VERSION=$ORCA_VERSION is not the pinned $pinned_version:" \
              "pass --build-arg ORCA_SHA256=<sha256 of $asset> (or 'skip')" >&2; exit 1; \
    fi; \
    cd /tmp; \
    curl -fsSL --retry 3 -o orca.AppImage \
      "https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v${ORCA_VERSION}/${asset}"; \
    if [ "$sum" = "skip" ]; then echo "WARNING: SHA-256 check skipped" >&2; \
    else echo "$sum  orca.AppImage" | sha256sum -c -; fi; \
    # squashfs offset = end of the 64-bit ELF runtime = e_shoff + e_shentsize * e_shnum
    shoff=$(od -An -tu8 -j40 -N8 orca.AppImage | tr -d ' '); \
    shentsize=$(od -An -tu2 -j58 -N2 orca.AppImage | tr -d ' '); \
    shnum=$(od -An -tu2 -j60 -N2 orca.AppImage | tr -d ' '); \
    unsquashfs -q -n -o "$((shoff + shentsize * shnum))" -d /opt/orca orca.AppImage; \
    rm orca.AppImage; \
    # HS-01 verified that STL -> G-code output is identical with these directories empty.
    # profiles/ is kept whole: Bambu 3MFs need profiles/BBL, and profile import (HS-03,
    # HS-16) may resolve `inherits` against the bundled vendor profiles.
    if [ "$ORCA_SLIM" = "1" ]; then \
      for d in hms web images handy_models i18n calib fonts; do \
        rm -rf "/opt/orca/resources/$d"; mkdir "/opt/orca/resources/$d"; \
      done; \
    fi; \
    echo "$ORCA_VERSION" > /opt/orca/VERSION

# --- Stage 2: runtime -------------------------------------------------------------------
FROM ubuntu:24.04
ARG ORCA_VERSION=2.4.2
ENV DEBIAN_FRONTEND=noninteractive
LABEL org.opencontainers.image.title="HeadlessSlicer slicer" \
      io.headlessslicer.orca-version="${ORCA_VERSION}"

# Libraries the AppImage links (DT_NEEDED) but does not bundle: GTK3, WebKitGTK 4.1,
# GStreamer, libsoup3, GL/GLU/EGL, X11/Wayland. The CLI never opens a window, but the
# binary does not load without them. python3-minimal plus libpython3.12-stdlib (json,
# subprocess, ...) run the standard-library-only worker.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libgtk-3-0t64 libwebkit2gtk-4.1-0 libsoup-3.0-0 libsecret-1-0 \
      libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 \
      libopengl0 libgl1 libglu1-mesa libegl1 libglx0 \
      libwayland-client0 libwayland-egl1 libwayland-server0 \
      libx11-6 libxext6 libsm6 libice6 libxkbcommon0 libdbus-1-3 \
      python3-minimal libpython3.12-stdlib \
 && rm -rf /var/lib/apt/lists/*

COPY --from=fetch /opt/orca /opt/orca
RUN printf '#!/bin/sh\nexec /opt/orca/AppRun "$@"\n' > /usr/local/bin/orca-slicer \
 && chmod +x /usr/local/bin/orca-slicer

COPY bin/ /usr/local/bin/
COPY worker/ /opt/headlessslicer/worker/
COPY selftest/ /opt/headlessslicer/selftest/

# Non-root, with the same UID/GID as the API image so both can share the /data volume.
# HOME and XDG_RUNTIME_DIR must be writable (Orca writes a small cache there).
RUN groupadd --gid 10001 slicer \
 && useradd --create-home --uid 10001 --gid 10001 slicer \
 && mkdir -p /data \
 && chown slicer:slicer /data
USER slicer
ENV HOME=/home/slicer \
    XDG_RUNTIME_DIR=/tmp/xdg-slicer \
    HS_DATA_DIR=/data
WORKDIR /home/slicer

# Smoke test at build time, so an Orca upgrade that cannot slice the reference cube
# fails the build (PRD UF7). Uses a throwaway HOME so nothing is left in the image.
RUN HOME=/tmp/build-home hs-slicer-selftest /tmp/build-selftest \
 && rm -rf /tmp/build-home /tmp/build-selftest /tmp/xdg-slicer

VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD ["hs-slicer-healthcheck"]
CMD ["hs-slicer-worker"]
