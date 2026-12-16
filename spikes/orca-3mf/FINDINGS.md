# HS-02 findings: slicing project 3MFs while keeping the plate layout

Orca **2.4.2** CLI, the HS-01 image (`headlessslicer/orca-cli-spike:2.4.2`) and the HS-01 flattened
"MyKlipper 0.4 nozzle" profiles (250×250 bed, single extruder). Sources read: `src/OrcaSlicer.cpp`,
`src/libslic3r/Format/bbs_3mf.cpp`, `src/slic3r/GUI/PartPlate.{cpp,hpp}` at tag `v2.4.2`.

Inputs:

- **Generated fixtures** (`fixtures/`, from `tools/make_3mf.py`, 4–7 KB each): Bambu-flavoured and
  Orca-flavoured multi-plate projects, a 2-filament project (multi-part object, painted faces, object
  on filament 2), a layout too wide for our bed, and a project saved for a smaller bed.
- **Three of the owner's downloaded Bambu Studio projects** (not committed, only sliced locally):
  1 plate / 3 filaments / painted object (Bambu Studio 1.10), 3 plates / 5 filaments / multi-part
  objects (Bambu Studio 2.7), 7 plates / 4 filaments / painted object, 3 objects set non-printable
  (Bambu Studio 2.4).

## TL;DR

- **Layout is kept.** On every plate of every file, all objects move by the *same* vector, which can
  be predicted exactly from Orca's rules (below). Usually a few mm (Bambu 256 → our 250 bed: −3 mm).
- **Settings are only partly replaced by the CLI alone.** `--load-settings`/`--load-filaments` win
  for every key *our flattened profiles define* (≈237 keys). Every other key (≈350 more) is taken from
  the 3MF's `project_settings.config`, not from Orca defaults. Raw-CLI slices of the Bambu
  projects differed from our STL baseline in **97 keys** (e.g. `wall_generator`, `seam_gap`,
  `fuzzy_skin`, `ironing_*`, bed type → bed temperature), and 2 of the 3 owner files **failed with
  `-18`** (`raft_first_layer_expansion = -1`, a Bambu value Orca rejects).
- **Multi-colour projects are not flattened by the CLI.** It keeps the object/part/paint filament
  assignments and emits `T1`, `T2` … tool changes (54 in the 2-filament fixture) for our single-extruder
  printer. Klipper would abort on an unknown `T1`.
- **Fix: pre-process in Python, then call the CLI** (`tools/prepare_3mf.py`, ~150 lines, stdlib).
  After it, all 3 owner files and all fixtures slice, with **zero tool changes** and a G-code config
  identical to the STL baseline except plate-level `print_sequence` and wipe-tower metadata.
- **Plate selection works**: `--slice N` loads only plate N's objects and writes only `plate_N.gcode`.

## Exact invocation (project 3MF, our profiles)

```sh
python3 tools/prepare_3mf.py upload.3mf job/prepared.3mf      # see "Pre-processing" below
orca-slicer \
  --slice 2 \
  --load-settings "/profiles/machine.json;/profiles/process.json" \
  --load-filaments /profiles/filament.json \
  --allow-newer-file \
  --curr-bed-type "Textured PEI Plate" \
  --outputdir /out --logfile /out/orca.log --debug 3 \
  job/prepared.3mf
```

- `--allow-newer-file` and `--load-defaultfila` are **bare flags**. `--allow-newer-file 1` makes the CLI
  treat `1` as an input file and fail with `-3` ("input files not found"). `--slice N` and
  `--arrange N` do take a value.
- `--allow-newer-file` is needed for anything saved by **Bambu Studio ≥ 2.5**: the CLI compares the
  3MF's `Application` version (`BambuStudio-02.07…`) with its own (2.4.2) and fails with `-24`
  otherwise. It skips only that check.
- The project 3MF must be the **first** input file (`-4` otherwise, HS-01) and no `--arrange`.
- `--curr-bed-type` (or `"curr_bed_type"` in the process JSON; both verified) is needed for STL too:
  the bed type is not part of a printer or filament profile, defaults to "Cool Plate", and so our PLA
  got `M190 S35`. A raw 3MF silently supplies its own ("Textured PEI Plate" → 55 °C).

## Q1. Which flags make Orca use our machine/process/filament?

| Flag | What it does with a project 3MF |
|---|---|
| `--load-settings "m;p"` | Our machine + process override the 3MF's **for the keys they contain**. |
| `--load-filaments "f1;f2;…"` | **Positional**: file *i* replaces project filament slot *i*. Slots without a file keep the 3MF's embedded filament settings. One file on a 3-filament project → slots 2 and 3 stay "Generic PLA Silk" etc. (seen in the 1.10 file). |
| `--load-defaultfila` | With an empty entry (`"f.json;"`) fills the empty slot with the first filament. Bare flag. |
| `--allow-newer-file` | See above. |
| `--arrange 0/1` | For a project 3MF arrange is off by default; `1` re-arranges (discards the layout). |
| `--curr-bed-type "…"` | Any config key can be given as `--key-with-dashes value`; highest priority. |

What the CLI **cannot** do on its own: drop the embedded keys our profiles lack. The priority list in
`--help` is right, but "3MF settings (lowest)" still beats Orca's built-in defaults. Canary test
(fixture `project_settings.config` sets both kinds of key):

| key | 3MF value | ours | raw CLI result | after `prepare_3mf.py` |
|---|---|---|---|---|
| `layer_height` / `wall_loops` / `sparse_infill_density` | 0.28 / 6 / 40% | 0.2 / 3 / 15% | **ours** | ours |
| `wall_generator` | classic | (not in profile) | **classic** (leaked) | arachne (default) |
| `seam_gap` / `fuzzy_skin` / `only_one_wall_top` | 15% / external / 1 | (not in profile) | **leaked** | defaults |
| `curr_bed_type` | Textured PEI | (not in profile) | **leaked** | Cool Plate (set it explicitly) |

Things that legitimately survive (they live in `model_settings.config`, not in project settings):

- **Per-object overrides**: `wall_loops=5` on one object gave 5 walls on that object, 3 on the
  others (counted at Z=5).
- **Plate-level settings**: a plate's `print_sequence = by object` (the 1.10 owner file has it)
  overrides our process's `by layer` for that plate.
- `printable="0"` objects are skipped (not sliced), like in the desktop app.

**Switching printer / `machine_full`** (HS-01's open question): for every Bambu file the log shows
`can not find system preset file: …/profiles/BBL/machine_full/Bambu Lab X1 Carbon 0.4 nozzle.json`
(and `process_full/…`), then carries on. That lookup only feeds `upward_compatible_machine`, which is
used when the loaded *process is not compatible with the loaded machine*. Since we always load a
machine **and** a compatible process, the CLI logs `compatible 1` and never needs it: no `-16`/`-17`
on any input. It also reads `profiles/BBL/cli_config.json` ("check printer cli safe params"), finds no
entry for our printer model and continues. Deleting `resources/profiles/BBL` was **not** tested;
keep it until it is (cheap: 79 MB for all vendors in HS-01).

## Q2. Do object positions match the source plate?

Compared with `tools/check_positions.py`: source centre = XY bbox centre of the build item's
transformed mesh minus the plate's origin; G-code centre = `EXCLUDE_OBJECT_DEFINE … CENTER=`.

**All objects on a plate move by one rigid vector (rotation and spacing preserved), and the vector is
exactly what Orca's `shrink_to_new_bed` logic predicts** (within 0.001 mm):

| Source bed vs ours (250×250, no exclude area) | Orca's rule | Example |
|---|---|---|
| same size, same `bed_exclude_area` | no shift | Orca fixture on 250 bed: Δ = (0, 0) |
| source smaller | keep each object's offset from the bed centre | 180 bed: Δ = (+35, +35) |
| source larger, *or* exclude area differs | centre the bbox of the plate's objects on our bed | Bambu 256 (exclude 18×28): Δ ≈ (−3, −3); single 10 mm cube at (40,40) → (125,125) |

Results: fixtures 9/9 plates PASS; owner files 1 + 3 + 7 = 11/11 plates PASS (after preparation).

Gotchas:

- Plates live in one world coordinate system: plate *i* (0-based) has origin
  `(col·1.2·W, −row·1.2·D)`, `cols = ceil(sqrt(plate_count))` (`PartPlate.cpp`). Build-item
  transforms of plate 2+ are therefore far off the bed (e.g. x = 435.2); subtract the origin.
- The "bbox" for re-centring **includes the prime tower** when the plate uses >1 filament, at the
  3MF's `wipe_tower_x/y`, even if the tower is later disabled. Raw 2-filament fixture: objects shifted
  by (−7.5, **−53.5**) instead of (−7.5, −3). Flattening to one filament first removes this.
- Non-printable objects count in that bbox.
- Positions therefore do **not** match the source in absolute bed coordinates when beds differ, but
  the arrangement does. Exact absolute coordinates are possible by writing *our* bed into the
  skeleton (`prepare_3mf.py --bed-from machine.json`); that is worse for a 256→250 move (objects near
  the edge fall off), so the default keeps Orca's centring.

## Q3. Multi-plate: selecting a plate, listing plates, thumbnails

- `--slice N` (1-based) works on project 3MFs: only objects in plate N are loaded (`bbs_3mf.cpp`
  filters by `model_settings.config` plate membership) and only `plate_N.gcode` is written.
  `result.json` has `"plate_index": N`. Verified on the 3-plate fixture (`--slice 2`) and the 7-plate
  owner file (`--slice 2`, and `--slice 0` → 7 G-code files).
- For a non-project 3MF (no `Application` = `BambuStudio-…`/`OrcaSlicer-…`), `--slice N` is reset to 0
  with a warning, and the CLI arranges objects itself.
- **Plate list** = `<plate>` elements in `Metadata/model_settings.config`: `plater_id`, `plater_name`,
  `thumbnail_file`, `<model_instance object_id instance_id>`, plus plate-level settings
  (`print_sequence`, …). Object names come from `<object id><metadata key="name">`.
  `tools/inspect_3mf.py` prints it (JSON or `--brief`).
- **Thumbnails**: Bambu Studio writes `Metadata/plate_N.png` (512×512) and `plate_N_small.png`,
  `top_N.png`, `pick_N.png` for every plate; all owner files had them.
  `inspect_3mf.py FILE --thumb N out.png` extracts one. Use it for the picker and embed it into the
  G-code instead of rendering (the CLI writes no G-code thumbnails, HS-01). The image shows the
  *source* plate (Bambu bed and colours), not our shifted layout; fine for a picker and History.

## Q4. Multi-colour / multi-filament projects on our single extruder

What Orca does (no error):

- Filament assignment comes from object `extruder`, part `extruder` and triangle `paint_color`
  (`"4"` = filament 1, `"8"` = 2, `"0C"` = 3 …). It keeps all of them.
- With fewer `--load-filaments` than project slots, the remaining slots keep the 3MF's filament
  presets (or `-5` "preset file invalid" if the project lacks full per-filament arrays).
- Our single-extruder machine has `single_extruder_multi_material = 1`, so Orca emits `T1`, `T2`
  tool changes (1.10 owner file: T0/T1/T2; 2-filament fixture: 27× T1). If all loaded filaments
  have the same name it disables the prime tower ("map all the filaments to the same one"), but the
  tool changes stay.

Pre-processing that flattens it (`prepare_3mf.py`, default on), verified with 0 tool changes on all
inputs:

1. set every object and part `<metadata key="extruder">` in `model_settings.config` to `1`;
2. delete every `paint_color="…"` attribute in `3D/**/*.model` (painted triangles fall back to their
   volume's filament; support and seam painting use other attributes and are kept);
3. drop colour-change (`type="0"`) and tool-change (`type="2"`) entries from
   `Metadata/custom_gcode_per_layer.xml`, keep pauses and custom G-code;
4. trim the filament lists in the settings skeleton to one entry.

The app should warn "multi-colour project printed in one filament" (F3) whenever
`inspect_3mf.py` reports `multi_filament: true` for the chosen plate.

## Q5. Layout that doesn't fit our bed

- Raw or prepared, a plate whose objects (after Orca's centring) don't fit fails with
  **`-50`** "One of the plate is empty or has no object fully inside it". Fixture: two 30 mm cubes at
  x = 16 and x = 240 on the 256 bed (layout 254 mm wide, ours is 250).
- `--arrange 1` fixes it (exit 0), but it re-arranges **the whole plate**: the cubes moved to
  (125,141) and (125,109). The layout is lost.
- Recommendation: try with the layout first; on `-50` (or when `inspect` already shows the layout
  bbox is larger than our bed) offer "Re-arrange on my bed" which re-runs with `--arrange 1`.
  `inspect_3mf.py` gives each object's `bbox_on_plate`, so this can be detected before slicing.

## Q6. Recommendation for HS-22: pre-process in Python, then the CLI

CLI-only is not enough: embedded settings leak (97 keys on a real file, including ones that change
the print), real downloads fail with `-18`, and multi-colour projects produce `T1`. A small,
deterministic Python step fixes all three and keeps everything Q8 wants (plates, transforms, part
matrices, modifiers, per-object overrides, plate names and thumbnails):

1. **Skeleton settings**: replace `Metadata/project_settings.config` with only
   `from, name, version, printer_settings_id, printer_model, printer_variant, print_settings_id,
   filament_settings_id[:1], inherits_group, nozzle_diameter, printable_area, bed_exclude_area,
   printable_height` (the keys the CLI reads before loading ours). Keep the bed keys so Orca's
   centring works.
2. **Flatten filaments** (Q4).
3. **Drop stale extras**: `Metadata/plate_N.gcode(.md5)`, `plate_N.json`, `filament_sequence.json`,
   embedded user presets.
4. Keep per-object overrides and plate settings by default but **show them** in New Print Job
   ("this project overrides walls on 1 object", "plate 1 prints by object");
   `--strip-object-settings` removes them if the owner prefers.

With it, the G-code config of a prepared 3MF equals the STL baseline except `print_sequence` (plate
setting), the unused wipe-tower position and `different_settings_to_system` labels.

### What HS-22 still needs beyond the merged HS-21 ingest module

`backend/src/headlessslicer/ingest/` already lists plates (`plater_id`, thumbnail path, falling back
to `Metadata/plate_N.png`) and flags `is_project` by the presence of `project_settings.config`. Still
missing:

- **Project detection the way Orca does it**: `Application` metadata starting with `BambuStudio-`
  or `OrcaSlicer-` (or an `OrcaSlicer` version tag). A 3MF with `project_settings.config` but another
  Application is arranged and `--slice N` is ignored.
- **Per-plate details for the picker**: plate name, object names, printable flags, filaments used
  (object/part extruders + paint), `multi_filament` warning, layout bbox vs our bed (fits / needs
  re-arrange), plate-level settings and per-object overrides. `threemf.py` computes all of these.
- **The pre-processor** (`prepare_3mf.py` logic) run on the job copy before slicing, plus
  hardening for untrusted XML: `defusedxml`, per-entry size caps (one owner file has a 22 MB mesh
  entry), and regex/streaming for paint removal rather than a DOM.
- **Slicer arguments**: `--slice N`, `--allow-newer-file`, `--curr-bed-type`, and `--arrange 1` only
  when the user chose re-arrange.
- **Error mapping**: `-24` (newer file, should not happen with the flag), `-18` (invalid value in
  3MF, should not happen after preparation), `-50` (offer re-arrange), `-5` (filament slots).

## Guidance for HS-18 (slicer worker)

- Run the preparation step in the worker (or the API) on a copy in the job dir; never slice the
  upload directly.
- Always pass: our machine + process, exactly one filament, `--allow-newer-file` (bare),
  `--curr-bed-type` from settings, `--slice <plate>` for projects, `--logfile` + `--debug 3`.
  Never `--allow-newer-file 1` / `--load-defaultfila 1`.
- Output is still `plate_<N>.gcode` (N = selected plate number, not always 1).
- Thumbnails: take `Metadata/plate_N.png` from the source 3MF and embed it with HS-01's
  `gcode_thumbs.py` format, instead of rendering.
- Keep `resources/profiles/BBL` in the image until a run without it is tested.
- Slicing large projects is fine: the 7-plate owner file (`--slice 0`) and single plates finished in
  seconds on 4 CPUs.

## Reproduce

```sh
spikes/orca-cli/run.sh                                  # builds the HS-01 image if needed
spikes/orca-3mf/run.sh                                  # fixtures: raw vs prepared, leaks, positions
OWNER_DIR="$HOME/Downloads copy" spikes/orca-3mf/run.sh # also local 3MFs (outputs in out/, git-ignored)
python3 spikes/orca-3mf/tools/inspect_3mf.py FILE.3mf --brief
python3 spikes/orca-3mf/tools/prepare_3mf.py IN.3mf OUT.3mf --report
python3 spikes/orca-3mf/tools/check_positions.py FILE.3mf PLATE plate_PLATE.gcode
```
