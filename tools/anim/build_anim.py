"""Build a rigged, animated creature from rig.v1 + clips.v1 JSON, headless.

blender --background --factory-startup --python-exit-code 1 --python build_anim.py -- \
    --rig rig.pig.json --clips clips.pig.json --out-dir <dir> --name pig [--defect none] [--no-fbx]
    [--body-glb pig_body.glb]   # one body pipeline: skin the gen_pig mesh (rig from fit_rig.py)

--body-glb (toolkit-fix 2026-12-09): the body is the styled gen_pig GLB (stage palette, thin/fat
shape keys) instead of the voxel primitives below. The rig must come from fit_rig.py so the bones
sit inside that body. Shape keys survive skinning and export as glTF morph targets with weight 0.

Pipeline: primitives from the rig spec -> voxel remesh -> decimate -> palette vertex
colours -> armature from the spec -> automatic (heat) weights, <= 4 influences ->
leg IK (Blender IK constraint + hoof copy-rotation driven by gait targets) and FK
oscillators -> bake every frame to rotation keys (location only on root) -> remove
helpers -> GLB + FBX + .blend + build-report.json.

--defect seeds one known error so anim_check.py can be shown to go red:
  slide        planted feet travel at 70% of body speed (foot sliding)
  loop         last frame of every loop clip gets +6 deg on spine_02 (open loop)
  penetration  feet are planted 3 cm below the ground
  unweighted   25 vertices lose all weights
  bones        10 extra deform bones (rig over budget)
  nomorph      (--body-glb only) the thin/fat shape keys are dropped before export
  cross        the left feet are planted on the right side of the body (legs cross)

Red-test hook: PG_TEST_RAISE=build_anim raises after the .blend is saved and before the GLB export
(the step must go red and leave no GLB). build-report.json carries the weight stats measured on the
.blend (unweighted_verts, max_influences): anim_check --build-report uses them for GLB/FBX.
"""
import argparse
import hashlib
import json
import math
import os
import sys
import time

import bpy
import bmesh
from mathutils import Matrix, Vector, Quaternion

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path[1:1] = [os.path.join(HERE, "..", "lib"), os.path.join(HERE, "..", "assets", "lib")]  # toolkit / game repo
import animlib  # noqa: E402
import pg_toon  # noqa: E402

T0 = time.time()
LOG = []


def log(msg):
    line = f"[{time.time() - T0:7.2f}s] {msg}"
    LOG.append(line)
    print(line, flush=True)


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--rig", required=True)
    p.add_argument("--clips", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--name", default="creature")
    p.add_argument("--defect", default="none",
                   choices=["none", "slide", "loop", "penetration", "unweighted", "bones", "nomorph", "cross"])
    p.add_argument("--body-glb", default=None, help="skin this gen_pig GLB instead of building primitives")
    p.add_argument("--no-fbx", action="store_true")
    p.add_argument("--tris-target", type=int, default=3800)
    return p.parse_args(argv)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


# ---------------------------------------------------------------- mesh

def align_z(direction):
    """Rotation matrix taking +Z to direction."""
    d = Vector(direction).normalized()
    return d.to_track_quat("Z", "Y").to_matrix().to_4x4()


def _seg(p, a, b, r1, r2):
    ab = b - a
    t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-12)))
    return (p - (a + ab * t)).length - (r1 + (r2 - r1) * t)


def _box(q, half):
    d = Vector((abs(q.x) - half[0], abs(q.y) - half[1], abs(q.z) - half[2]))
    outside = Vector((max(d.x, 0), max(d.y, 0), max(d.z, 0))).length
    return outside + min(max(d.x, d.y, d.z), 0.0)


def part_sdf(p, part, bones):
    """Approximate signed distance from p to one primitive (deterministic, no BVH)."""
    t = part["type"]
    if t == "ellipsoid":
        c, r = Vector(part["center"]), part["radii"]
        q = Vector(((p.x - c.x) / r[0], (p.y - c.y) / r[1], (p.z - c.z) / r[2]))
        return (q.length - 1.0) * min(r)
    if t == "box":
        return _box(p - Vector(part["center"]), [x / 2 for x in part["size"]])
    if t in ("cone", "capsule", "bonebox"):
        if t == "cone":
            a, b = Vector(part["a"]), Vector(part["b"])
        else:
            a, b = Vector(bones[part["bone"]]["head"]), Vector(bones[part["bone"]]["tail"])
        if t == "bonebox":
            ext = part.get("extend", 0.0)
            d = (b - a).normalized()
            a, b = a - d * ext, b + d * ext
            m = Matrix.Translation((a + b) / 2) @ align_z(b - a)
            return _box(m.inverted() @ p, [part["w"] / 2, part["d"] / 2, (b - a).length / 2])
        q = p
        if "flatten" in part:
            n = Vector(part.get("flatten_normal", (1, 0, 0))).normalized()
            mid = (a + b) / 2
            v = q - mid
            q = mid + v + n * (v.dot(n) * (1.0 / part["flatten"] - 1.0))
        return _seg(q, a, b, part["r1"], part["r2"])
    raise ValueError(t)


def build_body(rig):
    mesh_spec = rig["mesh"]
    palette = mesh_spec["palette"]
    colors = list(palette.keys())
    bones = {b["name"]: b for b in rig["bones"]}
    bm = bmesh.new()
    face_col, face_part = [], []

    def tag(before, cname, pi):
        bm.faces.ensure_lookup_table()
        for _ in range(len(bm.faces) - before):
            face_col.append(colors.index(cname))
            face_part.append(pi)

    for pi, p in enumerate(mesh_spec["parts"]):
        before = len(bm.faces)
        if p["type"] == "ellipsoid":
            m = Matrix.Translation(p["center"]) @ Matrix.Diagonal((*p["radii"], 1.0))
            bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=1.0, matrix=m)
        elif p["type"] == "box":
            m = Matrix.Translation(p["center"]) @ Matrix.Diagonal((*p["size"], 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=m)
        elif p["type"] == "bonebox":  # box around a bone: w (x) by d (y) cross-section
            a, b = Vector(bones[p["bone"]]["head"]), Vector(bones[p["bone"]]["tail"])
            ext = p.get("extend", 0.0)
            d = (b - a).normalized()
            a, b = a - d * ext, b + d * ext
            m = Matrix.Translation((a + b) / 2) @ align_z(b - a) @ Matrix.Diagonal((p["w"], p["d"], (b - a).length, 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=m)
        elif p["type"] in ("cone", "capsule"):
            if p["type"] == "capsule":
                a, b = Vector(bones[p["bone"]]["head"]), Vector(bones[p["bone"]]["tail"])
            else:
                a, b = Vector(p["a"]), Vector(p["b"])
            length = (b - a).length
            rot = align_z(b - a)
            flat = Matrix.Identity(4)
            if "flatten" in p:  # squash across a world-space normal (ears)
                nrm = Vector(p.get("flatten_normal", (1, 0, 0))).normalized()
                k = p["flatten"] - 1.0
                for i in range(3):
                    for j in range(3):
                        flat[i][j] += k * nrm[i] * nrm[j]
            m = Matrix.Translation((a + b) / 2) @ flat @ rot
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16,
                                  radius1=p["r1"], radius2=p["r2"], depth=length, matrix=m)
            if p["type"] == "capsule":
                for c, r in ((a, p["r1"]), (b, p["r2"])):
                    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=8, radius=r,
                                              matrix=Matrix.Translation(c))
        else:
            raise ValueError(f"unknown part type {p['type']}")
        tag(before, p["color"], pi)

    bm.faces.ensure_lookup_table()
    src_me = bpy.data.meshes.new("src")
    bm.to_mesh(src_me)
    bm.free()
    src = bpy.data.objects.new("src", src_me)
    bpy.context.scene.collection.objects.link(src)

    if not mesh_spec.get("remesh", True):  # blocky style: keep the primitives as separate rigid pieces
        body = src
        body.name = "body"
        tris_remesh = sum(len(p.vertices) - 2 for p in src_me.polygons)
    else:
        # voxel remesh unions the primitives into one closed skin
        rm = src.modifiers.new("remesh", "REMESH")
        rm.mode = "VOXEL"
        rm.voxel_size = mesh_spec.get("voxel_size", 0.011)
        dg = bpy.context.evaluated_depsgraph_get()
        remeshed = bpy.data.meshes.new_from_object(src.evaluated_get(dg))
        tris_remesh = sum(len(p.vertices) - 2 for p in remeshed.polygons)
        body = bpy.data.objects.new("body", remeshed)
        bpy.context.scene.collection.objects.link(body)
        dec = body.modifiers.new("decimate", "DECIMATE")
        target = min(ARGS.tris_target, int(0.9 * rig.get("limits", {}).get("tris_max", 10 ** 9)))
        dec.ratio = min(1.0, target / max(1, tris_remesh))
        dec.use_collapse_triangulate = True
        dg = bpy.context.evaluated_depsgraph_get()
        final = bpy.data.meshes.new_from_object(body.evaluated_get(dg))
        body.modifiers.clear()
        body.data = final
        bpy.data.meshes.remove(remeshed)
        bpy.data.objects.remove(src)
        bpy.data.meshes.remove(src_me)

    # palette colours by nearest source primitive face
    me = body.data
    attr = me.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
    vcol, binds = [], {}
    if not mesh_spec.get("remesh", True):  # pieces kept as built: each face knows its part
        owner = {}
        for poly in me.polygons:
            for vi in poly.vertices:
                owner[vi] = poly.index
    for v in me.vertices:
        if not mesh_spec.get("remesh", True):
            pi = face_part[owner[v.index]]
        else:
            # the part whose surface this vertex sits on: smallest signed distance, ties by part order.
            # (BVHTree.find_nearest was tried first: its answers vary run to run on Blender 5.2.5)
            sd = [part_sdf(v.co, part, bones) for part in mesh_spec["parts"]]
            pi = min(range(len(sd)), key=lambda i: (round(sd[i], 6), i))
        part = mesh_spec["parts"][pi]
        rgb = palette[part["color"]]
        vcol.append((*rgb, 1.0))
        bone = part.get("bind")
        if bone:  # rigid part: these verts follow one bone only (hooves, boots)
            binds.setdefault(bone, []).append(v.index)
    for loop in me.loops:
        attr.data[loop.index].color = vcol[loop.vertex_index]
    me.color_attributes.active_color = attr
    mat = bpy.data.materials.new("pig_palette")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    cnode = nt.nodes.new("ShaderNodeVertexColor")
    cnode.layer_name = "Col"
    nt.links.new(cnode.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.9
    me.materials.append(mat)
    tris = sum(len(p.vertices) - 2 for p in me.polygons)
    log(f"body: remesh {tris_remesh} tris -> decimated {tris} tris, {len(me.vertices)} verts")
    return body, tris, binds


def load_body_glb(rig, path):
    """Import the gen_pig GLB as the body; hooves bind rigidly to the foot bones."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if len(meshes) != 1:
        raise RuntimeError("--body-glb must hold exactly one mesh, got %d" % len(meshes))
    body = meshes[0]
    for o in new:
        if o is not body:
            bpy.data.objects.remove(o)
    body.parent = None
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    body.name = "body"
    me = body.data
    if me.color_attributes:
        me.color_attributes.active_color = me.color_attributes[0]
    spec = rig["mesh"]
    rad, zmax = spec["hoof_bind_radius_m"], spec["hoof_bind_z_m"]
    binds = {}
    for leg in rig["legs"]:
        sx, sy = leg["sole"][0], leg["sole"][1]
        idx = [v.index for v in me.vertices
               if v.co.z <= zmax and (v.co.x - sx) ** 2 + (v.co.y - sy) ** 2 <= rad * rad]
        binds[leg["foot"]] = idx
    keys = [k.name for k in me.shape_keys.key_blocks] if me.shape_keys else []
    tris = sum(len(p.vertices) - 2 for p in me.polygons)
    log(f"body from GLB {os.path.basename(path)}: {tris} tris, {len(me.vertices)} verts, shape keys {keys}")
    return body, tris, binds


def fill_unweighted(body, arm):
    """Heat weights can leave small closed islands (eyes, nostrils) empty: give them the nearest deform bone."""
    deform = [b for b in arm.data.bones if b.use_deform]
    mw = arm.matrix_world
    segs = [(b.name, mw @ b.head_local, mw @ b.tail_local) for b in deform]

    def dist(p, a, b):
        ab = b - a
        t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-12)))
        return (p - (a + ab * t)).length

    filled = 0
    for v in body.data.vertices:
        if any(g.weight > 0 for g in v.groups):
            continue
        name = min(segs, key=lambda s: (round(dist(v.co, s[1], s[2]), 6), s[0]))[0]
        vg = body.vertex_groups.get(name) or body.vertex_groups.new(name=name)
        vg.add([v.index], 1.0, "REPLACE")
        filled += 1
    return filled


# ---------------------------------------------------------------- rig

def defect_bone(rig, prefer):
    """Bone for a seeded defect: the pig name if the rig has it, else the first non-root deform bone
    (so --defect loop/bones also work on the human and other rigs)."""
    names = [b["name"] for b in rig["bones"]]
    if prefer in names:
        return prefer
    return next(b["name"] for b in rig["bones"] if b.get("parent") and b.get("deform", True))


def build_armature(rig, extra_bones=0):
    arm_data = bpy.data.armatures.new("rig")
    arm = bpy.data.objects.new("rig", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for b in rig["bones"]:
        e = eb.new(b["name"])
        e.head, e.tail = Vector(b["head"]), Vector(b["tail"])
        e.roll = 0.0
        e.use_deform = b.get("deform", True)
    for b in rig["bones"]:
        if b.get("parent"):
            e = eb[b["name"]]
            e.parent = eb[b["parent"]]
            e.use_connect = bool(b.get("connect", False))
    for i in range(extra_bones):  # defect: over-budget rig
        e = eb.new(f"extra_{i:02d}")
        e.head = Vector((0, 0.1 - 0.05 * i, 0.70))
        e.tail = Vector((0, 0.1 - 0.05 * i - 0.04, 0.70))
        e.parent = eb[defect_bone(rig, "spine_01")]
    bpy.ops.object.mode_set(mode="OBJECT")
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    return arm


def skin(body, arm, binds):
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    rigid_only = sum(len(i) for i in binds.values()) >= len(body.data.vertices)
    if ARGS.body_glb:
        # the gen_pig body is many overlapping closed pieces: heat weights fail on it. Weight a voxel-remeshed
        # proxy (one closed skin) and transfer the weights to the body by nearest face, interpolated.
        bpy.ops.object.parent_set(type="ARMATURE_NAME")
        proxy_me = body.data.copy()
        proxy = bpy.data.objects.new("weight_proxy", proxy_me)
        bpy.context.scene.collection.objects.link(proxy)
        if proxy.data.shape_keys:
            proxy.shape_key_clear()
        rm = proxy.modifiers.new("remesh", "REMESH")
        rm.mode = "VOXEL"
        rm.voxel_size = rig_voxel = 0.012
        dg = bpy.context.evaluated_depsgraph_get()
        closed = bpy.data.meshes.new_from_object(proxy.evaluated_get(dg))
        proxy.modifiers.clear()
        proxy.data = closed
        bpy.ops.object.select_all(action="DESELECT")
        proxy.select_set(True)
        arm.select_set(True)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
        bpy.ops.object.select_all(action="DESELECT")
        body.select_set(True)
        proxy.select_set(True)
        bpy.context.view_layer.objects.active = proxy
        bpy.ops.object.data_transfer(use_reverse_transfer=False, data_type="VGROUP_WEIGHTS",
                                     vert_mapping="POLYINTERP_NEAREST", layers_select_src="ALL", layers_select_dst="NAME")
        bpy.data.objects.remove(proxy)
        log(f"skin: heat weights on a voxel proxy ({rig_voxel} m), transferred to the body")
    else:
        # every vertex bound to one bone -> plain rigid skin, no heat weights needed
        bpy.ops.object.parent_set(type="ARMATURE_NAME" if rigid_only else "ARMATURE_AUTO")
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    for bone, idxs in binds.items():
        for vg in body.vertex_groups:
            vg.remove(idxs)
        body.vertex_groups[bone].add(idxs, 1.0, "REPLACE")
    if binds:
        log("rigid binds: " + ", ".join(f"{b} {len(i)} verts" for b, i in binds.items()))
    bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)
    filled = fill_unweighted(body, arm) if ARGS.body_glb else 0
    if filled:
        log(f"skin: {filled} verts without heat weights got the nearest deform bone")
    unweighted = sum(1 for v in body.data.vertices if not any(g.weight > 0 for g in v.groups))
    maxinf = max((sum(1 for g in v.groups if g.weight > 0) for v in body.data.vertices), default=0)
    log(f"skin: {len(body.vertex_groups)} vertex groups, unweighted verts {unweighted}, max influences {maxinf}")
    return unweighted, maxinf


# ---------------------------------------------------------------- animation

def make_helpers(arm, rig):
    helpers = {}
    for leg in rig["legs"]:
        ik_t = bpy.data.objects.new(f"ik_{leg['id']}", None)
        rot_t = bpy.data.objects.new(f"rot_{leg['id']}", None)
        for o in (ik_t, rot_t):
            bpy.context.scene.collection.objects.link(o)
        c = arm.pose.bones[leg["lower"]].constraints.new("IK")
        c.target = ik_t
        c.chain_count = 2
        c.use_tail = True
        c.use_stretch = False
        c2 = arm.pose.bones[leg["foot"]].constraints.new("COPY_ROTATION")
        c2.target = rot_t
        helpers[leg["id"]] = (ik_t, rot_t)
    return helpers


def rest_mats(arm):
    return {b.name: b.matrix_local.copy() for b in arm.data.bones}


def axis_rot(bone_rest3, axis, angle):
    """Basis quaternion for a rotation about an armature-space axis at rest."""
    r = Matrix.Rotation(angle, 3, axis)
    return (bone_rest3.inverted() @ r @ bone_rest3).to_quaternion()


def pose_frame(arm, rig, clip, f, fps, helpers, rest, defect):
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
    rp = Vector(animlib.root_pos(clip, f, fps))
    root_rest = rest["root"]
    arm.pose.bones["root"].location = (root_rest.inverted() @ Matrix.Translation(rp) @ root_rest).to_translation()
    rots = {}
    for o in clip.get("osc", []):
        a = animlib.osc_angle(o, f, clip["frames"])
        q = axis_rot(rest[o["bone"]].to_3x3(), o["axis"], a)
        rots[o["bone"]] = rots.get(o["bone"], Quaternion()) @ q
    if defect == "loop" and clip["loop"] and f == clip["frames"]:
        lb = defect_bone(rig, "spine_02")
        q = axis_rot(rest[lb].to_3x3(), "X", math.radians(6))
        rots[lb] = rots.get(lb, Quaternion()) @ q
    for name, q in rots.items():
        arm.pose.bones[name].rotation_quaternion = q
    for leg in rig["legs"]:
        dy, dz, pitch = animlib.foot_local(clip, leg["id"], f, fps)
        if defect == "slide":
            dy *= 0.7
        sole_rest = Vector(leg["sole"])
        sole = Vector((sole_rest.x, sole_rest.y + rp.y + dy, dz))
        if defect == "penetration":
            sole.z -= 0.03
        if defect == "cross" and leg["id"].endswith("L"):
            sole.x = -0.6 * sole_rest.x  # the left foot lands right of the midline
        R = Matrix.Rotation(pitch, 4, "X")
        M = Matrix.Translation(sole) @ R @ Matrix.Translation(-sole_rest) @ rest[leg["foot"]]
        ik_t, rot_t = helpers[leg["id"]]
        ik_t.matrix_world = Matrix.Translation(M.to_translation())
        rot_t.matrix_world = M


def bake_clip(arm, rig, clip, fps, helpers, rest, defect):
    scene = bpy.context.scene
    names = [b.name for b in arm.data.bones]
    parent = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
    for con_owner in arm.pose.bones:
        for c in con_owner.constraints:
            c.mute = False
    arm.animation_data_create()
    arm.animation_data.action = None
    captured = []
    for f in range(clip["frames"] + 1):
        pose_frame(arm, rig, clip, f, fps, helpers, rest, defect)
        bpy.context.view_layer.update()
        ev = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
        captured.append({n: ev.pose.bones[n].matrix.copy() for n in names})
    for pb in arm.pose.bones:
        for c in pb.constraints:
            c.mute = True
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
    act = bpy.data.actions.new(clip["id"])
    act.use_fake_user = True
    arm.animation_data.action = act
    max_nonroot_loc = 0.0
    prev = {}
    for f, mats in enumerate(captured):
        for n in names:
            pm = mats[n]
            if parent[n]:
                rel = rest[parent[n]].inverted() @ rest[n]
                basis = rel.inverted() @ mats[parent[n]].inverted() @ pm
            else:
                basis = rest[n].inverted() @ pm
            loc, q, _ = basis.decompose()
            if n in prev and prev[n].dot(q) < 0:
                q.negate()
            prev[n] = q
            pb = arm.pose.bones[n]
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=f, group=n)
            if parent[n] is None:
                pb.location = loc
                pb.keyframe_insert("location", frame=f, group=n)
            else:
                max_nonroot_loc = max(max_nonroot_loc, loc.length)
    # linear keys: Bezier handles between per-frame keys made the planted feet drift up to
    # 0.67 cm at half frames in the .blend (trot); exporters sample linearly anyway
    from bpy_extras import anim_utils
    cb = anim_utils.action_get_channelbag_for_slot(act, arm.animation_data.action_slot)
    for fc in (cb.fcurves if cb else []):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    act.use_frame_range = True
    act.frame_start, act.frame_end = 0, clip["frames"]
    act.use_cyclic = bool(clip.get("loop"))
    # bake error: replay keys with constraints muted and compare bone heads
    err = 0.0
    for f, mats in enumerate(captured):
        scene.frame_set(f)
        ev = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
        for n in names:
            err = max(err, (ev.pose.bones[n].matrix.to_translation() - mats[n].to_translation()).length)
    track = arm.animation_data.nla_tracks.new()
    track.name = clip["id"]
    track.strips.new(clip["id"], 0, act)
    track.mute = True
    arm.animation_data.action = None
    log(f"clip {clip['id']}: {clip['frames'] + 1} keys, bake error {err * 1000:.3f} mm, "
        f"max non-root bone translation {max_nonroot_loc * 1000:.3f} mm")
    return {"id": clip["id"], "frames": clip["frames"], "bake_error_mm": round(err * 1000, 4),
            "nonroot_translation_mm": round(max_nonroot_loc * 1000, 4)}


# ---------------------------------------------------------------- main

ARGS = args()


def main():
    rig = animlib.load_rig(ARGS.rig)
    clips = animlib.load_clips(ARGS.clips)
    fps = clips["fps"]
    os.makedirs(ARGS.out_dir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = fps
    scene.frame_start = 0
    log(f"Blender {bpy.app.version_string}; rig {rig['id']}; defect {ARGS.defect}")
    if ARGS.body_glb:
        body, tris, binds = load_body_glb(rig, ARGS.body_glb)
    else:
        if ARGS.defect == "nomorph":
            raise SystemExit("--defect nomorph needs --body-glb")
        body, tris, binds = build_body(rig)
    t = time.time()
    # bones defect: always over the rig's own bone budget (the human rig has fewer bones than the pig)
    extra = max(10, rig.get("limits", {}).get("bones_max", 35) + 1 - len(rig["bones"]))
    arm = build_armature(rig, extra_bones=extra if ARGS.defect == "bones" else 0)
    unweighted, maxinf = skin(body, arm, binds)
    log(f"armature + weights in {time.time() - t:.2f}s")
    if ARGS.defect == "unweighted":
        for v in list(body.data.vertices)[:25]:
            for gid in [g.group for g in v.groups]:
                body.vertex_groups[gid].remove([v.index])
        unweighted = sum(1 for v in body.data.vertices if not any(g.weight > 0 for g in v.groups))
    helpers = make_helpers(arm, rig)
    rest = rest_mats(arm)
    clip_reports = []
    for clip in clips["clips"]:
        clip_reports.append(bake_clip(arm, rig, clip, fps, helpers, rest, ARGS.defect))
    for pb in arm.pose.bones:
        for c in list(pb.constraints):
            pb.constraints.remove(c)
    for ik_t, rot_t in helpers.values():
        bpy.data.objects.remove(ik_t)
        bpy.data.objects.remove(rot_t)
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
    scene.frame_set(0)

    if ARGS.defect == "nomorph" and body.data.shape_keys:
        body.shape_key_clear()
    if body.data.shape_keys:
        for kb in body.data.shape_keys.key_blocks:
            kb.value = 0.0  # glTF default weights must be 0 (lint morph_default_zero)
    morphs = [kb.name for kb in body.data.shape_keys.key_blocks[1:]] if body.data.shape_keys else []
    # skinned mesh as a root node (glTF NODE_SKINNED_MESH_NON_ROOT); the Armature modifier stays
    mw = body.matrix_world.copy()
    body.parent = None
    body.matrix_world = mw
    base = os.path.join(ARGS.out_dir, ARGS.name)
    outputs = {}
    bpy.ops.wm.save_as_mainfile(filepath=base + ".blend")
    outputs["blend"] = base + ".blend"
    pg_toon.maybe_raise("build_anim")  # red test only
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    t = time.time()
    bpy.ops.export_scene.gltf(filepath=base + ".glb", export_format="GLB", use_selection=True,
                              export_animations=True, export_animation_mode="ACTIONS",
                              export_force_sampling=True, export_def_bones=False,
                              export_anim_single_armature=True, export_vertex_color="ACTIVE",
                              export_morph=True, export_morph_normal=False, export_yup=True)
    outputs["glb"] = base + ".glb"
    log(f"GLB export {time.time() - t:.2f}s, {os.path.getsize(base + '.glb')} bytes")
    if not ARGS.no_fbx:
        t = time.time()
        bpy.ops.export_scene.fbx(filepath=base + ".fbx", use_selection=True,
                                 object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
                                 bake_anim=True, bake_anim_use_all_actions=True,
                                 bake_anim_use_nla_strips=False, bake_anim_force_startend_keying=True,
                                 bake_anim_simplify_factor=0.0, axis_forward="-Z", axis_up="Y",
                                 apply_scale_options="FBX_SCALE_ALL", primary_bone_axis="Y",
                                 secondary_bone_axis="X", armature_nodetype="NULL",
                                 mesh_smooth_type="FACE", colors_type="SRGB")
        outputs["fbx"] = base + ".fbx"
        log(f"FBX export {time.time() - t:.2f}s, {os.path.getsize(base + '.fbx')} bytes")
    bones = len(arm.data.bones)
    deform = sum(1 for b in arm.data.bones if b.use_deform)
    report = {
        "tool": "build_anim.py", "blender": bpy.app.version_string, "rig": rig["id"],
        "defect": ARGS.defect, "bones": bones, "bone_names": [b.name for b in arm.data.bones], "deform_bones": deform, "tris": tris,
        "verts": len(body.data.vertices), "unweighted_verts": unweighted, "max_influences": maxinf,
        "weights_measured_on": "blend (before export; exporters fill missing weights)",
        "body": os.path.basename(ARGS.body_glb) if ARGS.body_glb else "primitives", "morph_targets": morphs,
        "clips": clip_reports,
        "contacts": {c["id"]: {leg["id"]: animlib.contact_windows(c, leg["id"]) for leg in rig["legs"]}
                     for c in clips["clips"]},
        "outputs": {k: {"path": os.path.basename(v), "bytes": os.path.getsize(v), "sha256": sha256(v)}
                    for k, v in outputs.items() if k != "blend"},
        "seconds": round(time.time() - T0, 2),
    }
    with open(base + ".build-report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    log(f"BUILD_OK bones={bones} deform={deform} tris={tris} total {time.time() - T0:.2f}s")


main()
