"""Web Push core for the HS-05 spike: VAPID keys, subscription store, sender.

Shared by server.py (HTTP endpoints) and send_push.py (CLI). Everything that
must survive a restart lives in DATA_DIR (default ./data, git-ignored):

    data/vapid_private.pem   VAPID private key (EC P-256). Never commit.
    data/subscriptions.json  push subscriptions, keyed by endpoint
    data/receipts.json       last N "push received" reports from service workers
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("HS_PUSH_DATA_DIR", HERE / "data"))

# Apple's push service validates the VAPID "sub" claim; it must be a mailto: or
# https: URI. Override with HS_VAPID_SUBJECT if Apple ever answers 403 BadJwtToken.
VAPID_SUBJECT = os.environ.get("HS_VAPID_SUBJECT", "mailto:headlessslicer@example.com")

# Push services drop the message if the device is unreachable for longer than TTL.
DEFAULT_TTL = 60 * 60  # 1 h
# Remove subscriptions when the push service says they are gone.
GONE_STATUSES = {404, 410}
MAX_RECEIPTS = 50


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


# --------------------------------------------------------------------------- VAPID


class VapidKeys:
    """Loads the VAPID key pair from DATA_DIR, generating it on first use."""

    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self.path = data_dir / "vapid_private.pem"
        if not self.path.exists():
            data_dir.mkdir(parents=True, exist_ok=True)
            v = Vapid()
            v.generate_keys()
            v.save_key(str(self.path))
            os.chmod(self.path, 0o600)
        self.vapid = Vapid.from_file(str(self.path))

    @property
    def public_key_b64url(self) -> str:
        """Uncompressed P-256 point, base64url: the PWA's applicationServerKey."""
        raw = self.vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return b64url(raw)


# ------------------------------------------------------------------- Subscriptions


class SubscriptionStore:
    """Push subscriptions in a JSON file, keyed by endpoint. Thread-safe."""

    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self.path = data_dir / "subscriptions.json"
        self._lock = threading.Lock()

    def all(self) -> dict[str, dict]:
        with self._lock:
            return _read_json(self.path, {})

    def add(self, subscription: dict, user_agent: str = "") -> bool:
        """Store or refresh a subscription. Returns True if it was new."""
        endpoint = subscription["endpoint"]
        keys = subscription.get("keys") or {}
        if not endpoint.startswith("https://") and not os.environ.get("HS_PUSH_ALLOW_HTTP_ENDPOINTS"):
            raise ValueError("push endpoint must be https")
        if not keys.get("p256dh") or not keys.get("auth"):
            raise ValueError("subscription is missing keys.p256dh / keys.auth")
        with self._lock:
            subs = _read_json(self.path, {})
            is_new = endpoint not in subs
            prev = subs.get(endpoint, {})
            subs[endpoint] = {
                "endpoint": endpoint,
                "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]},
                "expirationTime": subscription.get("expirationTime"),
                "user_agent": user_agent,
                "created_at": prev.get("created_at", time.time()),
                "updated_at": time.time(),
            }
            _atomic_write_json(self.path, subs)
            return is_new

    def remove(self, endpoint: str) -> bool:
        with self._lock:
            subs = _read_json(self.path, {})
            existed = subs.pop(endpoint, None) is not None
            if existed:
                _atomic_write_json(self.path, subs)
            return existed


class ReceiptLog:
    """Service workers POST here when a push arrives: proof of delivery that
    does not depend on anyone looking at the phone screen."""

    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self.path = data_dir / "receipts.json"
        self._lock = threading.Lock()

    def add(self, receipt: dict) -> dict:
        entry = {**receipt, "server_received_at": time.time()}
        with self._lock:
            items = _read_json(self.path, [])
            items.append(entry)
            _atomic_write_json(self.path, items[-MAX_RECEIPTS:])
        return entry

    def all(self) -> list[dict]:
        with self._lock:
            return _read_json(self.path, [])


# --------------------------------------------------------------------------- Send


@dataclass
class SendResult:
    endpoint: str
    status: int | None
    ok: bool
    removed: bool = False
    error: str | None = None

    @property
    def push_service(self) -> str:
        return urlparse(self.endpoint).netloc

    def as_dict(self) -> dict:
        return {
            "push_service": self.push_service,
            "endpoint_tail": self.endpoint[-16:],
            "status": self.status,
            "ok": self.ok,
            "removed": self.removed,
            "error": self.error,
        }


@dataclass
class Payload:
    title: str = "HeadlessSlicer"
    body: str = "Test notification"
    url: str = "/"
    tag: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    sent_at: float = field(default_factory=time.time)

    def to_json(self) -> str:
        d = {"id": self.id, "title": self.title, "body": self.body, "url": self.url,
             "sent_at": self.sent_at}
        if self.tag:
            d["tag"] = self.tag
        return json.dumps(d)


def send_one(subscription: dict, payload: Payload, keys: VapidKeys,
             ttl: int = DEFAULT_TTL, urgency: str = "high", timeout: float = 15) -> SendResult:
    endpoint = subscription["endpoint"]
    try:
        resp = webpush(
            subscription_info={"endpoint": endpoint, "keys": subscription["keys"]},
            data=payload.to_json(),
            vapid_private_key=keys.vapid,
            # pywebpush MUTATES this dict (adds aud/exp). Always pass a fresh dict,
            # otherwise the aud of the first push service leaks to the next one.
            vapid_claims={"sub": VAPID_SUBJECT},
            ttl=ttl,
            headers={"Urgency": urgency},
            timeout=timeout,
        )
        return SendResult(endpoint, resp.status_code, True)
    except WebPushException as exc:
        status = exc.response.status_code if exc.response is not None else None
        body = exc.response.text[:300] if exc.response is not None else str(exc)
        return SendResult(endpoint, status, False, error=body.strip() or str(exc))
    except Exception as exc:  # network errors, bad keys, ...
        return SendResult(endpoint, None, False, error=f"{type(exc).__name__}: {exc}")


def send_to_all(payload: Payload, store: SubscriptionStore | None = None,
                keys: VapidKeys | None = None, ttl: int = DEFAULT_TTL) -> list[SendResult]:
    """Send payload to every stored subscription. Subscriptions the push service
    reports as gone (404/410) are deleted from the store."""
    store = store or SubscriptionStore()
    keys = keys or VapidKeys()
    results = []
    for sub in store.all().values():
        res = send_one(sub, payload, keys, ttl=ttl)
        if res.status in GONE_STATUSES:
            res.removed = store.remove(sub["endpoint"])
        results.append(res)
    return results
