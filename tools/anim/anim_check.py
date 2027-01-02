"""Animation QA metrics on an exported GLB or FBX, headless.

blender --background --factory-startup --python-exit-code 1 --python anim_check.py -- \
    --asset pig.glb --rig rig.pig.json --clips clips.pig.json \
    --thresholds anim-thresholds.json --out report.json

Imports the shipped file into an empty scene (so the check sees what the engine
will get), plays every clip from clips.json frame by frame and measures:
foot slide inside the planted windows declared by the clip spec, hover of a
planted foot, ground penetration of the deformed mesh, loop closure (first vs
last pose), root drift and speed, non-root bone translation, NaN, bone count,
triangles, weights. Exit code: 0 all green, 1 a threshold failed, 2 tool error.

toolkit-fix 2026-12-09 additions:
  --build-report <name>.build-report.json   weights from the .blend at build time (unweighted verts, max
      influences). The glTF/FBX exporters fill missing weights, so on .glb/.fbx the gate needs this;
      a missing report or missing keys fail the check.
  --require-morphs thin,fat                 reads the shape keys back from the imported .glb/.fbx/.blend:
      every name must exist with value 0 (R1 visible weight survives skinning and export).
  --actions-from <other.glb|fbx>            G-anim-2 probe: drop the asset's own clips and play the clips of
      another body build on this body (bound by bone name, like a Generic rig in Unity binds by path).
  legs crossing                             per left/right pair (FL/FR, HL/HR, L/R): the sideways gap
      between the soles must stay >= leg_cross_gap_ratio_min of the rest gap (feet crossing or
      hitting each other).
"""
import argparse
import json
import math
import os
import sys
import time

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path[1:1] = [os.path.join(HERE, "..", "lib"), os.path.join(HERE, "..", "assets", "lib")]  # toolkit / game repo
import animlib  # noqa: E402
import pg_toon  # noqa: E402

T0 = time.time()


def parse():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--asset", required=True)
    p.add_argument("--rig", required=True)
    p.add_argument("--clips", required=True)
    p.add_argument("--thresholds", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--build-report", default=None, help="build-report.json with weight stats from the .blend")
    p.add_argument("--actions-from", default=None, help="G-anim-2 probe: play another build's clips on this body")
    p.add_argument("--require-morphs", default="", help="comma list of shape keys that must survive, e.g. thin,fat")
    p.add_argument("--substeps", type=int, default=2,
                   help="samples per frame; 2 also checks the half-frame the engine interpolates")
    return p.parse_args(argv)


def import_asset(path, fps):
    if path.lower().endswith(".blend"):  # source file: the only place unweighted verts are visible
        bpy.ops.wm.open_mainfile(filepath=path)
        bpy.context.scene.render.fps = fps
        for o in bpy.data.objects:
            if o.type == "ARMATURE" and o.animation_data:
                for t in o.animation_data.nla_tracks:
                    t.mute = True
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.render.fps = fps
    if path.lower().endswith(".blend"):
        pass
    elif path.lower().endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=path)
    elif path.lower().endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=path, use_anim=True)
    else:
        raise ValueError("asset must be .glb, .gltf, .fbx or .blend")
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    # skinned meshes only: the glTF importer also adds an "Icosphere" bone-shape mesh
    meshes = [o for o in bpy.data.objects if o.type == "MESH"
              and any(md.type == "ARMATURE" for md in o.modifiers)]
    if len(arms) != 1 or not meshes:
        raise RuntimeError(f"expected 1 armature and >= 1 mesh, got {len(arms)} and {len(meshes)}")
    return arms[0], meshes


def _is_object_action(a):
    # FBX import of a mesh with shape keys also creates shape-key actions (slot id_root KEY): skip them
    slots = getattr(a, "slots", None)
    return not slots or any(getattr(s, "target_id_type", "OBJECT") == "OBJECT" for s in slots)


def find_action(clip_id):
    cands = [a for a in bpy.data.actions
             if (a.name == clip_id or a.name.split("|")[-1] == clip_id
                 or a.name.startswith(clip_id + "_") or a.name.endswith("|" + clip_id)) and _is_object_action(a)]
    return cands[0] if cands else None


def assign(arm, act):
    arm.animation_data_create()
    arm.animation_data.action = act
    if getattr(act, "slots", None) and len(act.slots):
        obj_slots = [s for s in act.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"]
        arm.animation_data.action_slot = (obj_slots or list(act.slots))[0]


def finite(m):
    return all(math.isfinite(x) for row in m for x in row)


def quat_angle_deg(q1, q2):
    d = min(1.0, abs(q1.dot(q2)))
    return math.degrees(2 * math.acos(d))


def main():
    a = parse()
    rig = animlib.load_rig(a.rig)
    clips = animlib.load_clips(a.clips)
    th = json.load(open(a.thresholds, encoding="utf-8"))
    for k in ("bones_min", "bones_max", "tris_max", "max_influences"):  # rig spec may tighten or widen
        if k in rig.get("limits", {}):
            th[k] = rig["limits"][k]
    fps = clips["fps"]
    arm, meshes = import_asset(a.asset, fps)
    if a.actions_from:  # G-anim-2: same clips, other body
        for act in list(bpy.data.actions):
            bpy.data.actions.remove(act)
        before = set(bpy.data.objects)
        if a.actions_from.lower().endswith(".fbx"):
            bpy.ops.import_scene.fbx(filepath=a.actions_from, use_anim=True)
        else:
            bpy.ops.import_scene.gltf(filepath=a.actions_from)
        for o in set(bpy.data.objects) - before:
            bpy.data.objects.remove(o)
    scene = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    W = arm.matrix_world.copy()
    fails = []

    # static checks
    bones = len(arm.data.bones)
    tris = sum(sum(len(p.vertices) - 2 for p in m.data.polygons) for m in meshes)
    unweighted, maxinf, sum_err = 0, 0, 0.0
    for m in meshes:
        for v in m.data.vertices:
            ws = [g.weight for g in v.groups if g.weight > 1e-6]
            if not ws:
                unweighted += 1
            maxinf = max(maxinf, len(ws))
            if ws:
                sum_err = max(sum_err, abs(sum(ws) - 1.0))
    static = {"bones": bones, "tris": tris, "unweighted_verts": unweighted,
              "max_influences": maxinf, "weight_sum_error": round(sum_err, 5),
              "actions": [x.name for x in bpy.data.actions]}
    if not th["bones_min"] <= bones <= th["bones_max"]:
        fails.append(f"bones {bones} outside {th['bones_min']}..{th['bones_max']}")
    if tris > th["tris_max"]:
        fails.append(f"tris {tris} > {th['tris_max']}")
    if unweighted > th["unweighted_verts_max"]:
        fails.append(f"unweighted verts {unweighted} > {th['unweighted_verts_max']}")
    if maxinf > th["max_influences"]:
        fails.append(f"max influences {maxinf} > {th['max_influences']}")
    missing = [b["name"] for b in rig["bones"] if b["name"] not in arm.data.bones]
    if missing:
        fails.append(f"bones missing from asset: {missing}")
    # weights as built (.blend): exporters fill weights, so GLB/FBX alone cannot show unweighted verts
    if a.build_report:
        try:
            br = json.load(open(a.build_report, encoding="utf-8"))
            bw = {"unweighted_verts": int(br["unweighted_verts"]), "max_influences": int(br["max_influences"])}
        except (OSError, ValueError, KeyError, TypeError) as e:
            bw = None
            fails.append(f"build report weights missing ({type(e).__name__}: {e})")
        if bw is not None:
            static["build_report_weights"] = bw
            if bw["unweighted_verts"] > th["unweighted_verts_max"]:
                fails.append(f"build report: unweighted verts {bw['unweighted_verts']} > {th['unweighted_verts_max']}")
            if bw["max_influences"] > th["max_influences"]:
                fails.append(f"build report: max influences {bw['max_influences']} > {th['max_influences']}")
    elif not a.asset.lower().endswith(".blend"):
        static["weights_note"] = "GLB/FBX only: exporters fill missing weights; pass --build-report or check the .blend"
    # shape keys read back from the shipped file (glTF morph targets / FBX blend shapes)
    sk = {}
    for m in meshes:
        if m.data.shape_keys:
            for kb in m.data.shape_keys.key_blocks[1:]:
                val = round(kb.value, 6)
                if kb.name not in sk or abs(val) > abs(sk[kb.name]):
                    sk[kb.name] = val
    static["shape_keys"] = sk
    for name in [x for x in a.require_morphs.split(",") if x]:
        if name not in sk:
            fails.append(f"shape key '{name}' missing after export/import (have {sorted(sk)})")
        elif abs(sk[name]) > 1e-6:
            fails.append(f"shape key '{name}' default value {sk[name]} != 0")

    sole_local = {}
    for leg in rig["legs"]:
        rest_w = W @ arm.data.bones[leg["foot"]].matrix_local
        sole_local[leg["id"]] = rest_w.inverted() @ Vector(leg["sole"])

    clip_reports = []
    for clip in clips["clips"]:
        cid = clip["id"]
        act = find_action(cid)
        if act is None:
            fails.append(f"{cid}: action not found in asset")
            continue
        assign(arm, act)
        f0 = int(round(act.frame_range[0]))
        n = clip["frames"]
        sub = max(1, a.substeps)
        frames = [f0 + i / sub for i in range(n * sub + 1)]
        soles = {leg["id"]: [] for leg in rig["legs"]}
        root_w, quats, nonroot_loc, min_z, nan = [], [], 0.0, 1e9, False
        for f in frames:
            scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
            ev = arm.evaluated_get(dg)
            for pb in ev.pose.bones:
                if not finite(pb.matrix):
                    nan = True
            for leg in rig["legs"]:
                soles[leg["id"]].append(W @ ev.pose.bones[leg["foot"]].matrix @ sole_local[leg["id"]])
            root_w.append(W @ ev.pose.bones["root"].matrix.to_translation())
            quats.append({pb.name: pb.matrix_basis.to_quaternion() for pb in ev.pose.bones})
            for pb in ev.pose.bones:
                if pb.name != "root" and pb.parent is not None:
                    nonroot_loc = max(nonroot_loc, (W.to_3x3() @ pb.matrix_basis.to_translation()).length)
            for m in meshes:
                mev = m.evaluated_get(dg)
                me = mev.to_mesh()
                mw = mev.matrix_world
                min_z = min(min_z, min((mw @ v.co).z for v in me.vertices))
                mev.to_mesh_clear()
        # foot contact
        slide, hover, per_foot, min_lift = 0.0, 0.0, {}, 1e9
        for leg in rig["legs"]:
            wins = animlib.contact_windows(clip, leg["id"])
            fs, fh = 0.0, 0.0
            for s, e in wins:
                p0 = soles[leg["id"]][s * sub]
                for i in range(s * sub, e * sub + 1):
                    p = soles[leg["id"]][i]
                    fs = max(fs, math.hypot(p.x - p0.x, p.y - p0.y))
                    fh = max(fh, p.z)
            track = soles[leg["id"]]
            lift = max(p.z for p in track) - min(p.z for p in track)
            reach = max(p.y for p in track) - min(p.y for p in track)
            per_foot[leg["id"]] = {"windows": wins, "slide_cm": round(fs * 100, 3), "hover_cm": round(fh * 100, 3),
                                   "lift_cm": round(lift * 100, 3), "travel_y_cm": round(reach * 100, 3)}
            slide, hover = max(slide, fs), max(hover, fh)
            min_lift = min(min_lift, lift)
        # legs crossing: sideways gap of each left/right pair vs its rest gap
        cross = {}
        ids = [leg["id"] for leg in rig["legs"]]
        rest_x = {leg["id"]: leg["sole"][0] for leg in rig["legs"]}
        for lid in ids:
            if not lid.endswith("L") or lid[:-1] + "R" not in ids:
                continue
            rid = lid[:-1] + "R"
            rest_gap = rest_x[lid] - rest_x[rid]
            if abs(rest_gap) < 1e-6:
                continue
            ratio = min((pl.x - pr.x) / rest_gap for pl, pr in zip(soles[lid], soles[rid]))
            cross[lid[:-1] or "LR"] = round(ratio, 4)
        cross_min = min(cross.values()) if cross else 1.0
        sole_min = min(p.z for v in soles.values() for p in v)
        penetration = max(0.0, -min(min_z, sole_min))
        # loop closure and root
        travel = root_w[-1] - root_w[0]
        expect = Vector((0, -clip["speed_mps"] * n / fps, 0))
        loop_rot = max(quat_angle_deg(quats[0][k], quats[-1][k]) for k in quats[0] if k != "root")
        loop_root = (travel - expect).length
        lateral = max(abs(r.x - root_w[0].x) for r in root_w)
        speed = -travel.y / (n / fps)
        r = {"id": cid, "action": act.name, "frames": n, "first_frame": f0,
             "slide_cm": round(slide * 100, 3), "hover_cm": round(hover * 100, 3),
             "penetration_cm": round(penetration * 100, 3), "mesh_min_z_cm": round(min_z * 100, 3),
             "loop_rot_deg": round(loop_rot, 4), "loop_root_cm": round(loop_root * 100, 4),
             "root_lateral_cm": round(lateral * 100, 4), "speed_mps": round(speed, 4),
             "speed_declared_mps": clip["speed_mps"], "nonroot_translation_cm": round(nonroot_loc * 100, 4),
             "nan": nan, "feet": per_foot, "leg_gap_ratio_min": cross}
        checks = [
            (slide * 100 <= th["slide_cm_max"], f"slide {slide * 100:.2f} cm > {th['slide_cm_max']}"),
            (hover * 100 <= th["hover_cm_max"], f"hover {hover * 100:.2f} cm > {th['hover_cm_max']}"),
            (penetration * 100 <= th["penetration_cm_max"], f"penetration {penetration * 100:.2f} cm > {th['penetration_cm_max']}"),
            (lateral * 100 <= th["root_lateral_cm_max"], f"root lateral drift {lateral * 100:.2f} cm"),
            (nonroot_loc * 100 <= th["nonroot_translation_cm_max"], f"non-root bone translation {nonroot_loc * 100:.3f} cm"),
            (not nan, "NaN/Inf in pose"),
            (cross_min >= th.get("leg_cross_gap_ratio_min", 0.5),
             f"legs cross: left/right sole gap down to {cross_min:.2f} of rest (< {th.get('leg_cross_gap_ratio_min', 0.5)})"),
        ]
        if clip.get("loop"):
            checks.append((loop_rot <= th["loop_rot_deg_max"], f"loop open: {loop_rot:.2f} deg"))
            checks.append((loop_root * 100 <= th["loop_root_cm_max"], f"loop root mismatch {loop_root * 100:.2f} cm"))
        if clip["gait"]["duty"] < 1.0:
            want = 0.5 * clip["gait"]["lift_m"]
            checks.append((min_lift >= want, f"a foot lifts only {min_lift * 100:.2f} cm (< half of declared {clip['gait']['lift_m'] * 100:.1f} cm): dragging or frozen leg"))
        if clip["speed_mps"] > 0:
            err = abs(speed - clip["speed_mps"]) / clip["speed_mps"] * 100
            r["speed_error_pct"] = round(err, 3)
            checks.append((err <= th["speed_error_pct_max"], f"speed error {err:.1f}%"))
        else:
            checks.append((travel.length * 100 <= th["idle_root_travel_cm_max"], f"idle root travel {travel.length * 100:.2f} cm"))
        r["fails"] = [msg for ok, msg in checks if not ok]
        fails += [f"{cid}: {m}" for m in r["fails"]]
        clip_reports.append(r)

    pg_toon.maybe_raise("anim_check")  # red test only: a crash must leave no report and a non-zero exit
    report = {"tool": "anim_check.py", "blender": bpy.app.version_string,
              "asset": os.path.basename(a.asset), "actions_from": os.path.basename(a.actions_from or "") or None,
              "thresholds": th, "static": static,
              "clips": clip_reports, "fails": fails, "pass": not fails,
              "seconds": round(time.time() - T0, 2)}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    for c in clip_reports:
        print(f"ANIM_CHECK {c['id']}: slide {c['slide_cm']} cm, hover {c['hover_cm']} cm, "
              f"penetration {c['penetration_cm']} cm, loop {c['loop_rot_deg']} deg / {c['loop_root_cm']} cm, "
              f"speed {c['speed_mps']} m/s, lateral {c['root_lateral_cm']} cm")
    print(f"ANIM_CHECK static: {json.dumps({k: v for k, v in static.items() if k != 'actions'})}")
    print("ANIM_CHECK " + ("PASS" if not fails else "FAIL: " + "; ".join(fails)))
    sys.exit(0 if not fails else 1)


try:
    main()
except SystemExit:
    raise
except Exception as e:  # tool error, not a red metric
    import traceback
    traceback.print_exc()
    print(f"ANIM_CHECK ERROR {e}")
    sys.exit(2)
