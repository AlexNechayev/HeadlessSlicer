# HS-03 findings: resolving Orca profile inheritance

Orca **2.4.2** (desktop on macOS and the HS-01 Docker CLI image `headlessslicer/orca-cli-spike:2.4.2`).
Sources read: Orca `v2.4.2` (`src/libslic3r/{Preset,PresetBundle,Config}.cpp`,
`src/slic3r/GUI/CreatePresetsDialog.cpp`, `src/OrcaSlicer.cpp`) and `v2.5.3` for `include`.

## TL;DR

- `resolve.py` (pure Python 3.9+, stdlib only) flattens a user or system preset through its whole
  `inherits` chain and writes a machine + process + filament set the CLI accepts. 21 pytest tests,
  vendor-only fixtures.
- **Fidelity: exact.** For the owner's real printer, with the owner's own user presets, the effective
  config the CLI echoes into its G-code equals the config block of G-code the desktop sliced and
  uploaded to the printer, key for key (only GUI/host/project keys differ, see below). Re-slicing a
  desktop job's model in the Docker CLI gives **23m 49s vs 23m 50s (−0.07 %) and 2746.33 mm vs
  2746.33 mm (0.00 %)** of filament. The Mac app's CLI gives the same numbers as Docker on four models.
- **Bundle format:** `.orca_printer` / `.orca_filament` are zip files with a `bundle_structure.json`.
  In a printer bundle the **printer preset is already fully flattened** (minus print-host keys) but the
  **process and filament presets are the raw user files**, which hold only the keys that differ from
  their parent and name it in `inherits`. The server therefore still has to resolve them.
- **Biggest pitfall:** the owner's printer vendor is **not shipped with Orca 2.4.2, nor with any
  earlier or later release**. Its system profiles exist only in the desktop's `<data_dir>/system`
  cache, installed from the vendor's own download. A bundle export does not contain them, so user
  process/filament presets that inherit from that vendor **cannot be resolved on the server** from the
  bundle plus the pinned Orca's resources. HS-16 has to accept the vendor's system profiles as well
  (see the design section).
- The CLI has no plate/bed-type flag and defaults to **Cool Plate**, so bed temperatures come out
  wrong (35 °C instead of 65 °C here) unless `curr_bed_type` is set. Setting
  `"curr_bed_type": "Textured PEI Plate"` in the process JSON works (verified in the G-code: `M140 S65`).

## Export bundle format (File → Export → Export Preset Bundle)

From `ExportConfigsDialog` (`CreatePresetsDialog.cpp`). The dialog offers five export types:

| Type | File | Contents |
|---|---|---|
| Printer config bundle | `<printer name>.orca_printer` (zip) | `bundle_structure.json`, `printer/<file>.json`, `filament/<file>.json`…, `process/<file>.json`… |
| Filament bundle | `<filament name>.orca_filament` (zip) | `bundle_structure.json`, `<printer vendor>/<filament preset name>.json`… |
| Printer presets | `Printer presets.zip` | `<preset name>.json` per selected user printer (no structure file) |
| Filament presets | `Filament presets.zip` | `<preset name>.json` (no structure file) |
| Process presets | `Process presets.zip` | `<preset name>.json` (no structure file) |

`bundle_structure.json` of a printer bundle:

```json
{ "version": "", "bundle_id": "offline_<printer name>_<ms timestamp>",
  "bundle_type": "printer config bundle", "printer_preset_name": "<printer name>",
  "printer_config": ["printer/<file>.json"],
  "filament_config": ["filament/<file>.json", ...],
  "process_config": ["process/<file>.json", ...] }
```

(`version` is the cloud agent's version and `bundle_id` starts with the user id when signed in to
a cloud account.) A filament bundle has `"bundle_type": "filament config bundle"`, `filament_name`
and `printer_vendor: [{vendor, filament_path: [...]}]`.

What goes in, for each printer the user ticks:

- **Printer**: the preset is re-saved with `Preset::save(nullptr)`, i.e. its **full** in-memory config
  (all keys, parent already merged), `inherits` kept, `from` = `User` (or `System` for a system printer
  that only has user filament/process presets), and `print_host`, `print_host_webui`,
  `printhost_apikey`, `printhost_cafile`, `printhost_user`, `printhost_password`, `printhost_port`
  **removed**. So no secrets leak, but the server must keep its own printer host settings.
- **Filament / process**: every *user* preset that is compatible with that printer, copied byte for
  byte from `<data_dir>/user/<id>/{filament,process}/*.json`. These are **diffs**: only keys that
  differ from the parent, plus `inherits`, `name`, `from: "User"`, `*_settings_id`, `version`.
  System presets are never included.
- A system printer is listed only if it has user filament or process presets; user printers always.
- A bundle can be **incomplete** for our purposes: a user process whose `compatible_printers` lists
  other printers (or whose condition does not match) is not exported for this printer.

Orca's own importer (`PresetBundle::import_presets`) takes `.orca_printer`, `.orca_bundle`,
`.orca_filament` and `.zip`, detects each file's type from `printer_settings_id` /
`print_settings_id` / `filament_settings_id`, resolves `inherits` against loaded presets and **skips**
a preset whose parent it cannot find. `resolve.py --user` accepts the same files, plus the desktop's
user folder layout and loose JSON.

## Inheritance rules (what resolve.py implements)

- **Whole-key replacement.** `config = parent_config; config.apply(child)`. A child's list replaces
  the parent's list entirely; nothing merges element-wise. `"nil"` is a real value of nullable
  options (e.g. `filament_retract_lift_above: ["nil"]` = "use the printer's value"); keep it.
  Exception not needed here: multi-extruder printers (Bambu H2D style, `*_extruder_variant` with
  more than one entry) merge per variant (`update_diff_values_to_child_config`, `set_with_nil`).
  `resolve.py` warns if it sees more than one variant.
- **Root = Orca defaults.** A chain's root (`fdm_machine_common` etc.) is applied on top of Orca's
  built-in defaults. The CLI does the same for every key missing from the JSON, so the flattened
  files do not need the defaults written in (verified: config blocks match).
- **Where parents are looked up.**
  - System preset → **its own vendor** first (`fdm_machine_common`, `fdm_klipper_common`,
    `fdm_process_common` exist in many vendors with different content), then, for filaments,
    `OrcaFilamentLibrary` (the base bundle).
  - User preset → by name among user presets and **visible** system presets of every vendor
    (`instantiation: "true"`). A user preset cannot inherit a template (`instantiation: "false"`);
    the desktop skips such a preset.
  - Not found → `renamed_from` of a system preset, then Orca's `find_preset2` fallback
    `"... Generic X @Anything"` → `"Generic X @System"`.
- **`@System` names.** The visible generic filaments live in `OrcaFilamentLibrary` as
  `"Generic PLA @System"` etc., with templates under `filament/base/`. Vendors and user presets
  inherit them by that full name. Vendor-specific presets use `"<name> @<printer>"`.
- **`include`** (new in Orca 2.5, not in 2.4.2): a list of template names. Each one's resolved keys
  are layered **between** the parent and the preset's own keys, in order. Orca applies only the
  template's keys that differ from the defaults; `resolve.py` applies all of the template's keys
  (same result unless a template sets a key back to the default over a parent's value).
- **Metadata that is not config**: `inherits`, `instantiation`, `setting_id`, `base_id`,
  `renamed_from`, `include`, `description`, `is_custom_defined`, `user_id`, `updated_time`. Dropped.
  `name`, `type`, `from`, `version` are rewritten. `filament_id` is kept and inherited like a
  normal key; the CLI reports it as `filament_ids`. `.info` files next to user presets hold sync
  state only (`sync_info`, `setting_id`, `base_id`, `updated_time`) and are ignored.
- **Type detection.** Desktop user presets have no `type` key; the folder (`machine`/`process`/
  `filament`, or `printer/` in a bundle) or the `*_settings_id` key decides.
- **Which system profiles.** The desktop reads vendors from `<data_dir>/system` (a cache that can be
  newer than, or absent from, the app's `resources/profiles`); `--profiles` takes several dirs, first
  wins.

### Output shape (accepted by the CLI)

- User leaf: `"from": "User"`, own `name`, `inherits` = nearest **system** ancestor (a label only),
  every key flattened. The CLI then reports the same `printer_settings_id`, `print_settings_id`,
  `filament_settings_id` and `inherits_group` as the desktop.
- System leaf, or user preset with no system ancestor: `"from": "system"`, no `inherits`.
- Process `compatible_printers` = `[<machine system name>]` (system name = machine name if system,
  else its system ancestor). An empty list fails with `-17`; desktop processes often list other
  printers or only a condition. `compatible_printers_condition` is ignored by the CLI.

## Fidelity check (local only; nothing from it is committed)

Setup: the owner's desktop user presets (`<data_dir>/user/default`) + `<data_dir>/system` + Orca 2.4.2
resources → `resolve.py` → Docker CLI (`slice.sh`) → `compare.py` against desktop G-code.

**Oracle:** 115 desktop-sliced G-code files on the printer, read with Moonraker read-only GETs
(`/server/files/list`, then HTTP `Range` requests for the header and the last 200 KB). Every
desktop G-code ends with `; CONFIG_BLOCK_START … ; CONFIG_BLOCK_END`, the full effective config, in
the same serializer the CLI uses, so two blocks can be diffed as strings. None of the G-code was
saved to the repo.

| Case | Trio (owner's printer, 0.4 nozzle) | Desktop oracle | Result |
|---|---|---|---|
| A | user printer → vendor printer; **user process → vendor "0.20mm Standard (0.4 nozzle)"**; user PLA → vendor PLA | a 2.4.2 desktop slice from after the last preset edit | **0 differences** in 636 keys after the ignore lists below |
| B | user printer; **vendor "0.20mm Standard (0.4 nozzle)"**; user PLA | a 2.4.2 slice from two days *before* the PLA preset was last saved | 3 keys differ, all `nozzle_temperature*`: 205 vs 195. The desktop's own `different_settings_to_system` and the preset file's mtime show the preset changed after that slice. Not a resolver issue. |
| C | user printer; vendor "0.20mm Standard (0.4 nozzle)"; `Generic PETG-CF @System` | 2.4.2 desktop slice of 9 × 60×60×0.2 mm squares; model regenerated from the `EXCLUDE_OBJECT_DEFINE` polygons | config: only `printer_notes` differs (printer preset edited an hour after that slice). **Time 23m 49s vs 23m 50s (−0.07 %), filament 2746.33 mm / 8.39 g vs 2746.33 mm / 8.39 g (0.00 %).** |

Ignored keys (`compare.py`): project/plate state (`curr_bed_type`, colours, flush matrix, wipe tower
position, print sequence), desktop bookkeeping (`different_settings_to_system`,
`print_compatible_printers`, `upward_compatible_machine`), and keys the desktop writes but the CLI
does not (`host_type`, `printhost_*`, `bbl_use_printhost`, `thumbnails_format`, `default_bed_type`,
`pellet_*`, `ironing_expansion`, …; none affects toolpaths). Per-filament lists are compared on
the first slot, because the desktop project had four filament slots. With `--no-volatile` the full
list is visible.

Other desktop slices with the same presets differ only in keys the user changed for that job
without saving the preset (supports on, `tree(manual)`, `outer_only` brim). That is exactly what the
F5 overrides do with a derived process JSON.

**Second oracle, the Mac app's CLI** (`OrcaSlicer --datadir <scratch> --slice 0 ...`, same flattened
files; `--datadir` keeps the desktop's own settings untouched):

| Model (case A trio) | Docker (linux/arm64) | Mac app CLI |
|---|---|---|
| 20 mm cube | 9m 50s, 1160.57 mm | 9m 50s, 1160.57 mm |
| 60 mm sphere (179k triangles) | 59m 8s, 10265.32 mm | 59m 8s, 10265.32 mm |
| 40 mm feature tower (overhang, bridge) | 26m 5s, 3116.46 mm | 26m 6s, 3116.45 mm |
| case C plate | 23m 49s, 2746.33 mm | 23m 49s, 2746.33 mm |

Config blocks are identical; G-code differs only in object names. The Mac CLI did not write
`result.json` with `--datadir`.

### Re-running it

```sh
D="$HOME/Library/Application Support/OrcaSlicer"
python3 resolve.py --profiles "$D/system" --profiles /Applications/OrcaSlicer.app/Contents/Resources/profiles \
  --user "$D/user/default" --machine "<printer>" --process "<process>" --filament "<filament>" --out out/flat
# add "curr_bed_type": "<plate>" to out/flat/process.json, then
FILAMENT_SLOTS=4 ./slice.sh out/flat out/cube ../orca-cli/fixtures/cube_20mm.stl
python3 compare.py --first-slot <desktop.gcode> out/cube/plate_1.gcode
```

To check estimates without an old job: in the desktop, slice `../orca-cli/fixtures/cube_20mm.stl`
with the same three presets and plate type (don't touch any setting), export the G-code, and run
`compare.py` against `slice.sh` output with `FILAMENT_SLOTS` = the project's slot count. Expect 0
config differences and the same time and filament.

## Pitfalls

1. **Vendor not in the pinned Orca** (see TL;DR). Any user preset that inherits from it is
   unresolvable from the bundle alone. The desktop's `<data_dir>/system/<Vendor>.json` +
   `<Vendor>/` folder is the missing piece.
2. **Desktop slices carry unsaved edits.** The config block reflects the edited preset at slice time;
   don't treat a mismatch as a resolver bug before checking `different_settings_to_system` and file
   times.
3. **Bed type is project state**, not a preset key (`curr_bed_type`; the desktop keeps the last one per
   printer in `OrcaSlicer.conf`). The CLI default is Cool Plate.
4. **`compatible_printers` must be rewritten** (empty → `-17`), and desktop processes may be
   "compatible" via a condition the CLI never evaluates.
5. **Same template names in many vendors**: never look templates up globally.
6. **Filament slot count changes the config.** With N filaments loaded, the CLI may think a wipe tower
   is needed and fail with `-101` (G-code conflicts) when objects sit where the tower would go. Load
   only the filaments the plate uses.
7. **Several separate STL objects with `--arrange 0`** failed with `-101` even 50 mm apart;
   one STL with all shells works. Keep arranging on (default) for uploads.
8. **User preset names may have trailing spaces** (one of the owner's process presets does).
   Use names exactly as given; never strip.
9. **Some user presets are full copies** (300+ keys) inheriting a preset from another vendor
   (`… @BBL X1C`) and listing those printers in `compatible_printers`. They resolve, but are
   probably not meant for this printer: show the system ancestor in the import UI.
10. A system printer in a bundle is saved with `"from": "System"` (capital S), which the CLI rejects (`-5`). `resolve.py` rewrites `from`.
11. `version` in user presets is the vendor profile version, not Orca's. Re-import after every Orca or
    vendor-profile upgrade (R4), since keys move between versions.

## Recommended design

### HS-16 (import + diff + activate)

1. **Accept** `.orca_printer` (primary), `.zip` of presets and loose `.json`, plus an optional
   **vendor profile upload**: a zip of `<data_dir>/system/<Vendor>.json` + `<Vendor>/`. Tell the owner
   where to find it. Keep uploaded vendors per Orca version in `data/profiles/vendors/`.
2. **Store raw first**: keep every imported file unmodified (`data/profiles/imports/<ts>/`), with
   `bundle_structure.json`, so a later Orca upgrade can re-resolve from source.
3. **Resolve** with `resolve.py`'s algorithm against, in order: uploaded vendors, the pinned Orca's
   `resources/profiles` (read from the worker image), user presets in the import. If a parent is
   missing, block activation and name the missing vendor/preset.
4. **Validate**: exactly one printer (the configured one); list processes/filaments that resolve;
   warn on `thumbnails` explicitly empty, multi-variant extruders, processes whose system ancestor
   belongs to another vendor.
5. **Diff** (`diff_presets`): added / removed / changed presets, and per changed preset the keys with
   old → new and the provenance (which level set it). Show only user-visible names.
6. **Activate** atomically: write flattened `machine.json`, `process/<name>.json`,
   `filament/<name>.json` with `compatible_printers` already set; keep the previous set for
   rollback. Store the printer's host settings separately (the bundle strips them). Store a
   default bed type per printer (asked on import, prefilled from `default_bed_type`).

### HS-19 (slice job: profiles into the worker)

1. Per job, copy the active flattened machine + the chosen process + the chosen filament(s) into the
   job dir; never mutate them.
2. Build a **derived process JSON** for overrides (F5): `enable_support`, `support_type`,
   `brim_type`, `sparse_infill_density`, and always **`curr_bed_type`**. Keep `name` /
   `print_settings_id` and `compatible_printers` as they are.
3. `--load-settings "machine.json;process.json" --load-filaments "<one per used slot>"`; load only the
   filaments the plate uses (pitfall 6).
4. After slicing, read the G-code config block for the result card (`print_settings_id`,
   `filament_settings_id`, layer height) and keep the block with the job for debugging.
5. Build-time smoke test: resolve a fixture trio and slice the cube in the worker image, so an Orca
   upgrade that changes keys is caught.

## Files

- `resolve.py`: library + CLI (`--list` shows every user preset's chain; `--out` writes the trio and
  `report.json` with chains, per-key provenance and warnings).
- `compare.py`: diff two G-code config blocks and estimates.
- `slice.sh`: slice with flattened profiles in the HS-01 image (`ENGINE=mac` for the Mac app CLI).
- `tools/make_models.py`: generated boxes / feature tower (cube and sphere come from HS-01's `make_stl.py`).
- `tests/`: `make_fixtures.py` copies the needed chains from Orca 2.4.2's bundled `Custom`, `Voron`
  and `OrcaFilamentLibrary` profiles into `tests/fixtures/profiles`; `test_resolve.py` (21 tests; the
  last one slices with the Docker image when present, else it is skipped).

```sh
uv run --no-project --with pytest pytest spikes/orca-profiles/tests -q
```
