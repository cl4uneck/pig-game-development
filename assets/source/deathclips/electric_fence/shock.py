"""Run from repo root with blender -b --factory-startup --python-exit-code 1 -P <this file>.

Pass -- --check to verify the existing GLB without overwriting it.
The pose is in place. SequencePlayer owns approach motion, squash, FX and cut.
"""
import json
import sys
from math import radians
from pathlib import Path

import bpy
from bpy_extras.anim_utils import action_get_channelbag_for_slot
from mathutils import Quaternion

HERE = Path(__file__).resolve().parent
D2 = HERE.parents[1] / "pig"
SPEC = HERE.parents[3] / "content/deathclips/electric_fence.none.json"
config = json.loads((HERE / "clips.json").read_text())
clip, = config["clips"]
fps = config["fps"]
output = HERE / (clip["id"] + ".glb")


def timing():
    spec = json.loads(SPEC.read_text())
    assert spec["victim"] == {"mode": "clip", "clip": clip["id"]}
    steps = {s["type"]: s for s in spec["steps"]}
    squash, freeze = steps["squash"], steps["freeze"]
    zap, = [s for s in spec["steps"] if s.get("id") == "sfx.zap_short_01"]
    assert zap["t"] == squash["t"] and freeze["time_scale"] == 0
    assert abs(squash["t"] + squash["dur"] - freeze["t"]) < 1e-6
    assert abs(freeze["t"] + freeze["dur"] - steps["cut"]["t"]) < 1e-6
    assert fps == 30 and not clip["loop"]
    assert [s["t"] * fps for s in (zap, freeze, steps["cut"])] == [9, 18, 24]
    assert clip["frames"] == 24


def bake(arm):
    # Reuse D2's solved leg rotations by traversing the getup action backwards.
    # Sample its baked keys, then replace only the expression and tail controls.
    scene = bpy.context.scene
    arm.animation_data.action = bpy.data.actions["getup"]
    poses = []
    for frame, source, neck, head, ear, spread, tail in clip["keys"]:
        scene.frame_set(source)
        rotations = {b.name: b.rotation_quaternion.copy() for b in arm.pose.bones}
        for name, pitch, yaw in (
            ("neck", neck, 0), ("head", head, 0), ("tail_01", tail, 0),
            ("ear.L", ear, spread), ("ear.R", ear, -spread),
        ):
            # Degrees about the rig's X and Z axes, converted to rest-local axes.
            rest = arm.data.bones[name].matrix_local.to_quaternion()
            turn = Quaternion((0, 0, 1), radians(yaw)) @ Quaternion((1, 0, 0), radians(pitch))
            rotations[name] = rest.inverted() @ turn @ rest
        poses.append((frame, arm.pose.bones["root"].location.copy(), rotations))

    arm.animation_data_clear()
    for old in list(bpy.data.actions):
        bpy.data.actions.remove(old)
    action = bpy.data.actions.new(clip["id"])
    arm.animation_data_create().action = action
    for frame, location, rotations in poses:
        root = arm.pose.bones["root"]
        root.location = location
        root.keyframe_insert("location", frame=frame)
        for name, rotation in rotations.items():
            bone = arm.pose.bones[name]
            bone.rotation_quaternion = rotation
            bone.keyframe_insert("rotation_quaternion", frame=frame)
    bag = action_get_channelbag_for_slot(action, arm.animation_data.action_slot)
    for curve in bag.fcurves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
    action.use_cyclic = False
    scene.frame_start, scene.frame_end = 0, clip["frames"]
    scene.frame_set(0)


def sample(arm):
    # Skin transforms are independent of bone roll chosen by the glTF importer.
    result = []
    for frame in range(clip["frames"] + 1):
        bpy.context.scene.frame_set(frame)
        result.append({b.name: b.matrix @ b.bone.matrix_local.inverted() for b in arm.pose.bones})
    return result


def hierarchy(arm):
    return {b.name: b.parent.name if b.parent else None for b in arm.data.bones}


def max_delta(a, b):
    return max(abs(x - y) for name in a for rows in zip(a[name], b[name]) for x, y in zip(*rows))


def verify(expected, parents, tip):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = fps
    bpy.ops.import_scene.gltf(filepath=str(output))
    arm, = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    assert hierarchy(arm) == parents
    action, = bpy.data.actions
    assert action.name == clip["id"] and not action.use_cyclic, action.name
    assert tuple(action.frame_range) == (0, clip["frames"]), tuple(action.frame_range)
    arm.animation_data.action = action
    if getattr(action, "slots", None) and len(action.slots):
        obj_slots = [s for s in action.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"]
        arm.animation_data.action_slot = (obj_slots or list(action.slots))[0]
    actual = sample(arm)
    error = max(max_delta(ref, got) for ref, got in zip(expected, actual))
    assert error < 1e-4, error
    # A missing impact or a moving hold can otherwise pass a generic gait check.
    heights = [(actual[f]["snout"] @ tip).z for f in (9, 12, 18)]
    assert heights[1] > max(heights[0], heights[2]) + 0.05, heights
    for frame in range(19, 25):
        assert max_delta(actual[18], actual[frame]) < 1e-5, frame
    print(f"SHOCK_OK {action.name} bones={len(parents)} 0..24 @ {fps} fps, "
          f"0.8 s, freeze=18..24, max_skin_error={error:.2g}, "
          f"snout_z_m(9,12,18)={[round(h, 3) for h in heights]}")


timing()
bpy.ops.wm.open_mainfile(filepath=str(D2 / "pig.blend"))
rig = bpy.data.objects["rig"]
assert bpy.context.scene.render.fps == fps
bake(rig)
reference = sample(rig)
parents = hierarchy(rig)
if "--check" not in sys.argv:
    bpy.context.scene.frame_set(0)
    bpy.ops.export_scene.gltf(
        filepath=str(output), export_format="GLB", export_animation_mode="ACTIONS",
        export_force_sampling=True, export_def_bones=False, export_vertex_color="ACTIVE",
        export_morph=True, export_morph_normal=False, export_yup=True)
verify(reference, parents, rig.data.bones["snout"].tail_local.copy())
