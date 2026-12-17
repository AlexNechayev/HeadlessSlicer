"""SQLite store for the filament mapping."""

from headlessslicer.db import Database


class MappingStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def all(self) -> dict[str, str]:
        async with self._db.conn.execute("SELECT key, preset FROM filament_mapping") as cur:
            return {row["key"]: row["preset"] for row in await cur.fetchall()}

    async def get(self, key: str) -> str | None:
        async with self._db.conn.execute(
            "SELECT preset FROM filament_mapping WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
        return row["preset"] if row else None

    async def set(self, key: str, preset: str) -> None:
        await self._db.conn.execute(
            "INSERT INTO filament_mapping (key, preset) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET preset = excluded.preset,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (key, preset),
        )
        await self._db.conn.commit()

    async def clear(self, key: str) -> None:
        await self._db.conn.execute("DELETE FROM filament_mapping WHERE key = ?", (key,))
        await self._db.conn.commit()
