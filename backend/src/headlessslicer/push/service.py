"""``PushService``: fan a notification out to every stored subscription."""

import asyncio
import json
import logging
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush

from headlessslicer.push.store import Subscription, SubscriptionStore
from headlessslicer.push.vapid import VapidKeys

log = logging.getLogger(__name__)

GONE_STATUSES = {404, 410}
MAX_CONCURRENCY = 8
TTL_S = 3600
TIMEOUT_S = 15


@dataclass(frozen=True)
class PushOutcome:
    """Result for one subscription. Never carries the endpoint itself (it is a secret)."""

    id: str
    push_service: str
    ok: bool
    status: int | None = None
    removed: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class PushService:
    def __init__(self, store: SubscriptionStore, keys: VapidKeys, contact: str) -> None:
        self.store = store
        self.keys = keys
        self.contact = contact
        self._sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async def notify(
        self,
        title: str,
        body: str,
        url: str | None = None,
        tag: str | None = None,
        data: dict[str, Any] | None = None,
        *,
        icon: str | None = None,
        kind: str | None = None,
        endpoint: str | None = None,
    ) -> list[PushOutcome]:
        """Send to all subscriptions (or just ``endpoint``). Never raises.

        Payload the service worker receives: ``{title, body, url, tag, icon?, data?}``.
        ``kind`` names the event type (e.g. ``print_done``) for the per-event preferences
        of HS-37; it is not consulted yet.
        """
        try:
            payload = {"title": title, "body": body, "url": url or "/", "tag": tag}
            if icon:
                payload["icon"] = icon
            if data:
                payload["data"] = data
            message = json.dumps(payload)
            subs = await self.store.list(endpoint)
            results = await asyncio.gather(*(self._send(s, message) for s in subs))
            return list(results)
        except Exception:
            log.exception("push notify failed")
            return []

    async def _send(self, sub: Subscription, message: str) -> PushOutcome:
        service = urlsplit(sub.endpoint).netloc
        try:
            async with self._sem:
                status, error = await asyncio.to_thread(self._blocking_send, sub, message)
            if error is None:
                await self.store.record_success(sub.id)
                return PushOutcome(sub.id, service, True, status)
            removed = status in GONE_STATUSES
            if removed:
                await self.store.delete_id(sub.id)
            else:
                await self.store.record_error(sub.id, error)
            log.warning(
                "push failed",
                extra={"subscription": sub.id, "push_service": service, "status": status},
            )
            return PushOutcome(sub.id, service, False, status, removed, error)
        except Exception as exc:
            log.exception("push send crashed", extra={"subscription": sub.id})
            return PushOutcome(sub.id, service, False, error=f"{type(exc).__name__}")

    def _blocking_send(self, sub: Subscription, message: str) -> tuple[int | None, str | None]:
        try:
            resp = webpush(
                subscription_info={
                    "endpoint": sub.endpoint,
                    "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
                },
                data=message,
                vapid_private_key=self.keys.vapid,
                # pywebpush mutates the claims (adds aud/exp): always a fresh dict.
                vapid_claims={"sub": self.contact},
                ttl=TTL_S,
                headers={"Urgency": "high"},
                timeout=TIMEOUT_S,
            )
            return resp.status_code, None
        except WebPushException as exc:
            response = exc.response
            if response is None:
                return None, f"WebPushException: {exc}"[:300]
            text = (response.text or "").strip()[:200]
            return response.status_code, f"HTTP {response.status_code} {text}".strip()
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"[:300]
