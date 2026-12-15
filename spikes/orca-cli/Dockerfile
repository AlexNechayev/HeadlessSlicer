# HS-01 spike: pinned OrcaSlicer CLI, headless, in a container.
#
#   docker build -t headlessslicer/orca-cli-spike:2.4.2 spikes/orca-cli
#   docker build --platform linux/amd64 ...                      # production arch
#   docker build --build-arg ORCA_VERSION=2.5.3 --build-arg ORCA_SHA256= ...   # other version, no checksum
#
# The official Linux AppImage is unpacked at build time (no FUSE at runtime) and its
# binary is run directly. Ubuntu 24.04 base because the AppImage is built on/for
# Ubuntu 24.04 and expects the host to provide GTK3/WebKitGTK 4.1/GL (see FINDINGS.md).

# --- Stage 1: download + unpack on the build machine's own arch --------------------
# `./orca.AppImage --appimage-extract` works natively, but fails with "Exec format error"
# when building linux/amd64 on an arm64 Mac (the AppImage magic bytes in the ELF header
# break binfmt/emulation). The payload is a plain squashfs appended to the runtime ELF,
# so unsquashfs at the ELF's end offset does the same job on any build arch.
FROM --platform=$BUILDPLATFORM ubuntu:24.04 AS fetch
ARG ORCA_VERSION=2.4.2
# Set by BuildKit from --platform (amd64 | arm64).
ARG TARGETARCH
# Pinned SHA-256 of the release assets (from the GitHub release API "digest").
# Pass ORCA_SHA256=<hash> to override, or an empty value to skip the check for other versions.
ARG ORCA_SHA256_AMD64=d12fb8c8eac1aecd2dfb6377acd48f994f8fa439ed5292fa532dd82880f029fd
ARG ORCA_SHA256_ARM64=e1a07275a25f176626c55a5df39e91bc4476d8c28ee4a3192ff758e29dd5c3ba
ARG ORCA_SHA256=unset
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl squashfs-tools \
 && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) asset="OrcaSlicer_Linux_AppImage_Ubuntu2404_V${ORCA_VERSION}.AppImage"; sum="$ORCA_SHA256_AMD64" ;; \
      arm64) asset="OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_V${ORCA_VERSION}.AppImage"; sum="$ORCA_SHA256_ARM64" ;; \
      *) echo "unsupported TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    [ "$ORCA_SHA256" = "unset" ] || sum="$ORCA_SHA256"; \
    cd /tmp; \
    curl -fsSL --retry 3 -o orca.AppImage \
      "https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v${ORCA_VERSION}/${asset}"; \
    if [ -n "$sum" ]; then echo "$sum  orca.AppImage" | sha256sum -c -; fi; \
    # squashfs offset = end of the 64-bit ELF runtime = e_shoff + e_shentsize * e_shnum
    shoff=$(od -An -tu8 -j40 -N8 orca.AppImage | tr -d ' '); \
    shentsize=$(od -An -tu2 -j58 -N2 orca.AppImage | tr -d ' '); \
    shnum=$(od -An -tu2 -j60 -N2 orca.AppImage | tr -d ' '); \
    offset=$((shoff + shentsize * shnum)); \
    unsquashfs -q -n -o "$offset" -d /opt/orca orca.AppImage; \
    rm orca.AppImage; \
    echo "$ORCA_VERSION" > /opt/orca/VERSION

# --- Stage 2: runtime ---------------------------------------------------------------
FROM ubuntu:24.04
# 1 = also install Xvfb (only useful for --export-3mf plate thumbnails on Orca >= 2.5.0).
ARG WITH_XVFB=0
ENV DEBIAN_FRONTEND=noninteractive

# Runtime libraries the AppImage does not bundle: it links GTK3, WebKitGTK 4.1,
# GStreamer, libsoup3, GL/GLU/EGL, X11/Wayland client libs directly (DT_NEEDED),
# so they must exist even though the CLI never opens a window.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libgtk-3-0t64 libwebkit2gtk-4.1-0 libsoup-3.0-0 libsecret-1-0 \
      libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 \
      libopengl0 libgl1 libglu1-mesa libegl1 libglx0 \
      libwayland-client0 libwayland-egl1 libwayland-server0 \
      libx11-6 libxext6 libsm6 libice6 libxkbcommon0 libdbus-1-3 \
      python3-minimal \
 && if [ "$WITH_XVFB" = "1" ]; then apt-get install -y --no-install-recommends xvfb xauth libgl1-mesa-dri; fi \
 && rm -rf /var/lib/apt/lists/*

COPY --from=fetch /opt/orca /opt/orca
RUN printf '#!/bin/sh\nexec /opt/orca/AppRun "$@"\n' > /usr/local/bin/orca-slicer \
 && chmod +x /usr/local/bin/orca-slicer

COPY tools/ /opt/spike/tools/
COPY fixtures/ /opt/spike/fixtures/

# Non-root; HOME/XDG dirs must be writable (Orca writes a small cache there).
RUN useradd --create-home --uid 10001 slicer
USER slicer
ENV HOME=/home/slicer XDG_RUNTIME_DIR=/tmp/xdg-slicer
WORKDIR /work

ENTRYPOINT ["orca-slicer"]
CMD ["--help"]
