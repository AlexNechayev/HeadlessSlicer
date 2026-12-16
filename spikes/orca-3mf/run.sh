#!/usr/bin/env bash
# HS-02 spike: slice project 3MFs with our flattened Klipper profiles (from ../orca-cli).
#
#   ./run.sh                 generated fixtures: raw CLI vs prepared, positions, settings leak
#   OWNER_DIR=~/dl ./run.sh  also every *.3mf in OWNER_DIR (read-only, outputs in out/, never commit)
#
# Needs the HS-01 image (build it with ../orca-cli/run.sh). Env: IMAGE, CPUS.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PROFILES="$HERE/../orca-cli/fixtures"
IMAGE="${IMAGE:-headlessslicer/orca-cli-spike:2.4.2}"
OUT="$HERE/out"
PY="python3 -I"
rm -rf "$OUT"; mkdir -p "$OUT/prep" "$OUT/runs"

$PY "$HERE/tools/make_3mf.py" "$HERE/fixtures" >/dev/null

# slice NAME DIR_WITH_MODEL MODEL_FILE [orca args...]
slice() {
  local name="$1" dir="$2" file="$3"; shift 3
  local d="$OUT/runs/$name"; mkdir -p "$d"; chmod 777 "$d"
  docker run --rm --network none --cpus "${CPUS:-4}" \
    -v "$PROFILES:/profiles:ro" -v "$dir:/in:ro" -v "$d:/out" "$IMAGE" \
    --load-settings "/profiles/machine.json;/profiles/process.json" \
    --load-filaments "${FILAMENTS:-/profiles/filament.json}" \
    --allow-newer-file --outputdir /out --logfile /out/orca.log --debug 3 \
    "$@" "/in/$file" >"$d/stdout.txt" 2>&1 || true
  printf '  %-28s %s\n' "$name" "$($PY -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["return_code"], d["error_string"][:60])' "$d/result.json" 2>/dev/null || echo 'no result.json')"
}

# leak KEY... : print the value of each key in a G-code config block
leak() { local g="$1"; shift; for k in "$@"; do grep -m1 "^; $k = " "$g" || true; done | tr '\n' ' '; echo; }

positions() { # positions 3MF PLATE GCODE
  [ -f "$3" ] && $PY "$HERE/tools/check_positions.py" "$1" "$2" "$3" | tail -1 | sed "s/^ */    plate $2: /"
}

echo "==> fixtures, raw CLI (embedded settings left in place)"
F="$HERE/fixtures"
slice raw_multiplate_all   "$F" bambu_multiplate.3mf  --slice 0
slice raw_multiplate_p2    "$F" bambu_multiplate.3mf  --slice 2
slice raw_orca_same_bed    "$F" orca_multiplate.3mf   --slice 0
slice raw_orca_small_bed   "$F" orca_small_bed.3mf    --slice 0
slice raw_multicolour_1fil "$F" bambu_multicolour.3mf --slice 1
FILAMENTS="/profiles/filament.json;/profiles/filament.json" \
slice raw_multicolour_2fil "$F" bambu_multicolour.3mf --slice 1
slice raw_wide             "$F" bambu_wide_layout.3mf --slice 1
slice raw_wide_arrange     "$F" bambu_wide_layout.3mf --slice 1 --arrange 1
echo "    leak check (ours: layer_height 0.2, wall_loops 3, 15%; 3MF canaries: classic / 15% / external / 1):"
echo -n "    "; leak "$OUT/runs/raw_multiplate_all/plate_2.gcode" layer_height wall_loops sparse_infill_density wall_generator seam_gap fuzzy_skin only_one_wall_top curr_bed_type
echo "    tool changes, multicolour with 2 filament slots: $(grep -cE '^T[0-9]' "$OUT/runs/raw_multicolour_2fil/plate_1.gcode" || true)"
echo "    positions:"
positions "$F/bambu_multiplate.3mf" 1 "$OUT/runs/raw_multiplate_all/plate_1.gcode"
positions "$F/bambu_multiplate.3mf" 2 "$OUT/runs/raw_multiplate_p2/plate_2.gcode"
positions "$F/orca_multiplate.3mf"  1 "$OUT/runs/raw_orca_same_bed/plate_1.gcode"
positions "$F/orca_small_bed.3mf"   1 "$OUT/runs/raw_orca_small_bed/plate_1.gcode"
positions "$F/bambu_multicolour.3mf" 1 "$OUT/runs/raw_multicolour_2fil/plate_1.gcode"

echo "==> fixtures, prepared with tools/prepare_3mf.py"
for f in bambu_multiplate orca_multiplate orca_small_bed bambu_multicolour bambu_wide_layout; do
  $PY "$HERE/tools/prepare_3mf.py" "$F/$f.3mf" "$OUT/prep/$f.3mf"
done
P="$OUT/prep"
slice prep_multiplate_all  "$P" bambu_multiplate.3mf  --slice 0
slice prep_multicolour     "$P" bambu_multicolour.3mf --slice 1
slice prep_wide            "$P" bambu_wide_layout.3mf --slice 1
echo -n "    leak check: "; leak "$OUT/runs/prep_multiplate_all/plate_2.gcode" layer_height wall_loops sparse_infill_density wall_generator seam_gap fuzzy_skin only_one_wall_top curr_bed_type
echo "    tool changes, prepared multicolour: $(grep -cE '^T[0-9]' "$OUT/runs/prep_multicolour/plate_1.gcode" || true)"
echo "    positions:"
for p in 1 2 3; do positions "$P/bambu_multiplate.3mf" $p "$OUT/runs/prep_multiplate_all/plate_$p.gcode"; done
positions "$P/bambu_multicolour.3mf" 1 "$OUT/runs/prep_multicolour/plate_1.gcode"

echo "==> plate list for the picker (tools/inspect_3mf.py)"
$PY "$HERE/tools/inspect_3mf.py" "$F/bambu_multiplate.3mf" --brief

if [ -n "${OWNER_DIR:-}" ]; then
  echo "==> owner's 3MFs in $OWNER_DIR (outputs stay in out/, which is git-ignored)"
  mkdir -p "$OUT/owner"
  for src in "$OWNER_DIR"/*.3mf; do
    b="$(basename "$src" .3mf)"; n="$(echo "$b" | tr -c 'A-Za-z0-9\n' '_')"
    cp "$src" "$OUT/owner/$n.3mf"
    slice "raw_$n"  "$OUT/owner" "$n.3mf" --slice 0
    $PY "$HERE/tools/prepare_3mf.py" "$OUT/owner/$n.3mf" "$OUT/prep/$n.3mf"
    slice "prep_$n" "$OUT/prep" "$n.3mf" --slice 0
    for g in "$OUT/runs/prep_$n"/plate_*.gcode; do
      [ -f "$g" ] || continue
      p="${g##*plate_}"; p="${p%.gcode}"
      positions "$OUT/prep/$n.3mf" "$p" "$g"
    done
  done
fi
