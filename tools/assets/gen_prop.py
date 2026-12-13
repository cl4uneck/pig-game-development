"""Prop kit generator: stage 1 farm equipment (D1).

blender --background --factory-startup --python-exit-code 1 --python gen_prop.py -- \
    --spec data/props/gate_latch.json --palette data/palettes/stage1.json --out out/gate_latch.glb
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

import pg_style as pg  # noqa: E402


def set_origin(obj, p):
    p = Vector(p)
    obj.data.transform(Matrix.Translation(-p))
    obj.location = p


# ------------------------------------------------------------------ trough
def build_trough(spec, pal, inject):
    L, W, H = spec["length_m"], spec["width_m"], spec["height_m"]
    wall, foot = spec["wall_m"], spec["foot_m"]
    k = pg.Kit(pal)
    z0 = foot
    k.box((0, 0, z0 + wall / 2), (L, W, wall), "steel_galv")
    for s in (-1, 1):
        k.box((0, s * (W / 2 - wall / 2), z0 + H / 2), (L, wall, H), "steel_galv")
        k.tube((-L / 2, s * W / 2, z0 + H), (L / 2, s * W / 2, z0 + H), spec["rim_r_m"], color="steel_dark")
        k.box((s * (L / 2 - wall / 2), 0, z0 + H / 2), (wall, W - 2 * wall, H), "steel_galv")
    for x in (-L / 2 + 0.15, L / 2 - 0.15):
        k.box((x, 0, foot / 2), (0.08, W * 0.9, foot), "steel_dark", bevel=0.01)
    # anti-fight dividers: inverted U hoops
    n = spec["dividers"]
    hh = spec["divider_height_m"]
    for i in range(n):
        x = -L / 2 + L * (i + 1) / (n + 1)
        r = spec["rim_r_m"] * 0.8
        top = z0 + H + hh
        for s in (-1, 1):
            k.tube((x, s * W / 2, z0 + H), (x, s * W / 2, top), r, color="steel_galv", sides=6)
        k.tube((x, -W / 2, top), (x, W / 2, top), r, color="steel_galv", sides=6)
    # feed
    fill = spec["feed_level"]
    fz = z0 + wall + (H - wall) * fill
    k.box((0, 0, fz - 0.01), (L - 2 * wall - 0.01, W - 2 * wall - 0.01, 0.02), "straw_shadow", bevel=0)
    rnd = random.Random(spec.get("seed", 1))
    for i in range(spec["feed_lumps"]):
        x = rnd.uniform(-L / 2 + 0.15, L / 2 - 0.15)
        y = rnd.uniform(-W / 4, W / 4)
        k.ellipsoid((x, y, fz), (0.09, 0.07, 0.035), "straw_shadow", segments=6, rings=3)
    obj = k.to_object(spec["id"], inject)
    return [obj]


# ------------------------------------------------------------------ gate
def build_gate(spec, pal, inject):
    W, H = spec["width_m"], spec["height_m"]
    r, clr = spec["bar_r_m"], spec["ground_clearance_m"]
    post, post_h = spec["post_m"], spec["post_height_m"]
    hinge_x = -W / 2
    # static posts
    kp = pg.Kit(pal)
    for x in (-W / 2 - post / 2 - 0.02, W / 2 + post / 2 + 0.02):
        kp.box((x, 0, post_h / 2), (post, post, post_h), "steel_dark", bevel=0.008)
    lz = clr + spec["latch_height_m"]
    kp.box((W / 2 + 0.03, 0, lz), (0.05, 0.06, 0.08), "steel_dark", bevel=0.005)  # keeper
    posts = kp.to_object("gate_posts", inject)

    # gate leaf: tube frame
    kl = pg.Kit(pal)
    x0, x1 = -W / 2 + 0.03, W / 2 - 0.03
    zb, zt = clr, clr + H
    kl.tube((x0, 0, zb), (x0, 0, zt), r, color="steel_galv")
    kl.tube((x1, 0, zb), (x1, 0, zt), r, color="steel_galv")
    for i in range(spec["rails"]):
        z = zb + (zt - zb) * i / (spec["rails"] - 1)
        kl.tube((x0, 0, z), (x1, 0, z), r if i in (0, spec["rails"] - 1) else r * 0.75, color="steel_galv")
    for i in range(spec["pickets"]):
        x = x0 + (x1 - x0) * (i + 1) / (spec["pickets"] + 1)
        kl.tube((x, 0, zb), (x, 0, zt), r * 0.6, color="steel_galv", sides=6)
    kl.tube((x0, 0, zb + 0.02), (x1, 0, zt - 0.02), r * 0.8, color="steel_galv")  # brace
    for z in (zb + 0.15, zt - 0.15):  # hinges around the hinge post
        kl.tube((hinge_x - 0.07, 0, z), (x0, 0, z), r * 1.3, color="steel_dark", sides=6)
        kl.box((hinge_x - post / 2 - 0.02, 0, z), (post + 0.03, post + 0.03, 0.05), "steel_dark", bevel=0.005)
    kl.box((x1 - 0.06, 0, lz), (0.12, 0.05, 0.07), "steel_dark", bevel=0.005)  # bolt housing
    leaf = kl.to_object("gate_leaf", "")
    set_origin(leaf, (hinge_x - post / 2 - 0.02, 0, 0))

    # latch bolt: moves along +X to lock; handle sticks out on -Y (pig/player side)
    kb = pg.Kit(pal)
    kb.tube((x1 - 0.1, 0, lz), (W / 2 + 0.05, 0, lz), 0.014, color="safety_yellow", sides=6)
    kb.tube((x1 - 0.06, 0, lz), (x1 - 0.06, -0.09, lz), 0.012, color="safety_yellow", sides=6)
    kb.box((x1 - 0.06, -0.1, lz), (0.04, 0.03, 0.04), "safety_yellow", bevel=0.006)
    bolt = kb.to_object("latch_bolt", "")
    set_origin(bolt, (x1 - 0.06, 0, lz))
    bolt_world = bolt.location.copy()
    bolt.parent = leaf
    bolt.location = bolt_world - leaf.location  # local to the hinge pivot, no parent inverse
    pg.set_provenance(leaf, pivot="hinge axis, rotates around Z (Blender) / Y (glTF)",
                      open_angle_deg=spec["open_angle_deg"])
    pg.set_provenance(bolt, pivot="slides along X", travel_m=spec["latch_travel_m"],
                      tag="tag.passage.latch")
    return [posts, leaf, bolt]


# ------------------------------------------------------------------ bale
def build_bale(spec, pal, inject):
    L, W, H = spec["length_m"], spec["width_m"], spec["height_m"]
    rnd = random.Random(spec.get("seed", 7))
    k = pg.Kit(pal)
    n = spec["flakes"]
    fl = L / n
    for i in range(n):
        x = -L / 2 + fl * (i + 0.5)
        dz = rnd.uniform(-0.01, 0.012)
        dy = rnd.uniform(-0.008, 0.008)
        k.box((x, dy, H / 2 + dz / 2), (fl * 0.97, W + rnd.uniform(-0.01, 0.01), H + dz), "straw", bevel=0.02)
    for xb in spec["twine_x"]:
        k.box((xb * L / 2, 0, H / 2), (0.018, W + 0.012, H + 0.012), spec["twine_color"], bevel=0.003)
    # tufts sticking out of the cut ends and the top for a straw silhouette
    for i in range(spec["tufts"]):
        side = rnd.choice((-1, 1))
        y = rnd.uniform(-W / 2 + 0.05, W / 2 - 0.05)
        z = rnd.uniform(0.06, H - 0.05)
        base = Vector((side * (L / 2 - 0.005), y, z))
        ln = rnd.uniform(0.04, 0.08)
        tip = base + Vector((side * ln, rnd.uniform(-0.03, 0.03), rnd.uniform(-0.02, 0.03)))
        k.tube(base, tip, 0.018, 0.002, color="straw_shadow", sides=4)
    for i in range(spec["top_tufts"]):
        base = Vector((rnd.uniform(-L / 2 + 0.05, L / 2 - 0.05), rnd.uniform(-W / 2 + 0.05, W / 2 - 0.05), H - 0.005))
        tip = base + Vector((rnd.uniform(-0.05, 0.05), rnd.uniform(-0.03, 0.03), rnd.uniform(0.03, 0.05)))
        k.tube(base, tip, 0.015, 0.002, color="straw_shadow", sides=4)
    return [k.to_object(spec["id"], inject)]


def build_drum(spec, pal, inject):
    """Sealed steel drum with rolled chimes, two swages and offset bung plugs."""
    k = pg.Kit(pal)
    r, h = spec["radius_m"], spec["height_m"]
    k.tube((0, 0, .012), (0, 0, h - .012), r, color="overall_blue", sides=16)
    for z in (0, .32 * h, .67 * h, h - .024):
        k.tube((0, 0, z), (0, 0, z + .024), r + .012, color="steel_galv", sides=16)
    for x, size in ((-.62 * r, .041), (.62 * r, .026)):
        k.tube((x, 0, h), (x, 0, h + .013), size, color="steel_dark")
        k.tube((x, 0, h + .013), (x, 0, h + .022), size * .72, color="steel_galv", sides=6)
    # Enamel stock label on the front flat of the 16-sided shell.
    y = -r * .981
    k.box((0, y, h * .5), (.102, .006, .14), "white_plastic")
    k.box((0, y - .004, h * .55), (.09, .004, .028), "heat_red")
    for i in range(3):
        k.box((-.01, y - .004, h * .5 - i * .018), (.06, .004, .006), "steel_dark", bevel=0)
    return [k.to_object(spec["id"], inject)]


def build_heat_lamp(spec, pal, inject):
    """Fixed brooder with a cantilever, reflector and bulb guard."""
    k = pg.Kit(pal)
    h, arm, r = spec["height_m"], spec["reach_m"], spec["shade_radius_m"]
    x = -arm / 2
    for s in (-1, 1):
        k.box((0, s * .23, .025), (arm + .19, .055, .05), "steel_dark")
        k.tube((x, 0, .42), (x, s * .23, .04), .014, color="steel_galv", sides=6)
    k.box((x, 0, .045), (.075, .5, .05), "steel_galv")
    k.tube((x, 0, .055), (x, 0, h), .032, color="steel_dark")
    k.tube((x, 0, h), (-x, 0, h), .024)
    k.tube((x, 0, h - .36), (x + .36, 0, h), .016, sides=6)
    k.tube((-x, 0, h), (-x, 0, h - .19), .012, color="pig_black", sides=6)
    k.tube((-x, 0, h - .13), (-x, 0, h - .24), .066, color="steel_dark")
    z = h - .39
    k.tube((-x, 0, z), (-x, 0, h - .23), r, .082, "heat_red", sides=12)
    k.tube((-x, 0, z - .02), (-x, 0, z), r + .009, color="steel_dark", sides=12)
    k.ellipsoid((-x, 0, z - .018), (.085, .085, .106), "pig_ginger")
    for dx, dy in ((1, 0), (0, 1)):
        for s in (-1, 1):
            k.tube((-x + s * dx * r * .93, s * dy * r * .93, z - .01),
                   (-x + s * dx * .09, s * dy * .09, z - .14), .008, sides=6)
        k.tube((-x - dx * .09, -dy * .09, z - .14), (-x + dx * .09, dy * .09, z - .14), .008, sides=6)
    return [k.to_object(spec["id"], inject)]


def build_feed_cart(spec, pal, inject):
    """Parked two-wheel tub with rear skids, open hopper and push bar."""
    k = pg.Kit(pal)
    l, w, r = spec["length_m"], spec["width_m"], spec["wheel_radius_m"]
    x, z = -.31 * l, 2 * r
    k.box((0, 0, z), (l, w, .05), "steel_dark")
    k.tube((x, -w * .68, r), (x, w * .68, r), .032, color="steel_galv")
    for s in (-1, 1):
        y = s * w / 2
        k.tube((x, y * .94, r), (x, y * .94, z), .035, color="steel_dark")
        k.tube((x, y * 1.04, r), (x, y * 1.28, r), r, color="pig_black", sides=12)
        k.tube((x, y * 1.03, r), (x, y * 1.30, r), r * .64, color="steel_galv")
        k.box((l * .39, y * .85, r), (.052, .052, z), "steel_dark")
        k.box((0, y, z + .215), (l, .03, .43), "overall_blue")
        k.box((s * l / 2, 0, z + .215), (.03, w, .43), "overall_blue")
        k.tube((-l / 2, y, z + .43), (l / 2, y, z + .43), .021)
        k.tube((s * l / 2, -w / 2, z + .43), (s * l / 2, w / 2, z + .43), .021)
        k.tube((l / 2, y, z + .28), (l / 2 + .24, y, z + .58), .022)
    k.tube((l / 2 + .24, -w / 2, z + .58), (l / 2 + .24, w / 2, z + .58),
           .03, color="steel_dark")
    k.box((0, 0, z + .30), (l - .026, w - .026, .035), "straw_shadow")
    return [k.to_object(spec["id"], inject)]


BUILDERS = {"trough": build_trough, "gate": build_gate, "bale": build_bale,
            "drum": build_drum, "heat_lamp": build_heat_lamp, "feed_cart": build_feed_cart}


def main():
    args = pg.parse_args([("--spec", {"required": True})])
    with open(args.spec, encoding="utf-8") as f:
        spec = json.load(f)
    pal = pg.Palette(args.palette)
    pg.reset_scene()
    objs = BUILDERS[spec["kind"]](spec, pal, args.inject)
    root = objs[0]
    pg.set_provenance(root, asset_id=spec["id"], asset_class=spec["class"], script="tools/assets/gen_prop.py",
                      spec=os.path.basename(args.spec), palette=pal.id, seed=spec.get("seed", 0))
    pg.export_glb(args.out)
    print("PG_GEN_OK", spec["id"])


if __name__ == "__main__":
    pg.run_main(main)
