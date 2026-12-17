"""Key/value app settings over the SQLite ``settings`` table (values are JSON text)."""

import json
from typing import Any

from headlessslicer.db import Database


class SettingsStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, key: str, default: Any = None) -> Any:
        async with self._db.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return default if row is None else json.loads(row["value"])

    async def set(self, key: str, value: Any) -> None:
        await self._db.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
            "value = excluded.value, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (key, json.dumps(value)),
        )
        await self._db.conn.commit()

    async def delete(self, key: str) -> None:
        await self._db.conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        await self._db.conn.commit()

    async def get_many(self, keys: list[str]) -> dict[str, Any]:
        marks = ",".join("?" * len(keys))
        async with self._db.conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({marks})",  # noqa: S608
            keys,
        ) as cur:
            return {row["key"]: json.loads(row["value"]) async for row in cur}
