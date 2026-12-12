"""PIG GAME shared bpy style library (draft, toolkit 2026-12-09).

Every model generator builds geometry ONLY through this module:
  - Kit: accumulates parts; each part has exactly one palette colour per face,
  - palette colours come from data/palettes/*.json by name (no raw RGB in generators),
  - finalize(): one mesh object, one material, colour attribute "Color" (sRGB bytes),
    flat shading, pivot on the ground, model faces Blender -Y (= glTF +Z),
  - export_glb(): fixed exporter options, provenance in node extras.

Run inside Blender 5.2 LTS:  blender --background --factory-startup --python-exit-code 1 --python <gen>.py -- ...
"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

STYLE = {
    # shared style constants (critic-feasibility: one style system, not per-asset taste)
    "bevel_ratio": 0.08,      # bevel width as share of the smallest box side
    "bevel_max_m": 0.03,
    "round_sides": 8,         # sides for round bars and limbs
    "small_round_sides": 6,
    "loft_sides": 10,         # ring sides of lofted bodies (pig, dog): 10 = faceted, 12-14 = rounder
}


# ---------------------------------------------------------------- palette
class Palette:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            self.data = json.load(f)
        self.id = self.data["id"]
        self.colors = self.data["colors"]
        self.by_name = {c["name"]: c for c in self.colors}

    def index(self, name):
        if name not in self.by_name:
            raise KeyError(f"colour '{name}' is not in palette {self.id}")
        return self.by_name[name]["index"]

    def srgb(self, index):
        h = self.colors[index]["hex"].lstrip("#")
        return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def lerp_table(table, u):
    """Piecewise-linear interpolation over (u, value) pairs: profiles for lofted bodies."""
    if u <= table[0][0]:
        return table[0][1]
    for (u0, v0), (u1, v1) in zip(table, table[1:]):
        if u <= u1:
            t = (u - u0) / (u1 - u0) if u1 > u0 else 0
            return v0 + (v1 - v0) * t
    return table[-1][1]


# ---------------------------------------------------------------- args
def parse_args(extra):
    """extra: list of (flag, kwargs) for argparse."""
    import argparse
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--palette", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--inject", default="", help="red-run defect: off_palette|over_budget|bad_scale|no_color|extra_material|off_ground")
    for flag, kw in extra:
        ap.add_argument(flag, **kw)
    a = ap.parse_args(argv)
    if a.inject == "raise":  # red run: a generator that crashes must turn the build red
        raise RuntimeError("planted defect: generator raises (--inject raise)")
    return a


def run_main(main):
    """Run a generator's main(); any exception exits 2 (Blender would otherwise exit 0 when
    --python-exit-code is missing or placed after --python)."""
    import traceback
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.exit(2)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 1.0


# ---------------------------------------------------------------- kit
class Kit:
    """Accumulates faces with palette indices. Topology depends only on code, not on
    numeric parameters, so two builds with different parameters can become shape keys."""

    def __init__(self, palette):
        self.pal = palette
        self.verts = []
        self.faces = []
        self.face_col = []
        self.raw_override = {}  # face index -> raw sRGB (only for red-run injection)

    # -- low level
    def add(self, verts, faces, color):
        base = len(self.verts)
        self.verts.extend(tuple(float(c) for c in v) for v in verts)
        for i, f in enumerate(faces):
            self.faces.append(tuple(base + j for j in f))
            c = color[i] if isinstance(color, (list, tuple)) else color
            self.face_col.append(self.pal.index(c))
        return base

    def add_bm(self, bm, color, matrix=None):
        if matrix is not None:
            bmesh.ops.transform(bm, matrix=matrix, verts=bm.verts)
        bm.verts.index_update()
        verts = [v.co.copy() for v in bm.verts]
        faces = [[v.index for v in f.verts] for f in bm.faces]
        bm.free()
        return self.add(verts, faces, color)

    # -- primitives
    def box(self, center, size, color, bevel=None, rot=(0, 0, 0)):
        """Axis box (size = full x,y,z), optional chamfer. bevel=None -> style default."""
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
        if bevel is None:
            bevel = min(STYLE["bevel_max_m"], min(size) * STYLE["bevel_ratio"])
        if bevel > 0:
            bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel, offset_type="OFFSET",
                            profile_type="SUPERELLIPSE", segments=1, profile=0.5,
                            affect="EDGES", clamp_overlap=True)
        m = Matrix.Translation(Vector(center)) @ _euler(rot)
        return self.add_bm(bm, color, m)

    def tube(self, p0, p1, r0, r1=None, color="steel_galv", sides=None, cap=True, rx_scale=1.0):
        """Tapered cylinder between two points."""
        r1 = r0 if r1 is None else r1
        sides = sides or STYLE["round_sides"]
        p0, p1 = Vector(p0), Vector(p1)
        axis = p1 - p0
        length = axis.length
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=cap, cap_tris=False, segments=sides,
                              radius1=r0, radius2=r1, depth=length)
        if rx_scale != 1.0:
            bmesh.ops.scale(bm, vec=Vector((rx_scale, 1, 1)), verts=bm.verts)
        # cone is along Z centred at origin -> align to axis
        rot = Vector((0, 0, 1)).rotation_difference(axis.normalized()).to_matrix().to_4x4()
        m = Matrix.Translation((p0 + p1) / 2) @ rot
        return self.add_bm(bm, color, m)

    def ellipsoid(self, center, radii, color, segments=8, rings=5):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=1.0)
        bmesh.ops.scale(bm, vec=Vector(radii), verts=bm.verts)
        return self.add_bm(bm, color, Matrix.Translation(Vector(center)))

    def prism(self, pts, a, b, color, cap_colors=None):
        """Extrude a 2D polygon. pts: list of Vector-like 3D points on the base plane,
        offset vector b-a gives thickness. Side faces get `color`, caps cap_colors=(front, back)."""
        n = len(pts)
        off = Vector(b) - Vector(a)
        base = [Vector(p) + Vector(a) for p in pts]
        top = [p + off for p in base]
        verts = base + top
        faces = [list(range(n))[::-1], [n + i for i in range(n)]]
        cols = list(cap_colors) if cap_colors else [color, color]
        for i in range(n):
            j = (i + 1) % n
            faces.append([i, j, n + j, n + i])
            cols.append(color)
        return self.add(verts, faces, cols)

    def loft(self, rings, color_fn, cap_start_color=None, cap_end_color=None):
        """rings: list of (centre Vector, half_width_x, half_height_z, sides) along any path.
        Ring planes are perpendicular to Y (models are built along Y). color_fn(ring_i, side_j) -> name."""
        sides = rings[0][3]
        verts, faces, cols = [], [], []
        for (c, rx, rz, _s) in rings:
            for j in range(sides):
                a = 2 * math.pi * j / sides + math.pi / sides
                verts.append((c[0] + rx * math.cos(a), c[1], c[2] + rz * math.sin(a)))
        for i in range(len(rings) - 1):
            for j in range(sides):
                k = (j + 1) % sides
                a0, a1 = i * sides + j, i * sides + k
                b0, b1 = (i + 1) * sides + j, (i + 1) * sides + k
                faces.append([a0, b0, b1, a1])
                cols.append(color_fn(i, j))
        if cap_start_color:
            faces.append(list(range(sides)))
            cols.append(cap_start_color)
        if cap_end_color:
            last = (len(rings) - 1) * sides
            faces.append([last + j for j in range(sides)][::-1])
            cols.append(cap_end_color)
        return self.add(verts, faces, cols)

    # -- finish
    def to_object(self, name, inject=""):
        verts = list(self.verts)
        faces = list(self.faces)
        cols = list(self.face_col)
        if inject == "over_budget":  # add a dense hidden sphere (about 4k tris)
            bm = bmesh.new()
            bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=0.05)
            bm.verts.index_update()
            base = len(verts)
            verts += [tuple(v.co + Vector((0, 0, 0.3))) for v in bm.verts]
            for f in bm.faces:
                faces.append(tuple(base + v.index for v in f.verts))
                cols.append(cols[0])
            bm.free()
        me = bpy.data.meshes.new(name)
        me.from_pydata(verts, [], faces)
        me.validate(clean_customdata=False)
        # outward normals per closed part: Unity culls back faces, an inverted face is a hole in game
        bm = bmesh.new()
        bm.from_mesh(me)
        pal_layer = bm.faces.layers.int.new("pg_pal")  # palette index travels with faces through triangulation
        bm.faces.ensure_lookup_table()
        for fi, f in enumerate(bm.faces):
            f[pal_layer] = cols[fi]
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        # triangulate here with fixed methods: the exporter's own n-gon fill gave a different
        # triangle order on every run (byte-level nondeterminism seen on 2026-12-09)
        bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="FIXED", ngon_method="EAR_CLIP")
        bm.faces.index_update()
        cols = [f[pal_layer] for f in bm.faces]
        bm.faces.layers.int.remove(pal_layer)
        bm.to_mesh(me)
        bm.free()
        attr = me.color_attributes.new("Color", "BYTE_COLOR", "CORNER")
        me.color_attributes.active_color = attr
        me.attributes.default_color_name = "Color"
        loop_cols = []
        pal = self.pal
        for pi, poly in enumerate(me.polygons):
            rgb = pal.srgb(cols[pi])
            if inject == "off_palette" and pi % 7 == 0:
                rgb = (0.2, 0.9, 0.3)  # acid green, far from every palette entry
            for _ in range(poly.loop_total):
                loop_cols.append(rgb)
        for li, rgb in enumerate(loop_cols):
            attr.data[li].color_srgb = (rgb[0], rgb[1], rgb[2], 1.0)
        if inject == "no_color":
            me.color_attributes.remove(attr)
        obj = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(obj)
        obj.data.materials.append(palette_material())
        if inject == "extra_material":
            m2 = bpy.data.materials.new("PG_Extra")
            obj.data.materials.append(m2)
            for i, p in enumerate(me.polygons):
                p.material_index = i % 2
        if inject == "bad_scale":
            obj.scale = (100.0, 100.0, 100.0)  # the classic cm/m mix-up
        if inject == "off_ground":
            obj.location.z += 0.25
        return obj


def palette_material():
    mat = bpy.data.materials.get("PG_Palette")
    if mat:
        return mat
    mat = bpy.data.materials.new("PG_Palette")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 1.0
    bsdf.inputs["Metallic"].default_value = 0.0
    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "Color"
    nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def _euler(rot):
    from mathutils import Euler
    return Euler(tuple(math.radians(a) for a in rot), "XYZ").to_matrix().to_4x4()


def set_provenance(obj, **kw):
    for k, v in kw.items():
        obj["pg_" + k] = v if isinstance(v, (int, float, str)) else json.dumps(v, ensure_ascii=False)


def export_glb(path, objects=None):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if objects is not None:
        bpy.ops.object.select_all(action="DESELECT")
        for o in objects:
            o.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=path, export_format="GLB", use_selection=objects is not None,
        export_yup=True, export_apply=True, export_vertex_color="ACTIVE",
        export_all_vertex_colors=False, export_normals=True, export_materials="EXPORT",
        export_animations=False, export_morph=True, export_morph_normal=False,
        export_extras=True, export_skins=True)
    tris = 0
    for o in (objects or [o for o in bpy.context.scene.objects if o.type == "MESH"]):
        if o.type == "MESH":
            tris += sum(len(p.vertices) - 2 for p in o.data.polygons)
    print(f"PG_EXPORT_OK path={path} bytes={os.path.getsize(path)} tris={tris}")
    return tris
