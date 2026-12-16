"""From repo root: blender -b --factory-startup --python-exit-code 1 --python assets/source/deathclips/fight/build.py

Append -- --check to read back the existing GLB only. Never save the D2 file.
"""
import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras import anim_utils
from mathutils import Euler, Matrix, Vector

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
D2 = REPO / "assets/source/pig"
sys.path.insert(0, str(REPO / "tools/anim"))
import animlib

spec = animlib.load_clips(HERE / "clips.json")
clip, = spec["clips"]
fps = spec["fps"]
name = clip["id"]
out = HERE / (name + ".glb")
sequence = json.loads((REPO / "content/deathclips/fight.none.json").read_text())
rig = animlib.load_rig(D2 / "rig.json")


def check_timing():
    freeze, = (s for s in sequence["steps"] if s["type"] == "freeze")
    cut, = (s for s in sequence["steps"] if s["type"] == "cut")
    assert sequence["victim"] == {"mode": "clip", "clip": name}
    assert fps == 30 and clip["loop"] is False
    assert freeze["t"] * fps == 18 and freeze["time_scale"] == 0
    assert freeze["t"] + freeze["dur"] == cut["t"] == clip["frames"] / fps == 0.8


# Frame, forward cm, root height cm, pelvis pitch, neck, head tilt, ear flick,
# foreleg reach, hindleg reach, outward fan, tail. Angles in degrees.
# The supporting point switches from hooves to belly. No squash baked into D2.
POSES = [
    (0,   0,    0,  0,   0,   0,   0,  0,  0,  0,   0),
    (3,   0,    0,  0, -13, -12,  22,  0,  0,  0,  14),
    (7,   0,    0,  0,   2,  -3,  -6,  0,  0,  0,  -6),
    (9,   0,    0,  0,   8,  -9, -14,  0,  0,  0, -14),
    (10,  1,  3.2, -3,  -3,  -9,  -6, 12,  6,  2,  -8),
    (12,  4,  6.0, -4, -10, -10,  25, 38, 29, 10,  19),
    (14,  7,  2.5,  5,  -7, -16,  35, 54, 53, 14,  26),
    (16, 10, -6.0,  8,  -5, -19,  18, 68, 64, 18,  15),
    (17, 12,  -16,  1,  -2, -16, -12, 74, 74, 19, -10),
]


def pose(frame):
    for a, b in zip(POSES, POSES[1:]):
        if frame <= b[0]:
            u = (frame - a[0]) / (b[0] - a[0])
            return [x + u * (y - x) for x, y in zip(a[1:], b[1:])]
    return POSES[-1][1:]


def floor_z(body):
    evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return min((evaluated.matrix_world @ v.co).z for v in evaluated.data.vertices)


def build():
    bpy.ops.wm.open_mainfile(filepath=str(D2 / "pig.blend"))
    arm, body = bpy.data.objects["rig"], bpy.data.objects["body"]
    arm.animation_data_clear()
    for old in list(bpy.data.actions):
        bpy.data.actions.remove(old)
    scene = bpy.context.scene
    scene.render.fps = fps
    scene.frame_start, scene.frame_end = 0, clip["frames"]
    bones = arm.pose.bones
    for bone in bones:
        bone.matrix_basis = Matrix.Identity(4)
        bone.rotation_mode = "QUATERNION"

    def turn(key, pitch=0, roll=0, yaw=0):
        # Express anatomical rotations in D2 rest axes, independent of bone roll.
        rest = bones[key].bone.matrix_local.to_quaternion()
        rotation = Euler(tuple(map(math.radians, (pitch, roll, yaw)))).to_quaternion()
        bones[key].rotation_quaternion = rest.inverted() @ rotation @ rest

    action = bpy.data.actions.new(name)
    arm.animation_data_create().action = action
    for f in range(clip["frames"] + 1):
        advance, height, pitch, neck, tilt, ear, front, hind, fan, tail = pose(f)
        turn("pelvis", pitch)
        turn("neck", neck)
        turn("head", roll=tilt, yaw=tilt * 0.45)
        turn("tail_01", tail)
        for side, sign in ((".L", 1), (".R", -1)):
            turn("ear" + side, ear, sign * ear * 0.45)
            turn("front_upper" + side, -front * 0.85, -sign * fan)
            turn("front_lower" + side, -front * 0.15)
            turn("hind_upper" + side, hind * 0.80, -sign * fan)
            turn("hind_lower" + side, hind * 0.20)
        root = bones["root"]
        root.location = (0, advance / 100, height / 100)
        bpy.context.view_layer.update()
        root.location.z -= min(0, floor_z(body))
        root.keyframe_insert("location", frame=f)
        for bone in bones:
            bone.keyframe_insert("rotation_quaternion", frame=f)

    bag = anim_utils.action_get_channelbag_for_slot(action, arm.animation_data.action_slot)
    for curve in bag.fcurves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
    action.use_cyclic = False
    scene.frame_set(0)
    bpy.ops.export_scene.gltf(
        filepath=str(out), export_format="GLB", export_animation_mode="ACTIONS",
        export_force_sampling=True, export_def_bones=False, export_anim_single_armature=True,
        export_vertex_color="ACTIVE", export_morph=True, export_morph_normal=False,
        export_yup=True,
    )


def verify():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = fps
    bpy.ops.import_scene.gltf(filepath=str(out))
    arm, = (o for o in scene.objects if o.type == "ARMATURE")
    body, = (o for o in scene.objects if any(m.type == "ARMATURE" for m in o.modifiers))
    actual = {b.name: b.parent.name if b.parent else None for b in arm.data.bones}
    assert actual == {b["name"]: b.get("parent") for b in rig["bones"]}
    for b in rig["bones"]:
        assert (arm.data.bones[b["name"]].head_local - Vector(b["head"])).length < 1e-5, b["name"]
    action, = bpy.data.actions
    assert action.name == name and not action.use_cyclic
    assert tuple(action.frame_range) == (0, clip["frames"]), action.frame_range[:]
    arm.animation_data.action = action
    arm.animation_data.action_slot = action.slots[0]
    bones = arm.pose.bones
    heights = {}
    for f in range(clip["frames"] + 1):
        scene.frame_set(f)
        heights[f] = bones["chest"].head.z
        matrices = [v for bone in bones for row in bone.matrix for v in row]
        assert all(map(math.isfinite, matrices))
        if f == 17:
            impact = matrices
            assert abs(floor_z(body)) < 0.001
            # Contact under the centre of the torso, not just a lowered hoof.
            skin = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
            centre = bones["spine_01"].head
            assert any(abs(v.co.x - centre.x) < 0.02 and abs(v.co.y - centre.y) < 0.06
                       and abs(v.co.z) < 0.001 for v in skin.data.vertices)
        if f >= 18:
            assert max(abs(x - y) for x, y in zip(impact, matrices)) < 1e-5, f
    assert heights[12] > heights[0] + 0.04 and heights[17] < heights[0] - 0.08, heights
    print(f"FIGHT_OK {name} bones={len(actual)} frames=0..24 fps={fps} duration=0.8s "
          f"chest_z_m={[round(heights[f], 3) for f in (0, 12, 17)]} hold=17..24")
    return body


check_timing()
if "--check" not in sys.argv:
    build()
body = verify()
if "--check" not in sys.argv:
    sys.path.insert(0, str(HERE))
    from preview import render_sheet
    render_sheet(body, sequence["camera"]["offset_m"], HERE / "sheet.png")
