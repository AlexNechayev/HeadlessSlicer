import contextlib
import io
import zipfile
from pathlib import Path

import anyio
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from model_fixtures import PNG, bambu_project_3mf, binary_stl, minimal_3mf, zip_bytes

pytestmark = pytest.mark.anyio


def jobs(data_dir: Path) -> list[Path]:
    root = data_dir / "jobs"
    return list(root.iterdir()) if root.exists() else []


def files(*items: tuple[str, bytes]):
    return [("files", (name, data, "application/octet-stream")) for name, data in items]


async def test_upload_stl(client: AsyncClient, data_dir: Path) -> None:
    r = await client.post("/api/uploads", files=files(("cube.stl", binary_stl(4))))
    assert r.status_code == 200
    body = r.json()
    assert len(body["job_id"]) == 32
    [f] = body["files"]
    assert (f["name"], f["type"], f["supported"]) == ("cube.stl", "stl", True)
    assert f["stl"]["triangles"] == 4
    assert body["ignored"] == []
    assert [p.name for p in jobs(data_dir)] == [body["job_id"]]
    assert not (jobs(data_dir)[0] / "upload").exists()


async def test_upload_3mf_and_zip_and_several(client: AsyncClient) -> None:
    archive = zip_bytes({"a/one.stl": binary_stl(), "__MACOSX/._one.stl": b"x"})
    r = await client.post(
        "/api/uploads",
        files=files(("part.3mf", minimal_3mf()), ("pack.zip", archive), ("b.stl", binary_stl())),
    )
    assert r.status_code == 200
    body = r.json()
    by_name = {f["name"]: f for f in body["files"]}
    assert by_name["part.3mf"]["type"] == "3mf"
    assert by_name["a/one.stl"]["archive"] == "pack.zip"
    assert "b.stl" in by_name
    assert body["ignored"]


async def test_wrong_type(client: AsyncClient, data_dir: Path) -> None:
    r = await client.post(
        "/api/uploads", files=files(("ok.stl", binary_stl()), ("doc.pdf", b"%PDF-1.4"))
    )
    assert r.status_code == 415
    assert r.json()["code"] == "unsupported_upload"
    assert r.json()["filename"] == "doc.pdf"
    assert jobs(data_dir) == []


async def test_not_multipart_and_no_files(client: AsyncClient, data_dir: Path) -> None:
    r = await client.post("/api/uploads", content=b"hello")
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_request"
    r = await client.post("/api/uploads", data={"x": "y"}, files={"f": ("", b"")})
    assert r.status_code == 400
    assert jobs(data_dir) == []


async def test_corrupt_file_is_listed_unsupported(client: AsyncClient) -> None:
    r = await client.post("/api/uploads", files=files(("bad.zip", b"PK\x03\x04garbage")))
    assert r.status_code == 200
    [f] = r.json()["files"]
    assert f["supported"] is False
    assert f["reason_code"] == "corrupt"


async def test_unsafe_zip(client: AsyncClient, data_dir: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.stl", binary_stl())
    r = await client.post("/api/uploads", files=files(("evil.zip", buf.getvalue())))
    assert r.status_code == 422
    assert r.json()["code"] == "unsafe_archive"
    assert jobs(data_dir) == []


@pytest.fixture
async def tiny_client(data_dir: Path) -> AsyncClient:
    app: FastAPI = create_app(Settings(data_dir=data_dir, max_upload_mb=1, max_files_per_job=2))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        yield ac


async def test_oversize_file_aborts_and_cleans_up(tiny_client: AsyncClient, data_dir: Path) -> None:
    big = binary_stl() + b"\0" * (1024 * 1024 + 1)
    r = await tiny_client.post(
        "/api/uploads", files=files(("small.stl", binary_stl()), ("big.stl", big))
    )
    assert r.status_code == 413
    assert r.json()["code"] == "file_too_large"
    assert r.json()["filename"] == "big.stl"
    assert jobs(data_dir) == []


async def test_too_many_files(tiny_client: AsyncClient, data_dir: Path) -> None:
    r = await tiny_client.post(
        "/api/uploads", files=files(*[(f"{i}.stl", binary_stl()) for i in range(3)])
    )
    assert r.status_code == 413
    assert r.json()["code"] == "too_many_files"
    assert jobs(data_dir) == []


async def test_disconnect_mid_upload_cleans_up(app: FastAPI, data_dir: Path) -> None:
    boundary = "xyz"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="a.stl"\r\n\r\n'
    ).encode()
    messages = [
        {"type": "http.request", "body": head + b"partial", "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive():
        return messages.pop(0)

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/api/uploads",
        "raw_path": b"/api/uploads",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("test", 80),
        "client": ("c", 1),
        "headers": [(b"content-type", f"multipart/form-data; boundary={boundary}".encode())],
    }
    async with app.router.lifespan_context(app):
        with contextlib.suppress(Exception):  # ClientDisconnect propagating is fine
            await app(scope, receive, send)
    assert jobs(data_dir) == []


async def test_get_and_delete_job(client: AsyncClient, data_dir: Path) -> None:
    r = await client.post("/api/uploads", files=files(("cube.stl", binary_stl())))
    job_id = r.json()["job_id"]
    got = await client.get(f"/api/jobs/{job_id}")
    assert got.status_code == 200
    assert got.json() == r.json()
    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204
    assert jobs(data_dir) == []
    assert (await client.get(f"/api/jobs/{job_id}")).status_code == 404
    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 404


@pytest.mark.parametrize(
    "job_id",
    ["0" * 32, "unknown", "..", "%2e%2e", "..%2f..%2fetc", "%2e%2e%2f%2e%2e%2fapp.db", "A" * 32],
)
async def test_unknown_and_malicious_job_ids(
    client: AsyncClient, data_dir: Path, job_id: str
) -> None:
    sentinel = data_dir / "app.db.sentinel"
    await anyio.to_thread.run_sync(sentinel.write_text, "keep")
    for method in (client.get, client.delete):
        r = await method(f"/api/jobs/{job_id}")
        assert r.status_code == 404
    assert sentinel.exists()


async def test_plate_thumbnail_endpoint(client: AsyncClient, data_dir: Path) -> None:
    r = await client.post(
        "/api/uploads",
        files=files(("proj.3mf", bambu_project_3mf()), ("plain.3mf", minimal_3mf())),
    )
    body = r.json()
    job_id = body["job_id"]
    proj = next(f for f in body["files"] if f["name"] == "proj.3mf")
    plain = next(f for f in body["files"] if f["name"] == "plain.3mf")
    url = f"/api/jobs/{job_id}/files/{proj['id']}/plates/2/thumbnail"
    ok = await client.get(url)
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "image/png"
    assert "max-age" in ok.headers["cache-control"]
    assert ok.content == PNG
    assert (await client.get(url)).content == PNG  # served from the job-dir cache

    missing = [
        f"/api/jobs/{job_id}/files/{proj['id']}/plates/3/thumbnail",  # no such plate
        f"/api/jobs/{job_id}/files/{plain['id']}/plates/1/thumbnail",  # plate without thumbnail
        f"/api/jobs/{job_id}/files/nope/plates/1/thumbnail",
        f"/api/jobs/{job_id}/files/ingest.json/plates/1/thumbnail",
        f"/api/jobs/{'0' * 32}/files/{proj['id']}/plates/1/thumbnail",
        f"/api/jobs/not-a-job/files/{proj['id']}/plates/1/thumbnail",
    ]
    for path in missing:
        r = await client.get(path)
        assert r.status_code == 404, path
        assert set(r.json()) >= {"code", "message"}
