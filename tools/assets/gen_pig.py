"""Stylized low-poly pig generator (draft, toolkit 2026-12-09).

Parameters: breed JSON (proportions, colours), stage piglet|adult, weight_kg, condition 0..1 (thin..fat).
Output: one mesh "pig_body", faces Blender -Y (glTF +Z), pivot on the ground, palette vertex colours,
shape keys "thin" and "fat" (glTF morph targets) for the visible-weight mechanic (R1).
No rig here: the deform rig and clips are toolkit-anim / probe 2.6 work; topology is fixed by code
so the rig can rely on stable vertex groups.

blender --background --factory-startup --python-exit-code 1 --python gen_pig.py -- \
    --breed data/breeds/yorkshire.json --stage adult --palette data/palettes/stage1.json --out pig.glb \
    [--weight-kg 110] [--condition 0.5] [--no-shape-keys]
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

import pg_style as pg  # noqa: E402

SIDES = pg.STYLE["loft_sides"]  # even count: a vertex on top -> low-poly spine ridge
# toolkit-fix 2026-12-09 (critic: side view read as a tapir, legs as tall pillars):
LEG_K = 0.83     # adult legs about 17% shorter than the breed leg_ratio says
SNOUT_K = 0.78   # snout about 22% shorter ...
SNOUT_R = 1.15   # ... and 15% thicker


lerp_table = pg.lerp_table


def resolve(breed, stage, weight_kg, condition):
    ad, pl = breed["adult"], breed["piglet"]
    w = weight_kg if weight_kg else (ad["weight_kg"] if stage == "adult" else pl["weight_kg"])
    j = min(max((ad["weight_kg"] - w) / (ad["weight_kg"] - pl["weight_kg"]), 0.0), 1.0)  # 1 = piglet
    L = ad["length_m"] * (w / ad["weight_kg"]) ** 0.4  # stylized: piglets read small but not tiny
    b, h, e = dict(breed["body"]), dict(breed["head"]), dict(breed["ears"])
    b["height_ratio"] *= 1 + 0.10 * j
    b["leg_ratio"] *= 1 + 0.12 * j
    b["belly_sag"] *= 1 - 0.6 * j
    h["head_ratio"] *= 1 + 0.30 * j
    h["snout_ratio"] *= 1 - 0.25 * j
    e["size"] *= 1 + 0.35 * j
    return {"L": L, "w": w, "j": j, "c": condition, "body": b, "head": h, "ears": e,
            "tail": breed["tail"], "colors": breed["colors"]}


def build(P, pal):
    k = pg.Kit(pal)
    lm = {"legs": [], "ears": {}}  # landmarks for rig fitting (blender/anim/fit_rig.py), Blender coords
    L, c = P["L"], P["c"]
    b, h, e, col = P["body"], P["head"], P["ears"], P["colors"]
    skin = col["skin"]
    fw = 0.82 + 0.36 * c                     # condition widens the body
    sag = b["belly_sag"] + (c - 0.5) * 0.5   # and drops the belly
    H = L * b["height_ratio"]
    legH = H * b["leg_ratio"] * LEG_K
    D = H - legH
    Wd = L * b["width_ratio"] * fw
    head_len = L * h["head_ratio"]
    body_len = L - head_len
    y_rump = L / 2
    y_neck = y_rump - body_len
    rr, sway = b["rump_round"], b["back_sway"]
    lift = (c - 0.5) * 0.04 * H

    T = [(0, 0.70), (0.04, 0.86), (0.12, 0.97), (0.25, 1.0), (0.5, 1.0 - 0.10 * sway), (0.78, 0.99), (1.0, 0.94)]
    B = [(0, legH + 0.55 * D), (0.04, legH + 0.30 * D), (0.12, legH + 0.10 * D), (0.25, legH),
         (0.5, legH - sag * 0.42 * D), (0.78, legH + 0.02 * D), (1.0, legH + 0.22 * D)]
    Wt = [(0, 0.30 + 0.15 * rr), (0.04, 0.72 + 0.1 * rr), (0.12, 0.95), (0.25, 1.0),
          (0.5, 1.0 + 0.12 * max(sag, 0)), (0.78, 0.95), (1.0, 0.80)]
    rings = []
    body_u = [0, 0.04, 0.12, 0.25, 0.38, 0.5, 0.64, 0.78, 0.9, 1.0]
    for u in body_u:
        top = H * lerp_table(T, u) + lift * math.sin(math.pi * u)
        bot = max(lerp_table(B, u), 0.3 * legH + 0.01)  # a sagging belly never goes through the floor (lint pivot_ground caught Lon I)
        rings.append((Vector((0, y_rump - u * body_len, (top + bot) / 2)), Wd / 2 * lerp_table(Wt, u), (top - bot) / 2, SIDES))

    # head: neck -> jowl -> eyes -> snout base -> snout tip
    top1 = H * T[-1][1]
    bot1 = B[-1][1]
    rsz = H * 0.115 * (1 + 0.15 * P["j"]) * SNOUT_R
    rsx = rsz * 1.15
    zs = H * (0.47 + 0.14 * h["snout_up"]) + 0.03 * H * P["j"]
    sb = 1 - h["snout_ratio"] * SNOUT_K
    dish = h["dish"]
    head_v = [
        (0.18, H * 0.95, H * (0.48 - 0.07 * h["jowl"]) + 0.0, 0.80),
        (0.38, H * 0.90, zs - rsz * 1.3 - 0.03 * H * h["jowl"], 0.70),
        (sb * 0.85 + 0.0, H * (0.82 - 0.06 * dish), zs - rsz * 1.25, 0.50),
        (sb, zs + rsz * (1.45 - 0.25 * dish), zs - rsz * 1.12, None),
        (sb + (1 - sb) * 0.55, zs + rsz * 1.12, zs - rsz * 1.0, None),
        (0.965, zs + rsz, zs - rsz, None),
        (1.0, zs + rsz * 0.96, zs - rsz * 0.96, None),
    ]
    for v, top, bot, wr in head_v:
        rx = Wd / 2 * wr if wr else rsx * (1.12 if v == sb else 1.0)
        rings.append((Vector((0, y_neck - v * head_len, (top + bot) / 2)), rx, (top - bot) / 2, SIDES))
    lm["body"] = {"L": L, "H": H, "legH": legH, "D": D, "Wd": Wd, "y_rump": y_rump, "y_neck": y_neck,
                  "head_len": head_len, "z_back": H * lerp_table(T, 0.5), "z_center": (H * lerp_table(T, 0.5) + lerp_table(B, 0.5)) / 2}
    lm["head"] = {"y_neck": y_neck - 0.18 * head_len, "z_neck": (head_v[0][1] + head_v[0][2]) / 2,
                  "y_snout_base": y_neck - sb * head_len, "z_snout": zs, "y_tip": -L / 2, "z_jaw": zs - rsz,
                  "z_top": head_v[1][1]}
    n_body = len(body_u)
    snout_first = n_body + 3  # ring index of the snout base

    def ring_color(i, j):
        a = 2 * math.pi * j / SIDES + math.pi / SIDES
        if col.get("snout_band") and i >= snout_first:
            return col["snout_band"]
        if col.get("belly") and math.sin(a) < -0.45 and i < n_body:
            return col["belly"]
        return skin

    k.loft(rings, ring_color, cap_start_color=skin, cap_end_color=col["snout"])

    def head_at(v):
        # nearest head ring for placing ears and eyes
        best = min(head_v, key=lambda r: abs(r[0] - v))
        top, bot = best[1], best[2]
        rx = Wd / 2 * best[3] if best[3] else rsx
        return y_neck - v * head_len, top, bot, rx

    # nostrils: two dark dots on the snout disc
    tip_y = -L / 2
    for s in (-1, 1):
        k.ellipsoid((s * rsx * 0.38, tip_y - 0.002, zs), (rsx * 0.14, 0.008, rsz * 0.24), "pig_black" if col["snout"] != "pig_black" else "steel_dark", segments=6, rings=3)

    # eyes
    ye, te, be, rxe = head_at(0.42)
    ze = be + (te - be) * 0.72
    er = max(0.012, L * 0.016)
    for s in (-1, 1):
        xe = s * rxe * 0.86
        if col.get("eye_ring"):
            k.ellipsoid((xe, ye, ze), (er * 0.6, er * 1.5, er * 1.5), col["eye_ring"], segments=6, rings=4)
        k.ellipsoid((xe + s * er * 0.25, ye, ze), (er * 0.6, er, er), col["eye"], segments=6, rings=4)

    # ears: thin triangular prisms; erect = up and out, forward = tilted over the eyes
    ya, ta, ba, rxa = head_at(0.22)
    el = head_len * e["size"] * 1.15
    th = max(0.01, L * 0.012)
    for s in (-1, 1):
        # ear plane faces forward (-Y): base runs across the head, inner side shows from the front
        base_c = Vector((s * rxa * 0.52, ya, ta - 0.03 * H))
        b0 = base_c + Vector((-s * el * 0.05, 0, 0))
        # base swept back about 30 deg (toolkit-fix 2026-12-09): from the side an ear used to be edge-on and read
        # as a thin spike or horn; now it shows a triangle from the side and still reads from the front
        b1 = base_c + Vector((s * el * 0.48, el * 0.28, -el * 0.10))
        if e.get("folded"):
            # Embed the root in the skull and fold the wide ear down over the cheek.
            base_c.z -= .04 * H
            b0 = base_c + Vector((-s * el * .08, 0, .02 * H))
            b1 = base_c + Vector((s * el * .38, el * .24, el * .13))
            tip = base_c + Vector((s * el * .48, -el * .54, -el * .32))
        elif e["type"] == "forward":
            tip = base_c + Vector((s * el * 0.55, -el * 0.70, el * 0.35))
        else:
            tip = base_c + Vector((s * el * 0.45, -el * 0.12, el * 0.88))
        n = (b1 - b0).cross(tip - b0).normalized() * th
        if n.y < 0:
            n = -n  # extrude backwards so the base face (inner colour) looks forward
        k.prism([b0, b1, tip], (0, 0, 0), n, skin, cap_colors=(col.get("ear_inner") or skin, skin))
        if s == 1:
            lm["ears"] = {"base": list(base_c), "tip": list(tip)}

    # legs: upper (skin), lower (points colour), hoof
    rl = Wd * 0.16
    for u, rear in ((0.15, True), (0.80, False)):
        y = y_rump - u * body_len
        for s in (-1, 1):
            x = s * Wd * 0.26
            r = rl * (1.12 if rear else 1.0)
            ztop = legH + 0.3 * D
            zk = legH * 0.48
            zh = max(0.025, legH * 0.16)
            low = col.get("legs_lower") or skin
            k.tube((x, y, ztop), (x, y, zk), r * 1.15, r * 0.8, color=skin, sides=6)  # taper: thick ham, thin shank
            k.tube((x, y, zk), (x, y, zh), r * 0.8, r * 0.68, color=low, sides=6)
            k.tube((x, y - r * 0.1, zh), (x, y - r * 0.1, 0.0), r * 0.68, r * 0.74, color=col["hoof"], sides=6)  # vertical: a tilted cap dips below the ground (lint pivot_ground caught it)
            lm["legs"].append({"id": ("H" if rear else "F") + ("L" if s == 1 else "R"), "x": x, "y": y, "y_hoof": y - r * 0.1,
                               "ztop": ztop, "zk": zk, "zh": zh, "r": r})

    # tail: short curl
    curl = P["tail"]["curl"]
    tr = max(0.008, L * 0.011)
    p = Vector((0, y_rump - 0.01, H * 0.78))
    pts = [p]
    for i in range(1, 5):
        a = i * (0.9 + 0.6 * curl)
        pts.append(p + Vector((math.sin(a) * 0.03 * L * curl, 0.03 * L * i * 0.55, -0.02 * L * i + math.cos(a) * 0.015 * L * curl)))
    for i in range(4):
        cc = col.get("tail_tip") if (i == 3 and col.get("tail_tip")) else skin
        k.tube(pts[i], pts[i + 1], tr * (1 - 0.18 * i), tr * (1 - 0.18 * (i + 1)), color=cc, sides=4)
    lm["tail"] = [list(q) for q in pts]
    k.landmarks = lm
    return k


def main():
    args = pg.parse_args([
        ("--breed", {"required": True}),
        ("--stage", {"choices": ["piglet", "adult"], "required": True}),
        ("--weight-kg", {"type": float, "default": None}),
        ("--condition", {"type": float, "default": 0.5}),
        ("--no-shape-keys", {"action": "store_true"}),
        ("--loft-sides", {"type": int, "default": None, "help": "style A/B: override STYLE loft_sides"}),
        ("--landmarks-out", {"default": None, "help": "write leg/head/ear/tail landmarks JSON for fit_rig.py"}),
    ])
    global SIDES
    if args.loft_sides:
        SIDES = args.loft_sides
    breed = json.load(open(args.breed, encoding="utf-8"))
    pal = pg.Palette(args.palette)
    pg.reset_scene()
    P = resolve(breed, args.stage, args.weight_kg, args.condition)
    kit = build(P, pal)
    obj = kit.to_object("pig_body", args.inject)
    if not args.no_shape_keys:
        obj.shape_key_add(name="Basis")
        for name, cnd in (("thin", 0.0), ("fat", 1.0)):
            kk = build(dict(P, c=cnd), pal)
            assert len(kk.verts) == len(kit.verts), "topology must not depend on condition"
            sk = obj.shape_key_add(name=name)
            sk.value = 0.0  # Blender 5.2 creates keys at 1.0; glTF would ship default weights [1, 1]
            if args.inject == "morph_nonzero":
                sk.value = 1.0  # red run for lint rule morph_default_zero
            for i, v in enumerate(kk.verts):
                sk.data[i].co = v
    pg.set_provenance(obj, asset_id=f"pig_{breed['id'].split('.')[-1]}_{args.stage}",  # not the file name: rebuilds must be byte-comparable
                      asset_class=f"pig.{args.stage}", script="toolkit/blender/gen_pig.py",
                      breed=breed["id"], stage=args.stage, weight_kg=round(P["w"], 2),
                      condition=args.condition, length_m=round(P["L"], 3), palette=pal.id)
    pg.export_glb(args.out)
    if args.landmarks_out:
        with open(args.landmarks_out, "w", encoding="utf-8") as f:
            json.dump({"schema": "pig-landmarks.v1", "breed": breed["id"], "stage": args.stage, "weight_kg": round(P["w"], 2),
                       "condition": args.condition, **kit.landmarks}, f, indent=1)
    print(f"PG_GEN_OK pig breed={breed['id']} stage={args.stage} weight={P['w']} L={P['L']:.3f} verts={len(kit.verts)}")


if __name__ == "__main__":
    pg.run_main(main)
