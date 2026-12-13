#!/usr/bin/env bash
# From the repository root, reproduce D1 and capture landmarks for the rig.
set -eu
out=${1:-assets/source/pig/.evidence/piglet}
stage=${2:-piglet}
palette=tools/assets/data/palettes/stage1-d1.json
mkdir -p "$out"
blender --background --factory-startup --python-exit-code 1 --python tools/assets/gen_pig.py -- \
    --breed tools/assets/data/breeds/landrace.json --stage "$stage" --condition 0.5 --loft-sides 10 \
    --palette "$palette" --out "$out/body.glb" --landmarks-out "$out/landmarks.json"
python3 tools/assets/checks/glb_lint.py "$out/body.glb" --class "pig.$stage" \
    --budgets tools/assets/data/budgets.json --palette "$palette" --require-morphs thin,fat --out "$out/body.lint.json"
if [ "$stage" = piglet ]; then
    # Blender may reorder triangles. Compare geometry, then skin the exact D1 file.
    python3 - "$out/body.lint.json" <<'PYTHON'
import json
import sys

with open("assets/source/d1/validation.json") as f:
    records = json.load(f)
with open(sys.argv[1]) as f:
    mesh = json.load(f)
expected = next(row["lint"]["geo_hash"] for row in records if row["id"] == "pig_landrace_piglet")
if mesh["geo_hash"] != expected:
    sys.exit("D1 geometry changed")
PYTHON
fi
