"""Blender post-bake assertions missing from the export format checks."""
import math
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path("tools/anim").resolve()))
from animlib import load_rig

arm = bpy.data.objects["rig"]
body = bpy.data.objects["body"]
template = load_rig("tools/anim/rig.pig.json")
assert set(arm.data.bones.keys()) == {bone["name"] for bone in template["bones"]}
for spec in template["bones"]:
    bone = arm.data.bones[spec["name"]]
    assert (bone.parent.name if bone.parent else None) == spec.get("parent"), bone.name
    assert bone.use_deform == spec.get("deform", True), bone.name
    assert not arm.pose.bones[bone.name].constraints, bone.name
    if spec.get("socket"):
        assert not bone.use_deform
        print("socket", bone.name, bone.parent.name, tuple(round(v, 4) for v in bone.head_local))

assert any(m.type == "ARMATURE" and m.object == arm for m in body.modifiers)
for vertex in body.data.vertices:
    weights = [g.weight for g in vertex.groups if g.weight > 0]
    assert 1 <= len(weights) <= 4 and abs(sum(weights) - 1) < 1e-5, vertex.index
    if vertex.co.z < 1e-5:
        groups = [body.vertex_groups[g.group].name for g in vertex.groups if g.weight > 0]
        assert len(groups) == 1 and "_hoof." in groups[0], vertex.index

keys = body.data.shape_keys.key_blocks
assert keys["thin"].value == keys["fat"].value == 0
# Compare the torso at the midpoint between the shoulders and hips, excluding ears.
mid = (arm.data.bones["front_upper.L"].head_local.y + arm.data.bones["hind_upper.L"].head_local.y) / 2
band = abs(arm.data.bones["hind_upper.L"].head_local.y - mid) / 2
indices = [v.index for v in body.data.vertices if abs(v.co.y - mid) < band]
widths = []
for name in ("thin", "Basis", "fat"):
    x = [keys[name].data[i].co.x for i in indices]
    widths.append(max(x) - min(x))
assert widths[0] < widths[1] < widths[2], widths
print("RIG_OK torso widths in m (thin, Basis, fat)", [round(w, 4) for w in widths])

# The one-shot must start exactly where downed loops and finish standing.
def pose(name, frame):
    arm.animation_data.action = bpy.data.actions[name]
    bpy.context.scene.frame_set(frame)
    return {bone.name: bone.matrix.copy() for bone in arm.pose.bones}


clips = {a.name: a for a in bpy.data.actions}
assert set(clips) == {"idle", "walk", "trot", "run", "eat", "sniff", "downed", "getup"}
assert {a.name for a in clips.values() if not a.use_cyclic} == {"getup"}
down = pose("downed", int(clips["downed"].frame_end))
start = pose("getup", 0)
end = pose("getup", int(clips["getup"].frame_end))
for bone in arm.data.bones:
    name = bone.name
    for a, b in ((down[name], start[name]), (end[name], bone.matrix_local)):
        assert (a.translation - b.translation).length < 0.0001, name
        angle = a.to_quaternion().rotation_difference(b.to_quaternion()).angle
        assert min(angle, math.tau - angle) < 0.002, name
print("GETUP_OK downed -> getup -> standing")
