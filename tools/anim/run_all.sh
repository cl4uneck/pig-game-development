#!/usr/bin/env bash
# Animation end-to-end run: [gen_pig body -> fit_rig] -> build -> glTF validate -> [glb_lint] -> anim_check (GLB, FBX,
# .blend) -> render (TOON sheet + reel) -> rebuild (same GLB bytes) -> seeded defects -> planted crashes.
#
# Usage: run_all.sh <out_dir> <path to node_modules/gltf-validator> [rig.json clips.json name]
#   Game repo (ADR-007): bash tools/anim/run_all.sh .evidence/<task>/anim/pig tools/node_modules/gltf-validator
# Helpers are found next to this script in both layouts (tools/anim + tools/assets, or blender/anim + blender + checks).
#
# One body pipeline: with BODY_BREED=<breed.json> [BODY_STAGE=adult BODY_KG=60 BODY_CONDITION=0.5] the body is the
# styled gen_pig mesh (BODY_KG defaults to 60 for adult, the breed piglet weight for piglet): gen_pig -> fit_rig (template = the rig arg) -> build --body-glb, then glb_lint (stage palette,
# thin/fat morphs) and anim_check --require-morphs thin,fat on the GLB, the FBX and the .blend.
# Env: SKIP_DEFECTS=1 skips the seeded defects and planted crashes (the gate uses it); KEEP_BLEND=1 keeps <name>.blend.
#
# Fail-closed (toolkit-fix 2026-12-09): every step deletes its expected outputs first and must leave them behind;
# a missing output turns the step red whatever the exit code is. expect=crash steps run with PG_TEST_RAISE=<step>
# and pass only if the exit code is non-zero AND no output is left. Every step logs to <out>/logs/<step>.log;
# <out>/run-summary.tsv lists step, expect, exit, seconds, verdict. Exit 1 if any verdict is not ok.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$1"; VALIDATOR="$(cd "$2" && pwd)" || { echo "no validator dir $2"; exit 2; }  # node require needs an absolute path
RIG="${3:-$HERE/rig.pig.json}"; CLIPS="${4:-$HERE/clips.pig.json}"; NAME="${5:-pig}"
TH="$HERE/anim-thresholds.json"
if [ -f "$HERE/../gen_pig.py" ]; then ASSETS="$(cd "$HERE/.." && pwd)"; else ASSETS="$(cd "$HERE/../assets" && pwd)"; fi
if [ -f "$ASSETS/checks/glb_lint.py" ]; then CHECKS="$ASSETS/checks"; else CHECKS="$(cd "$ASSETS/../checks" && pwd)"; fi
mkdir -p "$OUT/logs"
SUMMARY="$OUT/run-summary.tsv"
printf "step\texpect\texit\tseconds\tverdict\n" > "$SUMMARY"
BAD=0

run() {  # run <step> <expect: 0|nonzero|crash> "<outputs, | separated, or ->" <cmd...>
  local step="$1" expect="$2" outs="$3"; shift 3
  [ "$outs" = "-" ] && outs=""
  local f old_ifs="$IFS"
  if [ -n "$outs" ]; then
    IFS='|'; set -f
    for f in $outs; do rm -f "$f"; done
    set +f; IFS="$old_ifs"
  fi
  local t0; t0=$(python3 -c 'import time;print(time.time())')
  if [ "$expect" = crash ]; then
    PG_TEST_RAISE="${step#raise_}" "$@" > "$OUT/logs/$step.log" 2>&1
  else
    "$@" > "$OUT/logs/$step.log" 2>&1
  fi
  local rc=$?
  local dt; dt=$(python3 -c "import time;print(round(time.time()-$t0,2))")
  local missing=0 left=0
  if [ -n "$outs" ]; then
    IFS='|'; set -f
    for f in $outs; do if [ -s "$f" ]; then left=1; else missing=1; fi; done
    set +f; IFS="$old_ifs"
  fi
  local verdict=ok
  case "$expect" in
    0)       if [ $rc -ne 0 ]; then verdict=FAILED; elif [ $missing = 1 ]; then verdict=MISSING_OUTPUT; fi ;;
    nonzero) if [ $rc -eq 0 ]; then verdict=NOT_CAUGHT; elif [ $rc -eq 2 ]; then verdict=TOOL_ERROR; fi ;;
    crash)   if [ $rc -eq 0 ]; then verdict=CRASH_EXIT_0; elif [ $left = 1 ]; then verdict=OUTPUT_LEFT; fi ;;
  esac
  [ "$verdict" = ok ] || BAD=1
  printf "%s\t%s\t%s\t%s\t%s\n" "$step" "$expect" "$rc" "$dt" "$verdict" >> "$SUMMARY"
  echo "$step expect=$expect exit=$rc ${dt}s $verdict"
}

B="blender --background --factory-startup --python-exit-code 1 --python"
BODY_ARGS=(); MORPHS=()
if [ -n "${BODY_BREED:-}" ]; then
  mkdir -p "$OUT/body"
  STAGE="${BODY_STAGE:-adult}"
  CLS="${BODY_CLASS:-pig.$STAGE}"
  KG="${BODY_KG:-}"; [ -z "$KG" ] && [ "$STAGE" = adult ] && KG=60   # 60 kg grower: the size the clips were tuned on
  KG_ARGS=(); [ -n "$KG" ] && KG_ARGS=(--weight-kg "$KG")
  run gen_body 0 "$OUT/body/$NAME.body.glb|$OUT/body/$NAME.landmarks.json" \
      $B "$ASSETS/gen_pig.py" -- --breed "$BODY_BREED" --stage "$STAGE" ${KG_ARGS[@]+"${KG_ARGS[@]}"} \
      --condition "${BODY_CONDITION:-0.5}" --palette "$ASSETS/data/palettes/stage1.json" \
      --out "$OUT/body/$NAME.body.glb" --landmarks-out "$OUT/body/$NAME.landmarks.json"
  run fit_rig 0 "$OUT/body/$NAME.rig.fitted.json" \
      python3 "$HERE/fit_rig.py" --template "$RIG" --landmarks "$OUT/body/$NAME.landmarks.json" --out "$OUT/body/$NAME.rig.fitted.json"
  RIG="$OUT/body/$NAME.rig.fitted.json"
  BODY_ARGS=(--body-glb "$OUT/body/$NAME.body.glb")
  MORPHS=(--require-morphs thin,fat)
fi
BR="$OUT/$NAME.build-report.json"
CK=(--rig "$RIG" --clips "$CLIPS" --thresholds "$TH")

run build 0 "$OUT/$NAME.glb|$OUT/$NAME.fbx|$OUT/$NAME.blend|$BR" \
    $B "$HERE/build_anim.py" -- --rig "$RIG" --clips "$CLIPS" --out-dir "$OUT" --name "$NAME" ${BODY_ARGS[@]+"${BODY_ARGS[@]}"}
run gltf_validate 0 - node "$CHECKS/gltf_validate.js" "$OUT/$NAME.glb" "$VALIDATOR"
if [ ${#BODY_ARGS[@]} -gt 0 ]; then
  run lint_glb 0 "$OUT/$NAME.lint.json" python3 "$CHECKS/glb_lint.py" "$OUT/$NAME.glb" --class "$CLS" --budgets "$ASSETS/data/budgets.json" \
      --palette "$ASSETS/data/palettes/stage1.json" --require-morphs thin,fat --out "$OUT/$NAME.lint.json"
fi
run check_glb 0 "$OUT/$NAME.check.glb.json" $B "$HERE/anim_check.py" -- --asset "$OUT/$NAME.glb" "${CK[@]}" --build-report "$BR" ${MORPHS[@]+"${MORPHS[@]}"} --out "$OUT/$NAME.check.glb.json"
run check_fbx 0 "$OUT/$NAME.check.fbx.json" $B "$HERE/anim_check.py" -- --asset "$OUT/$NAME.fbx" "${CK[@]}" --build-report "$BR" ${MORPHS[@]+"${MORPHS[@]}"} --out "$OUT/$NAME.check.fbx.json"
run check_blend 0 "$OUT/$NAME.check.blend.json" $B "$HERE/anim_check.py" -- --asset "$OUT/$NAME.blend" "${CK[@]}" ${MORPHS[@]+"${MORPHS[@]}"} --out "$OUT/$NAME.check.blend.json"
run render 0 "$OUT/render/sheet.png|$OUT/render/reel.mp4" $B "$HERE/render_anim.py" -- --asset "$OUT/$NAME.glb" --clips "$CLIPS" --out-dir "$OUT/render"

# reproducibility: a second build must give a byte-identical GLB (FBX is only recorded: it embeds a timestamp)
run rebuild 0 "$OUT/rebuild/$NAME.glb" $B "$HERE/build_anim.py" -- --rig "$RIG" --clips "$CLIPS" --out-dir "$OUT/rebuild" --name "$NAME" ${BODY_ARGS[@]+"${BODY_ARGS[@]}"}
run rebuild_same_glb 0 - python3 -c "import hashlib,sys
h=lambda p: hashlib.sha256(open(p,'rb').read()).hexdigest()
a,b=h(sys.argv[1]),h(sys.argv[2])
f1,f2=h(sys.argv[3]),h(sys.argv[4])
print('glb',a,b,'same' if a==b else 'DIFFERENT'); print('fbx',f1,f2,'same' if f1==f2 else 'different')
sys.exit(0 if a==b else 1)" "$OUT/$NAME.glb" "$OUT/rebuild/$NAME.glb" "$OUT/$NAME.fbx" "$OUT/rebuild/$NAME.fbx"
rm -rf "$OUT/rebuild"

if [ "${SKIP_DEFECTS:-0}" != 1 ]; then
  for d in slide loop penetration unweighted bones cross; do
    D="$OUT/defects/$d"; mkdir -p "$D"
    run "defect_${d}_build" 0 "$D/$NAME.glb|$D/$NAME.build-report.json" \
        $B "$HERE/build_anim.py" -- --rig "$RIG" --clips "$CLIPS" --out-dir "$D" --name "$NAME" --defect "$d" --no-fbx ${BODY_ARGS[@]+"${BODY_ARGS[@]}"}
    if [ "$d" = unweighted ]; then
      # the glTF exporter hides unweighted verts: the .blend shows them, and so does the build report on the GLB
      run "defect_${d}_check" nonzero - $B "$HERE/anim_check.py" -- --asset "$D/$NAME.blend" "${CK[@]}" --out "$D/$NAME.check.json"
      run "defect_${d}_check_glb_report" nonzero - $B "$HERE/anim_check.py" -- --asset "$D/$NAME.glb" "${CK[@]}" --build-report "$D/$NAME.build-report.json" --out "$D/$NAME.check.glb.json"
    else
      run "defect_${d}_check" nonzero - $B "$HERE/anim_check.py" -- --asset "$D/$NAME.glb" "${CK[@]}" --build-report "$D/$NAME.build-report.json" --out "$D/$NAME.check.json"
    fi
    rm -f "$D/$NAME.blend" "$D/$NAME.blend1" "$D/$NAME.glb"  # keep only the build and check reports
  done
  # a GLB checked without its build report is not trusted: the check must go red
  D="$OUT/defects/noreport"; mkdir -p "$D"
  run defect_noreport_check nonzero - $B "$HERE/anim_check.py" -- --asset "$OUT/$NAME.glb" "${CK[@]}" --build-report "$D/missing.build-report.json" --out "$D/$NAME.check.json"
  if [ ${#BODY_ARGS[@]} -gt 0 ]; then
    D="$OUT/defects/nomorph"; mkdir -p "$D"
    run defect_nomorph_build 0 "$D/$NAME.glb|$D/$NAME.fbx" \
        $B "$HERE/build_anim.py" -- --rig "$RIG" --clips "$CLIPS" --out-dir "$D" --name "$NAME" --defect nomorph ${BODY_ARGS[@]+"${BODY_ARGS[@]}"}
    run defect_nomorph_lint nonzero - python3 "$CHECKS/glb_lint.py" "$D/$NAME.glb" --class "$CLS" --budgets "$ASSETS/data/budgets.json" \
        --palette "$ASSETS/data/palettes/stage1.json" --require-morphs thin,fat --out "$D/$NAME.lint.json"
    run defect_nomorph_check_glb nonzero - $B "$HERE/anim_check.py" -- --asset "$D/$NAME.glb" "${CK[@]}" --build-report "$D/$NAME.build-report.json" ${MORPHS[@]+"${MORPHS[@]}"} --out "$D/$NAME.check.glb.json"
    run defect_nomorph_check_fbx nonzero - $B "$HERE/anim_check.py" -- --asset "$D/$NAME.fbx" "${CK[@]}" --build-report "$D/$NAME.build-report.json" ${MORPHS[@]+"${MORPHS[@]}"} --out "$D/$NAME.check.fbx.json"
    rm -f "$D/$NAME.blend" "$D/$NAME.blend1" "$D/$NAME.glb" "$D/$NAME.fbx"
  fi
  # planted crashes: a Python exception in a Blender step must turn it red (non-zero exit AND no output)
  R="$OUT/raise"; mkdir -p "$R"
  run raise_build_anim crash "$R/$NAME.glb" $B "$HERE/build_anim.py" -- --rig "$RIG" --clips "$CLIPS" --out-dir "$R" --name "$NAME" --no-fbx ${BODY_ARGS[@]+"${BODY_ARGS[@]}"}
  run raise_render_anim crash "$R/render/sheet.png" $B "$HERE/render_anim.py" -- --asset "$OUT/$NAME.glb" --clips "$CLIPS" --out-dir "$R/render" --no-reel --frames 2
  run raise_anim_check crash "$R/$NAME.check.json" $B "$HERE/anim_check.py" -- --asset "$OUT/$NAME.glb" "${CK[@]}" --build-report "$BR" --out "$R/$NAME.check.json"
  rm -rf "$R"
fi
rm -rf "$OUT/render/_frames"
rm -f "$OUT/$NAME.blend1"
[ "${KEEP_BLEND:-0}" = 1 ] || rm -f "$OUT/$NAME.blend"
echo "summary: $SUMMARY"
exit $BAD
