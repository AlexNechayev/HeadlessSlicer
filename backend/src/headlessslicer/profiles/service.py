"""Import, preview, activate: the profile import workflow (PRD F4).

An import is built completely in ``profiles/.staging/<id>/`` (raw uploads, flattened
presets, manifest). Activating it renames that directory to ``profiles/<id>/`` and then
switches the pointer in SQLite (``settings`` key ``profiles.active``) in one transaction,
so readers see either the old set or the new one, never a half-written one.
"""

import asyncio
import json
import logging
import os
import shutil
import uuid
from datetime import UTC, datetime
from typing import BinaryIO

from headlessslicer.config import Settings
from headlessslicer.db import Database
from headlessslicer.profiles.build import BUNDLE_FILE, VENDOR_DIR, build_set
from headlessslicer.profiles.errors import NotFoundError
from headlessslicer.profiles.models import ActiveProfiles, ImportPreview
from headlessslicer.profiles.safezip import ZipLimits, extract_json, save_upload
from headlessslicer.profiles.store import (
    STAGING,
    ProfileSet,
    check_id,
    diff_sets,
    profiles_root,
    purge_stale_staging,
    write_set,
)

log = logging.getLogger(__name__)

ACTIVE_KEY = "profiles.active"
MiB = 1024 * 1024
_MAX_ENTRIES = 20_000


class ProfileService:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.root = profiles_root(settings.data_dir)
        self._lock = asyncio.Lock()
        self._limits = ZipLimits(settings.max_extract_mb * MiB, _MAX_ENTRIES)

    @property
    def orca_profiles(self):  # noqa: ANN201
        res = self.settings.orca_resources_dir
        return res / "profiles" if res else None

    # ------------------------------------------------------------------ import
    async def import_bundle(self, bundle: BinaryIO, vendor: BinaryIO | None) -> ImportPreview:
        """Stage an upload. Nothing is active until :meth:`activate`."""
        set_id = uuid.uuid4().hex
        stage = self.root / STAGING / set_id
        try:
            await asyncio.to_thread(self._stage, set_id, stage, bundle, vendor)
        except BaseException:
            await asyncio.to_thread(shutil.rmtree, stage, True)
            raise
        return await self.preview(set_id)

    def _stage(
        self, set_id: str, stage: "os.PathLike[str]", bundle: BinaryIO, vendor: BinaryIO | None
    ) -> None:
        from pathlib import Path

        stage = Path(stage)
        purge_stale_staging(self.root)
        raw = stage / "raw"
        cap = self.settings.max_upload_mb * MiB
        save_upload(bundle, raw / BUNDLE_FILE, cap, "the bundle")
        if vendor is not None:
            save_upload(vendor, raw / "vendor.zip", cap, "the vendor ZIP")
            extract_json(raw / "vendor.zip", raw / VENDOR_DIR, self._limits)
        built = build_set(raw, self.orca_profiles, self._limits)
        write_set(stage, set_id, built)

    async def preview(self, set_id: str) -> ImportPreview:
        check_id(set_id)
        staged = await asyncio.to_thread(self._load, self.root / STAGING / set_id)
        active = await self.active_set()
        diff = await asyncio.to_thread(diff_sets, active, staged)
        summary = staged.summary()
        return ImportPreview(
            id=set_id,
            created_at=staged.manifest["created_at"],
            warnings=staged.manifest["warnings"],
            vendors=staged.manifest["vendors"],
            diff=diff,
            active_set_id=active.id if active else None,
            **summary.model_dump(),
        )

    @staticmethod
    def _load(path) -> ProfileSet:  # noqa: ANN001
        if not path.is_dir():
            raise NotFoundError("no such import (it may have expired or been activated)")
        return ProfileSet.load(path)

    # ---------------------------------------------------------------- activate
    async def activate(self, set_id: str) -> ActiveProfiles:
        check_id(set_id)
        async with self._lock:
            target = self.root / set_id
            if not target.is_dir():
                staged = self.root / STAGING / set_id
                await asyncio.to_thread(self._load, staged)  # 404 when missing
                await asyncio.to_thread(os.rename, staged, target)  # atomic, same filesystem
            await asyncio.to_thread(ProfileSet.load, target)
            now = datetime.now(UTC).isoformat(timespec="seconds")
            await self.db.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
                (ACTIVE_KEY, json.dumps({"set_id": set_id, "activated_at": now})),
            )
            await self.db.conn.commit()
        log.info("profile set activated", extra={"set_id": set_id})
        return await self.active()

    # ------------------------------------------------------------------ active
    async def _pointer(self) -> dict[str, str] | None:
        async with self.db.conn.execute(
            "SELECT value FROM settings WHERE key = ?", (ACTIVE_KEY,)
        ) as cur:
            row = await cur.fetchone()
        return json.loads(row["value"]) if row else None

    async def active_set(self) -> ProfileSet | None:
        """The active set, or None. HS-19/HS-20: ``preset_path("process", name)`` etc."""
        pointer = await self._pointer()
        if pointer is None:
            return None
        try:
            return await asyncio.to_thread(ProfileSet.load, self.root / check_id(pointer["set_id"]))
        except NotFoundError:
            log.warning("active profile set is missing on disk", extra=pointer)
            return None

    async def active(self) -> ActiveProfiles:
        pointer = await self._pointer()
        current = await self.active_set()
        if current is None or pointer is None:
            return ActiveProfiles(
                set_id=None, activated_at=None, printer=None, processes=[], filaments=[]
            )
        s = current.summary()
        return ActiveProfiles(
            set_id=current.id,
            activated_at=pointer["activated_at"],
            printer=s.printer,
            processes=s.processes,
            filaments=s.filaments,
        )
