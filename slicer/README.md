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

## Worker (HS-18)

The container runs `hs-slicer-worker`: the build-time self-test again at start, then
`worker/hs_slicer_worker.py` (Python standard library only) until stopped. It slices **one job at a
time, FIFO**, one `orca-slicer` process per job, using the command from HS-01 (`--slice 0
--load-settings machine;process --load-filaments f1;... --outputdir <job>/slice --logfile ... --debug 3`).

**Why in the slicer container, driven by files:** the api cannot `docker exec`, and copying the
1 GB Orca install into the api image would couple the two. The worker watches the `/data` volume
both services already share, so no new network port, auth or queue service is needed.

Contract, in `/data/jobs/<job_id>/` (details in the worker's module docstring):

| File | Written by | Content |
|---|---|---|
| `slice-request.json` | api (atomic rename) | `model`, `machine`, `process`, `filaments[]` (flattened profile paths), optional `thumbnail_png`, `timeout_s` |
| `slice-progress.json` | worker | `state` queued/running/done/failed, `queue_position` (0 running, 1 next), `stage`, `percent`, `elapsed_s` |
| `slice-result.json` | worker, last | `ok`, `error_code` + `error` (our wording), `exit_code`, `gcode`, `metadata`, `warnings`, `thumbnail`, `log_tail` |
| `slice/` | worker | `plate_1.gcode`, Orca's `result.json`, `orca.log`, `stdout.txt` |

- **Result, not exit code.** Orca's `result.json` decides; its error codes map to our own messages
  (Orca's text mentions Bambu cloud and 3MF files). Exit 137 / SIGKILL without a `result.json` is
  `out_of_memory`.
- **Timeout.** `HS_SLICE_TIMEOUT_S` (default 600, per request `timeout_s`); the process group is
  killed (`--mstpp` does not abort).
- **Progress.** Orca's CLI prints none, so `percent` is a coarse estimate (preparing 2, slicing
  5-85 against the timeout budget, finishing 90, done 100).
- **Metadata** from the G-code comments: estimated time, filament mm and g, layer height and
  count, plus Orca's warnings.
- **Thumbnails.** The CLI never writes them. If the request names a PNG (the 3MF's
  `plate_N.png`), it is embedded after `; HEADER_BLOCK_END` at its own size. Rendering a thumbnail
  from the mesh is not done yet: `render_thumbnail()` in the worker is the hook (TODO).
- **Health.** The worker rewrites `/data/slicer-worker.json` every ~2 s, also while slicing; the
  healthcheck needs it fresh and `orca-slicer --help` working. The api reads it with
  `headlessslicer.slicing.worker_status`.
- **Tests.** `make test-slicer` (fake `orca-slicer`: timeout, OOM, failures, parsing, FIFO).
