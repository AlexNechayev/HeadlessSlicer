"""HeadlessSlicer slicer worker (HS-18): runs the OrcaSlicer CLI for queued jobs, one at a time.

Standard library only (it runs on the slicer image's system Python). It talks to the api
service through files on the shared data volume, inside each job directory
``$HS_DATA_DIR/jobs/<job_id>/``:

  slice-request.json   written by the api (atomically: write a temp file, then rename). Fields:
                         model          path to the model (STL/3MF/...)            required
                         machine        flattened machine profile JSON             required
                         process        flattened process profile JSON             required
                         filaments      list of flattened filament profile JSONs   required, >= 1
                         thumbnail_png  PNG to embed as the G-code thumbnail       optional
                         args           extra orca options, e.g. ["--slice", "2"]  optional
                         timeout_s      overrides HS_SLICE_TIMEOUT_S for this job  optional
                       Relative paths are relative to the job directory; every path must
                       resolve inside the data directory.
  slice-progress.json  written by the worker on every state change and about every second:
                         state queued|running|done|failed, queue_position (0 = running,
                         1 = next), stage, percent, elapsed_s, updated_at
  slice-result.json    written once, last (its presence means the job is finished). On success
                         ok=true plus gcode path and ``metadata``; on failure ok=false plus
                         ``error_code`` / ``error`` (our wording), ``exit_code``, ``log_tail``.
  slice/               Orca's output directory: plate_1.gcode, result.json (Orca's own),
                       orca.log, stdout.txt (stdout and stderr of the CLI)

Jobs run strictly one at a time in FIFO order (by the request file's modification time).
``$HS_DATA_DIR/slicer-worker.json`` is the worker's heartbeat (see worker_status in the api).

Run as ``python3 -m hs_slicer_worker``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import signal
import struct
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("hs_slicer_worker")

REQUEST = "slice-request.json"
PROGRESS = "slice-progress.json"
RESULT = "slice-result.json"
OUTDIR = "slice"
HEARTBEAT = "slicer-worker.json"

DEFAULT_TIMEOUT_S = 600

# Our wording for Orca's CLI codes (Utils.hpp CLI_*; Orca's own text talks about Bambu cloud
# uploads and 3MF files even for STL input, see spikes/orca-cli/FINDINGS.md).
ERROR_MESSAGES: dict[int, tuple[str, str]] = {
    -3: ("input_not_found", "The model or a profile file could not be found."),
    -5: ("profile_invalid", "A slicing profile is not valid JSON and could not be read."),
    -17: (
        "profile_incompatible",
        "The process profile is not compatible with the printer profile.",
    ),
    -24: ("model_unsupported", "This 3MF file was made by an unsupported version of the slicer."),
    -50: (
        "model_outside_bed",
        "The model does not fit on the print bed or is taller than the printer allows.",
    ),
    -52: ("model_outside_bed", "Part of the model is outside the print bed."),
    -58: ("timeout", "Slicing took longer than the allowed time."),
    -59: ("model_too_complex", "The model has too many triangles to slice."),
    -100: (
        "slicing_failed",
        "The model could not be sliced. Its mesh may be broken or open; try repairing it.",
    ),
}
GENERIC_FAILURE = ("slicing_failed", "Slicing failed. See the slice log for details.")


# --- small file helpers -----------------------------------------------------------------


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- thumbnails -------------------------------------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# A provider returns PNG bytes for a request, or None. TODO(thumbnails): add a provider that
# renders the mesh (spikes/orca-cli/tools/gcode_thumbs.py has a pure-Python rasterizer) for
# models that come without a plate_N.png; render_thumbnail below is the hook for it.
ThumbnailProvider = Callable[[dict[str, Any], Path], "bytes | None"]


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def plate_png_provider(request: dict[str, Any], job_dir: Path) -> bytes | None:
    """The PNG the request names (the 3MF's Metadata/plate_N.png, extracted by the api)."""
    ref = request.get("thumbnail_png")
    if not ref:
        return None
    return resolve_path(ref, job_dir).read_bytes()


def render_thumbnail(request: dict[str, Any], job_dir: Path) -> bytes | None:
    """TODO: render a thumbnail from the mesh. Out of scope for HS-18; returns None."""
    return None


DEFAULT_THUMBNAIL_PROVIDERS: tuple[ThumbnailProvider, ...] = (plate_png_provider, render_thumbnail)


def thumbnail_block(png: bytes) -> list[str] | None:
    """The PrusaSlicer/Orca ``thumbnail begin`` block at the PNG's own size (no resampling)."""
    size = png_size(png)
    if size is None:
        return None
    b64 = base64.b64encode(png).decode()
    lines = [";", "; THUMBNAIL_BLOCK_START", f"; thumbnail begin {size[0]}x{size[1]} {len(b64)}"]
    lines += [f"; {b64[i : i + 78]}" for i in range(0, len(b64), 78)]
    return [*lines, "; thumbnail end", "; THUMBNAIL_BLOCK_END", ";"]


def embed_thumbnail(gcode: Path, png: bytes) -> bool:
    """Insert the thumbnail after ``; HEADER_BLOCK_END`` (or at the top). False if invalid."""
    block = thumbnail_block(png)
    if block is None:
        return False
    tmp = gcode.with_name(gcode.name + ".thumb")
    done = False
    with gcode.open("rb") as src, tmp.open("wb") as dst:
        for raw in src:
            dst.write(raw)
            if not done and raw.startswith(b"; HEADER_BLOCK_END"):
                dst.write(("\n".join(block) + "\n").encode())
                done = True
    if not done:  # no header block: prepend instead
        with gcode.open("rb") as src, tmp.open("wb") as dst:
            dst.write(("\n".join(block) + "\n").encode())
            dst.write(src.read())
    os.replace(tmp, gcode)
    return True


# --- parsing Orca's output --------------------------------------------------------------

_TIME_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([dhms])")
_UNIT_S = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_duration(text: str) -> float | None:
    """'1d 2h 3m 4s' -> seconds."""
    parts = _TIME_PART.findall(text)
    return round(sum(float(n) * _UNIT_S[u] for n, u in parts), 1) if parts else None


def _floats(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text)]


def parse_gcode_metadata(gcode: Path) -> dict[str, Any]:
    """Estimated time, filament use, layer count and height from Orca's ``; key = value`` lines."""
    wanted = {
        "estimated printing time (normal mode)": "time",
        "filament used [mm]": "filament_mm",
        "filament used [g]": "filament_g",
        "total filament used [g]": "total_g",
        "total layers count": "layers",
        "total layer number": "layers_header",
        "layer_height": "layer_height",
        "max_z_height": "max_z",
    }
    found: dict[str, str] = {}
    with gcode.open("r", errors="replace") as fh:
        for line in fh:
            if not line.startswith("; "):
                continue
            key, sep, value = line[2:].partition(" = ")
            if not sep:
                key, sep, value = line[2:].partition(": ")  # header block uses 'key: value'
            name = wanted.get(key.strip())
            if sep and name and name not in found:
                found[name] = value.strip()
    meta: dict[str, Any] = {}
    if "time" in found:
        meta["estimated_time_s"] = parse_duration(found["time"])
        meta["estimated_time"] = found["time"]
    if "filament_mm" in found:
        per_slot = _floats(found["filament_mm"])
        meta["filament_mm"] = round(sum(per_slot), 2)
        meta["filament_mm_per_slot"] = per_slot
    if "filament_g" in found or "total_g" in found:
        per_slot = _floats(found.get("filament_g", ""))
        meta["filament_g"] = (
            _floats(found["total_g"])[0] if "total_g" in found else round(sum(per_slot), 2)
        )
        meta["filament_g_per_slot"] = per_slot
    layers = found.get("layers") or found.get("layers_header")
    if layers:
        meta["layer_count"] = int(float(layers))
    if "layer_height" in found:
        meta["layer_height"] = _floats(found["layer_height"])[0]
    if "max_z" in found:
        meta["max_z_mm"] = _floats(found["max_z"])[0]
    return meta


def map_failure(
    *, return_code: int | None, exit_code: int | None, timed_out: bool, oom: bool
) -> tuple[str, str]:
    if timed_out:
        return "timeout", "Slicing took longer than the allowed time and was stopped."
    if oom:
        return (
            "out_of_memory",
            "The slicer ran out of memory: the model is too complex for this server.",
        )
    if return_code is not None and return_code in ERROR_MESSAGES:
        return ERROR_MESSAGES[return_code]
    if return_code is None:
        return (
            "no_result",
            f"The slicer stopped without a result (exit code {exit_code}). See the slice log.",
        )
    return GENERIC_FAILURE


# --- the worker -------------------------------------------------------------------------


def resolve_path(ref: str, job_dir: Path) -> Path:
    """Resolve a request path (relative to the job dir) and require it inside the data dir."""
    data_dir = job_dir.parent.parent.resolve()
    path = (job_dir / ref).resolve()  # an absolute ref replaces job_dir
    if not path.is_relative_to(data_dir):
        raise ValueError(f"path outside the data directory: {ref}")
    return path


class RequestError(ValueError):
    pass


def validate_request(request: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    """Return the request with resolved absolute paths. Raises RequestError."""
    try:
        model = resolve_path(str(request["model"]), job_dir)
        machine = resolve_path(str(request["machine"]), job_dir)
        process = resolve_path(str(request["process"]), job_dir)
        filaments = [resolve_path(str(f), job_dir) for f in request["filaments"]]
    except KeyError as e:
        raise RequestError(f"missing field: {e.args[0]}") from e
    except (ValueError, TypeError) as e:
        raise RequestError(str(e)) from e
    if not filaments:
        raise RequestError("at least one filament profile is required")
    for p in (model, machine, process, *filaments):
        if not p.is_file():
            raise RequestError(f"file not found: {p.name}")
    args = request.get("args")
    if args is not None and not (isinstance(args, list) and all(isinstance(a, str) for a in args)):
        raise RequestError("args must be a list of strings")
    return {**request, "model": model, "machine": machine, "process": process,
            "filaments": filaments}  # fmt: skip


class Worker:
    def __init__(
        self,
        data_dir: Path,
        orca_bin: str = "orca-slicer",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        poll_s: float = 1.0,
        thumbnail_providers: tuple[ThumbnailProvider, ...] = DEFAULT_THUMBNAIL_PROVIDERS,
    ) -> None:
        self.data_dir = data_dir
        self.jobs_dir = data_dir / "jobs"
        self.orca_bin = orca_bin
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self.thumbnail_providers = thumbnail_providers
        self.stopping = False
        self.current: str | None = None
        self._last_beat = 0.0

    # queue ---------------------------------------------------------------------------

    def pending(self) -> list[Path]:
        """Job directories with a request and no result yet, oldest request first."""
        found: list[tuple[int, str, Path]] = []
        for req in self.jobs_dir.glob(f"*/{REQUEST}"):
            job_dir = req.parent
            if (job_dir / RESULT).exists():
                continue
            try:
                found.append((req.stat().st_mtime_ns, job_dir.name, job_dir))
            except OSError:
                continue
        return [d for _, _, d in sorted(found)]

    def update_positions(self, queue: list[Path], running: Path | None = None) -> None:
        """Write queued progress for each waiting job (position 1 = next to run)."""
        waiting = [d for d in queue if d != running]
        for pos, job_dir in enumerate(waiting, start=1):
            prev = read_json(job_dir / PROGRESS) or {}
            if prev.get("state") == "queued" and prev.get("queue_position") == pos:
                continue
            self.write_progress(job_dir, state="queued", stage="queued", percent=0,
                                queue_position=pos)  # fmt: skip

    def write_progress(self, job_dir: Path, **fields: Any) -> None:
        data = {"job_id": job_dir.name, "state": "queued", "queue_position": 0, "stage": None,
                "percent": None, "elapsed_s": 0.0, **fields, "updated_at": now_iso()}  # fmt: skip
        write_json_atomic(job_dir / PROGRESS, data)

    def heartbeat(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_beat < 2:
            return
        self._last_beat = now
        write_json_atomic(
            self.data_dir / HEARTBEAT,
            {"pid": os.getpid(), "busy_job": self.current, "updated_at": now_iso(),
             "ts": time.time()},
        )  # fmt: skip

    # main loop -----------------------------------------------------------------------

    def recover(self) -> None:
        """A job left 'running' by a crashed worker is failed, not silently re-run."""
        for job_dir in self.pending():
            prog = read_json(job_dir / PROGRESS)
            if prog and prog.get("state") == "running":
                self.finish(job_dir, self.failure_result("worker_restarted",
                            "The slicer restarted while slicing this job. Please try again."))  # fmt: skip

    def run_forever(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.recover()
        while not self.stopping:
            self.heartbeat()
            queue = self.pending()
            if not queue:
                time.sleep(self.poll_s)
                continue
            self.update_positions(queue)
            self.run_job(queue[0])

    def run_once(self) -> bool:
        """Run the oldest pending job, if any. For tests."""
        queue = self.pending()
        if not queue:
            return False
        self.update_positions(queue)
        self.run_job(queue[0])
        return True

    # one job -------------------------------------------------------------------------

    def run_job(self, job_dir: Path) -> None:
        self.current = job_dir.name
        started = time.monotonic()
        try:
            request = read_json(job_dir / REQUEST)
            if request is None:
                result = self.failure_result("bad_request", "The slice request is not valid JSON.")
            else:
                result = self.slice(job_dir, request, started)
        except RequestError as e:
            result = self.failure_result("bad_request", f"Invalid slice request: {e}")
        except Exception as e:  # noqa: BLE001 - a job must never kill the worker
            log.exception("job %s crashed", job_dir.name)
            result = self.failure_result("worker_error", f"Internal slicer error: {e}")
        result["elapsed_s"] = round(time.monotonic() - started, 1)
        self.finish(job_dir, result)
        self.current = None

    def failure_result(self, code: str, message: str, **extra: Any) -> dict[str, Any]:
        return {"ok": False, "error_code": code, "error": message, **extra}

    def finish(self, job_dir: Path, result: dict[str, Any]) -> None:
        result = {"job_id": job_dir.name, **result, "finished_at": now_iso()}
        # Progress first, result last: the result's presence is the "finished" signal.
        self.write_progress(job_dir, state="done" if result["ok"] else "failed",
                            stage="done" if result["ok"] else "failed", percent=100,
                            elapsed_s=result.get("elapsed_s", 0.0))  # fmt: skip
        write_json_atomic(job_dir / RESULT, result)

    @staticmethod
    def slice_args(request: dict[str, Any]) -> list[str]:
        """Orca's slicing options: the request's ``args`` (HS-20, e.g. ``--slice 2``), default
        ``--slice 0`` (every plate; a lone STL/OBJ yields plate_1)."""
        args = [str(a) for a in request.get("args") or []]
        return args if "--slice" in args else [*args, "--slice", "0"]

    @classmethod
    def plate_file(cls, request: dict[str, Any]) -> str:
        args = cls.slice_args(request)
        n = args[args.index("--slice") + 1] if args.index("--slice") + 1 < len(args) else "0"
        return f"plate_{int(n) if n.isdigit() and int(n) > 0 else 1}.gcode"

    def command(self, request: dict[str, Any], outdir: Path) -> list[str]:
        return [
            self.orca_bin, *self.slice_args(request),
            "--load-settings", f"{request['machine']};{request['process']}",
            "--load-filaments", ";".join(str(f) for f in request["filaments"]),
            "--outputdir", str(outdir),
            "--logfile", str(outdir / "orca.log"), "--debug", "3",
            str(request["model"]),
        ]  # fmt: skip

    def slice(self, job_dir: Path, request: dict[str, Any], started: float) -> dict[str, Any]:
        request = validate_request(request, job_dir)
        timeout = float(request.get("timeout_s") or self.timeout_s)
        outdir = job_dir / OUTDIR
        outdir.mkdir(exist_ok=True)
        for stale in ("result.json", "plate_1.gcode"):
            (outdir / stale).unlink(missing_ok=True)

        def progress(stage: str, percent: int) -> None:
            self.write_progress(job_dir, state="running", stage=stage, percent=percent,
                                elapsed_s=round(time.monotonic() - started, 1))  # fmt: skip

        progress("preparing", 2)
        stdout_path = outdir / "stdout.txt"
        with stdout_path.open("wb") as out:
            proc = subprocess.Popen(
                self.command(request, outdir), stdout=out, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )  # fmt: skip
            timed_out = False
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if time.monotonic() > deadline:
                    timed_out = True
                    self.kill(proc)
                    break
                # Orca's CLI prints no progress, so the percent is an estimate against the
                # timeout budget, capped well below 100 until the slice really finishes.
                spent = 1 - (deadline - time.monotonic()) / timeout
                progress("slicing", 5 + int(min(spent, 1) * 80))
                self.heartbeat()
                self.update_positions(self.pending(), running=job_dir)
                time.sleep(min(self.poll_s, 0.5))
            exit_code = proc.returncode

        orca_result = read_json(outdir / "result.json")
        return_code = orca_result.get("return_code") if orca_result else None
        oom = exit_code in (137, -signal.SIGKILL) and not timed_out and orca_result is None
        gcode_name = self.plate_file(request)
        gcode = outdir / gcode_name
        base = {
            "exit_code": exit_code, "return_code": return_code,
            "orca_error": orca_result.get("error_string") if orca_result else None,
            "log": f"{OUTDIR}/orca.log", "stdout": f"{OUTDIR}/stdout.txt",
        }  # fmt: skip

        if timed_out or oom or return_code != 0 or not gcode.is_file():
            code, message = map_failure(return_code=return_code, exit_code=exit_code,
                                        timed_out=timed_out, oom=oom)  # fmt: skip
            return self.failure_result(code, message, **base, log_tail=self.tail(stdout_path),
                                       timed_out=timed_out)  # fmt: skip

        progress("finishing", 90)
        thumbnail = self.embed_thumbnail(job_dir, request, gcode)
        meta = parse_gcode_metadata(gcode)
        if orca_result and "layer_height" not in meta:
            meta["layer_height"] = round(float(orca_result.get("layer_height", 0)), 4)
        plates = (orca_result or {}).get("sliced_plates") or []
        warnings = [w for p in plates if (w := str(p.get("warning_message") or "").strip())]
        return {"ok": True, **base, "gcode": f"{OUTDIR}/{gcode_name}", "metadata": meta,
                "warnings": warnings, "thumbnail": thumbnail, "timed_out": False}  # fmt: skip

    def embed_thumbnail(self, job_dir: Path, request: dict[str, Any], gcode: Path) -> dict[str, Any]:
        for provider in self.thumbnail_providers:
            try:
                png = provider(request, job_dir)
            except Exception as e:  # noqa: BLE001 - a bad thumbnail must not fail the slice
                log.warning("thumbnail provider %s failed: %s", provider.__name__, e)
                continue
            if png is None:
                continue
            if embed_thumbnail(gcode, png):
                return {"embedded": True, "source": provider.__name__, "size": png_size(png)}
            log.warning("thumbnail from %s is not a PNG", provider.__name__)
        return {"embedded": False, "source": None, "size": None}

    @staticmethod
    def kill(proc: subprocess.Popen[bytes]) -> None:
        """SIGKILL the whole process group (Orca's launcher script execs, but be safe)."""
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    @staticmethod
    def tail(path: Path, lines: int = 20) -> list[str]:
        try:
            return path.read_text(errors="replace").splitlines()[-lines:]
        except OSError:
            return []


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    worker = Worker(
        Path(os.environ.get("HS_DATA_DIR", "/data")),
        orca_bin=os.environ.get("HS_ORCA_BIN", "orca-slicer"),
        timeout_s=float(os.environ.get("HS_SLICE_TIMEOUT_S", DEFAULT_TIMEOUT_S)),
    )

    def stop(*_: Any) -> None:
        worker.stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("slicer worker started (data=%s timeout=%ss)", worker.data_dir, worker.timeout_s)
    worker.run_forever()


if __name__ == "__main__":
    sys.exit(main())
