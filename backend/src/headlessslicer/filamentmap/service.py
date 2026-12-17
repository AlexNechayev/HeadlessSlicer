"""Combine Spoolman filaments, the saved mapping and the active profile set."""

from pydantic import BaseModel

from headlessslicer.filamentmap.store import MappingStore
from headlessslicer.filamentmap.suggest import filament_key, suggest
from headlessslicer.profiles import ProfileService
from headlessslicer.spoolman.service import SpoolmanService


class SuggestionOut(BaseModel):
    preset: str
    score: int


class Mapping(BaseModel):
    key: str
    preset: str
    stale: bool
    """The preset is not in the active profile set (or none is active)."""


class FilamentEntry(BaseModel):
    key: str
    filament_id: int | None = None
    vendor: str | None = None
    name: str | None = None
    material: str | None = None
    color_hex: str | None = None
    spool_count: int
    mapping: Mapping | None = None
    suggestions: list[SuggestionOut] = []
    """Only for filaments without a valid mapping."""


class MappingOverview(BaseModel):
    configured: bool
    reachable: bool
    error: str | None = None
    has_profiles: bool
    presets: list[str]
    mappings: list[Mapping]
    filaments: list[FilamentEntry]


class ActiveMapping(BaseModel):
    configured: bool
    reachable: bool
    error: str | None = None
    has_profiles: bool
    spool_id: int | None = None
    filament_key: str | None = None
    mapped: bool = False
    stale: bool = False
    preset: str | None = None
    """The valid mapped preset; None when unmapped or stale."""
    stale_preset: str | None = None
    suggestions: list[SuggestionOut] = []


class MappingError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FilamentMappingService:
    def __init__(
        self, store: MappingStore, profiles: ProfileService, spoolman: SpoolmanService
    ) -> None:
        self._store = store
        self._profiles = profiles
        self._spoolman = spoolman

    async def _presets(self) -> list[str]:
        return [f.name for f in (await self._profiles.active()).filaments]

    @staticmethod
    def _mapping(key: str, preset: str, presets: list[str]) -> Mapping:
        return Mapping(key=key, preset=preset, stale=preset not in presets)

    @staticmethod
    def _suggestions(
        vendor: str | None, name: str | None, material: str | None, presets: list[str]
    ) -> list[SuggestionOut]:
        return [
            SuggestionOut(preset=s.preset, score=s.score)
            for s in suggest(vendor, name, material, presets)
        ]

    async def overview(self) -> MappingOverview:
        presets = await self._presets()
        saved = await self._store.all()
        spools = await self._spoolman.list()
        entries: dict[str, FilamentEntry] = {}
        for s in spools.spools:
            key = filament_key(s.filament_id, s.vendor, s.filament_name, s.material)
            if key in entries:
                entries[key].spool_count += 1
                continue
            mapping = self._mapping(key, saved[key], presets) if key in saved else None
            entries[key] = FilamentEntry(
                key=key,
                filament_id=s.filament_id,
                vendor=s.vendor,
                name=s.filament_name,
                material=s.material,
                color_hex=s.color_hex,
                spool_count=1,
                mapping=mapping,
                suggestions=[]
                if mapping and not mapping.stale
                else self._suggestions(s.vendor, s.filament_name, s.material, presets),
            )
        return MappingOverview(
            configured=spools.configured,
            reachable=spools.reachable,
            error=spools.error,
            has_profiles=bool(presets),
            presets=presets,
            mappings=[self._mapping(k, p, presets) for k, p in sorted(saved.items())],
            filaments=sorted(
                entries.values(), key=lambda e: ((e.vendor or ""), (e.name or ""), e.key)
            ),
        )

    async def active(self) -> ActiveMapping:
        presets = await self._presets()
        result = await self._spoolman.active()
        out = ActiveMapping(
            configured=result.configured,
            reachable=result.reachable,
            error=result.error,
            has_profiles=bool(presets),
        )
        spool = result.spool
        if spool is None:
            return out
        key = filament_key(spool.filament_id, spool.vendor, spool.filament_name, spool.material)
        out.spool_id = spool.id
        out.filament_key = key
        saved = await self._store.get(key)
        if saved is not None and saved in presets:
            out.mapped = True
            out.preset = saved
            return out
        out.stale = saved is not None
        out.stale_preset = saved
        out.suggestions = self._suggestions(
            spool.vendor, spool.filament_name, spool.material, presets
        )
        return out

    async def put(self, key: str, preset: str | None) -> Mapping | None:
        """Set (preset given) or clear (None) one mapping."""
        if preset is None:
            await self._store.clear(key)
            return None
        presets = await self._presets()
        if not presets:
            raise MappingError("no_profiles", "Import and activate a profile set first")
        if preset not in presets:
            raise MappingError("unknown_preset", f"{preset!r} is not an active filament preset")
        await self._store.set(key, preset)
        return Mapping(key=key, preset=preset, stale=False)
