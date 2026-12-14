"""Offline tests: no request leaves the machine (httpx.MockTransport)."""

import sys
from pathlib import Path

import httpx
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rewrite  # noqa: E402
from app import create_app  # noqa: E402

PAGE = (
    "<html><head><title>x</title></head><body>"
    '<a href="https://www.printables.com/model/3161-3d-benchy">m</a>'
    '<img src="https://media.printables.com/media/a.png">'
    '<script>fetch("https://api.printables.com/graphql/")</script>'
    '<script>{"u":"https:\\/\\/www.printables.com\\/model\\/1"}</script>'
    "</body></html>"
)


def handler(request: httpx.Request) -> httpx.Response:
    assert "cookie" not in request.headers
    assert request.headers["user-agent"] == rewrite.USER_AGENT
    if request.url.path.startswith("/challenged"):
        return httpx.Response(
            403,
            headers={"cf-mitigated": "challenge", "content-type": "text/html"},
            text="<title>Just a moment...</title>",
        )
    if request.url.host == "api.printables.com":
        return httpx.Response(200, json={"data": {"print": {"id": "3161", "name": "3D BENCHY"}}})
    return httpx.Response(
        200,
        headers={
            "content-type": "text/html; charset=utf-8",
            "x-frame-options": "SAMEORIGIN",
            "content-security-policy": "default-src 'self'; frame-ancestors 'none'",
            "set-cookie": "session=abc",
        },
        text=PAGE,
    )


def client() -> TestClient:
    return TestClient(create_app(httpx.MockTransport(handler)))


def test_strips_framing_headers_and_cookies():
    with client() as c:
        c.cookies.set("session", "leak")
        r = c.get("/browse/printables/model/3161-3d-benchy")
    assert r.status_code == 200
    assert "x-frame-options" not in r.headers
    assert "set-cookie" not in r.headers
    assert r.headers["content-security-policy"] == "default-src 'self'"


def test_rewrites_urls_and_injects_script():
    with client() as c:
        body = c.get("/browse/printables/").text
    assert rewrite.INJECT_TAG in body
    assert body.index(rewrite.INJECT_TAG) < body.index("<title>")
    assert 'href="/browse/printables/model/3161-3d-benchy"' in body
    assert 'src="/browse/printables/__media/media/a.png"' in body
    assert 'fetch("/browse/printables/__api/graphql/")' in body
    assert "/browse/printables\\/model\\/1" in body
    assert "printables.com" not in body


def test_challenge_is_not_relayed():
    with client() as c:
        r = c.get("/browse/printables/challenged")
    assert r.status_code == 502
    assert r.headers["x-hs-upstream"] == "cloudflare-challenge"
    assert "Just a moment" not in r.text
    assert "hs:blocked" in r.text


def test_resolve_paste_link():
    with client() as c:
        r = c.get("/resolve", params={"url": "https://www.printables.com/model/3161-3d-benchy"})
        bad = c.get("/resolve", params={"url": "https://example.com/x"})
    assert r.json()["data"]["print"]["id"] == "3161"
    assert bad.status_code == 400


def test_model_id_from_url():
    assert rewrite.model_id_from_url("https://www.printables.com/model/3161-3d-benchy/files") == "3161"
    assert rewrite.model_id_from_url("https://www.printables.com/de/model/42-x") == "42"
    assert rewrite.model_id_from_url("https://www.printables.com/") is None
