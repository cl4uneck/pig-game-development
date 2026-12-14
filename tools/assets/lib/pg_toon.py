"""One TOON preview setup for every Blender render of the toolkit (model sheets, lineups, anim sheets, reels).

TOON = EEVEE preview of the planned in-game look (ADR-005: toon or unlit; art-3d B2 PigToon):
lit side = exact palette colour (vertex colour), 2 darker bands, one sun with shadows, no textures,
no outlines. It is a Blender preview, not the URP shader: S judges style on it only until probe 2.5
brings URP captures.

Used by render_sheet.py (models) and anim/render_anim.py (animation), so a rigged pig and the
model pig are judged on the same look (toolkit-critic-tools finding, fixed 2026-12-09).
"""
import math
import os

import bpy


def setup_toon(scene, world, transparent=True, bg_strength=0.35):
    """Set EEVEE + sun + the toon material on every mesh object in the file. Returns the material."""
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.film_transparent = transparent
    scene.view_settings.view_transform = "Standard"  # palette colours as authored (no AgX/Filmic)
    scene.view_settings.look = "None"
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (1, 1, 1, 1)
    bg.inputs[1].default_value = bg_strength
    scene.world = world
    sun = bpy.data.lights.new("Sun", "SUN")
    sun.energy = 4.0
    sun.angle = math.radians(3)
    so = bpy.data.objects.new("Sun", sun)
    scene.collection.objects.link(so)
    so.rotation_euler = (math.radians(40), math.radians(-10), math.radians(30))
    toon = bpy.data.materials.new("PG_ToonPreview")
    toon.use_nodes = True
    nt = toon.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    s2r = nt.nodes.new("ShaderNodeShaderToRGB")
    bw = nt.nodes.new("ShaderNodeRGBToBW")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = 0.0, (0.62, 0.62, 0.66, 1)
    el[1].position, el[1].color = 0.55, (1, 1, 1, 1)
    mid = el.new(0.22)
    mid.color = (0.80, 0.80, 0.83, 1)
    vc = nt.nodes.new("ShaderNodeVertexColor")
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 1.0
    em = nt.nodes.new("ShaderNodeEmission")
    outn = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(diff.outputs[0], s2r.inputs[0])
    nt.links.new(s2r.outputs["Color"], bw.inputs[0])
    nt.links.new(bw.outputs[0], ramp.inputs[0])
    nt.links.new(vc.outputs["Color"], mix.inputs["A"])
    nt.links.new(ramp.outputs["Color"], mix.inputs["B"])
    nt.links.new(mix.outputs["Result"], em.inputs["Color"])
    nt.links.new(em.outputs[0], outn.inputs["Surface"])
    toon.use_backface_culling = True  # like Unity: inverted faces show up as holes
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.data.materials.clear()
            o.data.materials.append(toon)
    return toon


def maybe_raise(step):
    """Red-test hook: PG_TEST_RAISE=<step> makes that Blender step raise a Python exception
    just before it writes its main output. Used only by the red runs that prove a crash turns
    the step red (exit code non-zero AND output missing)."""
    if os.environ.get("PG_TEST_RAISE", "") == step:
        raise RuntimeError(f"planted defect: PG_TEST_RAISE={step}")
