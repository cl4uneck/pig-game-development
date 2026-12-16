"""D2 greybox. Run from repository root with Blender 5.2 LTS.

blender -b --factory-startup --python-exit-code 1 -P assets/source/deathclips/crush/crush.py
Append -- --check to verify the existing GLB without rebuilding or rendering.
Only the victim up to cut. Unity physics and sequence playback remain in #128.
"""
import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.anim_utils import action_get_channelbag_for_slot
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
D2 = Path("assets/source/pig").resolve()
sys.path.insert(0, str(Path("tools/anim").resolve()))
from animlib import load_rig

spec = json.loads((HERE / "clips.json").read_text())
clip, = spec["clips"]
fps = spec["fps"]
asset = HERE / (clip["id"] + ".glb")
sequence = json.loads(Path("content/deathclips/crush.none.json").read_text())


def step(kind):
    event, = [s for s in sequence["steps"] if s["type"] == kind]
    return event


squash, freeze, cut = map(step, ("squash", "freeze", "cut"))
assert sequence["victim"] == {"mode": "baked_ragdoll", "ragdoll": clip["id"]}
assert sequence["gore_level"] == "none" and sequence["seed"] == 7
assert squash["t"] == freeze["t"] == 0.6 and freeze["time_scale"] == 0
assert squash["curve"] == [[0, 1], [squash["dur"], 0.4]] and squash["dur"] == 0.1
assert freeze["t"] + freeze["dur"] == cut["t"] == 0.8
impact = round(freeze["t"] * fps)
settled = impact + round(squash["dur"] * fps)
end = round(cut["t"] * fps)
assert clip["frames"] == end and fps == 30 and not clip["loop"]


def check():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = fps
    bpy.ops.import_scene.gltf(filepath=str(asset))
    rig, = [obj for obj in scene.objects if obj.type == "ARMATURE"]
    body, = [obj for obj in scene.objects if obj.find_armature() == rig and obj.type == "MESH"]
    bones = load_rig(D2 / "rig.json")["bones"]
    assert {b.name: b.parent.name if b.parent else None for b in rig.data.bones} == {
        b["name"]: b["parent"] for b in bones
    }, "D2 hierarchy changed"
    action, = bpy.data.actions
    assert action.name == clip["id"] and rig.animation_data.action == action, action.name
    assert tuple(action.frame_range) == (0, end), tuple(action.frame_range)
    curves = action_get_channelbag_for_slot(action, rig.animation_data.action_slot).fcurves
    height_curve = curves.find('pose.bones["root"].scale', index=2)
    assert [round(k.co.x, 4) for k in height_curve.keyframe_points] == list(range(end + 1)), "missing baked samples"

    # Check rendered geometry as well as local keys. A frozen pose still changes
    # height while the presentation squash runs on its separate clock.
    for frame in range(end + 1):
        scene.frame_set(frame)
        root = rig.pose.bones["root"]
        head = rig.pose.bones["head"].matrix_basis.to_quaternion()
        if frame == 0:
            initial_head = head
        if frame == 12:
            assert initial_head.rotation_difference(head).angle > math.radians(10), "no anticipation"
        if frame < impact:
            assert abs(root.scale.z - 1) < 1e-5, "early squash"
            continue

        ev = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [ev.matrix_world @ v.co for v in ev.data.vertices]
        if frame == impact:
            frozen = points
            rotations = {b.name: b.matrix_basis.to_quaternion() for b in rig.pose.bones}
        for bone in rig.pose.bones:
            assert rotations[bone.name].rotation_difference(bone.matrix_basis.to_quaternion()).angle < 0.002, bone.name
        scale = 1 - 0.6 * min(1, (frame - impact) / (settled - impact))
        assert abs(root.scale.z - scale) < 1e-5, (frame, root.scale.z)
        error = max((p - Vector((q.x, q.y, q.z * scale))).length for p, q in zip(points, frozen))
        assert error < 1e-5, (frame, error)
        print(f"f{frame} t={frame/fps:.3f}s height={max(p.z for p in points):.4f}m "
              f"scale={scale:.2f} max_error={error:.7f}m")
    print(f"CRUSH_OK {action.name} D2 bones={len(bones)} samples={end + 1} fps={fps} cut={end/fps}s")
    return body


def ease(frame, start, stop):
    t = max(0, min(1, (frame - start) / (stop - start)))
    return t * t * (3 - 2 * t)


def build():
    # Load a disposable copy. Reuse D2's solved leg contacts from standing
    # through the brace, then remove all library actions before export.
    bpy.ops.wm.open_mainfile(filepath=str(D2 / "pig.blend"))
    scene = bpy.context.scene
    rig = bpy.data.objects["rig"]
    rig.animation_data_clear()
    rise = bpy.data.actions["getup"]
    rig.animation_data_create().action = rise
    poses = []
    for frame in range(impact + 1):
        scene.frame_set(round(rise.frame_end * (1 - ease(frame, 12, impact))))
        poses.append(({b.name: b.rotation_quaternion.copy() for b in rig.pose.bones},
                      rig.pose.bones["root"].location.copy()))
    rig.animation_data_clear()
    for old in list(bpy.data.actions):
        bpy.data.actions.remove(old)
    scene.frame_start, scene.frame_end = 0, end
    scene.render.fps = fps
    act = bpy.data.actions.new(clip["id"])
    rig.animation_data_create().action = act
    for frame in range(end + 1):
        rotations, offset = poses[min(frame, impact)]
        # Turn towards the hoofbeats, look up on the whoosh, fold the ears.
        glance = ease(frame, 1, 10) - ease(frame, 12, impact)
        listen = ease(frame, 4, 12) - ease(frame, 12, impact)
        tuck = ease(frame, 13, impact)
        turns = {
            "neck": ("Z", 9 * glance), "head": ("X", -22 * listen),
            "ear.L": ("Y", -20 * listen + 19 * tuck),
            "ear.R": ("Y", 15 * glance - 19 * tuck),
            "tail_01": ("Z", 24 * glance - 12 * tuck),
        }
        for b in rig.pose.bones:
            q = rotations[b.name]
            if b.name in turns:
                axis, degrees = turns[b.name]
                rest = b.bone.matrix_local.to_3x3()
                q = q @ (rest.inverted() @ Matrix.Rotation(math.radians(degrees), 3, axis) @ rest).to_quaternion()
            b.rotation_quaternion = q
            b.keyframe_insert("rotation_quaternion", frame=frame)
        root = rig.pose.bones["root"]
        progress = max(0, min(1, (frame - impact) / (settled - impact)))
        height = 1 + (squash["curve"][-1][1] - 1) * progress
        root.scale = (1, 1, height)
        root.location = offset * height  # squash about the soles, not the pelvis
        root.keyframe_insert("location", frame=frame)
        root.keyframe_insert("scale", frame=frame)
    for curve in action_get_channelbag_for_slot(act, rig.animation_data.action_slot).fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    scene.frame_set(0)
    # Keep D2 rig and mesh as siblings. Parenting body would produce a
    # non-root skinned mesh in glTF. The sole armature is checked on import.
    bpy.ops.export_scene.gltf(
        filepath=str(asset), export_format="GLB", export_animation_mode="ACTIONS",
        export_force_sampling=True, export_def_bones=False, export_vertex_color="ACTIVE",
        export_morph=True, export_morph_normal=False, export_yup=True)


def sheet(body):
    """Orthographic side and overhead views sampled from the reimported skin."""
    sys.path.insert(0, str(Path("tools/assets/lib").resolve()))
    import pg_toon

    scene = bpy.context.scene
    frames = (0, 12, impact, settled - 1, settled, end)
    # A small yaw reveals the snout while keeping the height comparison exact.
    side = Matrix(((0, 1, 0), (0, 0, 1), (1, 0, 0))) @ Matrix.Rotation(math.radians(14), 3, "Z")
    top = Matrix(((0, 1, 0), (-1, 0, 0), (0, 0, 1)))
    for i, frame in enumerate(frames):
        scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        mesh = bpy.data.meshes.new_from_object(body.evaluated_get(deps))
        mesh.transform(body.matrix_world)
        for y, axes in ((0.025, side), (-0.245, top)):
            pose = bpy.data.objects.new(f"f{frame}", mesh)
            scene.collection.objects.link(pose)
            pose.rotation_euler = axes.to_euler()
            pose.location = (i - 2.5, y, 0)
    body.hide_render = True
    pg_toon.setup_toon(scene, bpy.data.worlds.new("Paper"), transparent=False, bg_strength=0.91)
    scene.eevee.taa_render_samples = 12

    def ink(name, rgb):
        mat = bpy.data.materials.new(name)
        nodes = mat.node_tree.nodes
        em = nodes.new("ShaderNodeEmission")
        em.inputs[0].default_value = (*rgb, 1)
        mat.node_tree.links.new(em.outputs[0], nodes.get("Material Output").inputs[0])
        return mat

    dark = ink("Ink", (0.018, 0.04, 0.065))
    accent = ink("Teal", (0.0, 0.23, 0.215))
    rule = ink("Rule", (0.51, 0.60, 0.61))

    def text(label, x, y, size, material, align="CENTER"):
        font = bpy.data.curves.new(label, "FONT")
        font.body, font.size, font.align_x = label, size, align
        font.materials.append(material)
        obj = bpy.data.objects.new(label, font)
        scene.collection.objects.link(obj)
        obj.location = (x, y, 0.6)

    text("D2    /    CRUSH     +     POSE STUDY", -2.91, 0.62, 0.098, dark, "LEFT")
    text("ragdoll.crush_v1     /     30 FPS     /     SIDE + TOP", 2.91, 0.62, 0.071, accent, "RIGHT")
    labels = ("REST", "WHOOSH", "FREEZE", "SQUASH", "HOLD", "CUT")
    for i, (frame, label) in enumerate(zip(frames, labels)):
        x = i - 2.5
        text(label, x, -0.55, 0.083, accent if frame >= impact else dark)
        text(f"F{frame:02d}    /    {frame / fps:.3f} s", x, -0.66, 0.064, dark)
        bpy.ops.mesh.primitive_plane_add(size=1, location=(x, 0.019, -0.5))
        line = bpy.context.object
        line.scale = (0.83, 0.009, 1)
        line.data.materials.append(rule)
    bpy.ops.object.camera_add(location=(0, 0, 5))
    scene.camera = bpy.context.object
    scene.camera.data.type = "ORTHO"
    scene.camera.data.ortho_scale = 6.2
    scene.render.resolution_x, scene.render.resolution_y = 1860, 480
    scene.render.resolution_percentage = 100
    scene.render.dither_intensity = 0
    scene.render.image_settings.compression = 95
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = str(HERE / "sheet.png")
    bpy.ops.render.render(write_still=True)


if "--check" in sys.argv:
    check()
else:
    build()
    sheet(check())
