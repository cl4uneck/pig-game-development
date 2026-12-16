#!/usr/bin/env bash
# Build the same skeleton at either end of the Landrace preset range.
set -euo pipefail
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
# Blender stores the home directory in BLEND and the native file path in FBX.
# Resolve the executable first because some launchers locate Blender via HOME.
blender_bin=$(blender --background --factory-startup --python-exit-code 1 \
    --python-expr 'import bpy; print("BLENDER_BIN=" + bpy.app.binary_path)' | sed -n 's/^BLENDER_BIN=//p')
build=$(mktemp -d /tmp/pig-d2.XXXXXX)
trap 'rm -rf "$build"' EXIT
root=$PWD
(
    cd "$build"
    export HOME="$build" TMPDIR=/tmp
    "$blender_bin" --background --factory-startup --python-exit-code 1 --python "$root/tools/anim/build_anim.py" -- \
        --body-glb "$root/$body" --rig "$root/$out/rig.json" --clips "$root/$clips" --out-dir "$build" --name pig
)
blender --background --factory-startup "$build/pig.blend" --python-exit-code 1 --python "$src/inspect_rig.py"
cp "$build"/pig.{blend,fbx,glb,build-report.json} "$out/"
