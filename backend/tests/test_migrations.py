from pathlib import Path

import aiosqlite
import pytest

from headlessslicer.config import Settings
from headlessslicer.db import Database
from headlessslicer.db.migrate import apply_migrations, load_migrations, schema_version
from headlessslicer.main import create_app

pytestmark = pytest.mark.anyio


async def _tables(conn: aiosqlite.Connection) -> set[str]:
    async with conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cur:
        return {row[0] for row in await cur.fetchall()}


async def test_applies_migrations_once(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "app.db") as conn:
        first = await apply_migrations(conn)
        second = await apply_migrations(conn)

        assert first == [m.version for m in load_migrations()]
        assert first[0] == 1
        assert second == []
        assert await schema_version(conn) == first[-1]
        assert {"settings", "schema_migrations"} <= await _tables(conn)
        async with conn.execute("SELECT version, name FROM schema_migrations") as cur:
            assert [tuple(row) for row in await cur.fetchall()][0] == (1, "settings")


async def test_settings_table_is_usable(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "app.db") as conn:
        await apply_migrations(conn)
        await conn.execute("INSERT INTO settings (key, value) VALUES ('moonraker_url', '\"x\"')")
        await conn.commit()
        async with conn.execute("SELECT value, updated_at FROM settings") as cur:
            value, updated_at = await cur.fetchone()

    assert value == '"x"'
    assert updated_at.endswith("Z")


async def test_app_startup_migrates_and_restarts_cleanly(settings: Settings) -> None:
    for _ in range(2):
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            assert await app.state.db.schema_version() == 2

    assert settings.db_path.is_file()


async def test_failed_migration_is_rolled_back(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_first.sql").write_text("CREATE TABLE a (id INTEGER);")
    (migrations / "0002_broken.sql").write_text("CREATE TABLE b (id INTEGER);\nNOT SQL;")

    async with aiosqlite.connect(tmp_path / "app.db") as conn:
        with pytest.raises(aiosqlite.OperationalError):
            await apply_migrations(conn, migrations)

        assert await schema_version(conn) == 1
        assert "b" not in await _tables(conn)

        (migrations / "0002_broken.sql").write_text("CREATE TABLE b (id INTEGER);")
        assert await apply_migrations(conn, migrations) == [2]


@pytest.mark.parametrize("filename", ["1_short.sql", "0001-dash.sql", "0001_Upper.sql"])
async def test_rejects_bad_filenames(tmp_path: Path, filename: str) -> None:
    (tmp_path / filename).write_text("SELECT 1;")

    with pytest.raises(ValueError, match="Bad migration filename"):
        load_migrations(tmp_path)


async def test_rejects_duplicate_versions(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0001_b.sql").write_text("SELECT 1;")

    with pytest.raises(ValueError, match="Duplicate migration version 1"):
        load_migrations(tmp_path)


async def test_refuses_database_newer_than_build(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "app.db") as conn:
        await apply_migrations(conn)
        await conn.execute("INSERT INTO schema_migrations (version, name) VALUES (999, 'future')")
        await conn.commit()

        with pytest.raises(RuntimeError, match="newer than this build"):
            await apply_migrations(conn)


async def test_ping_is_false_when_closed(tmp_path: Path) -> None:
    db = Database(tmp_path / "nested" / "app.db")
    assert await db.ping() is False

    await db.connect()
    assert await db.ping() is True

    await db.close()
    assert await db.ping() is False
