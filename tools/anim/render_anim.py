"""Contact sheet and review reel for an animated GLB, headless (TOON preview, the same look as the model sheets).

blender --background --factory-startup --python-exit-code 1 --python render_anim.py -- \
    --asset pig.glb --clips clips.pig.json --out-dir <dir> [--frames 8] [--reel-seconds 2] [--no-reel]

Outputs in --out-dir:
  sheet.png            rows = clip x (side, 3/4 view), columns = --frames evenly spaced frames
  strip_<clip>.png     the same two rows for one clip
  reel.mp4             every clip looped for --reel-seconds in a 3/4 view (Blender's built-in FFmpeg;
                       no system ffmpeg needed), clip name and speed burned in
The ground is a 10 cm checker that is shifted by the root travel, so a sliding
foot is visible against the tiles.

Look (toolkit-fix 2026-12-09): lib/pg_toon.py, the same TOON setup render_sheet.py uses for model sheets,
so S judges motion on the same styled pig. --engine WORKBENCH keeps the old quick grey look.
Red-test hook: PG_TEST_RAISE=render_anim raises after the tiles are rendered, before sheet.png is written.
"""
import argparse
import math
import os
import sys
import time

import bpy
import bmesh
import numpy as np
from mathutils import Vector

T0 = time.time()
K = 1.0
HZ = 0.9


def parse():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--asset", required=True)
    p.add_argument("--clips", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--reel-seconds", type=float, default=2.0)
    p.add_argument("--no-reel", action="store_true")
    p.add_argument("--res", default="320x240")
    p.add_argument("--reel-res", default="640x360")
    p.add_argument("--engine", default="TOON", choices=["TOON", "WORKBENCH"])
    return p.parse_args(argv)


A = parse()
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path[1:1] = [os.path.join(HERE, "..", "lib"), os.path.join(HERE, "..", "assets", "lib")]  # toolkit / game repo
import animlib  # noqa: E402
import pg_toon  # noqa: E402


def setup(fps):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.fps = fps
    bpy.ops.import_scene.gltf(filepath=A.asset)
    for o in list(bpy.data.objects):  # glTF importer bone-shape helper
        if o.type == "MESH" and not any(m.type == "ARMATURE" for m in o.modifiers):
            bpy.data.objects.remove(o)
    arm = [o for o in bpy.data.objects if o.type == "ARMATURE"][0]
    arm.hide_render = True
    # framing scale: the pig (about 0.9 m tall, 1.2 m long) is K = 1
    global K
    pts = [o.matrix_world @ Vector(c) for o in bpy.data.objects if o.type == "MESH" for c in o.bound_box]
    global HZ
    length = max(p.y for p in pts) - min(p.y for p in pts)
    HZ = max(p.z for p in pts) - min(p.z for p in pts)
    K = max(0.5, max(length, HZ) / 1.2)
    sc.render.film_transparent = False
    sc.world = bpy.data.worlds.new("w")
    sc.world.color = (0.80, 0.84, 0.88)
    if A.engine == "WORKBENCH":
        sc.render.engine = "BLENDER_WORKBENCH"
        sh = sc.display.shading
        sh.light = "STUDIO"
        sh.color_type = "VERTEX"
        sh.show_shadows = True
        sh.shadow_intensity = 0.35
        sh.show_object_outline = True
        sh.show_cavity = True
        sh.background_type = "WORLD"
    # checker ground with colour attribute
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=60, y_segments=120, size=1.0)
    for v in bm.verts:
        v.co.x *= 3.0
        v.co.y *= 6.0
    me = bpy.data.meshes.new("ground")
    bm.to_mesh(me)
    bm.free()
    col = me.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
    for poly in me.polygons:
        c = poly.center
        dark = (math.floor(c.x / 0.1) + math.floor(c.y / 0.1)) % 2 == 0
        rgb = (0.42, 0.40, 0.36, 1) if dark else (0.62, 0.60, 0.55, 1)
        for li in poly.loop_indices:
            col.data[li].color = rgb
    ground = bpy.data.objects.new("ground", me)
    sc.collection.objects.link(ground)
    if A.engine == "TOON":  # after the ground exists: the toon material goes on every mesh
        pg_toon.setup_toon(sc, sc.world, transparent=False)  # same bands as the model sheets
        sc.eevee.taa_render_samples = 8  # flat toon bands need few samples: about 4x faster than the default
    # cameras
    side = bpy.data.objects.new("cam_side", bpy.data.cameras.new("cam_side"))
    side.data.type = "ORTHO"
    w, h = (int(x) for x in A.res.split("x"))
    side.data.ortho_scale = max(1.9 * length / 1.2, 1.25 * HZ * w / h)
    q34 = bpy.data.objects.new("cam_34", bpy.data.cameras.new("cam_34"))
    q34.data.lens = 50
    for c in (side, q34):
        sc.collection.objects.link(c)
    label = bpy.data.objects.new("label", bpy.data.curves.new("label", "FONT"))
    label.data.size = 0.09
    label.data.align_x = "LEFT"
    sc.collection.objects.link(label)
    lab_mat = bpy.data.materials.new("label")
    lab_mat.diffuse_color = (0.05, 0.05, 0.05, 1)  # Workbench
    if A.engine == "TOON":  # EEVEE: dark emission so the clip label reads on the light ground
        lab_mat.use_nodes = True
        nt = lab_mat.node_tree
        for n in list(nt.nodes):
            nt.nodes.remove(n)
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value = (0.03, 0.03, 0.03, 1)
        nt.links.new(em.outputs[0], nt.nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    label.data.materials.append(lab_mat)
    w, h = (int(x) for x in A.res.split("x"))
    sc.render.resolution_x, sc.render.resolution_y = w, h
    sc.render.resolution_percentage = 100
    return arm, ground, side, q34, label


def root_world(arm):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = arm.evaluated_get(dg)
    return arm.matrix_world @ ev.pose.bones["root"].matrix.to_translation()


def place(arm, ground, side, q34, label, cam, text, ground_shift):
    ground.location.y = ground_shift
    bpy.context.view_layer.update()
    r = root_world(arm)
    tgt = Vector((0.0, r.y - 0.05 * K, 0.47 * HZ))
    side.location = (3.0 * K, tgt.y, tgt.z + 3.0 * K * math.tan(math.radians(12)))
    side.rotation_euler = (math.radians(78), 0, math.radians(90))
    q34.location = tgt + Vector((1.9, -1.9, 0.95)) * K
    q34.rotation_euler = (tgt - q34.location).to_track_quat("-Z", "Y").to_euler()
    label.data.body = text
    if cam is side:
        label.data.size = 0.042 * side.data.ortho_scale
        o = side.data.ortho_scale
        label.location = (0.5 * K, tgt.y - 0.47 * o, tgt.z + 0.26 * o)
        label.rotation_euler = (math.radians(90), 0, math.radians(90))
    else:
        d = (tgt - q34.location).normalized()
        label.rotation_euler = q34.rotation_euler
        right = q34.matrix_world.to_3x3() @ Vector((1, 0, 0))
        up = q34.matrix_world.to_3x3() @ Vector((0, 1, 0))
        label.location = q34.location + (d * 1.2 - right * 0.4 + up * 0.25) * K
        label.data.size = 0.05 * K
    bpy.context.scene.camera = cam


def render_to(path):
    sc = bpy.context.scene
    sc.render.image_settings.file_format = "PNG"
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


def load_px(path):
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)


def save_px(arr, path):
    h, w, _ = arr.shape
    img = bpy.data.images.new(os.path.basename(path), w, h, alpha=True)
    img.pixels.foreach_set(arr.astype(np.float32).ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def _is_object_action(a):
    # FBX import of a mesh with shape keys also creates shape-key actions (slot id_root KEY): skip them
    slots = getattr(a, "slots", None)
    return not slots or any(getattr(s, "target_id_type", "OBJECT") == "OBJECT" for s in slots)


def assign(arm, act):
    arm.animation_data_create()
    arm.animation_data.action = act
    if getattr(act, "slots", None) and len(act.slots):
        obj_slots = [s for s in act.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"]
        arm.animation_data.action_slot = (obj_slots or list(act.slots))[0]


def find_action(cid):
    for a in bpy.data.actions:
        if (a.name == cid or a.name.startswith(cid + "_") or a.name.split("|")[-1] == cid) and _is_object_action(a):
            return a
    return None


def main():
    clips = animlib.load_clips(A.clips)
    fps = clips["fps"]
    os.makedirs(A.out_dir, exist_ok=True)
    tmp = os.path.join(A.out_dir, "_frames")
    os.makedirs(tmp, exist_ok=True)
    arm, ground, side, q34, label = setup(fps)
    sc = bpy.context.scene
    rows, n_rendered = [], 0
    for clip in clips["clips"]:
        act = find_action(clip["id"])
        if act is None:
            raise RuntimeError(f"action not found for clip {clip['id']!r}")
        assign(arm, act)
        f0 = int(round(act.frame_range[0]))
        n = clip["frames"]
        picks = [f0 + round(i * n / A.frames) for i in range(A.frames)]
        clip_rows = []
        for cam in (side, q34):
            tiles = []
            for i, f in enumerate(picks):
                sc.frame_set(f)
                place(arm, ground, side, q34, label, cam, f"{clip['id']}  f{f - f0:02d}", 0.0)
                path = os.path.join(tmp, f"{clip['id']}_{cam.name}_{i:02d}.png")
                render_to(path)
                n_rendered += 1
                tiles.append(load_px(path))
            clip_rows.append(np.concatenate(tiles, axis=1))
        strip = np.concatenate(clip_rows[::-1], axis=0)  # image rows are bottom-up
        save_px(strip, os.path.join(A.out_dir, f"strip_{clip['id']}.png"))
        rows.append(strip)
    sheet = np.concatenate(rows[::-1], axis=0)
    pg_toon.maybe_raise("render_anim")  # red test only
    save_px(sheet, os.path.join(A.out_dir, "sheet.png"))
    print(f"RENDER sheet {sheet.shape[1]}x{sheet.shape[0]}, {n_rendered} tiles, {time.time() - T0:.1f}s", flush=True)

    if not A.no_reel:
        t = time.time()
        reel_dir = os.path.join(tmp, "reel")
        os.makedirs(reel_dir, exist_ok=True)
        files = []
        per_clip = int(round(A.reel_seconds * fps))
        sc.render.resolution_x, sc.render.resolution_y = (int(x) for x in A.reel_res.split("x"))
        for clip in clips["clips"]:
            act = find_action(clip["id"])
            if act is None:
                raise RuntimeError(f"action not found for clip {clip['id']!r}")
            assign(arm, act)
            f0 = int(round(act.frame_range[0]))
            n = clip["frames"]
            travel = clip["speed_mps"] * n / fps
            for k in range(per_clip):
                cyc, j = divmod(k, n)
                sc.frame_set(f0 + j)
                place(arm, ground, side, q34, label, q34,
                      f"{clip['id']}  {clip['speed_mps']:.2f} m/s", cyc * travel)
                path = os.path.join(reel_dir, f"{len(files):04d}.png")
                render_to(path)
                files.append(os.path.basename(path))
        # encode with the VSE + Blender's bundled FFmpeg
        vs = bpy.data.scenes.new("reel")
        vs.render.fps = fps
        vs.render.resolution_x, vs.render.resolution_y = sc.render.resolution_x, sc.render.resolution_y
        vs.render.resolution_percentage = 100
        vs.view_settings.view_transform = "Standard"  # frames are already display-referred PNGs
        vs.view_settings.look = "None"
        ed = vs.sequence_editor_create()
        strips = ed.strips if hasattr(ed, "strips") else ed.sequences
        st = strips.new_image("frames", os.path.join(reel_dir, files[0]), 1, 1)
        for fn in files[1:]:
            st.elements.append(fn)
        vs.frame_start, vs.frame_end = 1, len(files)
        if hasattr(vs.render.image_settings, "media_type"):  # Blender 5.x
            vs.render.image_settings.media_type = "VIDEO"
        vs.render.image_settings.file_format = "FFMPEG"
        vs.render.ffmpeg.format = "MPEG4"
        vs.render.ffmpeg.codec = "H264"
        vs.render.ffmpeg.constant_rate_factor = "HIGH"
        vs.render.filepath = os.path.join(A.out_dir, "reel.mp4")
        vs.render.use_sequencer = True
        with bpy.context.temp_override(scene=vs):
            bpy.ops.render.render(animation=True, scene=vs.name)
        out = os.path.join(A.out_dir, "reel.mp4")
        cands = [f for f in os.listdir(A.out_dir) if f.startswith("reel") and f.endswith(".mp4")]
        if cands and not os.path.exists(out):
            os.rename(os.path.join(A.out_dir, cands[0]), out)
        if os.path.exists(out):  # machine check of the encoded reel
            mc = bpy.data.movieclips.load(out)
            print(f"RENDER reel_probe frames={mc.frame_duration} size={tuple(mc.size)} fps={mc.fps}", flush=True)
        print(f"RENDER reel {len(files)} frames -> {out} "
              f"({os.path.getsize(out) if os.path.exists(out) else 0} bytes) in {time.time() - t:.1f}s", flush=True)
    print(f"RENDER_OK {time.time() - T0:.1f}s", flush=True)


main()
