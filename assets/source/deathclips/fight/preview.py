"""Contact sheet made from the six evaluated poses in the reimported GLB."""
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools/assets/lib"))
import pg_toon


def render_sheet(body, direction, path):
    scene = bpy.context.scene
    camera = bpy.data.cameras.new("Contact sheet")
    scene.camera = cam = bpy.data.objects.new("Camera", camera)
    scene.collection.objects.link(cam)
    camera.type = "ORTHO"
    camera.ortho_scale = 3.15
    view = Vector(direction).normalized()
    orient = view.to_track_quat("Z", "Y")
    cam.rotation_euler = orient.to_euler()
    target = Vector((0, -0.035, 0.16))
    cam.location = target + view * 6
    right = orient @ Vector((1, 0, 0))
    up = orient @ Vector((0, 1, 0))
    back = Vector((-view.x, -view.y, 0)).normalized()
    ink = bpy.data.materials.new("Ink")
    ink.use_nodes = True
    nodes = ink.node_tree.nodes
    text_shader = nodes.new("ShaderNodeEmission")
    text_shader.inputs["Color"].default_value = (0.025, 0.07, 0.09, 1)
    ink.node_tree.links.new(text_shader.outputs[0], nodes["Material Output"].inputs[0])

    for i, (frame, label) in enumerate([(0, "Start"), (9, "Thump"), (12, "Lift"),
                                        (16, "Drop"), (18, "Freeze"), (24, "Cut")]):
        x, y = (i % 3 - 1) * 1.05, 0.3675 if i < 3 else -0.3675
        scene.frame_set(frame)
        obj = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = bpy.data.meshes.new_from_object(obj)
        snapshot = bpy.data.objects.new(label, mesh)
        scene.collection.objects.link(snapshot)
        snapshot.matrix_world = obj.matrix_world.copy()
        snapshot.location += right * x + back * (y / view.z)
        font = bpy.data.curves.new(label, "FONT")
        font.body = f"{frame:02d}   /   {frame / 30:.2f} s     {label.upper()}"
        font.align_x, font.size = "CENTER", 0.044
        font.materials.append(ink)
        text = bpy.data.objects.new(label, font)
        scene.collection.objects.link(text)
        text.rotation_euler = cam.rotation_euler
        text.location = target + right * x + up * (y - 0.31) + view * 3
        text.visible_shadow = False

    body.hide_render = True
    bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, -0.001))
    floor = bpy.context.object.data
    colors = floor.color_attributes.new("Color", "BYTE_COLOR", "CORNER")
    for element in colors.data:
        element.color = (0.66, 0.78, 0.78, 1)
    pg_toon.setup_toon(scene, bpy.data.worlds.new("Studio"), transparent=False)
    scene.render.resolution_x, scene.render.resolution_y = 1200, 560
    scene.render.resolution_percentage = 100
    scene.render.dither_intensity = 0
    scene.render.image_settings.compression = 95
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
