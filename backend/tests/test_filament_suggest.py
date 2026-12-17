from headlessslicer.filamentmap.suggest import filament_key, score, suggest

PRESETS = [
    "Generic PLA",
    "Generic PETG",
    "Prusament PLA",
    "Prusament PETG",
    "Bambu PLA Basic @BBL X1C",
    "Bambu PLA Matte @BBL X1C",
    "Generic ABS",
]


def names(vendor, name, material, presets=PRESETS):
    return [s.preset for s in suggest(vendor, name, material, presets)]


def test_vendor_and_material_win():
    assert names("Prusament", "Galaxy Black", "PLA")[0] == "Prusament PLA"


def test_material_only_falls_back_to_generic():
    assert names("Unknown", "x", "PETG") == ["Generic PETG", "Prusament PETG"]


def test_other_materials_are_excluded():
    assert "Generic ABS" not in names("Generic", None, "PLA")
    assert score("Generic", None, "PLA", "Generic PETG") == 0


def test_name_tokens_break_ties():
    assert names("Bambu", "PLA Matte Red", "PLA")[0] == "Bambu PLA Matte @BBL X1C"


def test_deterministic_and_limited():
    shuffled = list(reversed(PRESETS))
    assert names("Bambu", "PLA Basic", "PLA") == names("Bambu", "PLA Basic", "PLA", shuffled)
    assert len(names(None, None, "PLA")) <= 3


def test_no_material_vendor_only():
    assert names("Prusament", None, None)[:2] == ["Prusament PETG", "Prusament PLA"]


def test_no_match_is_empty():
    assert names("X", "Y", "TPU") == []
    assert suggest("X", "Y", "PLA", []) == []


def test_key_prefers_filament_id():
    assert filament_key(7, "A", "B", "PLA") == "spoolman:7"
    assert filament_key(None, "Prusa ment", "Gal-axy", "PLA") == "name:prusa ment|gal axy|pla"
    assert filament_key(None, None, None, None) == "name:||"
