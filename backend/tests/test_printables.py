"""Printables lookup. Offline: every upstream answer is a recorded fixture (MockTransport)."""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from headlessslicer.api.printables import get_printables
from headlessslicer.printables import PrintablesClient, PrintablesError, parse_model_id
from headlessslicer.printables.client import CACHE_TTL, ERROR_TTL, GRAPHQL_URL, USER_AGENT

FIXTURES = Path(__file__).parent / "fixtures" / "printables"
BENCHY_URL = "https://www.printables.com/model/3161-3d-benchy"
MEDIA = "https://media.printables.com/media/prints/3161"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def ok(name: str = "print_3161.json", **kw) -> httpx.Response:
    return httpx.Response(200, json=fixture(name), **kw)


def challenge() -> httpx.Response:
    return httpx.Response(
        403,
        headers={"cf-mitigated": "challenge", "server": "cloudflare", "content-type": "text/html"},
        text="<!DOCTYPE html><title>Just a moment...</title>",
    )


class Upstream:
    """Fake api.printables.com: answers with ``reply`` and records every request."""

    def __init__(self) -> None:
        self.reply: Callable[[httpx.Request], httpx.Response] = lambda _: ok()
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def upstream() -> Upstream:
    return Upstream()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def printables(upstream: Upstream, clock: Clock) -> AsyncIterator[PrintablesClient]:
    async with PrintablesClient(transport=httpx.MockTransport(upstream), clock=clock) as c:
        yield c


@pytest.fixture
async def api(
    app: FastAPI, client: AsyncClient, printables: PrintablesClient
) -> AsyncIterator[AsyncClient]:
    app.dependency_overrides[get_printables] = lambda: printables
    yield client
    app.dependency_overrides.clear()


# --- URL parsing -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.printables.com/model/3161-3d-benchy",
        "https://www.printables.com/de/model/3161-3d-benchy",
        "https://www.printables.com/pt-br/model/3161-3d-benchy",
        "https://www.printables.com/model/3161-3d-benchy?lang=cs#comments",
        "https://www.printables.com/model/3161-3d-benchy/files",
        "https://www.printables.com/model/3161",
        "http://printables.com/model/3161-3d-benchy",
        "WWW.PRINTABLES.COM/model/3161-3d-benchy",
        "  printables.com/model/3161-3d-benchy\n",
        "3161",
        " 3161 ",
    ],
)
def test_parses_model_urls(raw: str) -> None:
    assert parse_model_id(raw) == "3161"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "0",
        "abc",
        "https://www.printables.com/",
        "https://www.printables.com/model/",
        "https://www.printables.com/model/abc-x",
        "https://www.printables.com/@Prusa3D",
        "https://www.printables.com/models/3161",
        "https://www.printables.com/foo/bar/model/3161",
        "https://printables.com.evil.example/model/3161",
        "https://evilprintables.com/model/3161",
        "https://www.thingiverse.com/thing:3161",
        "ftp://www.printables.com/model/3161",
        "javascript:alert(1)//www.printables.com/model/3161",
        "https://www.printables.com/model/" + "1" * 3000,
    ],
)
def test_rejects_other_input(raw: str) -> None:
    with pytest.raises(PrintablesError) as info:
        parse_model_id(raw)
    assert info.value.code == "invalid_url"


# --- resolve -----------------------------------------------------------------------------


@pytest.mark.anyio
async def test_resolve_happy_path(api: AsyncClient, upstream: Upstream) -> None:
    response = await api.get("/api/printables/resolve", params={"url": BENCHY_URL})

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "3161"
    assert body["name"] == "3D BENCHY"
    assert body["url"] == BENCHY_URL
    assert body["author"] == {"name": "Prusa Research", "handle": "Prusa3D"}
    assert body["license"] == {"name": "Creative Commons — Public Domain", "abbreviation": "CC0"}
    assert body["preview_url"].startswith(f"{MEDIA}/images/") and body["preview_url"].endswith(
        "/benchy.jpg"
    )
    assert len(body["images"]) == 2 and body["images"][0] == body["preview_url"]
    assert body["files"][0] == {
        "id": "49068",
        "name": "3dbenchy.stl",
        "category": "model",
        "type": "stl",
        "size_bytes": 11285384,
        "preview_url": f"{MEDIA}/stls/123914_1f1d8ca1-252a-4770-846f-52f1208d193d/"
        "3dbenchy_preview.png",
    }
    assert [(f["category"], f["type"]) for f in body["files"][1:]] == [
        ("gcode", "bgcode"),
        ("gcode", "bgcode"),
        ("gcode", "gcode"),
        ("gcode", "gcode"),
    ]


@pytest.mark.anyio
async def test_upstream_request_is_anonymous_metadata_only(
    api: AsyncClient, upstream: Upstream
) -> None:
    await api.get("/api/printables/resolve", params={"url": "3161"})

    [request] = upstream.requests
    assert request.method == "POST"
    assert str(request.url) == GRAPHQL_URL
    assert request.headers["user-agent"] == USER_AGENT
    assert "HeadlessSlicer" in USER_AGENT and "Mozilla" not in USER_AGENT
    assert "cookie" not in request.headers
    body = json.loads(request.content)
    assert body["variables"] == {"id": "3161"}
    assert body["query"].lstrip().startswith("query ")
    for forbidden in ("mutation", "getDownloadLink", "turnstile", "token"):
        assert forbidden.lower() not in request.content.decode().lower()


@pytest.mark.anyio
async def test_upstream_cookies_are_never_kept_or_sent(
    printables: PrintablesClient, upstream: Upstream, clock: Clock
) -> None:
    upstream.reply = lambda _: ok(headers={"set-cookie": "csrftoken=abc; Path=/"})

    await printables.resolve("3161")
    clock.now += CACHE_TTL + 1
    await printables.resolve("3161")

    assert len(upstream.requests) == 2
    assert "cookie" not in upstream.requests[1].headers
    assert not printables._http.cookies


@pytest.mark.anyio
async def test_invalid_url_is_400_without_upstream_call(
    api: AsyncClient, upstream: Upstream
) -> None:
    for params in ({"url": "https://example.com/model/1"}, {}):
        response = await api.get("/api/printables/resolve", params=params)
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_url"
        assert response.json()["message"]
    assert upstream.requests == []


@pytest.mark.anyio
async def test_not_found(api: AsyncClient, upstream: Upstream) -> None:
    upstream.reply = lambda _: ok("print_not_found.json")

    response = await api.get("/api/printables/resolve", params={"url": "999999999"})

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


@pytest.mark.parametrize(
    "reply",
    [
        challenge,
        lambda: httpx.Response(403, text="Forbidden"),
        lambda: httpx.Response(429, text="Too Many Requests"),
        lambda: httpx.Response(503, headers={"cf-mitigated": "challenge"}, text="..."),
    ],
)
@pytest.mark.anyio
async def test_blocked(api: AsyncClient, upstream: Upstream, reply: Callable) -> None:
    upstream.reply = lambda _: reply()

    response = await api.get("/api/printables/resolve", params={"url": BENCHY_URL})

    assert response.status_code == 503
    assert response.json()["code"] == "blocked"
    assert "Just a moment" not in response.text
    assert len(upstream.requests) == 1  # no retries


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def reply(request: httpx.Request) -> httpx.Response:
        raise exc

    return reply


@pytest.mark.parametrize(
    "reply",
    [
        lambda _: httpx.Response(400, json=fixture("graphql_error.json")),
        lambda _: httpx.Response(500, text="oops"),
        lambda _: httpx.Response(200, text="<html>not json</html>"),
        lambda _: httpx.Response(200, json=["unexpected"]),
        lambda _: httpx.Response(200, json={"data": {"print": {"id": "1"}}}),  # no name
        _raise(httpx.ReadTimeout("slow")),
        _raise(httpx.ConnectError("down")),
    ],
)
@pytest.mark.anyio
async def test_upstream_error(api: AsyncClient, upstream: Upstream, reply: Callable) -> None:
    upstream.reply = reply

    response = await api.get("/api/printables/resolve", params={"url": BENCHY_URL})

    assert response.status_code == 502
    assert response.json()["code"] == "upstream_error"


# --- cache -------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_cache_reuses_answers_until_ttl(
    printables: PrintablesClient, upstream: Upstream, clock: Clock
) -> None:
    first = await printables.resolve(BENCHY_URL)
    again = await printables.resolve("https://www.printables.com/de/model/3161-x?y=1#z")
    assert again == first
    assert len(upstream.requests) == 1

    clock.now += CACHE_TTL + 1
    await printables.resolve("3161")
    assert len(upstream.requests) == 2


@pytest.mark.anyio
async def test_errors_are_cached_briefly(
    printables: PrintablesClient, upstream: Upstream, clock: Clock
) -> None:
    upstream.reply = lambda _: challenge()
    for _ in range(3):
        with pytest.raises(PrintablesError, match="refused"):
            await printables.resolve("3161")
    assert len(upstream.requests) == 1

    upstream.reply = lambda _: ok()
    clock.now += ERROR_TTL + 1
    assert (await printables.resolve("3161")).name == "3D BENCHY"
    assert len(upstream.requests) == 2


# --- health ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_health_ok_and_cached(api: AsyncClient, upstream: Upstream) -> None:
    first = await api.get("/api/printables/health")
    second = await api.get("/api/printables/health")

    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "ok" and body["model_id"] == "3161"
    assert body["code"] is None and body["checked_at"]
    assert second.json() == body
    assert len(upstream.requests) == 1


@pytest.mark.parametrize(
    ("reply", "expected", "code"),
    [
        (lambda _: challenge(), "blocked", "blocked"),
        (lambda _: httpx.Response(500), "error", "upstream_error"),
        (lambda _: ok("print_not_found.json"), "error", "not_found"),
    ],
)
@pytest.mark.anyio
async def test_health_reports_problems(
    api: AsyncClient, upstream: Upstream, reply: Callable, expected: str, code: str
) -> None:
    upstream.reply = reply

    response = await api.get("/api/printables/health")

    assert response.status_code == 200
    assert response.json()["status"] == expected
    assert response.json()["code"] == code
    assert response.json()["message"]


# --- wiring ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_lifespan_owns_the_client(app: FastAPI) -> None:
    async with app.router.lifespan_context(app):
        created = app.state.printables
        assert isinstance(created, PrintablesClient)
        assert not created.closed
    assert created.closed
