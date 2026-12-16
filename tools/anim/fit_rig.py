#!/usr/bin/env python3
"""fit_rig.py - fit the rig.v1 pig template to the body made by blender/gen_pig.py (toolkit-fix 2026-12-09).

One body pipeline for the hero asset: gen_pig.py builds the styled low-poly pig (palette, thin/fat
shape keys) and writes its landmarks; this script moves the template bones onto that body; build_anim.py
then skins and animates THAT mesh (--body-glb) instead of its own voxel primitives.

  python3 fit_rig.py --template rig.pig.json --landmarks pig.landmarks.json --out rig.fitted.json

Pure Python 3 (stdlib). Blender coords: metres, Z up, forward -Y, left +X. Bone names, parents,
legs ids and sockets stay the same for every breed and stage, so the clips and the engine-side
sockets do not change. Exit 0 ok, 2 bad input.
"""
import argparse
import json
import sys


def lerp(a, b, t):
    return a + (b - a) * t


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", required=True)
    ap.add_argument("--landmarks", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        tpl = json.load(open(a.template, encoding="utf-8"))
        lm = json.load(open(a.landmarks, encoding="utf-8"))
        legs = {g["id"]: g for g in lm["legs"]}
        hl, fl = legs["HL"], legs["FL"]
        body, head, ears, tail = lm["body"], lm["head"], lm["ears"], lm["tail"]
    except (OSError, ValueError, KeyError) as e:
        print(json.dumps({"tool": "fit_rig", "status": "error", "error": str(e)}))
        sys.exit(2)

    x = hl["x"]
    yh, yf = hl["y"], fl["y"]
    ztop = hl["ztop"]
    az = ztop / 0.46                       # template hip height 0.46 m
    k = 0.08 * az                          # knee offset that sets the IK bend direction
    z_sp = body["z_center"] + 0.25 * (body["z_back"] - body["z_center"])
    span = yh - yf

    def ys(t):  # 0 = over the hind legs, 1 = over the front legs
        return yh - span * t

    P = {}
    P["root"] = ([0, 0, 0], [0, -0.2, 0])
    P["pelvis"] = ([0, ys(0.0) + 0.02, z_sp - 0.01], [0, ys(0.30), z_sp])
    P["spine_01"] = (P["pelvis"][1], [0, ys(0.58), z_sp + 0.01])
    P["spine_02"] = (P["spine_01"][1], [0, ys(0.86), z_sp])
    P["chest"] = (P["spine_02"][1], [0, ys(1.0) - 0.06, z_sp - 0.005])
    P["neck"] = (P["chest"][1], [0, head["y_neck"], head["z_neck"] + 0.02])
    P["head"] = (P["neck"][1], [0, head["y_snout_base"], head["z_snout"] + 0.01])
    P["snout"] = (P["head"][1], [0, head["y_tip"], head["z_snout"]])
    P["jaw"] = ([0, lerp(head["y_neck"], head["y_snout_base"], 0.35), head["z_jaw"] + 0.03],
                [0, head["y_snout_base"] - 0.04, head["z_jaw"] + 0.005])
    P["ear.L"] = (ears["base"], ears["tip"])
    P["tail_01"] = (tail[0], tail[1])
    P["tail_02"] = (tail[1], tail[2])
    P["tail_03"] = (tail[2], tail[3])
    for leg, pre, up_parent_off, knee_dir in ((fl, "front", True, +1), (hl, "hind", False, -1)):
        zhoof = leg["zh"] + 0.02
        zknee = (ztop + zhoof) / 2
        hip = [x, leg["y"], ztop]
        knee = [x, leg["y"] + knee_dir * k, zknee]
        hoof = [x, leg["y_hoof"], zhoof]
        P[pre + "_upper.L"] = (hip, knee)
        P[pre + "_lower.L"] = (knee, hoof)
        P[pre + "_hoof.L"] = (hoof, [x, leg["y_hoof"] - 0.01, 0.012])
    P["scapula.L"] = ([x * 0.85, yf - 0.05, ztop + 0.16 * az], P["front_upper.L"][0])
    P["mouth_socket"] = ([0, head["y_tip"] + 0.05, head["z_jaw"] + 0.01], [0, head["y_tip"] - 0.01, head["z_jaw"] + 0.01])
    yc = lerp(head["y_neck"], head["y_snout_base"], 0.5)
    P["head_cam"] = ([0, yc, head["z_top"] + 0.02], [0, yc - 0.1, head["z_top"] + 0.02])

    out = dict(tpl)
    out["id"] = "%s.fitted.%s.%s" % (tpl["id"], lm["breed"].split(".")[-1], lm["stage"])
    out["note"] = ("Fitted by fit_rig.py from %s onto gen_pig landmarks (%s, %s, %s kg, condition %s). "
                   "Mesh comes from the gen_pig GLB (--body-glb)." % (a.template, lm["breed"], lm["stage"],
                                                                       lm["weight_kg"], lm["condition"]))
    bones, missing = [], []
    for b in tpl["bones"]:
        nb = dict(b)
        if b["name"] not in P:
            missing.append(b["name"])
            continue
        h, t = P[b["name"]]
        nb["head"] = [round(v, 5) for v in h]
        nb["tail"] = [round(v, 5) for v in t]
        bones.append(nb)
    if missing:
        print(json.dumps({"tool": "fit_rig", "status": "error", "error": "no fit for bones %s" % missing}))
        sys.exit(2)
    out["bones"] = bones
    out["legs"] = [
        {"id": "FL", "lower": "front_lower.L", "foot": "front_hoof.L", "sole": [round(x, 5), round(fl["y_hoof"], 5), 0.0]},
        {"id": "FR", "lower": "front_lower.R", "foot": "front_hoof.R", "sole": [round(-x, 5), round(fl["y_hoof"], 5), 0.0]},
        {"id": "HL", "lower": "hind_lower.L", "foot": "hind_hoof.L", "sole": [round(x, 5), round(hl["y_hoof"], 5), 0.0]},
        {"id": "HR", "lower": "hind_lower.R", "foot": "hind_hoof.R", "sole": [round(-x, 5), round(hl["y_hoof"], 5), 0.0]},
    ]
    out["mesh"] = {"source": "body_glb", "hoof_bind_radius_m": round(max(hl["r"], fl["r"]) * 1.2, 4),
                   "hoof_bind_z_m": round(hl["zh"] + 0.004, 4)}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print(json.dumps({"tool": "fit_rig", "status": "ok", "out": a.out, "bones": len(bones)}))


if __name__ == "__main__":
    main()
