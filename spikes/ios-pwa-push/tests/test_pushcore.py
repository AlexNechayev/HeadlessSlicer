"""Offline tests for pushcore against a local mock push service.

Checks what a real push service checks (VAPID JWT signature + claims, RFC 8291
aes128gcm payload encryption that the subscriber can decrypt) and the
404/410 cleanup rule.  Run:  uv run pytest -q
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import http_ece
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

os.environ["HS_PUSH_ALLOW_HTTP_ENDPOINTS"] = "1"  # the mock push service is plain http

import pushcore  # noqa: E402


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class MockPushService:
    """POST /<status>/<name> answers <status>; every request is recorded."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                status = int(self.path.strip("/").split("/")[0])
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, status: int, name: str, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self.port}/{status}/{name}"


class FakeBrowser:
    """The subscriber side: owns the p256dh key pair and auth secret."""

    def __init__(self, endpoint: str) -> None:
        self.priv = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        pub = self.priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.subscription = {"endpoint": endpoint, "expirationTime": None,
                             "keys": {"p256dh": pushcore.b64url(pub), "auth": pushcore.b64url(self.auth)}}

    def decrypt(self, body: bytes) -> dict:
        return json.loads(http_ece.decrypt(body, private_key=self.priv, auth_secret=self.auth,
                                           version="aes128gcm"))


def verify_vapid(auth_header: str, expected_pub: str) -> dict:
    scheme, _, params = auth_header.partition(" ")
    assert scheme == "vapid", auth_header  # RFC 8292 scheme (what Apple expects)
    parts = dict(p.strip().split("=", 1) for p in params.split(","))
    assert parts["k"] == expected_pub
    header_b64, claims_b64, sig_b64 = parts["t"].split(".")
    assert json.loads(b64d(header_b64)) == {"typ": "JWT", "alg": "ES256"}
    sig = b64d(sig_b64)
    assert len(sig) == 64
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64d(parts["k"]))
    pub.verify(encode_dss_signature(int.from_bytes(sig[:32]), int.from_bytes(sig[32:])),
               f"{header_b64}.{claims_b64}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if bad
    return json.loads(b64d(claims_b64))


@pytest.fixture
def env(tmp_path):
    return pushcore.VapidKeys(tmp_path), pushcore.SubscriptionStore(tmp_path), MockPushService()


def test_vapid_key_is_generated_once_and_persisted(tmp_path):
    k1 = pushcore.VapidKeys(tmp_path)
    k2 = pushcore.VapidKeys(tmp_path)
    assert k1.public_key_b64url == k2.public_key_b64url
    raw = b64d(k1.public_key_b64url)
    assert len(raw) == 65 and raw[0] == 4  # uncompressed P-256 point = applicationServerKey
    assert oct((tmp_path / "vapid_private.pem").stat().st_mode & 0o777) == "0o600"


def test_push_is_signed_encrypted_and_decryptable(env):
    keys, store, svc = env
    browser = FakeBrowser(svc.url(201, "ok"))
    store.add(browser.subscription, "pytest")

    payload = pushcore.Payload(title="Print complete", body="benchy", url="/printer")
    before = time.time()
    [res] = pushcore.send_to_all(payload, store, keys)
    assert res.ok and res.status == 201 and not res.removed

    [req] = svc.requests
    h = {k.lower(): v for k, v in req["headers"].items()}
    assert h["content-encoding"] == "aes128gcm"
    assert int(h["ttl"]) == pushcore.DEFAULT_TTL
    assert h["urgency"] == "high"
    claims = verify_vapid(h["authorization"], keys.public_key_b64url)
    assert claims["aud"] == f"http://127.0.0.1:{svc.port}"
    assert claims["sub"] == pushcore.VAPID_SUBJECT
    assert claims["sub"].startswith(("mailto:", "https://"))
    assert before < claims["exp"] <= before + 24 * 3600  # push services reject exp > 24 h

    msg = browser.decrypt(req["body"])
    assert msg["id"] == payload.id and msg["title"] == "Print complete" and msg["url"] == "/printer"


def test_aud_is_per_push_service(env):
    """pywebpush mutates vapid_claims; make sure each endpoint gets its own aud."""
    keys, store, svc = env
    store.add(FakeBrowser(svc.url(201, "a", host="127.0.0.1")).subscription)
    store.add(FakeBrowser(svc.url(201, "b", host="localhost")).subscription)
    pushcore.send_to_all(pushcore.Payload(), store, keys)
    auds = {}
    for req in svc.requests:
        h = {k.lower(): v for k, v in req["headers"].items()}
        auds[req["path"]] = verify_vapid(h["authorization"], keys.public_key_b64url)["aud"]
    assert auds == {"/201/a": f"http://127.0.0.1:{svc.port}", "/201/b": f"http://localhost:{svc.port}"}


def test_gone_subscriptions_are_removed_others_kept(env):
    keys, store, svc = env
    for status in (201, 404, 410, 500, 429):
        store.add(FakeBrowser(svc.url(status, f"s{status}")).subscription)
    results = {r.status: r for r in pushcore.send_to_all(pushcore.Payload(), store, keys)}
    assert results[404].removed and results[410].removed
    assert not results[201].removed and not results[500].removed and not results[429].removed
    assert results[201].ok and not results[500].ok
    left = sorted(int(e.split("/")[-2]) for e in store.all())
    assert left == [201, 429, 500]


def test_store_rejects_bad_subscriptions(tmp_path, monkeypatch):
    store = pushcore.SubscriptionStore(tmp_path)
    with pytest.raises(ValueError):
        store.add({"endpoint": "https://x.example/1", "keys": {"p256dh": "a"}})
    monkeypatch.delenv("HS_PUSH_ALLOW_HTTP_ENDPOINTS")
    with pytest.raises(ValueError):
        store.add({"endpoint": "http://x.example/1", "keys": {"p256dh": "a", "auth": "b"}})


def test_store_survives_reload_and_dedupes(tmp_path):
    sub = FakeBrowser("https://web.push.apple.com/abc").subscription
    assert pushcore.SubscriptionStore(tmp_path).add(sub) is True
    assert pushcore.SubscriptionStore(tmp_path).add(sub) is False  # refresh, not duplicate
    assert list(pushcore.SubscriptionStore(tmp_path).all()) == [sub["endpoint"]]
    assert pushcore.SubscriptionStore(tmp_path).remove(sub["endpoint"]) is True
    assert pushcore.SubscriptionStore(tmp_path).all() == {}
