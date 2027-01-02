#!/usr/bin/env python3
"""anim_gate.py - the animation DoD check: rebuild every clip set from its spec, then check it (toolkit-fix 2026-12-09).

  Game repo (ADR-007), from the repo root:
  python3 tools/anim/anim_gate.py --content content/anim --out .evidence/<task>/anim \
      --validator tools/node_modules/gltf-validator --reel-out .evidence/<task>/anim_reel.mp4 \
      --repo . --report .evidence/<task>/anim/anim_gate.json

A clip set is a folder content/anim/<set>/ with rig.json (rig.v1) and clips.json (clips.v1), plus an optional
body.json {"breed": "<path from the repo root to a gen_pig breed JSON>", "stage": "adult", "weight_kg": 60}.
With body.json the body is the styled gen_pig mesh (one body pipeline, thin/fat morphs kept); without it
build_anim.py builds its own body from rig.json mesh.parts (humans, greybox).

Per set it runs run_all.sh next to this script with SKIP_DEFECTS=1 and KEEP_BLEND=1, so it never checks a
stale prebuilt file and it sees what only the .blend shows:
  build -> glTF-Validator -> [glb_lint palette + thin/fat morphs] -> anim_check on .glb and .fbx (with the
  weight stats from build-report.json and, for gen_pig bodies, thin/fat read back from the file) AND on the
  .blend (unweighted vertices are visible only there) -> TOON sheet + reel.mp4 -> rebuild, same GLB bytes.
Every step must leave its outputs (run_all.sh deletes them first), so a stale file never passes.
The reel of the first set is copied to --reel-out (the DoD attachment anim_reel.mp4); other sets' reels go
next to it as anim_reel.<set>.mp4. Exit 0 all sets green, 1 a set failed, 2 usage error or no sets.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _reel_for_set(reel_out, name):
    root, ext = os.path.splitext(reel_out)
    return f"{root}.{name}{ext or '.mp4'}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--content", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--validator", required=True)
    ap.add_argument("--reel-out", required=True)
    ap.add_argument("--repo", default=os.getcwd(), help="repo root for body.json breed paths (default cwd)")
    ap.add_argument("--report")
    a = ap.parse_args()
    a.validator = os.path.abspath(a.validator)  # gltf_validate.js require() needs an absolute path
    if not os.path.isdir(a.content):
        print(json.dumps({"tool": "anim_gate", "status": "error", "error": "no dir %s" % a.content}))
        return 2
    sets = sorted(d for d in os.listdir(a.content)
                  if os.path.isfile(os.path.join(a.content, d, "rig.json")) and os.path.isfile(os.path.join(a.content, d, "clips.json")))
    if not sets:
        print(json.dumps({"tool": "anim_gate", "status": "error", "error": "no <set>/rig.json + clips.json under %s" % a.content}))
        return 2
    os.makedirs(a.out, exist_ok=True)
    for p in [a.reel_out] + [_reel_for_set(a.reel_out, s) for s in sets]:
        if os.path.isfile(p):
            os.remove(p)  # old evidence must never satisfy a new run
    results, ok_all = [], True
    for i, name in enumerate(sets):
        src = os.path.join(a.content, name)
        out = os.path.join(a.out, name)
        shutil.rmtree(out, ignore_errors=True)
        env = dict(os.environ, SKIP_DEFECTS="1", KEEP_BLEND="1")
        body = os.path.join(src, "body.json")
        if os.path.isfile(body):
            b = json.load(open(body, encoding="utf-8"))
            env.update(BODY_BREED=os.path.join(a.repo, b["breed"]), BODY_STAGE=str(b.get("stage", "adult")),
                       BODY_KG=str(b.get("weight_kg", 60)))
        t0 = time.time()
        p = subprocess.run(["bash", os.path.join(HERE, "run_all.sh"), out, a.validator, os.path.join(src, "rig.json"),
                            os.path.join(src, "clips.json"), name], env=env, capture_output=True, text=True)
        if p.returncode != 0 and p.stderr:
            sys.stderr.write(p.stderr)
        rows = []
        tsv = os.path.join(out, "run-summary.tsv")
        if os.path.isfile(tsv):
            lines = open(tsv, encoding="utf-8").read().splitlines()[1:]
            rows = [dict(zip(("step", "expect", "exit", "seconds", "verdict"), ln.split("\t"))) for ln in lines]
        steps = {r["step"] for r in rows}
        need = {"build", "gltf_validate", "check_glb", "check_fbx", "check_blend", "render", "rebuild_same_glb"}
        if os.path.isfile(body):
            need |= {"gen_body", "fit_rig", "lint_glb"}
        missing = sorted(need - steps)
        reel = os.path.join(out, "render", "reel.mp4")
        target = a.reel_out if i == 0 else _reel_for_set(a.reel_out, name)
        if os.path.isfile(reel) and p.returncode == 0:
            shutil.copyfile(reel, target)
        ok = p.returncode == 0 and not missing and all(r["verdict"] == "ok" for r in rows) and os.path.isfile(target)
        ok_all &= ok
        sheet = os.path.join(out, "render", "sheet.png")
        results.append({"set": name, "pass": ok, "exit": p.returncode, "seconds": round(time.time() - t0, 2),
                        "sheet": os.path.relpath(sheet, a.out) if os.path.isfile(sheet) else None,
                        "body": "gen_pig" if os.path.isfile(body) else "rig.mesh.parts", "missing_steps": missing,
                        "failed_steps": [r["step"] for r in rows if r["verdict"] != "ok"],
                        "reel": os.path.relpath(target, os.path.dirname(a.reel_out)) if os.path.isfile(target) else None})
    rep = {"tool": "anim_gate", "status": "pass" if ok_all else "fail", "sets": results,
           "summary": {"sets": len(results), "failed": sum(not r["pass"] for r in results)}}
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, ensure_ascii=False)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
