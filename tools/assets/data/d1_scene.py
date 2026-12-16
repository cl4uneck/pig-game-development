"""Blender 5.2: blender -b --factory-startup --python-exit-code 1 -P tools/assets/data/d1_scene.py -- OUT [--stills]

D1, Blender preview only. Read the actual LFS assets, including the scale reference.
"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

DATA = Path(__file__).resolve().parent
sys.path.insert(0, str(DATA.parent / "lib"))
import pg_style as pg
import pg_toon

SOURCE = DATA.parents[2] / "assets/source/d1"
OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
pg.reset_scene()
scene = bpy.context.scene
pal = pg.Palette(DATA / "palettes/stage1-d1.json")


def place(name, x, y, degrees=0):
    before = set(scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(SOURCE / (name + ".glb")))
    group = bpy.data.objects.new(name, None)
    scene.collection.objects.link(group)
    for obj in set(scene.objects) - before - {group}:
        if obj.parent is None:
            obj.parent = group
    group.location = (x, y, 0)
    group.rotation_euler.z = math.radians(degrees)
    return group


place("prop_gate_latch", 0, 1.18)
place("prop_heat_lamp", -1.38, .08, 12)
place("prop_straw_bale", -1.33, -.77, -14)
place("prop_feeder_trough", 1.22, -.31, 74)
place("prop_feed_cart", -1.89, 1.55, 18)
place("prop_drum", 1.79, 1.04, -23)
place("char_worker", .36, 1.97, -25)
pig = place("pig_landrace_piglet", -.17, -.51, 52)

# Repeated concrete bays and slotted drainage floor. Leave the camera path clear.
kit = pg.Kit(pal)
kit.box((0, 0, -.11), (20, 20, .12), "pig_black")
for i in range(-23, 24):
    kit.box((i * .34, 0, -.025), (.326, 15, .05), "concrete_dark")
for s in (-1, 1):
    for axis in (0, 1):
        for z, h, color in ((1.85, 3.7, "concrete_light"), (.46, .92, "steel_galv"),
                            (.98, .055, "overall_blue"), (2.43, .62, "white_plastic")):
            pos = [0, 0, z]
            pos[axis] = s * (6.2 if h > 1 else 6.16)
            size = [12.4, 12.4, h]
            size[axis] = .10
            kit.box(pos, size, color)
        for i in range(-3, 4):
            p = [i * 1.94, i * 1.94, 1.8]
            p[axis] = s * 6.04
            kit.box(p, (.17, .17, 3.6), "steel_galv")
    for x in (-3.38, -1.13, 1.13, 3.38):
        place("prop_gate_latch", x, s * 4.65, 180 if s < 0 else 0)
for x in (-5.4, -2.7, 0, 2.7, 5.4):
    kit.box((x, 0, 3.65), (.12, 13, .18), "steel_dark")
kit.to_object("Pen")

camera = bpy.data.objects.new("Overview", bpy.data.cameras.new("Overview"))
scene.collection.objects.link(camera)
scene.camera = camera
camera.data.sensor_fit = "VERTICAL"
camera.data.angle = math.radians(48)
camera.data.clip_start = .025
snout = pg.Kit(pal)
snout.ellipsoid((0, -.125, -.24), (.085, .042, .08), "pig_pink")
snout.ellipsoid((0, -.117, -.27), (.071, .036, .052), "pig_snout")
for x in (-.029, .029):
    snout.ellipsoid((x, -.089, -.27), (.010, .004, .011), "pig_black", segments=6, rings=3)
nose = snout.to_object("First-person study")
nose.parent = camera
nose.hide_render = True
material = pg_toon.setup_toon(scene, bpy.data.worlds.new("Shed"), transparent=False, bg_strength=.12)
ramp = next(n.color_ramp for n in material.node_tree.nodes if n.type == 'VALTORGB')
ramp.interpolation = 'EASE'
for element, level in zip(ramp.elements, (.82, .92, 1.)):
    element.color = (level, level, level, 1)
ramp.elements[1].position = .27
ramp.elements[2].position = .63
scene.render.resolution_x, scene.render.resolution_y = 1280, 800
scene.render.resolution_percentage = 100
scene.eevee.taa_render_samples = 8
scene.render.image_settings.file_format = "PNG"


def aim(pos, target):
    camera.location = pos
    camera.rotation_euler = (Vector(target) - Vector(pos)).to_track_quat("-Z", "Y").to_euler()


def still(name, pos, target):
    aim(pos, target)
    scene.render.filepath = str(OUT / (name + ".png"))
    bpy.ops.render.render(write_still=True)


still("overview", (.4, -3.60, 1.05), (0, 0, .65))
still("pen", (-3.15, -3.35, 2.37), (0, .28, .52))
still("piglet", (.34, -1.29, .39), (-.18, -.5, .22))
nose.hide_render = False
still("latch", (.68, .42, .62), (.89, 1.17, .68))
nose.hide_render = True

if "--stills" not in sys.argv:
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1, 240
    scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.filepath = str(OUT / "turntable.mp4")

    def orbit(sc):
        a = math.tau * (sc.frame_current - 1) / 240
        c, s = math.cos(a), math.sin(a)
        aim((.4 * c + 3.6 * s, .4 * s - 3.6 * c, 1.05 + .96 * (1 - c)), (0, 0, .65))

    bpy.app.handlers.frame_change_pre.append(orbit)
    bpy.ops.render.render(animation=True)
    clip = bpy.data.movieclips.load(scene.render.filepath)
    print("D1", clip.frame_duration, tuple(clip.size), clip.fps)
    assert clip.frame_duration == 240 and tuple(clip.size) == (1280, 800) and clip.fps == 24
