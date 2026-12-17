# HeadlessSlicer backend

Python 3.12 + FastAPI, managed with [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                                 # create .venv and install deps
HS_DATA_DIR=./data uv run python -m headlessslicer     # serve on :8000, every log line JSON
HS_DATA_DIR=./data uv run uvicorn headlessslicer.main:app --reload  # dev server with reload
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

Or use the root `Makefile` (`make install`, `make check`).

`python -m headlessslicer` is the production entry point: uvicorn's own startup lines are
JSON too. Under plain `uvicorn` the first couple of lines are uvicorn's text format; JSON
logging takes over when the app starts.

## Configuration

All settings come from environment variables with the `HS_` prefix
(`src/headlessslicer/config.py`).

| Variable | Default | Description |
|---|---|---|
| `HS_DATA_DIR` | `/data` | Root of persistent state. The SQLite database is `$HS_DATA_DIR/app.db`. Created at startup if missing. Point it somewhere writable for local dev (e.g. `./data`, which git ignores). |
| `HS_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` (case-insensitive). |
| `HS_MOONRAKER_URL` | unset | Moonraker base URL, e.g. `http://printer.lan:7125`. Optional for now; used by the printer integration. |
| `HS_MOONRAKER_API_KEY` | unset | Moonraker API key, only needed when Moonraker requires one (`[authorization]` without a trusted client range for this host). Sent as `X-Api-Key` on HTTP requests and the WebSocket handshake. Never logged. |
| `HS_HOST` | `0.0.0.0` | Bind address for `python -m headlessslicer`. Use the LAN interface address to avoid listening elsewhere (PRD §8). |
| `HS_PORT` | `8000` | Port for `python -m headlessslicer`. |
| `HS_MAX_UPLOAD_MB` | `200` | Largest accepted uploaded file, per file (MiB). |
| `HS_MAX_EXTRACT_MB` | `1024` | Most bytes a job's ZIP archives may extract to in total (MiB). Also caps the uncompressed size of one 3MF. |
| `HS_MAX_FILES_PER_JOB` | `500` | Most files in one job: uploads plus extracted archive entries (junk not counted). |
| `HS_JOB_TTL_HOURS` | `24` | Job directories idle for longer are deleted (at startup, then hourly). Queued or running slices are kept. |
| `HS_ORCA_VERSION` | unset | Pinned Orca version shown in Settings, Diagnostics (fallback when the worker heartbeat and `<resources>/../VERSION` do not say). |
| `HS_ORCA_RESOURCES_DIR` | unset | OrcaSlicer's `resources` dir of the pinned version; `<dir>/profiles` holds the vendor profiles used to resolve imported presets. The api image sets `/opt/orca/resources` (copied from the slicer image by compose). |

## Layout

```
src/headlessslicer/
  __main__.py      python -m headlessslicer (uvicorn with JSON logging)
  main.py          create_app() factory + lifespan (logging, DB + migrations, event bus)
  config.py        Settings (pydantic-settings, HS_ prefix)
  logging.py       JSON formatter, configure_logging(), request_id context var
  events.py        Event envelope + in-process EventBus
  db/
    __init__.py    Database: the SQLite connection (aiosqlite), ping()
    migrate.py     migration runner
    migrations/    NNNN_name.sql files
  ingest/          model file ingest (library; see "Model ingest")
    core.py        ingest(), check_upload_name(), load_result()
    jobs.py        job directories: create_job(), get_job(), delete_job()
    archive.py     safe ZIP extraction and limit checks
    detect.py      content sniffing + metadata for STL / OBJ / 3MF
    models.py      IngestResult, ModelFile, IngestLimits, IncomingFile
    errors.py      IngestError hierarchy
  moonraker/       Moonraker client (not wired into the app yet; HS-13 does that)
    http.py        MoonrakerClient: typed REST calls
    websocket.py   MoonrakerWebSocket: JSON-RPC, reconnect + resubscribe, events
    state.py       PrinterStateTracker, PrinterStatus, derived PrinterState
    models.py      pydantic response models
    errors.py      MoonrakerError hierarchy
  api/
    __init__.py    api_router (everything under /api)
    deps.py        SettingsDep, DatabaseDep, EventBusDep
    middleware.py  request ids (X-Request-ID) + access log
    health.py      GET /api/health
    printables.py  GET /api/printables/resolve, /api/printables/health
    ws.py          /api/ws
  printables/      Printables metadata lookup; client.py is the only code that talks to Printables
```

## API

- `GET /api/health`: `{"status": "ok", "version": "...", "database": {"reachable": true,
  "schema_version": 1}}`. Returns 503 with `"status": "degraded"` when SQLite does not answer.
- `/api/ws`: WebSocket. Every message is an event envelope
  `{"type": "printer.status", "ts": "2026-12-15T10:00:00Z", "data": {...}}`. The first
  message after connecting is `hello` (`data.version`). When the server shuts down it closes
  the socket with code 1001; reconnect with backoff.
- `GET /api/printables/resolve?url=`: metadata for a pasted Printables model link (any locale,
  query string or fragment) or bare model id: `{"id", "name", "url", "author": {"name",
  "handle"} | null, "license": {"name", "abbreviation"} | null, "preview_url", "images": [...],
  "files": [{"id", "name", "category": "model|gcode|sla|other", "type": "stl", "size_bytes",
  "preview_url"}]}`. Image URLs point at `media.printables.com`; load them directly. Errors are
  `{"code", "message"}`: `invalid_url` (400), `not_found` (404), `blocked` (503, Cloudflare
  challenge/403/429) and `upstream_error` (502). Answers are cached for 10 minutes (errors for 1),
  the timeout is 8 s. It uses Printables' undocumented GraphQL API anonymously: no cookies,
  no tokens, honest User-Agent, and it never downloads model files (PRD F2, R1, R2).
- `GET /api/printables/health`: `{"status": "ok|blocked|error", "checked_at", "model_id",
  "code", "message"}`, always HTTP 200. Resolves a fixed public model (3D Benchy, 3161),
  using the same cache.
- `POST /api/uploads`: multipart upload, one or more file parts (any field name; parts
  without a filename are ignored). Returns the ingest result `{"job_id", "files": [ModelFile],
  "ignored": [...]}` (see "Model ingest"). Parts are streamed to disk in chunks, so memory use is
  flat. Errors are `{"code", "message", "filename"?}`: `invalid_request` (400, not multipart, no
  files, malformed body), `unsupported_upload` (415, PDF/image/other non-model name),
  `file_too_large`, `extract_too_large`, `too_many_files`, `compression_ratio` (all 413) and
  `unsafe_archive` (422). A failed, aborted or disconnected upload leaves no job directory.
- `GET /api/jobs/{job_id}`: the stored ingest result. `404 {"code": "job_not_found"}` for an
  unknown or malformed id (ids must be 32 hex chars, so no path traversal).
- `DELETE /api/jobs/{job_id}`: removes the job directory; 204, or the same 404.

**Slice jobs (HS-20).** The job already exists from the upload, so the slice is created *on* it:
- `POST /api/jobs/{job_id}/slice` with `{file_id, plate?, process, filament, overrides?, arrange?}`
  (preset names from `GET /api/profiles`; `overrides` as in HS-19; `arrange` re-arranges a 3MF
  plate that doesn't fit). Returns `202 {job_id, state: "queued", queue_position}`. Errors are
  `{code, message, recommendation?}`: `job_not_found`, `file_not_found`, `preset_not_found`,
  `plate_not_found` (404); `no_active_profiles`, `slice_in_progress` (409); `unsupported_file`,
  `object_too_large`, `invalid_3mf`, `invalid_machine_profile` and `plate_does_not_fit` (422, with
  `recommendation: "arrange"`; resend with `arrange: true`).
- `GET /api/jobs/{job_id}/slice`: `{state: queued|running|done|failed, queue_position, stage,
  percent, elapsed_s}`, plus once ended `ok`, `metadata` (`estimated_time_s`, `estimated_time`,
  `filament_mm`, `filament_g`, `layer_height`, `layer_count`), `warnings`, `error {code, message}`
  and `log_tail` (failed), `gcode_url`, `log_url`, `thumbnail_url` (3MF projects). 404
  `slice_not_found` before the first slice.
- `GET /api/jobs/{job_id}/gcode` (attachment), `/log` (text), `/thumbnail` (PNG); 404
  `file_not_found` when there is none. File names come from JSON written by the worker, so each is
  resolved and must stay inside the job directory.
- Events on `/api/ws`: `slice.progress` (`job_id, state, queue_position, stage, percent,
  elapsed_s`; the last one also has `ok, error_code, error`), then `slice.done` or `slice.failed`
  with the same body as `GET .../slice`. The watchers are tasks owned by the app: cancelled on
  shutdown, restarted at startup for slices still in flight (the worker keeps going).
- Cleanup: `HS_JOB_TTL_HOURS`; a job counts as active at its newest of dir/ingest/slice files; a
  request without result older than 6 h is treated as abandoned.

**Security (uploads).** The API is LAN-only and unauthenticated, like the rest of it; do not
expose it to the internet. Limits: `HS_MAX_UPLOAD_MB` per file (enforced while streaming),
`HS_MAX_FILES_PER_JOB` files, `HS_MAX_EXTRACT_MB` extracted per job, a zip-bomb ratio check, only
STL/3MF/OBJ/ZIP (plus listed-but-unsupported CAD) names accepted, file names reduced to a base
name, archive entries confined to the job directory. HS-43 will add a shared-token header
for the iOS Shortcut upload route.

Every HTTP response carries an `X-Request-ID` header (taken from the request when it sends
one, otherwise generated). Log lines written while handling the request include it.

## Publishing events

Anything that should reach connected clients goes through the `EventBus` on
`app.state.event_bus` (or the `EventBusDep` dependency in a route):

```python
bus.publish("slice.progress", {"job_id": job_id, "percent": 42})  # dict payload
bus.publish("printer.status", status_model)  # or a pydantic model
```

Use dotted `area.name` types. `publish` never blocks; a client that falls behind loses its
oldest queued events (100 per client). Call it from the event loop; from a thread use
`loop.call_soon_threadsafe(bus.publish, ...)`.

## Moonraker client

`headlessslicer.moonraker` is the only code that talks to the printer.

```python
from headlessslicer.moonraker import (
    PrinterStateTracker,
    client_from_settings,
    websocket_from_settings,
)

async with client_from_settings(settings) as moonraker:  # HTTP
    await moonraker.upload_file(name, gcode, path="headlessslicer")
    await moonraker.start_print(f"headlessslicer/{name}")  # separate call (F9)

ws = websocket_from_settings(settings)  # subscribes to DEFAULT_SUBSCRIPTION
tracker = PrinterStateTracker()
ws.add_listener(tracker.handle)  # or: async with ws.events() as events: ...
await ws.start()  # connects in the background, reconnects forever
tracker.status  # PrinterStatus: state, message, temps, progress
await ws.close()
```

Errors: `MoonrakerUnreachableError` (incl. `MoonrakerTimeoutError`) when there is no
answer, `MoonrakerAPIError` with Moonraker's `message` when it answers with an error,
`KlippyNotReadyError` when Klipper is not ready, `SpoolmanError` from the Spoolman proxy.
The tests run against an in-process fake Moonraker (`tests/moonraker/fake_moonraker.py`).

## Database migrations

Migrations run automatically at startup. To change the schema, add the next numbered file to
`src/headlessslicer/db/migrations/`, e.g. `0002_filament_mapping.sql`:

- name it `NNNN_lowercase_name.sql` with the next free four-digit number;
- write plain SQL without `BEGIN`/`COMMIT`: the runner wraps each file in a transaction
  together with its row in `schema_migrations`, so a failing migration leaves nothing behind;
- never edit a migration that has been merged; add a new one instead.

The app refuses to start against a database whose schema is newer than the build knows.

## Model ingest

`headlessslicer.ingest` turns uploaded files into a job directory and a list of models the
user can pick from (PRD F3). It is synchronous; call it from a worker thread in async code.

```python
from headlessslicer.ingest import IncomingFile, IngestLimits, check_upload_name, create_job, ingest

check_upload_name(upload.filename)  # UnsupportedUploadError for PDFs, images, ...
job = create_job(settings.data_dir)
result = ingest(
    job, [IncomingFile(upload.filename, upload.file)], IngestLimits.from_settings(settings)
)
for f in result.files:  # f.id, f.name, f.path, f.type, f.size,
    ...  # f.supported, f.reason_code, f.reason,
    # f.stl / f.obj / f.three_mf metadata
```

Job directory layout:

```
$HS_DATA_DIR/jobs/<job_id>/      job_id: 32 hex chars (uuid4); get_job() validates it
  source/                        plain uploads, and ZIP contents under <zip stem>/
  ingest.json                    the IngestResult (load_result(job))
  incoming/                      transient, only while ingest() runs
```

`ModelFile.path` is relative to `source/`. `type` comes from the content (a `.zip` that is
really a 3MF is a `3mf`), so use it rather than the extension.

- Accepted: STL (binary and ASCII), OBJ, 3MF (plain and Bambu/Orca projects) and ZIPs of
  these. Everything else is listed with `supported: false` and a `reason_code`:
  `unsupported_type` (STEP, IGES, F3D, SCAD: "not supported yet"), `not_a_model` (PDF,
  images, text), `corrupt`, `empty_model` (3MF without a model, STL with no triangles, OBJ
  without faces), `nested_archive`, `encrypted`.
- 3MF metadata: objects and instances on the build plate, plates (from
  `Metadata/model_settings.config`, else the `Metadata/plate_N.png` thumbnails) with their
  thumbnail member paths, `is_project` (`Metadata/project_settings.config` present) and the
  writing application. XML is parsed with defusedxml.
- ZIPs are extracted one level deep only: a ZIP inside a ZIP is listed as `nested_archive`
  and not extracted. `__MACOSX`, hidden files (`.DS_Store`, `._*`), `Thumbs.db` and
  `desktop.ini` are skipped and reported in `result.ignored`.

Errors (all `IngestError`, with `.code` and `.filename`) abort the whole ingest; the job
directory may hold partial output, so delete it with `delete_job(job)`:

| Error | `code` | When |
|---|---|---|
| `FileTooLargeError` | `file_too_large` | an upload exceeds `HS_MAX_UPLOAD_MB` |
| `ExtractTooLargeError` | `extract_too_large` | ZIPs extract to more than `HS_MAX_EXTRACT_MB` in total, or one 3MF is larger uncompressed |
| `TooManyFilesError` | `too_many_files` | more than `HS_MAX_FILES_PER_JOB` files, or a ZIP with over 10x that many raw entries |
| `CompressionRatioError` | `compression_ratio` | an entry over 1 MiB compresses better than 100:1 (zip bomb) |
| `UnsafeArchiveError` | `unsafe_archive` | `..` or absolute paths (zip-slip), symlinks, duplicate entries |
| `UnsupportedUploadError` | `unsupported_upload` | raised by `check_upload_name()` only |

The first four subclass `LimitExceededError` (HTTP 413).

## Profile import

`headlessslicer.profiles` imports the desktop's Orca preset bundle (PRD F4, HS-03 findings).

| Endpoint | |
|---|---|
| `POST /api/profiles/import` | multipart: `bundle` (`.orca_printer`), optional `vendor` (ZIP of `<Orca data dir>/system/<Vendor>.json` + `<Vendor>/`). 201 with a preview: `id`, printer/process/filament names, `warnings`, `diff` against the active set (`added`, `removed`, `changed[].keys[]` with `old`/`new` and the preset that set each). Nothing is active yet. 422 `invalid_bundle`, `invalid_vendor`, `unresolved_inheritance` (names the missing vendor/preset); 400 `unsafe_archive`; 413 `limit_exceeded`. |
| `GET /api/profiles/import/{id}` | The preview again, diffed against the current active set. 404 once activated or expired (staging is purged after 24 h). |
| `POST /api/profiles/import/{id}/activate` | Atomically makes it the active set; returns the active listing. Idempotent. |
| `GET /api/profiles` | Active `printer`, `processes`, `filaments` (names plus system name); `set_id: null` before the first activation. |

Storage: `$HS_DATA_DIR/profiles/.staging/<id>/` until activated, then `profiles/<id>/` (rename), with
`raw/` (uploads as received), `flat/machine.json`, `flat/{process,filament}/<slug>.json`
(flattened, `compatible_printers` set, no chain left) and `manifest.json`. The active set is the
`profiles.active` row in `settings`; previous sets stay on disk. Resolution order: uploaded vendor,
then `$HS_ORCA_RESOURCES_DIR/profiles`. Code that slices uses
`await ProfileService.active_set()` then `.preset_path("process", name)` (`"machine"` takes no name).
