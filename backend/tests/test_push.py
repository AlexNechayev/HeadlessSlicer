import json
import stat
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pywebpush import WebPushException

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from headlessslicer.push import PushService
from headlessslicer.push import service as push_service_module

pytestmark = pytest.mark.anyio

P256DH = "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM"
AUTH = "tBHItJI5svbpez7KI4CCXg"


def sub_json(host: str = "push.example.net", n: int = 1, **extra: Any) -> dict[str, Any]:
    return {
        "endpoint": f"https://{host}/send/{n}",
        "expirationTime": None,
        "keys": {"p256dh": P256DH, "auth": AUTH},
        **extra,
    }


class FakeResponse:
    def __init__(self, status_code: int, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


class Calls(list[dict[str, Any]]):
    """Recorded webpush() calls; ``statuses`` maps endpoint to the HTTP status to answer."""

    def __init__(self) -> None:
        super().__init__()
        self.statuses: dict[str, int] = {}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()

    def fake_webpush(**kwargs: Any) -> FakeResponse:
        # Snapshot claims before pywebpush could mutate them.
        recorded.append({**kwargs, "claims_seen": dict(kwargs["vapid_claims"])})
        status = recorded.statuses.get(kwargs["subscription_info"]["endpoint"], 201)
        if status >= 400:
            raise WebPushException("boom", response=FakeResponse(status, "gone"))
        return FakeResponse(status)

    monkeypatch.setattr(push_service_module, "webpush", fake_webpush)
    return recorded


async def test_vapid_key_persists_across_restarts(settings: Settings) -> None:
    keys = []
    for _ in range(2):
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            keys.append(app.state.push_service.keys.public_key)
    assert keys[0] == keys[1]
    pem = settings.data_dir / "vapid_private.pem"
    assert stat.S_IMODE(pem.stat().st_mode) == 0o600


async def test_public_key_endpoint_never_exposes_private_key(
    client: AsyncClient, app: FastAPI, settings: Settings
) -> None:
    res = await client.get("/api/push/vapid-public-key")
    assert res.status_code == 200
    key = res.json()["public_key"]
    assert key == app.state.push_service.keys.public_key
    pem = (settings.data_dir / "vapid_private.pem").read_text()
    body = "".join(pem.splitlines()[1:-1])
    assert body not in res.text
    assert "PRIVATE" not in res.text
    assert body not in repr(app.state.push_service.keys)


async def test_subscribe_is_idempotent_and_unsubscribe(client: AsyncClient) -> None:
    sub = sub_json()
    first = await client.post("/api/push/subscribe", json={**sub, "label": "iPhone"})
    second = await client.post("/api/push/subscribe", json={**sub, "label": "iPhone 2"})
    assert first.status_code == 200
    assert first.json() == second.json()

    status = await client.get("/api/push/status", params={"endpoint": sub["endpoint"]})
    assert status.json() == {"subscribed": True, "count": 1}
    other = await client.get("/api/push/status", params={"endpoint": "https://x.test/y"})
    assert other.json() == {"subscribed": False, "count": 1}

    gone = await client.request("DELETE", "/api/push/subscribe", json={"endpoint": sub["endpoint"]})
    assert gone.json() == {"removed": True}
    again = await client.request(
        "DELETE", "/api/push/subscribe", json={"endpoint": sub["endpoint"]}
    )
    assert again.json() == {"removed": False}
    assert (await client.get("/api/push/status")).json() == {"subscribed": False, "count": 0}


async def test_subscribe_validation(client: AsyncClient) -> None:
    bad = {**sub_json(), "endpoint": "http://insecure.example/x"}
    assert (await client.post("/api/push/subscribe", json=bad)).status_code == 422
    nokeys = {"endpoint": "https://a.example/x", "keys": {"p256dh": "x"}}
    assert (await client.post("/api/push/subscribe", json=nokeys)).status_code == 422


async def test_send_success_payload_and_test_endpoint(client: AsyncClient, calls: Calls) -> None:
    await client.post("/api/push/subscribe", json=sub_json(n=1))
    await client.post("/api/push/subscribe", json=sub_json(n=2))

    res = await client.post("/api/push/test")
    body = res.json()
    assert body["sent"] == 2
    assert all(r["ok"] and r["status"] == 201 for r in body["results"])
    assert "endpoint" not in json.dumps(body)
    payload = json.loads(calls[0]["data"])
    assert set(payload) == {"title", "body", "url", "tag"}
    assert calls[0]["vapid_claims"]["sub"].startswith("mailto:")

    one = await client.post("/api/push/test", json={"endpoint": sub_json(n=2)["endpoint"]})
    assert one.json()["sent"] == 1


async def test_410_and_404_delete_subscription(client: AsyncClient, calls: Calls) -> None:
    for n in (1, 2, 3):
        await client.post("/api/push/subscribe", json=sub_json(n=n))
    calls.statuses[sub_json(n=1)["endpoint"]] = 410
    calls.statuses[sub_json(n=2)["endpoint"]] = 404

    body = (await client.post("/api/push/test")).json()
    assert body["sent"] == 1
    assert sorted(r["removed"] for r in body["results"]) == [False, True, True]
    assert (await client.get("/api/push/status")).json()["count"] == 1


async def test_5xx_is_recorded_not_deleted(client: AsyncClient, app: FastAPI, calls: Calls) -> None:
    await client.post("/api/push/subscribe", json=sub_json())
    calls.statuses[sub_json()["endpoint"]] = 503

    body = (await client.post("/api/push/test")).json()
    assert body["sent"] == 0
    assert body["results"][0]["status"] == 503
    assert body["results"][0]["removed"] is False
    [stored] = await app.state.push_service.store.list()
    assert stored.last_error and "503" in stored.last_error
    assert stored.last_success_at is None

    calls.statuses.clear()
    await client.post("/api/push/test")
    [stored] = await app.state.push_service.store.list()
    assert stored.last_error is None
    assert stored.last_success_at is not None


async def test_claims_are_fresh_for_every_send(
    client: AsyncClient, app: FastAPI, calls: Calls
) -> None:
    await client.post("/api/push/subscribe", json=sub_json("a.example", 1))
    await client.post("/api/push/subscribe", json=sub_json("b.example", 2))
    # Simulate pywebpush mutating the claims it is given.
    original = push_service_module.webpush

    seen: list[dict[str, str]] = []

    def mutating(**kwargs: Any) -> FakeResponse:
        seen.append(dict(kwargs["vapid_claims"]))
        kwargs["vapid_claims"]["aud"] = "leaked"
        return original(**kwargs)

    push_service_module.webpush = mutating  # restored by monkeypatch fixture via calls
    try:
        await client.post("/api/push/test")
        await client.post("/api/push/test")
    finally:
        push_service_module.webpush = original
    assert len(calls) == 4
    assert seen == [{"sub": app.state.settings.vapid_contact}] * 4
    assert len({id(c["vapid_claims"]) for c in calls}) == 4


async def test_notify_never_raises(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await client.post("/api/push/subscribe", json=sub_json())

    def explode(**_: Any) -> None:
        raise RuntimeError("network down")

    monkeypatch.setattr(push_service_module, "webpush", explode)
    service: PushService = app.state.push_service
    [outcome] = await service.notify("t", "b", url="/x", tag="g", data={"k": 1})
    assert not outcome.ok and outcome.removed is False
    assert "network down" in (outcome.error or "")

    async def broken(*_: Any) -> list[Any]:
        raise RuntimeError("db gone")

    monkeypatch.setattr(service.store, "list", broken)
    assert await service.notify("t", "b") == []


def test_vapid_contact_validation(tmp_path: Path) -> None:
    Settings(data_dir=tmp_path, vapid_contact="https://example.org/contact")
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, vapid_contact="admin@example.org")
