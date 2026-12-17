"""On-disk profile sets and the diff between two of them.

Layout under ``$HS_DATA_DIR/profiles/``::

    .staging/<id>/            an import that is not active yet (same layout as a set)
    <set-id>/                 an activated set (the staging dir, renamed)
        raw/                  uploads as received: bundle.orca_printer, vendor.zip, vendor/
        flat/machine.json     flattened printer
        flat/process/<slug>.json, flat/filament/<slug>.json
        manifest.json         names, files, provenance, warnings, vendor versions
"""

import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from headlessslicer.profiles.build import BuiltSet
from headlessslicer.profiles.errors import NotFoundError
from headlessslicer.profiles.models import (
    KeyChange,
    PresetChange,
    PresetRef,
    PresetSummary,
    PrinterSummary,
    ProfileDiff,
    ProfileSummary,
)
from headlessslicer.profiles.resolver import Json, PresetType

STAGING = ".staging"
STAGING_MAX_AGE_S = 24 * 3600
_ID = re.compile(r"^[0-9a-f]{32}$")


def profiles_root(data_dir: Path) -> Path:
    return data_dir / "profiles"


def check_id(value: str) -> str:
    if not _ID.match(value):
        raise NotFoundError("no such import")
    return value


def _slug(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:60] or "preset"
    return f"{base}-{hashlib.sha1(name.encode()).hexdigest()[:8]}"  # noqa: S324


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_set(dest: Path, set_id: str, built: BuiltSet) -> None:
    """Write the flattened presets and manifest next to ``dest/raw``."""
    entries = []
    for p in built.all():
        rel = "flat/machine.json" if p.type == "machine" else f"flat/{p.type}/{_slug(p.name)}.json"
        write_json(dest / rel, p.data)
        entries.append(
            {
                "type": p.type,
                "name": p.name,
                "file": rel,
                "system_name": p.system_name,
                "chain": p.chain,
                "provenance": p.provenance,
            }
        )
    manifest = {
        "version": 1,
        "id": set_id,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "printer_vendor": built.printer_vendor,
        "warnings": built.warnings,
        "vendors": built.vendors,
        "presets": entries,
    }
    write_json(dest / "manifest.json", manifest)


def purge_stale_staging(root: Path) -> None:
    staging = root / STAGING
    if not staging.is_dir():
        return
    cutoff = time.time() - STAGING_MAX_AGE_S
    for d in staging.iterdir():
        if d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


@dataclass(frozen=True)
class ProfileSet:
    """A set on disk. HS-19/HS-20 use :meth:`preset_path` to get flattened JSON files."""

    path: Path
    manifest: dict[str, Any]

    @classmethod
    def load(cls, path: Path) -> "ProfileSet":
        try:
            manifest = json.loads((path / "manifest.json").read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise NotFoundError("no such profile set") from exc
        return cls(path, manifest)

    @property
    def id(self) -> str:
        return self.manifest["id"]

    def _entries(self, ptype: PresetType) -> list[dict[str, Any]]:
        return [e for e in self.manifest["presets"] if e["type"] == ptype]

    def names(self, ptype: PresetType) -> list[str]:
        return [e["name"] for e in self._entries(ptype)]

    def preset_path(self, ptype: PresetType, name: str | None = None) -> Path:
        """Path of a flattened preset JSON. ``name`` may be omitted for the printer."""
        for e in self._entries(ptype):
            if name is None and ptype == "machine" or e["name"] == name:
                return self.path / e["file"]
        raise NotFoundError(f"no {ptype} preset {name!r} in the active profile set")

    def flat(self, ptype: PresetType, name: str | None = None) -> Json:
        return json.loads(self.preset_path(ptype, name).read_text("utf-8"))

    def summary(self) -> ProfileSummary:
        presets = self.manifest["presets"]
        machine = next(e for e in presets if e["type"] == "machine")
        flat = json.loads((self.path / machine["file"]).read_text("utf-8"))
        printer = PrinterSummary(
            name=machine["name"],
            system_name=machine["system_name"],
            vendor=self.manifest.get("printer_vendor"),
            default_bed_type=_bed_type(flat),
        )

        def summaries(t: PresetType) -> list[PresetSummary]:
            return [
                PresetSummary(name=e["name"], system_name=e["system_name"])
                for e in self._entries(t)
            ]

        return ProfileSummary(
            printer=printer, processes=summaries("process"), filaments=summaries("filament")
        )

    def keyed(self) -> dict[tuple[str, str], tuple[Json, dict[str, str]]]:
        out = {}
        for e in self.manifest["presets"]:
            data = json.loads((self.path / e["file"]).read_text("utf-8"))
            out[(e["type"], e["name"])] = (data, e["provenance"])
        return out


def _bed_type(flat: Json) -> str | None:
    value = flat.get("default_bed_type") or flat.get("curr_bed_type")
    return str(value) if value else None


def diff_sets(old: ProfileSet | None, new: ProfileSet) -> ProfileDiff:
    """Added, removed and changed presets, with the preset that set each changed key."""
    old_map = old.keyed() if old else {}
    new_map = new.keyed()
    added = [PresetRef(type=t, name=n) for (t, n) in sorted(new_map) if (t, n) not in old_map]  # type: ignore[arg-type]
    removed = [PresetRef(type=t, name=n) for (t, n) in sorted(old_map) if (t, n) not in new_map]  # type: ignore[arg-type]
    changed: list[PresetChange] = []
    for key in sorted(set(old_map) & set(new_map)):
        (o, o_prov), (n, n_prov) = old_map[key], new_map[key]
        keys = [
            KeyChange(
                key=k,
                old=o.get(k),
                new=n.get(k),
                old_set_by=o_prov.get(k),
                new_set_by=n_prov.get(k),
            )
            for k in sorted(set(o) | set(n))
            if o.get(k) != n.get(k)
        ]
        if keys:
            changed.append(PresetChange(type=key[0], name=key[1], keys=keys))  # type: ignore[arg-type]
    return ProfileDiff(added=added, removed=removed, changed=changed)
