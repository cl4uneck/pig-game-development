#!/usr/bin/env bash
# Read back each exported action, including half frames and the source weights.
set -eu
src=assets/source/pig
case "${1:-release}" in
    release) stage=piglet; input=$src ;;
    piglet|adult) stage=$1; input=$src/.evidence/$stage ;;
    *) echo "Use release, piglet or adult" >&2; exit 2 ;;
esac
out=$src/.evidence/${1:-release}
mkdir -p "$out"
validator=${VALIDATOR:-tools/node_modules/gltf-validator}
blender --background --factory-startup "$input/pig.blend" --python-exit-code 1 --python "$src/inspect_rig.py"
node tools/assets/checks/gltf_validate.js "$input/pig.glb" "$(cd "$validator" && pwd)"
python3 tools/assets/checks/glb_lint.py "$input/pig.glb" --class "pig.$stage" \
    --budgets tools/assets/data/budgets.json --palette tools/assets/data/palettes/stage1-d1.json \
    --require-morphs thin,fat --out "$out/pig.lint.json"
for ext in glb fbx blend; do
    blender --background --factory-startup --python-exit-code 1 --python tools/anim/anim_check.py -- \
        --asset "$input/pig.$ext" --rig "$input/rig.json" --clips "$src/clips.json" \
        --thresholds tools/anim/anim-thresholds.json --build-report "$input/pig.build-report.json" \
        --require-morphs thin,fat --out "$out/pig.check.$ext.json"
done
