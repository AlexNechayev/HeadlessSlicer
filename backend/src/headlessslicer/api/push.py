"""``/api/push``: VAPID public key, subscription management and a test notification."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AfterValidator, BaseModel, Field
from starlette.requests import HTTPConnection

from headlessslicer.push import PushService


def get_push_service(conn: HTTPConnection) -> PushService:
    return conn.app.state.push_service


PushDep = Annotated[PushService, Depends(get_push_service)]
router = APIRouter(prefix="/push", tags=["push"])


def _https(value: str) -> str:
    if not value.startswith("https://") or len(value) > 2048:
        raise ValueError("push endpoint must be an https:// URL")
    return value


Endpoint = Annotated[str, AfterValidator(_https)]


class VapidPublicKey(BaseModel):
    public_key: str


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=256)
    auth: str = Field(min_length=1, max_length=256)


class SubscribeBody(BaseModel):
    """A browser ``PushSubscription.toJSON()`` plus an optional device label."""

    endpoint: Endpoint
    keys: SubscriptionKeys
    expirationTime: float | None = None  # noqa: N815 (browser field name)
    label: str | None = Field(default=None, max_length=100)


class SubscribeResult(BaseModel):
    id: str
    subscribed: bool = True


class UnsubscribeBody(BaseModel):
    endpoint: Endpoint


class UnsubscribeResult(BaseModel):
    removed: bool


class PushStatus(BaseModel):
    subscribed: bool
    count: int


class TestBody(BaseModel):
    endpoint: Endpoint | None = None
    """Only this subscription; omit for all."""


class TestResult(BaseModel):
    sent: int
    results: list[dict]


@router.get("/vapid-public-key", response_model=VapidPublicKey)
async def vapid_public_key(push: PushDep) -> VapidPublicKey:
    return VapidPublicKey(public_key=push.keys.public_key)


@router.post("/subscribe", response_model=SubscribeResult)
async def subscribe(body: SubscribeBody, push: PushDep) -> SubscribeResult:
    sid = await push.store.upsert(
        body.endpoint, body.keys.p256dh, body.keys.auth, (body.label or "").strip() or None
    )
    return SubscribeResult(id=sid)


@router.delete("/subscribe", response_model=UnsubscribeResult)
async def unsubscribe(body: UnsubscribeBody, push: PushDep) -> UnsubscribeResult:
    return UnsubscribeResult(removed=await push.store.delete(body.endpoint))


@router.get("/status", response_model=PushStatus)
async def status(push: PushDep, endpoint: Annotated[str | None, Query()] = None) -> PushStatus:
    subscribed = await push.store.exists(endpoint) if endpoint else False
    return PushStatus(subscribed=subscribed, count=await push.store.count())


@router.post("/test", response_model=TestResult)
async def send_test(push: PushDep, body: TestBody | None = None) -> TestResult:
    outcomes = await push.notify(
        "HeadlessSlicer",
        "Test notification: push is working.",
        url="/",
        tag="test",
        endpoint=body.endpoint if body else None,
    )
    return TestResult(sent=sum(o.ok for o in outcomes), results=[o.as_dict() for o in outcomes])
