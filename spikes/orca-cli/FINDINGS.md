# HS-01 findings: OrcaSlicer CLI headless in Docker

Orca **2.4.2**, official `OrcaSlicer_Linux_AppImage_Ubuntu2404_*` release assets. Tested on an
arm64 Mac (Docker 28, 5 CPU / 8 GB to Docker), natively on arm64 and as linux/amd64 under
emulation.

## TL;DR

- **Headless slicing works.** No Xvfb, no display, no network (`--network none`), non-root user.
  A 20 mm cube slices in ~0.35 s wall, including container start.
- **The CLI never writes thumbnails into G-code**, whatever the profile says. The code path passes
  no thumbnail callback, in 2.4.2 and still in 2.5.3 / `main`; it is not a config problem (details
  below). The worker must render and embed thumbnails itself. `tools/gcode_thumbs.py` does this, and
  the sample G-code passes the grep check.
- Estimated time, filament length/weight/cost, layer count and `EXCLUDE_OBJECT_DEFINE` are all in the
  G-code by default.
- Profiles must be flattened (the CLI does not resolve `inherits`), **and** the process's
  `compatible_printers` must contain the machine's "system name", or the CLI refuses with `-17`.
  Rules below; this matters for HS-03.
- Image: ~1.0 GB uncompressed, ~357 MB compressed. About 600 MB of that is GTK/WebKitGTK/GL libraries
  the binary links even though the CLI never uses them.

## Exact invocation that works

```sh
orca-slicer \
  --slice 0 \
  --load-settings "/fixtures/machine.json;/fixtures/process.json" \
  --load-filaments /fixtures/filament.json \
  --outputdir /out \
  /fixtures/cube_20mm.stl
```

`orca-slicer` is a 2-line wrapper around `/opt/orca/AppRun`, the extracted AppImage entry point.
It sets `LD_LIBRARY_PATH` for the bundled libs, then execs `bin/orca-slicer`.

Output in `--outputdir`: `plate_1.gcode` (one file per plate, always named `plate_<n>.gcode`) and
**`result.json`**, which is written on success *and* on failure:

```json
{ "error_string": "Success.", "return_code": 0, "plate_index": 0,
  "sliced_plates": [ { "id": 1, "sliced_time": 3, "triangle_count": 179400, "warning_message": "" } ],
  "layer_height": 0.2, "sparse_infill_density": 15.0, "wall_loops": 3 }
```

Flags (verified unless noted):

| Flag | Effect |
|---|---|
| `--slice 0` | Slice all plates (`--slice N` = plate N). Required to get G-code. |
| `--load-settings "m.json;p.json"` | Machine + process, `;`-separated, at most one of each. |
| `--load-filaments "f1.json;f2.json"` | One per filament slot. If omitted, slicing still succeeds with built-in defaults (`filament_settings_id = ""`, 200 °C), so the worker must always pass it. |
| `--outputdir DIR` | Where `plate_N.gcode` and `result.json` go. |
| `--logfile F --debug 3` | Log to a file (0 = fatal … 5 = trace). Without `--logfile`, almost nothing reaches stdout/stderr. About 120 lines per slice at level 3. **Capture this for "View log".** |
| `--arrange 0/1` | For STL the default is to arrange (the cube is centred at 125,125). `--arrange 0` keeps the STL's coordinates (the cube stays at 0..20). For a 3MF given first, the code skips arranging by default. |
| `--orient 0/1` | Auto-orient (not exercised). |
| `--export-3mf out.3mf` | Also writes a 3MF with the G-code embedded (`Metadata/plate_1.gcode`, `slice_info.config`). Plate PNGs go into it only on Orca ≥ 2.5.0 **and** with an X display (see below). |
| `--pipe NAME` | Progress to a named pipe (Linux only). **Not tested.** A candidate for F6 live progress. |
| `--mstpp SECONDS` | "Max slicing time per plate". With `--mstpp 1` it **did not abort** a 3 s slice, so it is no substitute for a worker-side timeout. |

What did **not** work or does not exist:

- No `--export-gcode` / `-o file.gcode` in Orca 2.4.2 (the PrusaSlicer-style flags are gone).
  Use `--slice` + `--outputdir`.
- Flattened profiles with `"from": "User"` and no `inherits` fail with exit `-17` (see the profile rules).
- A process with `"compatible_printers": []` fails with `-17`. In the GUI, empty means "all printers";
  the CLI does not treat it that way.
- `./orca.AppImage --appimage-extract` fails with `Exec format error` when building linux/amd64 on
  arm64: the AppImage magic bytes in the ELF header confuse binfmt/emulation. It works natively. The
  Dockerfile instead runs `unsquashfs -o <offset>` on the build machine's own arch: the squashfs payload
  starts at the end of the runtime ELF (`e_shoff + e_shentsize * e_shnum`). The result is the same, and
  FUSE is not needed at runtime either way.

## Xvfb and extra libraries

- **Xvfb is not needed** for STL → G-code on 2.4.2. Nothing in that path touches a display.
- It is needed only for `--export-3mf` plate thumbnails, and those only work on Orca ≥ 2.5.0:
  - 2.4.2 requests an OpenGL context "3.4": it passes the GLFW *library* version as the GL version,
    which is invalid. The log says `Invalid OpenGL version 3.4 ... skipping thumbnail rendering`. This
    happens with or without Xvfb, and the exit code is still 0.
  - 2.5.3 with `xvfb-run` and Mesa llvmpipe (`libgl1-mesa-dri`) renders `Metadata/plate_1.png`
    (512²), `plate_1_small.png`, `top_1.png` etc. into the 3MF. Without a display, GLFW reports
    "Failed to detect any supported platform" and thumbnails are skipped (exit still 0).
    Build with `--build-arg WITH_XVFB=1` to try it.
- **Libraries.** The AppImage bundles only zlib/lzma/expat/mspack. `bin/orca-slicer` lists these as
  `DT_NEEDED`, and `AppRun` refuses to start without libOpenGL and WebKitGTK:
  GTK3, **WebKitGTK 4.1**, libsoup3, libsecret, GStreamer (+ plugins-base), libOpenGL/libGL/GLU/EGL/GLX,
  Wayland client/egl/server, X11/Xext/SM/ICE/xkbcommon, D-Bus. The `apt-get install` list in the
  Dockerfile covers them (Ubuntu 24.04 packages, `--no-install-recommends`); `ldd` then reports nothing
  missing.
- `HOME` and `XDG_RUNTIME_DIR` should point at writable places. Without `XDG_RUNTIME_DIR`, `xvfb-run`
  prints a harmless error.

## Thumbnails: why they are missing and the workaround

`src/OrcaSlicer.cpp` (v2.4.2, and still in v2.5.3 and on `main`) exports CLI G-code with
`print_fff->export_gcode(outfile, gcode_result, nullptr)`. The thumbnail callback is `nullptr`, and
`GCodeThumbnails::export_thumbnails_to_file` returns immediately on a null callback. So the CLI
**never** writes `; thumbnail begin` blocks, even with `thumbnails = 48x48/PNG,300x300/PNG` in the
machine profile. The profile value *is* echoed in the G-code config block, which is handy.

Workaround in this spike: `tools/gcode_thumbs.py MODEL.stl plate_1.gcode`

- reads the sizes from the G-code's own `; thumbnails = ...` line (i.e. from the printer profile);
- renders the mesh (isometric, flat-shaded, filament colour from `; filament_colour`);
- inserts standard `; THUMBNAIL_BLOCK_START` / `; thumbnail begin WxH LEN` / base64 / `; thumbnail end`
  blocks after `; HEADER_BLOCK_END`. That is where Orca's GUI puts them and the format Moonraker
  extracts;
- uses only the standard library (runs on `python3-minimal`), about 0.7 s for the cube. It is a
  pure-Python rasterizer, so it will be slow on 500k+ triangle meshes.

`run.sh` checks for `; thumbnail begin 48x48` and `; thumbnail begin 300x300` after this step.

## Image size

| Image | Uncompressed rootfs | `docker image inspect .Size` |
|---|---|---|
| 2.4.2 arm64 (`headlessslicer/orca-cli-spike:2.4.2`) | 1036 MB | 357 MB |
| 2.4.2 amd64 (`--platform linux/amd64`) | 1000 MB | 359 MB |
| 2.5.3 arm64 + Xvfb + Mesa DRI (experiment, deleted) | 1293 MB | 453 MB |

Breakdown for 2.4.2 arm64:

- Ubuntu base: 110 MB.
- Runtime libraries: about 600 MB, mostly WebKitGTK and GStreamer.
- Orca: about 375 MB. `bin/orca-slicer` is 119 MB and `resources/` is 257 MB (hms 63, profiles 79,
  images 35, fonts 35, web 22, i18n 15).

**Verified:** with `resources/{hms,web,images,handy_models,i18n,calib,fonts,profiles}` all hidden (an
empty tmpfs mounted over each), STL → G-code output is **identical** apart from the timestamp line.
About 250 MB can therefore be dropped for the STL path. Keep `resources/profiles/BBL` if Bambu 3MFs
are sliced, because the CLI looks up `profiles/BBL/...` for them.

## Slice times

Measured with `--cpus 4`, i.e. a Docker CPU quota on the Mac, not the Proxmox host, so treat these as
indicative. Wall time covers the whole `docker run`, including container start (~0.3 s). Settings:
`0.20mm Standard`, PLA.

| Model | Triangles | Layers | Wall (runs) | Orca `sliced_time` |
|---|---|---|---|---|
| 20 mm cube | 12 | 100 | 0.35 / 0.35 / 0.36 s | 0 s |
| 60 mm sphere | 179,400 | 300 | 3.57 / 3.58 / 3.35 s | 3 s |
| 150 mm sphere | 718,800 | 750 | 11.3 / 10.3 s | 7–8 s |
| 150 mm sphere, `--cpus 1` | 718,800 | 750 | 29.4 s | 31 s |
| 60 mm sphere, linux/amd64 **emulated** | 179,400 | 300 | 5.0 s | |
| 60 mm sphere, Orca 2.5.3 arm64 | 179,400 | 300 | 3.15 s | |

- Going from 1 to 4 CPUs is about 3× faster.
- Memory: the 150 mm sphere is OOM-killed at `--memory 512m` (exit 137, no `result.json`) and
  succeeds at `--memory 1g`.
- The 150 mm sphere's estimate is 13 h 8 m, a sanity check that the metadata scales.
- amd64 vs arm64 G-code: identical time and filament estimates. 18 lines differ only in the last digit
  of a feed rate (`F9251.231` vs `F9251.23`), from floating-point rounding.

## Errors and exit codes

The process exit code is `return_code & 0xFF` (negative codes wrap). `result.json` always holds the
signed code and an `error_string`. stdout gets one line like `run found error, return -50, exit...`,
sometimes after a useful line such as "No layers were detected...". **The worker should read
`result.json`, not parse stdout.**

| Case (`run.sh errors`) | Exit | `return_code` | `error_string` (abridged) |
|---|---|---|---|
| OK | 0 | 0 | Success. |
| Object bigger than the bed (400 mm cube) | 206 | -50 | One of the plate is empty or has no object fully inside it… |
| Object taller than `printable_height` | 206 | -50 | (same) |
| Broken / open mesh (cube missing 2 faces) | 156 | -100 | Failed slicing the model… (stdout: "No layers were detected. You might want to repair your STL…") |
| Model file missing | 253 | -3 | The input files to the slicer are not found. |
| Invalid JSON profile | 251 | -5 | The input preset file is invalid and can not be parsed. |
| Process not compatible with machine | 239 | -17 | The selected printer is not compatible with the process preset in the 3mf. |
| Container memory limit exceeded | 137 | (no result.json) | killed by the kernel |

- The messages mention "3mf" and "before uploading" even for STL input. This is Bambu cloud wording,
  so the API should map codes to its own messages.
- All codes are defined in `src/libslic3r/Utils.hpp` (`CLI_*`, -1 … -102), with their messages in
  `cli_errors` in `src/OrcaSlicer.cpp`. Notable unexercised ones: -24 unsupported 3MF version,
  -52 objects partly outside the bed, -58 slicing time limit, -59 triangle limit,
  -101/-102 G-code path conflicts.

## Profiles, inheritance and the compatibility check (for HS-03)

The bundled presets are partial. They form `inherits` chains, e.g.
`MyKlipper 0.4 nozzle → fdm_klipper_common → fdm_machine_common`, and for filaments
`Generic PLA @System → fdm_filament_pla → fdm_filament_common` (in `OrcaFilamentLibrary`).
The CLI **does not resolve `inherits`** for files passed with `--load-settings`/`--load-filaments`:
only the keys in the file are used.

`tools/flatten_profile.py` resolves the chain:

- walks it by preset `name`, in the same vendor first, then `OrcaFilamentLibrary`;
- merges parent-first, so child keys win;
- drops `inherits`, `instantiation`, `setting_id` and `base_id`;
- writes one self-contained JSON.

The fixtures are generated from Orca's bundled `resources/profiles/Custom` ("Generic Klipper Printer"):

- machine: `MyKlipper 0.4 nozzle`, plus `thumbnails`
- process: `0.20mm Standard @MyKlipper`
- filament: `Generic PLA @System`

How the CLI's compatibility check works (`OrcaSlicer.cpp`, near "process not compatible with printer"):

- The machine's "system name" is its `name` if `"from": "system"`, or its `inherits` value if
  `"from": "User"`.
- The process's `compatible_printers` must contain that system name. An empty list is **not** a
  wildcard, and `compatible_printers_condition` is not evaluated.
- `from` must be `system`, `User` or `user`; anything else is rejected with `-5`.

That leaves two shapes for flattened profiles that the CLI accepts:

1. `"from": "system"`, no `inherits`, and the process lists the machine's `name`. This is what the
   fixtures do.
2. Desktop-style user presets: `"from": "User"`, any `name` (e.g. "My Klipper (tuned)"), and
   `"inherits": "<system parent name>"` kept **only as a label**, with every key flattened in. This
   works (`run.sh errors` → `user_label`), and the G-code then shows
   `printer_settings_id = My Klipper (tuned)`.

Recommendation for HS-03: flatten on import, and explicitly set the process's `compatible_printers` to
the machine's system name. User process presets exported from the desktop often have an empty list or
only a condition, and those would fail with `-17`.

## 3MF notes for HS-02

No real Bambu/Printables 3MF was sliced in this spike (no third-party models). From the source:

- **Bambu 3MFs vs others.** The CLI treats a 3MF from Bambu Studio/Orca (it has
  `Metadata/project_settings.config`) differently from other 3MFs.
  - It must be the first file, or the CLI fails with `-4`.
  - It is not re-arranged by default, so the plate layout should be preserved.
  - Its printer/process are compared with the loaded ones. When the printer is switched, the CLI
    consults `upward_compatible_machine` from `resources/profiles/BBL/machine_full/<name>.json`, which
    is missing in the AppImage, so that lookup is skipped with a warning. Without a process loaded,
    `-16`/`-17` are possible. **HS-02 must test "Bambu 3MF + our Klipper machine/process/filament".**
- **Priority** (from `--help`): CLI values > `--load-settings`/`--load-filaments` > settings in the 3MF.
  Loading all three of our profiles should therefore replace the 3MF's settings. HS-02 should check
  that per-object modifiers and plate assignment survive.
- **Newer files.** `--allow-newer-file 1` may be needed for 3MFs from newer Bambu Studio releases
  (otherwise `-24`).
- **Thumbnails.** Bambu/Printables 3MFs usually already contain `Metadata/plate_N.png`. That is a cheap
  thumbnail source for the G-code, with no rendering needed.
- **`--export-3mf`** writes a project with `Metadata/plate_1.gcode` + `slice_info.config`. This could be
  useful for F12 re-print / "Recent slices".

## Recommendations for the `slicer/` worker image (HS-08 / HS-18)

1. **Base:** `ubuntu:24.04` plus the AppImage's runtime libraries, as in this Dockerfile. Don't use
   Alpine or distroless: the binary needs glibc and links GTK/WebKit. Pin both the version **and** the
   SHA-256 (the release API's `digest`).
2. **Extraction:** use `unsquashfs` in a `--platform=$BUILDPLATFORM` stage, as here, so the amd64
   production image builds on an arm64 Mac and vice versa. Copy only `/opt/orca` into the runtime stage.
3. **Slimming:** drop `resources/{hms,web,images,handy_models,i18n,calib,fonts}` and every vendor
   profile except `BBL`, which is needed for Bambu 3MFs. That saves about 250 MB and leaves STL output
   identical. Keep a "slice the reference cube" smoke test in the image build, so Orca upgrades that
   break something are caught (UF7).
4. **No Xvfb** while on 2.4.2. Make thumbnails in the worker:
   - use the 3MF's embedded `plate_N.png` when there is one;
   - otherwise render the arranged mesh (numpy rasterizer or offscreen GL; the pure-Python one here is
     spike-grade);
   - embed the sizes from the printer profile's `thumbnails` value, defaulting to
     `48x48/PNG,300x300/PNG`.
   On Orca ≥ 2.5.0, `xvfb-run ... --export-3mf` can render plate PNGs, but it adds about 250 MB and the
   G-code still needs the injection step.
5. **Run contract:**
   - one process per job, each with its own `--outputdir`;
   - capture `--logfile` with `--debug 3` for "View log";
   - parse `result.json` for status and map `return_code` to friendly messages;
   - enforce the 10-minute timeout in the worker, since `--mstpp` did not;
   - run with `--network none` (works) as a non-root user;
   - give the container **≥ 1 GB RAM**, and treat exit 137 as OOM ("model too complex").
6. **Progress:** try `--pipe` for F6 live progress (not tested here).
7. **Architecture:** production is amd64, and the same Dockerfile builds it with
   `--platform linux/amd64`. Emulated amd64 on the Mac works, is about 1.5× slower and gives the same
   output, so developing on arm64 is fine.
8. **Version:** the owner's desktop is 2.4.2, but 2.5.x is out (2.5.3). Upgrade desktop and worker
   together, and re-flatten profiles after each upgrade, since keys can change between versions (R4).
   Moving to 2.5.x would also fix the 3MF thumbnail rendering.

## Reproduce

```sh
spikes/orca-cli/run.sh                        # build + slice cube + embed thumbnails + grep checks
spikes/orca-cli/run.sh errors                 # the exit-code table above
spikes/orca-cli/run.sh bench                  # the timing table (generates spheres into out/)
PLATFORM=linux/amd64 spikes/orca-cli/run.sh   # production arch, under emulation on arm64
ORCA_VERSION=2.5.3 spikes/orca-cli/run.sh     # another version (checksum check skipped)
```

To regenerate the fixtures from Orca's bundled resources, run this from `spikes/orca-cli/`:

```sh
cid=$(docker create headlessslicer/orca-cli-spike:2.4.2) && mkdir -p /tmp/orca-profiles
for d in Custom OrcaFilamentLibrary; do docker cp "$cid:/opt/orca/resources/profiles/$d" /tmp/orca-profiles/; done
docker rm "$cid"
python3 tools/flatten_profile.py /tmp/orca-profiles Custom machine  "MyKlipper 0.4 nozzle" fixtures/machine.json 'thumbnails=48x48/PNG,300x300/PNG'
python3 tools/flatten_profile.py /tmp/orca-profiles Custom process  "0.20mm Standard @MyKlipper" fixtures/process.json
python3 tools/flatten_profile.py /tmp/orca-profiles Custom filament "Generic PLA @System" fixtures/filament.json
python3 tools/make_stl.py cube fixtures/cube_20mm.stl 20
```
