"""SQLite store for push subscriptions."""

import hashlib
from dataclasses import dataclass

from headlessslicer.db import Database


def subscription_id(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Subscription:
    id: str
    endpoint: str
    p256dh: str
    auth: str
    label: str | None
    created_at: str
    last_success_at: str | None
    last_error: str | None


class SubscriptionStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def upsert(self, endpoint: str, p256dh: str, auth: str, label: str | None) -> str:
        sid = subscription_id(endpoint)
        conn = self._db.conn
        await conn.execute(
            "INSERT INTO push_subscriptions (id, endpoint, p256dh, auth, label)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth,"
            " label = COALESCE(excluded.label, label)",
            (sid, endpoint, p256dh, auth, label),
        )
        await conn.commit()
        return sid

    async def delete(self, endpoint: str) -> bool:
        cur = await self._db.conn.execute(
            "DELETE FROM push_subscriptions WHERE id = ?", (subscription_id(endpoint),)
        )
        await self._db.conn.commit()
        return cur.rowcount > 0

    async def exists(self, endpoint: str) -> bool:
        async with self._db.conn.execute(
            "SELECT 1 FROM push_subscriptions WHERE id = ?", (subscription_id(endpoint),)
        ) as cur:
            return await cur.fetchone() is not None

    async def count(self) -> int:
        async with self._db.conn.execute("SELECT COUNT(*) FROM push_subscriptions") as cur:
            return (await cur.fetchone())[0]

    async def list(self, endpoint: str | None = None) -> list[Subscription]:
        sql = "SELECT * FROM push_subscriptions"
        args: tuple[str, ...] = ()
        if endpoint is not None:
            sql += " WHERE id = ?"
            args = (subscription_id(endpoint),)
        async with self._db.conn.execute(sql + " ORDER BY created_at, id", args) as cur:
            return [Subscription(**dict(row)) for row in await cur.fetchall()]

    async def record_success(self, sid: str) -> None:
        await self._db.conn.execute(
            "UPDATE push_subscriptions SET last_error = NULL,"
            " last_success_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (sid,),
        )
        await self._db.conn.commit()

    async def record_error(self, sid: str, error: str) -> None:
        await self._db.conn.execute(
            "UPDATE push_subscriptions SET last_error = ? WHERE id = ?", (error[:300], sid)
        )
        await self._db.conn.commit()

    async def delete_id(self, sid: str) -> None:
        await self._db.conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (sid,))
        await self._db.conn.commit()
