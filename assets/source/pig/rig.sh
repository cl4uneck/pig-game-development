#!/usr/bin/env bash
# Build the same skeleton at either end of the Landrace preset range.
set -eu
src=assets/source/pig
stage=${1:-piglet}
case "$stage" in piglet|adult) ;; *) echo "Use piglet or adult" >&2; exit 2 ;; esac
out=$src/.evidence/$stage
clips=$src/clips.json
bash "$src/body.sh" "$out" "$stage"
body=$out/body.glb
if [ "$stage" = piglet ]; then
    body=assets/source/d1/pig_landrace_piglet.glb
fi
python3 tools/anim/fit_rig.py --template tools/anim/rig.pig.json --landmarks "$out/landmarks.json" --out "$out/rig.json"
blender --background --factory-startup --python-exit-code 1 --python tools/anim/build_anim.py -- \
    --body-glb "$body" --rig "$out/rig.json" --clips "$clips" --out-dir "$out" --name pig
blender --background --factory-startup "$out/pig.blend" --python-exit-code 1 --python "$src/inspect_rig.py"
