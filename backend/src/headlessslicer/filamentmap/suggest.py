"""Rank Orca filament presets for a Spoolman filament: a pure, deterministic score."""

import re
from dataclasses import dataclass

MATERIAL_SCORE = 50
VENDOR_SCORE = 30
NAME_TOKEN_SCORE = 5
GENERIC_SCORE = 1
MAX_SUGGESTIONS = 3

# A preset for a different material is never a suggestion.
KNOWN_MATERIALS = frozenset(
    {"pla", "petg", "abs", "asa", "tpu", "pc", "pa", "pet", "pva", "hips", "pp", "pps", "peek"}
)


@dataclass(frozen=True)
class Suggestion:
    preset: str
    score: int


def tokens(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def filament_key(
    filament_id: int | None, vendor: str | None, name: str | None, material: str | None
) -> str:
    """Stable key for a Spoolman filament: its id when known, else vendor + name + material."""
    if filament_id is not None:
        return f"spoolman:{filament_id}"
    return "name:" + "|".join(" ".join(tokens(p)) for p in (vendor, name, material))


def score(vendor: str | None, name: str | None, material: str | None, preset: str) -> int:
    """Higher is better; 0 means not a candidate."""
    preset_tokens = set(tokens(preset))
    material_tokens = set(tokens(material))
    vendor_tokens = set(tokens(vendor))
    if material_tokens:
        if not material_tokens & preset_tokens:
            return 0
        total = MATERIAL_SCORE
    else:
        total = 0
    other_materials = (preset_tokens & KNOWN_MATERIALS) - material_tokens
    if material_tokens and other_materials:
        return 0
    if vendor_tokens and vendor_tokens <= preset_tokens:
        total += VENDOR_SCORE
    name_tokens = set(tokens(name)) - vendor_tokens - material_tokens
    total += NAME_TOKEN_SCORE * len(name_tokens & preset_tokens)
    if total and "generic" in preset_tokens:
        total += GENERIC_SCORE
    return total


def suggest(
    vendor: str | None,
    name: str | None,
    material: str | None,
    presets: list[str],
    limit: int = MAX_SUGGESTIONS,
) -> list[Suggestion]:
    """Best presets first; ties break on the preset name."""
    scored = [Suggestion(p, score(vendor, name, material, p)) for p in presets]
    scored = [s for s in scored if s.score > 0]
    scored.sort(key=lambda s: (-s.score, s.preset))
    return scored[:limit]
