#!/usr/bin/env bash
# Slice models with flattened profiles in the HS-01 Orca CLI image (or the Mac app's CLI).
#
#   slice.sh PROFILE_DIR OUT_DIR MODEL.stl [MODEL.stl ...] [-- extra orca args]
#
# PROFILE_DIR holds machine.json, process.json and filament_1.json [filament_2.json ...]
# as written by `resolve.py --out`. FILAMENT_SLOTS=N repeats filament_1.json N times
# (to match a desktop project that had N slots). ENGINE=mac uses
# /Applications/OrcaSlicer.app instead of Docker, with a throwaway --datadir so the
# desktop's own settings are never touched.
#
# Env: IMAGE (default headlessslicer/orca-cli-spike:2.4.2), CPUS (default 4), ENGINE (docker|mac),
#      ARRANGE (default 1; 0 keeps the STL coordinates).
set -euo pipefail

IMAGE="${IMAGE:-headlessslicer/orca-cli-spike:2.4.2}"
CPUS="${CPUS:-4}"
ENGINE="${ENGINE:-docker}"
ARRANGE="${ARRANGE:-1}"
MAC_ORCA="/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer"

[ $# -ge 3 ] || { sed -n '2,13p' "$0"; exit 2; }
prof="$(cd "$1" && pwd)"; out="$2"; shift 2
models=(); extra=()
while [ $# -gt 0 ]; do
  if [ "$1" = "--" ]; then shift; extra=("$@"); break; fi
  models+=("$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"); shift
done
rm -rf "$out"; mkdir -p "$out"; chmod 777 "$out"; out="$(cd "$out" && pwd)"

fils=()
if [ -n "${FILAMENT_SLOTS:-}" ]; then
  for _ in $(seq "$FILAMENT_SLOTS"); do fils+=("filament_1.json"); done
else
  for f in "$prof"/filament_*.json; do fils+=("$(basename "$f")"); done
fi

t0=$(python3 -c 'import time; print(time.time())')
rc=0
if [ "$ENGINE" = mac ]; then
  datadir="$out/.datadir"; mkdir -p "$datadir"
  fl=""; for f in "${fils[@]}"; do fl="${fl:+$fl;}$prof/$f"; done
  "$MAC_ORCA" --datadir "$datadir" --slice 0 --arrange "$ARRANGE" \
    --load-settings "$prof/machine.json;$prof/process.json" --load-filaments "$fl" \
    --outputdir "$out" --logfile "$out/orca.log" --debug 3 \
    ${extra[@]+"${extra[@]}"} "${models[@]}" >"$out/stdout.txt" 2>&1 || rc=$?
else
  mounts=(-v "$prof:/prof:ro" -v "$out:/out")
  cmodels=(); i=0
  for m in "${models[@]}"; do mounts+=(-v "$m:/models/$i-$(basename "$m"):ro"); cmodels+=("/models/$i-$(basename "$m")"); i=$((i+1)); done
  fl=""; for f in "${fils[@]}"; do fl="${fl:+$fl;}/prof/$f"; done
  docker run --rm --network none --cpus "$CPUS" "${mounts[@]}" "$IMAGE" \
    --slice 0 --arrange "$ARRANGE" \
    --load-settings "/prof/machine.json;/prof/process.json" --load-filaments "$fl" \
    --outputdir /out --logfile /out/orca.log --debug 3 \
    ${extra[@]+"${extra[@]}"} "${cmodels[@]}" >"$out/stdout.txt" 2>&1 || rc=$?
fi
t1=$(python3 -c 'import time; print(time.time())')
res=""
[ -f "$out/result.json" ] && res=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["return_code"], d["error_string"])' "$out/result.json")
printf '%s: exit=%s wall=%.2fs result=%s\n' "$(basename "$out")" "$rc" "$(python3 -c "print($t1-$t0)")" "$res"
[ "$rc" = 0 ]
