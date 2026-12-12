"""Blocky characters: farm worker (humanoid, A-pose) and farm dog (draft, toolkit 2026-12-09).

UGG-like puppets: no fingers, no face rig, a nose and a cap carry the read. No rig here:
the humanoid deform rig (Unity Humanoid names) and clips are toolkit-anim / probe 2.14 work.

blender --background --factory-startup --python-exit-code 1 --python gen_character.py -- \
    --spec data/characters/worker.json --palette data/palettes/stage1.json --out worker.glb
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import bpy  # noqa: E402,F401
from mathutils import Vector  # noqa: E402

import pg_style as pg  # noqa: E402


def build_human(s, pal):
    k = pg.Kit(pal)
    H = s["height_m"]
    b = s["build"]
    c = s["colors"]
    hip_z = H * 0.50
    chest_z = H * 0.71
    sh_z = H * 0.815
    neck_z = H * 0.835
    hw = 0.19 * b  # half hip/torso width
    # boots and legs
    for sx in (-1, 1):
        x = sx * hw * 0.52
        k.box((x, -0.035, 0.06), (0.12 * b, 0.27, 0.12), c["boots"], bevel=0.02)
        k.tube((x, 0.0, 0.11), (x, 0.0, 0.30), 0.068 * b, 0.07 * b, color=c["boots"], sides=8)
        k.tube((x, 0.0, 0.28), (x, 0.0, hip_z + 0.04), 0.066 * b, 0.082 * b, color=c["legs"], sides=8)
    # torso: pelvis + bib (overalls), chest (shirt), straps
    k.box((0, 0, hip_z + 0.06), (2 * hw + 0.02, 0.24 * b, 0.2), c["legs"], bevel=0.04)
    k.box((0, 0, (hip_z + chest_z) / 2 + 0.08), (2 * hw, 0.23 * b, chest_z - hip_z), c["legs"], bevel=0.05)
    k.box((0, 0.005, (chest_z + sh_z) / 2 + 0.02), (2 * hw + 0.04, 0.22 * b, sh_z - chest_z + 0.08), c["shirt"], bevel=0.05)
    for sx in (-1, 1):
        k.box((sx * hw * 0.5, -0.11 * b - 0.003, chest_z + 0.07), (0.045, 0.012, 0.18), c["legs"], bevel=0.004)
        k.box((sx * hw * 0.5, -0.11 * b - 0.006, chest_z - 0.01), (0.03, 0.012, 0.03), c["buttons"], bevel=0.003)
    # arms in A-pose (arm_angle from vertical, outward), sleeves rolled to the elbow
    a = math.radians(s["arm_angle_deg"])
    for sx in (-1, 1):
        sh = Vector((sx * (hw + 0.05), 0, sh_z - 0.03))
        d = Vector((sx * math.sin(a), 0, -math.cos(a)))
        el = sh + d * (H * 0.17)
        wr = el + d * (H * 0.15)
        k.ellipsoid(sh, (0.07 * b, 0.075 * b, 0.07 * b), c["shirt"], segments=8, rings=4)
        k.tube(sh, el, 0.058 * b, 0.052 * b, color=c["shirt"], sides=8)
        k.tube(el, wr, 0.045 * b, 0.04 * b, color=c["skin"], sides=8)
        k.ellipsoid(wr + d * 0.05, (0.045, 0.035, 0.06), c["hands"], segments=6, rings=4)
    # neck, head, nose, ears, cap
    k.tube((0, 0, sh_z - 0.02), (0, 0, neck_z + 0.04), 0.055, 0.05, color=c["skin"], sides=8)
    hz = neck_z + 0.04 + H * 0.065
    hr = H * 0.068
    k.ellipsoid((0, 0, hz), (hr * 0.92, hr, hr * 1.12), c["skin"], segments=10, rings=6)
    k.ellipsoid((0, -hr * 0.98, hz - hr * 0.08), (hr * 0.2, hr * 0.25, hr * 0.28), c["skin"], segments=6, rings=4)
    for sx in (-1, 1):
        k.ellipsoid((sx * hr * 0.92, 0.0, hz), (hr * 0.12, hr * 0.2, hr * 0.28), c["skin"], segments=6, rings=3)
    k.ellipsoid((0, 0.005, hz + hr * 0.45), (hr * 0.98, hr * 1.04, hr * 0.68), c["cap"], segments=10, rings=5)
    k.box((0, -hr * 0.95, hz + hr * 0.42), (hr * 1.4, hr * 0.9, 0.018), c["cap"], bevel=0.006)
    return k


def build_dog(s, pal):
    k = pg.Kit(pal)
    L, Hh = s["length_m"], s["withers_m"]
    c = s["colors"]
    legH = Hh * 0.55
    D = Hh - legH
    W = L * 0.34  # iteration 2: chunkier body, the first pass read as a greyhound
    head_len = L * 0.24
    body_len = L - head_len * 1.05
    y_r = L / 2
    sides = 8
    T = [(0, 0.86), (0.1, 0.95), (0.5, 0.96), (0.85, 1.0), (1.0, 1.04)]
    B = [(0, legH + 0.5 * D), (0.12, legH + 0.32 * D), (0.5, legH + 0.22 * D), (0.8, legH - 0.12 * D), (1.0, legH + 0.15 * D)]
    Wt = [(0, 0.55), (0.12, 0.8), (0.5, 0.78), (0.8, 1.0), (1.0, 0.75)]
    lerp_table = pg.lerp_table
    rings = []
    us = [0, 0.06, 0.18, 0.35, 0.5, 0.65, 0.8, 0.92, 1.0]
    for u in us:
        top = Hh * lerp_table(T, u)
        bot = lerp_table(B, u)
        rings.append((Vector((0, y_r - u * body_len, (top + bot) / 2)), W / 2 * lerp_table(Wt, u), (top - bot) / 2, sides))

    def ring_col(i, j):
        a = 2 * math.pi * j / sides + math.pi / sides
        if i >= len(us) - 4 and math.sin(a) < -0.2:
            return c["chest"]
        return c["coat"]
    k.loft(rings, ring_col, cap_start_color=c["coat"], cap_end_color=c["coat"])
    # neck + head + muzzle
    yn = y_r - body_len
    hz = Hh * 1.18
    k.tube((0, yn + 0.06, Hh * 0.9), (0, yn - head_len * 0.15, hz - 0.03), W * 0.36, W * 0.32, color=c["coat"], sides=8)
    k.box((0, yn - head_len * 0.35, hz), (W * 0.7, head_len * 0.6, Hh * 0.30), c["coat"], bevel=0.03)
    k.box((0, yn - head_len * 0.85, hz - Hh * 0.06), (W * 0.42, head_len * 0.55, Hh * 0.17), c["muzzle"], bevel=0.02)
    k.ellipsoid((0, yn - head_len * 1.12, hz - Hh * 0.0), (0.022, 0.018, 0.018), c["nose"], segments=6, rings=3)
    k.box((0, yn - head_len * 0.48, hz + Hh * 0.05), (W * 0.12, head_len * 0.5, Hh * 0.30), c["muzzle"], bevel=0.01)  # blaze
    for sx in (-1, 1):
        k.ellipsoid((sx * W * 0.2, yn - head_len * 0.66, hz + Hh * 0.05), (0.016, 0.012, 0.018), c["eye"], segments=6, rings=3)
        base = Vector((sx * W * 0.22, yn - head_len * 0.2, hz + Hh * 0.13))
        b0, b1 = base + Vector((-sx * 0.02, 0, 0)), base + Vector((sx * 0.06, 0, -0.01))
        tip = base + Vector((sx * 0.06, -0.035, Hh * 0.16))
        n = (b1 - b0).cross(tip - b0).normalized() * 0.012
        if n.y < 0:
            n = -n
        k.prism([b0, b1, tip], (0, 0, 0), n, c["coat"], cap_colors=(c["coat"], c["coat"]))
    # legs with white socks
    for u, rear in ((0.12, True), (0.86, False)):
        y = y_r - u * body_len
        for sx in (-1, 1):
            x = sx * W * 0.28
            k.tube((x, y, legH + 0.3 * D), (x, y, legH * 0.35), W * 0.16 * (1.15 if rear else 1.0), W * 0.12, color=c["coat"], sides=6)
            k.tube((x, y, legH * 0.35), (x, y, 0.02), W * 0.12, W * 0.11, color=c["paws"], sides=6)
            k.box((x, y - 0.02, 0.02), (W * 0.22, 0.08, 0.04), c["paws"], bevel=0.01)
    # tail: hanging brush with a white tip
    p0 = Vector((0, y_r, Hh * 0.88))
    pts = [p0, p0 + Vector((0, 0.07, -0.04)), p0 + Vector((0, 0.12, -0.13)), p0 + Vector((0, 0.14, -0.24))]
    for i in range(3):
        k.tube(pts[i], pts[i + 1], 0.04 - 0.006 * i, 0.034 - 0.006 * i, color=c["tail_tip"] if i == 2 else c["coat"], sides=6)
    return k


def main():
    args = pg.parse_args([("--spec", {"required": True})])
    spec = json.load(open(args.spec, encoding="utf-8"))
    pal = pg.Palette(args.palette)
    pg.reset_scene()
    kit = build_human(spec, pal) if spec["kind"] == "human" else build_dog(spec, pal)
    obj = kit.to_object(spec["id"], args.inject)
    pg.set_provenance(obj, asset_id=spec["id"], asset_class=spec["class"], script="toolkit/blender/gen_character.py",
                      spec=os.path.basename(args.spec), palette=pal.id)
    pg.export_glb(args.out)
    print("PG_GEN_OK", spec["id"], "verts", len(kit.verts))


if __name__ == "__main__":
    pg.run_main(main)
