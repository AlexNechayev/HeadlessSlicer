# Slicer image

The pinned OrcaSlicer CLI, running headless as a non-root user (UID/GID 10001, shared with
the API so both can use the `/data` volume). Built from the findings of the **HS-01** spike
(`spikes/orca-cli/FINDINGS.md`) and run by the root `docker-compose.yml` as the `slicer`
service.

```sh
make images                                   # build all images (or: docker compose build slicer)
docker build -t headlessslicer/slicer slicer  # this image only, native arch
docker build --platform linux/amd64 -t headlessslicer/slicer slicer   # production arch
```

- **Version pinning.** `ORCA_VERSION` (default `2.4.2`, `HS_ORCA_VERSION` in `.env`) picks the
  release; the AppImage's SHA-256 is pinned per arch in the `Dockerfile` for that version. Another
  version needs `ORCA_SHA256` (`HS_ORCA_SHA256`), or `skip` for experiments.
- **Extraction.** The AppImage is unpacked with `unsquashfs` on the build machine's arch, so an
  amd64 image builds on an arm64 Mac. No FUSE or Xvfb at runtime.
- **Slimming.** `ORCA_SLIM=1` (default) empties `resources/{hms,web,images,handy_models,i18n,calib,fonts}`,
  which HS-01 showed does not change STL → G-code output. `resources/profiles/` is kept whole
  (Bambu 3MFs need `profiles/BBL`; profile import may resolve `inherits` against vendor profiles).
- **Self-test.** `hs-slicer-selftest [DIR]` slices the reference 20 mm cube in `selftest/` (the
  HS-01 fixtures: flattened Generic Klipper machine, 0.20 mm process, Generic PLA) and checks
  `result.json` and the G-code. It runs during the image build, so an Orca upgrade that cannot
  slice fails the build (PRD UF7).
- **Memory.** Give the container at least 1 GB (`HS_SLICER_MEMORY`, default `2g`); large models
  are OOM-killed below that (exit 137).
- **Network.** In compose the container is on an internal network only: no internet access.

## Until HS-18

There is no job worker yet. The container runs `hs-slicer-placeholder`, which runs the self-test
on start, then idles. The healthcheck (`hs-slicer-healthcheck`) passes when that self-test
succeeded and `orca-slicer --help` still loads the binary.

**HS-18** replaces the `CMD` with the worker. The run contract from HS-01: one `orca-slicer`
process per job with its own `--outputdir` under `/data/jobs`, `--logfile … --debug 3` for the
log, `result.json` as the status, a worker-side timeout, and thumbnails rendered by the worker
(the CLI never writes them).
