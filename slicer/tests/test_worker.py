"""Unit tests for the slicer worker, driven by a fake ``orca-slicer`` script.

Run with ``make test-slicer``. The fake reads its behaviour from the model file's text:
ok | sleep | oom | fail:<return_code> | nojson | warn
"""

import base64
import json
import os
import stat
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
import hs_slicer_worker as w  # noqa: E402

FAKE_ORCA = r"""#!/usr/bin/env python3
import json, os, sys, time
a = sys.argv[1:]
out = a[a.index("--outputdir") + 1]
model = a[-1]
mode = open(model).read().strip()
open(os.path.join(out, "args.txt"), "w").write("\n".join(a))
if mode == "sleep":
    time.sleep(60)
if mode == "oom":
    os.kill(os.getpid(), 9)
def result(code, msg, warn=""):
    json.dump({"return_code": code, "error_string": msg, "layer_height": 0.2,
               "sliced_plates": [{"id": 1, "warning_message": warn}]},
              open(os.path.join(out, "result.json"), "w"))
if mode.startswith("fail:"):
    code = int(mode[5:]); result(code, "Bambu cloud wording"); sys.exit(code & 0xFF)
if mode == "nojson":
    sys.exit(1)
result(0, "Success.", "floating regions" if mode == "warn" else "")
open(os.path.join(out, "plate_1.gcode"), "w").write('''; HEADER_BLOCK_START
; total layer number: 100
; max_z_height: 20.00
; HEADER_BLOCK_END
G1 X1
; filament used [mm] = 1341.26, 10.5
; filament used [g] = 4.00, 0.50
; total filament used [g] = 4.50
; total layers count = 100
; estimated printing time (normal mode) = 1h 2m 3s
; layer_height = 0.2
''')
"""


def png(width: int = 4, height: int = 2) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * width for _ in range(height))
    return w.PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(
        b"IEND", b""
    )


@pytest.fixture
def data(tmp_path: Path) -> Path:
    (tmp_path / "jobs").mkdir()
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    for name in ("machine", "process", "filament"):
        (profiles / f"{name}.json").write_text("{}")
    fake = tmp_path / "bin" / "orca-slicer"
    fake.parent.mkdir()
    fake.write_text(FAKE_ORCA)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return tmp_path


def submit(data: Path, job: str, mode: str = "ok", mtime: int | None = None, **extra) -> Path:
    job_dir = data / "jobs" / job
    (job_dir / "source").mkdir(parents=True)
    (job_dir / "source" / "m.stl").write_text(mode)
    request = {
        "model": "source/m.stl",
        "machine": str(data / "profiles/machine.json"),
        "process": str(data / "profiles/process.json"),
        "filaments": [str(data / "profiles/filament.json")],
        **extra,
    }
    req = job_dir / w.REQUEST
    req.write_text(json.dumps(request))
    if mtime is not None:
        os.utime(req, ns=(mtime, mtime))
    return job_dir


def make_worker(data: Path, **kw) -> w.Worker:
    return w.Worker(data, orca_bin=str(data / "bin" / "orca-slicer"), poll_s=0.05, **kw)


def result_of(job_dir: Path) -> dict:
    return json.loads((job_dir / w.RESULT).read_text())


def test_success_parses_metadata_and_builds_command(data: Path) -> None:
    job = submit(data, "a")
    assert make_worker(data).run_once()
    res = result_of(job)
    assert res["ok"] and res["gcode"] == "slice/plate_1.gcode" and res["exit_code"] == 0
    meta = res["metadata"]
    assert meta["estimated_time_s"] == 3723 and meta["layer_count"] == 100
    assert meta["filament_mm"] == pytest.approx(1351.76)
    assert meta["filament_g"] == 4.5 and meta["layer_height"] == 0.2
    assert res["thumbnail"]["embedded"] is False
    progress = json.loads((job / w.PROGRESS).read_text())
    assert progress["state"] == "done" and progress["percent"] == 100
    args = (job / "slice/args.txt").read_text().splitlines()
    assert args[:2] == ["--slice", "0"]
    assert args[args.index("--load-settings") + 1] == (
        f"{data}/profiles/machine.json;{data}/profiles/process.json"
    )
    assert args[args.index("--load-filaments") + 1] == f"{data}/profiles/filament.json"
    assert args[-1] == str(job / "source/m.stl")
    assert (job / "slice/stdout.txt").exists()


def test_warnings_from_result_json(data: Path) -> None:
    job = submit(data, "a", "warn")
    make_worker(data).run_once()
    assert result_of(job)["warnings"] == ["floating regions"]


@pytest.mark.parametrize(
    ("mode", "code", "text"),
    [
        ("fail:-50", "model_outside_bed", "print bed"),
        ("fail:-17", "profile_incompatible", "not compatible"),
        ("fail:-100", "slicing_failed", "mesh"),
        ("fail:-77", "slicing_failed", "failed"),
        ("nojson", "no_result", "exit code 1"),
    ],
)
def test_failures_use_our_messages_not_orcas(data: Path, mode: str, code: str, text: str) -> None:
    job = submit(data, "a", mode)
    make_worker(data).run_once()
    res = result_of(job)
    assert not res["ok"] and res["error_code"] == code and text in res["error"]
    assert "Bambu" not in res["error"] and "3mf" not in res["error"].lower()
    assert json.loads((job / w.PROGRESS).read_text())["state"] == "failed"


def test_nonzero_exit_with_success_result_is_trusted_as_result_json(data: Path) -> None:
    # result.json, not the exit code, decides: -50 wraps to 206 but we read -50.
    job = submit(data, "a", "fail:-50")
    make_worker(data).run_once()
    res = result_of(job)
    assert res["exit_code"] == 206 and res["return_code"] == -50


def test_oom_kill_is_reported_as_out_of_memory(data: Path) -> None:
    job = submit(data, "a", "oom")
    make_worker(data).run_once()
    res = result_of(job)
    assert res["error_code"] == "out_of_memory" and res["exit_code"] == -9


def test_timeout_kills_the_process(data: Path) -> None:
    job = submit(data, "a", "sleep", timeout_s=0.5)
    worker = make_worker(data)
    worker.run_once()
    res = result_of(job)
    assert res["error_code"] == "timeout" and res["timed_out"] and res["elapsed_s"] < 10


def test_default_timeout_is_ten_minutes(data: Path) -> None:
    assert make_worker(data).timeout_s == 600


def test_fifo_order_and_queue_positions(data: Path) -> None:
    submit(data, "late", mtime=3_000_000_000)
    submit(data, "first", mtime=1_000_000_000)
    submit(data, "second", mtime=2_000_000_000)
    worker = make_worker(data)
    queue = worker.pending()
    assert [d.name for d in queue] == ["first", "second", "late"]
    worker.update_positions(queue)
    positions = {d.name: json.loads((d / w.PROGRESS).read_text()) for d in queue}
    assert [positions[n]["queue_position"] for n in ("first", "second", "late")] == [1, 2, 3]
    assert all(p["state"] == "queued" for p in positions.values())

    order = []
    while worker.pending():
        order.append(worker.pending()[0].name)
        worker.run_once()
    assert order == ["first", "second", "late"]
    # Finished jobs are not re-run.
    assert not worker.run_once()


def test_positions_shift_while_running(data: Path) -> None:
    a, b = submit(data, "a", mtime=1), submit(data, "b", mtime=2)
    worker = make_worker(data)
    worker.update_positions(worker.pending(), running=a)
    assert json.loads((b / w.PROGRESS).read_text())["queue_position"] == 1
    assert not (a / w.PROGRESS).exists()


def test_thumbnail_from_plate_png_is_embedded(data: Path) -> None:
    job = submit(data, "a", thumbnail_png="source/plate_1.png")
    (job / "source/plate_1.png").write_bytes(png(4, 2))
    make_worker(data).run_once()
    res = result_of(job)
    assert res["thumbnail"] == {"embedded": True, "source": "plate_png_provider", "size": [4, 2]}
    lines = (job / "slice/plate_1.gcode").read_text().splitlines()
    begin = next(i for i, ln in enumerate(lines) if ln.startswith("; thumbnail begin 4x2 "))
    end = lines.index("; thumbnail end")
    assert lines.index("; HEADER_BLOCK_END") < begin  # embedded after the header block
    payload = "".join(ln[2:] for ln in lines[begin + 1 : end])
    assert base64.b64decode(payload) == png(4, 2)
    assert int(lines[begin].split()[-1]) == len(payload)
    assert result_of(job)["metadata"]["layer_count"] == 100  # parsing still works


def test_invalid_thumbnail_does_not_fail_the_slice(data: Path) -> None:
    job = submit(data, "a", thumbnail_png="source/plate_1.png")
    (job / "source/plate_1.png").write_bytes(b"not a png")
    make_worker(data).run_once()
    res = result_of(job)
    assert res["ok"] and res["thumbnail"]["embedded"] is False


def test_bad_requests_fail_cleanly(data: Path) -> None:
    missing = submit(data, "a")
    req = json.loads((missing / w.REQUEST).read_text())
    req["filaments"] = [str(data / "profiles/nope.json")]
    (missing / w.REQUEST).write_text(json.dumps(req))
    outside = submit(data, "b")
    req = json.loads((outside / w.REQUEST).read_text())
    req["model"] = "/etc/passwd"
    (outside / w.REQUEST).write_text(json.dumps(req))
    broken = submit(data, "c")
    (broken / w.REQUEST).write_text("{nope")
    worker = make_worker(data)
    while worker.run_once():
        pass
    assert "file not found" in result_of(missing)["error"]
    assert "outside the data directory" in result_of(outside)["error"]
    assert all(result_of(j)["error_code"] == "bad_request" for j in (missing, outside, broken))


def test_recover_fails_job_left_running(data: Path) -> None:
    job = submit(data, "a")
    worker = make_worker(data)
    worker.write_progress(job, state="running", stage="slicing", percent=40)
    worker.recover()
    assert result_of(job)["error_code"] == "worker_restarted"


def test_heartbeat_file(data: Path) -> None:
    worker = make_worker(data)
    worker.heartbeat(force=True)
    beat = json.loads((data / w.HEARTBEAT).read_text())
    assert beat["pid"] == os.getpid() and beat["busy_job"] is None


def test_parse_duration() -> None:
    assert w.parse_duration("1d 2h 3m 4s") == 93784
    assert w.parse_duration("9m 54s") == 594
    assert w.parse_duration("nonsense") is None


def test_slice_args_default_and_plate_file() -> None:
    assert w.Worker.slice_args({}) == ["--slice", "0"]
    assert w.Worker.plate_file({}) == "plate_1.gcode"
    request = {"args": ["--allow-newer-file", "--slice", "3"]}
    assert w.Worker.slice_args(request) == ["--allow-newer-file", "--slice", "3"]
    assert w.Worker.plate_file(request) == "plate_3.gcode"
    assert w.Worker.slice_args({"args": ["--allow-newer-file"]})[-2:] == ["--slice", "0"]


def test_args_must_be_strings(data: Path) -> None:
    job = submit(data, "badargs", args="--slice 2")
    with pytest.raises(w.RequestError):
        w.validate_request(json.loads((job / w.REQUEST).read_text()), job)
