"""A minimal SQL migration runner.

Migrations are SQL files in ``db/migrations/`` named ``NNNN_description.sql`` (a
zero-padded version number, then a lowercase description). They are applied in version
order, each in its own transaction together with a row in ``schema_migrations`` that
records it, so a failed migration leaves no trace and is retried on the next start.
Applied migrations are never edited; change the schema by adding a new file. A migration
must not contain its own ``BEGIN``/``COMMIT``.
"""

import logging
import re
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable

import aiosqlite

log = logging.getLogger(__name__)

_FILENAME = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY NOT NULL,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
)
"""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def default_migrations_dir() -> Traversable:
    return resources.files("headlessslicer.db").joinpath("migrations")


def load_migrations(directory: Traversable | None = None) -> list[Migration]:
    """Read and validate the migration files, sorted by version."""
    directory = directory or default_migrations_dir()
    migrations: dict[int, Migration] = {}
    for entry in directory.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = _FILENAME.match(entry.name)
        if match is None:
            raise ValueError(f"Bad migration filename {entry.name!r}: expected NNNN_name.sql")
        version = int(match["version"])
        if version in migrations:
            raise ValueError(f"Duplicate migration version {version}: {entry.name!r}")
        migrations[version] = Migration(version, match["name"], entry.read_text("utf-8"))
    return [migrations[v] for v in sorted(migrations)]


async def schema_version(conn: aiosqlite.Connection) -> int:
    """The highest applied migration version (call after :func:`apply_migrations`)."""
    async with conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations") as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def apply_migrations(
    conn: aiosqlite.Connection, directory: Traversable | None = None
) -> list[int]:
    """Apply every migration newer than the current schema version.

    Returns the versions applied by this call (empty when already up to date).
    """
    migrations = load_migrations(directory)
    await conn.execute(_CREATE_TABLE)
    await conn.commit()
    current = await schema_version(conn)
    latest = migrations[-1].version if migrations else 0
    if current > latest:
        raise RuntimeError(
            f"Database schema version {current} is newer than this build supports ({latest})"
        )

    applied: list[int] = []
    for migration in migrations:
        if migration.version <= current:
            continue
        log.info(
            "applying migration %04d_%s",
            migration.version,
            migration.name,
            extra={"migration": migration.version},
        )
        # executescript() runs outside the sqlite3 module's implicit transactions, so the
        # script carries its own BEGIN/COMMIT and the bookkeeping row commits with it.
        # The name is safe to interpolate: it matched _FILENAME.
        script = (
            f"BEGIN;\n{migration.sql}\n;\n"
            "INSERT INTO schema_migrations (version, name) "
            f"VALUES ({migration.version}, '{migration.name}');\n"
            "COMMIT;"
        )
        try:
            await conn.executescript(script)
        except Exception:
            await conn.rollback()
            raise
        applied.append(migration.version)
    return applied
