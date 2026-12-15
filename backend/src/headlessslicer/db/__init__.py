"""SQLite storage: one database file, schema managed by :mod:`headlessslicer.db.migrate`."""

import logging
from pathlib import Path

import aiosqlite

from headlessslicer.db.migrate import apply_migrations, schema_version

log = logging.getLogger(__name__)

__all__ = ["Database"]


class Database:
    """Owns the app's single SQLite connection.

    The PRD keeps state small (settings, filament mapping, push subscriptions), so one
    long-lived connection is enough; aiosqlite runs its calls on a background thread.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def connect(self) -> None:
        """Open the database file (creating it if needed) and apply pending migrations."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.path)
        try:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA foreign_keys=ON")
            applied = await apply_migrations(conn)
        except BaseException:
            await conn.close()
            raise
        self._conn = conn
        log.info(
            "database ready",
            extra={"db_path": str(self.path), "migrations_applied": applied},
        )

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def ping(self) -> bool:
        """True when the database answers a trivial query."""
        if self._conn is None:
            return False
        try:
            async with self._conn.execute("SELECT 1") as cur:
                await cur.fetchone()
        except Exception:
            log.exception("database ping failed")
            return False
        return True

    async def schema_version(self) -> int:
        return await schema_version(self.conn)
