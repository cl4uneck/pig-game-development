"""4-view contact sheet for one or more GLB files (draft, toolkit 2026-12-09).

Renders the EXPORTED file (import back), not the generator scene:
  front, side (from the model's right), top (orthographic) and a 3/4 perspective,
  plus a header (id, tris, size) and a palette strip (used colours tall, unused short).

blender --background --factory-startup --python-exit-code 1 --python render_sheet.py -- \
    --glb a.glb [--glb b.glb ...] --palette data/palettes/stage1.json --out sheet.png \
    [--title "text"] [--engine BLENDER_WORKBENCH|TOON] [--view-px 512] [--lineup]

--lineup puts all GLBs in a row (left to right, 0.3 m gaps) with 1 m scale blocks, for size comparison.
"""
import argparse
import json
import math
import os
import sys
import shutil
import tempfile
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import pg_toon  # noqa: E402

argv = sys.argv[sys.argv.index("--") + 1:]
ap = argparse.ArgumentParser()
ap.add_argument("--glb", action="append", required=True)
ap.add_argument("--palette", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--title", default="")
ap.add_argument("--engine", default="BLENDER_WORKBENCH")
ap.add_argument("--view-px", type=int, default=512)
ap.add_argument("--lineup", action="store_true")
ap.add_argument("--views", default="front,side,top,persp")
ap.add_argument("--step-name", default="sheet", help="sheet | lineup | contact_sheet (log label and red-test hook PG_TEST_RAISE)")
A = ap.parse_args(argv)

t0 = time.time()
pal = json.load(open(A.palette, encoding="utf-8"))
PAL = [tuple(int(c["hex"].lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)) for c in pal["colors"]]

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.view_settings.view_transform = "Standard"   # show palette colours as authored (no AgX/Filmic)
sc.view_settings.look = "None"

# ---------------------------------------------------------------- import
groups = []
for path in A.glb:
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    groups.append((path, new))


def bbox(objs):
    mn, mx = Vector((1e9,) * 3), Vector((-1e9,) * 3)
    for o in objs:
        if o.type != "MESH":
            continue
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            mn = Vector(map(min, mn, w))
            mx = Vector(map(max, mx, w))
    return mn, mx


bpy.context.view_layer.update()
if A.lineup:
    x = 0.0
    for path, objs in groups:
        roots = [o for o in objs if o.parent is None]
        mn, mx = bbox(objs)
        for r in roots:
            r.location.x += x - mn.x
        bpy.context.view_layer.update()
        x += (mx.x - mn.x) + 0.3

meshes = [o for _, objs in groups for o in objs if o.type == "MESH"]
used = set()
tris = 0
for o in meshes:
    me = o.data
    tris += sum(len(p.vertices) - 2 for p in me.polygons)
    if me.color_attributes:
        attr = me.color_attributes[0]
        me.color_attributes.active_color = attr
        n = len(attr.data)
        buf = np.zeros(n * 4, dtype=np.float32)
        attr.data.foreach_get("color_srgb", buf)
        cols = np.unique(np.round(buf.reshape(-1, 4)[:, :3] * 255).astype(int), axis=0)
        for c in cols:
            d = [sum((c[k] / 255 - p[k]) ** 2 for k in range(3)) for p in PAL]
            used.add(int(np.argmin(d)))
mn, mx = bbox(meshes)
size = mx - mn
ctr = (mn + mx) / 2


def make_color_attr(me, rgb):
    a = me.color_attributes.new("Color", "BYTE_COLOR", "CORNER")
    for d in a.data:
        d.color_srgb = (*rgb, 1.0)
    me.color_attributes.active_color = a


# ground plane and 1 m scale blocks (lineup)
bpy.ops.mesh.primitive_plane_add(size=max(size.x, size.y) * 4 + 4, location=(ctr.x, ctr.y, 0))
ground = bpy.context.active_object
make_color_attr(ground.data, (0.86, 0.86, 0.84))
if A.lineup:
    for i in range(int(math.ceil(size.x)) + 1):
        bpy.ops.mesh.primitive_cube_add(size=1, location=(mn.x + i + 0.5, mn.y - 0.6, 0.01))
        b = bpy.context.active_object
        b.scale = (1, 0.15, 0.02)
        make_color_attr(b.data, (0.25, 0.25, 0.25) if i % 2 == 0 else (0.95, 0.95, 0.95))

# ---------------------------------------------------------------- render setup
sc.render.engine = A.engine if A.engine != "TOON" else "BLENDER_EEVEE"
sc.render.resolution_x = sc.render.resolution_y = A.view_px
sc.render.film_transparent = False
world = bpy.data.worlds.new("W")
sc.world = world
world.color = (0.93, 0.93, 0.95)
if A.engine == "BLENDER_WORKBENCH":
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "VERTEX"
    sh.show_shadows = True
    sh.shadow_intensity = 0.35
    sh.show_object_outline = True
    sh.object_outline_color = (0.15, 0.15, 0.15)
    sh.show_cavity = False
    sh.show_backface_culling = True  # like Unity: inverted faces show up as holes
    sc.display.light_direction = (0.45, -0.55, 0.7)
    sc.display.render_aa = "8"
else:
    # TOON: the shared preview look (lib/pg_toon.py), the same one render_anim.py uses for anim sheets
    pg_toon.setup_toon(sc, world, transparent=True)

cam_data = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_data)
sc.collection.objects.link(cam)
sc.camera = cam
tmp = tempfile.mkdtemp(prefix="pg_sheet_")
try:


    def look_at(obj, target):
        d = Vector(target) - obj.location
        obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


    def render_view(name):
        R = max(size.length / 2, 0.05)
        if name == "persp":
            cam_data.type = "PERSP"
            cam_data.lens = 50
            fov = cam_data.angle
            dist = R / math.sin(fov / 2) * 1.05
            d = Vector((0.75, -1.0, 0.65)).normalized()
            cam.location = ctr + d * dist
            look_at(cam, ctr)
        else:
            cam_data.type = "ORTHO"
            if name == "front":   # model faces -Y in Blender: look from -Y
                d, extent = Vector((0, -1, 0)), max(size.x, size.z)
            elif name == "side":  # from the model's right (+X)
                d, extent = Vector((1, 0, 0)), max(size.y, size.z)
            else:
                d, extent = Vector((0, 0, 1)), max(size.x, size.y)
            cam_data.ortho_scale = extent * 1.18 + 0.02
            cam.location = ctr + d * (R * 3 + 1)
            if name == "top":
                cam.rotation_euler = (0, 0, 0)
            else:
                look_at(cam, ctr)
        cam_data.clip_start = 0.01
        cam_data.clip_end = R * 10 + 10
        path = os.path.join(tmp, name + ".png")
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(path)
        px = np.array(img.pixels[:], dtype=np.float32).reshape(img.size[1], img.size[0], 4)
        if sc.render.film_transparent:
            a = px[:, :, 3:4]
            px[:, :, :3] = px[:, :, :3] * a + np.array([0.93, 0.93, 0.95]) * (1 - a)
            px[:, :, 3] = 1
        return px  # bottom-up rows


    views = A.views.split(",")
    tiles = [render_view(v) for v in views]

    # ---------------------------------------------------------------- header text (separate render)
    def render_text(text, w, h):
        s2 = bpy.data.scenes.new("Header")
        s2.render.engine = "BLENDER_WORKBENCH"
        s2.render.resolution_x, s2.render.resolution_y = w, h
        s2.view_settings.view_transform = "Standard"
        w2 = bpy.data.worlds.new("W2")
        w2.color = (1, 1, 1)
        s2.world = w2
        s2.display.shading.light = "FLAT"
        s2.display.shading.color_type = "SINGLE"
        s2.display.shading.single_color = (0.05, 0.05, 0.05)
        cu = bpy.data.curves.new("T", "FONT")
        cu.body = text
        cu.size = 1.0
        cu.align_y = "CENTER"
        to = bpy.data.objects.new("T", cu)
        s2.collection.objects.link(to)
        cd = bpy.data.cameras.new("C2")
        cd.type = "ORTHO"
        co = bpy.data.objects.new("C2", cd)
        s2.collection.objects.link(co)
        s2.camera = co
        cd.ortho_scale = max(len(text) * 0.62, 1.0)
        co.location = (cd.ortho_scale / 2 - 0.3, 0, 10)
        p = os.path.join(tmp, "header.png")
        s2.render.filepath = p
        bpy.ops.render.render(write_still=True, scene=s2.name)
        img = bpy.data.images.load(p)
        return np.array(img.pixels[:], dtype=np.float32).reshape(img.size[1], img.size[0], 4)


    V = A.view_px
    cols = 2 if len(tiles) > 1 else 1
    rows = int(math.ceil(len(tiles) / cols))
    W = V * cols
    HEAD = 48
    STRIP = 40
    canvas = np.ones((HEAD + V * rows + STRIP, W, 4), dtype=np.float32)
    # tiles: top-left origin layout, numpy rows bottom-up -> fill from top
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        y0 = STRIP + (rows - 1 - r) * V
        canvas[y0:y0 + V, c * V:(c + 1) * V] = t
        canvas[y0:y0 + V, c * V:c * V + 1] = (0.6, 0.6, 0.6, 1)
        canvas[y0:y0 + 1, c * V:(c + 1) * V] = (0.6, 0.6, 0.6, 1)
    # palette strip: 16 swatches, used = full height, unused = 30%
    sw = W / len(PAL)
    for i, rgb in enumerate(PAL):
        hgt = STRIP - 6 if i in used else int(STRIP * 0.3)
        canvas[3:3 + hgt, int(i * sw) + 2:int((i + 1) * sw) - 2, :3] = rgb
    title = A.title or os.path.basename(A.glb[0]).replace(".glb", "")
    text = f"{title}  |  tris {tris}  |  size m {size.x:.2f} x {size.y:.2f} x {size.z:.2f} (W x L x H)  |  {','.join(views)}  |  Blender preview, not URP"
    try:
        head = render_text(text, W, HEAD)
        canvas[HEAD * 0 + STRIP + V * rows:, :] = head[:HEAD, :W]
    except Exception as e:  # header is cosmetic; never fail the sheet because of it
        print("PG_HEADER_SKIPPED", e)

    pg_toon.maybe_raise(A.step_name)  # red test only: a crash here must leave no PNG and a non-zero exit
    out = bpy.data.images.new("sheet", W, canvas.shape[0], alpha=False)
    out.pixels[:] = canvas.ravel()
    out.filepath_raw = A.out
    out.file_format = "PNG"
    os.makedirs(os.path.dirname(os.path.abspath(A.out)), exist_ok=True)
    out.save()
    print(f"PG_SHEET_OK out={A.out} tris={tris} used={sorted(used)} seconds={time.time() - t0:.2f}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
