"""Convert the greybox death-clip victim GLBs (2.7.2) to FBX for Unity (2.7, #128).

Unity 6000.3 has no glTF importer in this project, so the existing pose probes are re-exported
as FBX with the baked one-shot action. No geometry or keys are edited: import -> export only.

Run from the repository root (after `git lfs pull`):
  blender -b --factory-startup --python-exit-code 1 -P game/Tools/deathclip/glb_to_fbx.py
"""
import os
import sys

import bpy

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
OUT_DIR = os.path.join(REPO, "game", "Assets", "Presentation", "DeathClips", "Victims")
FPS = 30  # clips.v1 fps of all three probes
SOURCES = [
    "assets/source/deathclips/electric_fence/pig.death_shock.glb",
    "assets/source/deathclips/crush/ragdoll.crush_v1.glb",
    "assets/source/deathclips/fight/pig.death_fight_knockdown.glb",
]


def convert(rel):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = FPS
    scene.render.fps_base = 1.0
    bpy.ops.import_scene.gltf(filepath=os.path.join(REPO, rel))
    rig = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.parent == rig]
    if not meshes:
        raise SystemExit(f"{rel}: no skinned mesh under the rig")
    action = rig.animation_data.action
    start, end = (int(round(v)) for v in action.frame_range)
    scene.frame_start, scene.frame_end = start, end
    # Bone-shape widgets that the glTF importer creates are not exported.
    for obj in bpy.data.objects:
        obj.select_set(obj == rig or obj in meshes)
    name = action.name
    out = os.path.join(OUT_DIR, name + ".fbx")
    bpy.ops.export_scene.fbx(
        filepath=out,
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_UNITS",
        axis_forward="-Z",
        axis_up="Y",
        add_leaf_bones=False,
        use_armature_deform_only=False,
        bake_anim=True,
        bake_anim_use_all_bones=True,
        bake_anim_use_nla_strips=False,
        bake_anim_use_all_actions=False,
        bake_anim_force_startend_keying=True,
        bake_anim_step=1.0,
        bake_anim_simplify_factor=0.0,
        path_mode="STRIP",
    )
    print(f"FBX_OK {name} frames={start}..{end} fps={FPS} bones={len(rig.data.bones)} -> {os.path.relpath(out, REPO)}")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for rel in SOURCES:
        convert(rel)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # non-zero exit for --python-exit-code
        print(f"FBX_FAIL {exc}", file=sys.stderr)
        raise
