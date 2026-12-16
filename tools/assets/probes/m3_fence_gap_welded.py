"""M3 welded_gap probe. Run from the development repository with Blender 5.2.5 LTS.

blender --background --factory-startup --python-exit-code 1 \
    --python tools/assets/probes/m3_fence_gap_welded.py -- --out /tmp/pig-861-evidence/a

Only the insert and proxy are exported. The frame is a test fixture, not level art.
Module coordinates are glTF metres (X east, Y up, Z lateral) after conversion from mm.
"""
import argparse
import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ASSETS = Path(__file__).resolve().parents[1]
DATA = ASSETS.parents[1] / "content/data"
sys.path[:0] = [str(ASSETS / folder) for folder in ("lib", "checks")]
import glb_lint
import pg_style as pg
import pg_toon


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def clearance(edges):
    (size,) = {(e["clearanceMm"]["width"], e["clearanceMm"]["height"]) for e in edges}
    if min(size) <= 0:
        raise ValueError(f"Invalid clearance in mm: {size}")
    return tuple(v / 1000 for v in size)


class Layout:
    def __init__(self):
        module = read(DATA / "modules/module.fence_gap.module.json")
        measure = read(DATA / "countermeasures/countermeasure.welded_gap_v1.json")
        target = measure["target"]
        variations = {v["variationId"]: v for v in module["variations"]}
        original = variations[target["variationId"]]["graph"]
        self.welded = variations[measure["effect"]["replacementVariationId"]]
        closed = self.welded["graph"]
        edges = {e["id"]: e for e in original["edges"]}
        passage = [edges[i] for i in target["passageEdgeIds"]]
        main = {i: e for i, e in edges.items() if "route.main" in e["routeIds"]}
        if (target["moduleId"] != module["id"]
                or any("route.gap" not in e["routeIds"] for e in passage)
                or set(edges) - set(target["passageEdgeIds"]) != set(main)
                or {e["id"]: e for e in closed["edges"]} != main
                or any(n not in original["nodes"] for n in closed["nodes"])
                or {n["id"] for n in closed["nodes"]} != {"west", "east"}):
            raise ValueError("Expected welded_gap to remove only the narrow passage")
        self.width, self.height = clearance(passage)
        self.lane, self.lane_height = clearance(main.values())
        nodes = {n["id"]: tuple(c / 1000 for c in n["positionMm"]) for n in original["nodes"]}
        self.west, floor, self.axis = nodes["west"]
        self.east, east_floor, east_axis = nodes["east"]
        self.x, gap_floor, gap_axis = nodes["gap"]
        if not (floor == east_floor == gap_floor == 0 and gap_axis == self.axis == east_axis):
            raise ValueError("Probe expects the current collinear ground-level graph")

        # Both routes share a centreline. Use gap.x as the fence station and reserve
        # half a gap width for the divider on the +Z side of the main clearance.
        self.post = self.width / 2
        self.z = self.axis + self.lane / 2 + self.post + self.width / 2
        self.depth = self.width / 10
        low, high = (tuple(c / 1000 for c in module["footprint"][k]) for k in ("minMm", "maxMm"))
        if not (low[0] <= self.west < self.x - self.post < self.x + self.post < self.east <= high[0]
                and low[1] <= 0 and max(self.height + self.post, self.lane_height) <= high[1]
                and low[2] <= self.axis - self.lane / 2 and self.z + self.width / 2 + self.post <= high[2]):
            raise ValueError("Fence or passage outside module footprint")


def insert(g, palette, collision):
    kit = pg.Kit(palette)
    w, h, d = g.width, g.height, g.depth
    # Keep the core square to stop even corner rays. Relief is visual only.
    kit.box((g.x, -g.z, h / 2), (d, w, h), "steel_dark", bevel=0)
    if not collision:
        for side in (-1, 1):
            face = g.x + side * d / 2
            kit.box((face, -g.z, h / 2), (d / 3, w * .85, h * .94), "steel_galv")
            for edge in (-1, 1):
                y = -g.z + edge * (w / 2 - d / 5)
                for fraction in (.12, .37, .63, .88):
                    z = fraction * h
                    kit.tube((face, y, z - h * .06), (face, y, z + h * .06),
                             d / 5, color="steel_galv", sides=6)
    key = "collisionRef" if collision else "geometryRef"
    obj = kit.to_object(g.welded[key])
    pg.set_provenance(obj, variation=g.welded["variationId"], resource=obj.name, ai_generated=True)
    if collision:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        sealed = all(e.is_manifold and e.is_contiguous for e in bm.edges)
        volume = bm.calc_volume(signed=True)
        bm.free()
        if not sealed or abs(volume - w * h * d) > 1e-6:
            raise ValueError(f"Invalid collision solid: sealed={sealed} volume={volume}")
        print(f"PROXY closed={sealed} volume_m3={volume:.6f}")
    return obj


def fixture(g, palette):
    kit = pg.Kit(palette)
    w, h, p = g.width, g.height, g.post
    for side in (-1, 1):
        y = -g.z + side * (w + p) / 2
        kit.box((g.x, y, (h + p) / 2), (p, p, h - p), "concrete_dark")
        kit.box((g.x, y, p / 2), (p * 1.15, p, p), "steel_dark")
    kit.box((g.x, -g.z, h + p / 2), (p, w + 2 * p, p), "concrete_light")
    return kit.to_object("proof_frame")


def check_rays(g, frame, mesh, proxy):
    def tree(obj):
        return BVHTree.FromPolygons([v.co for v in obj.data.vertices],
                                    [p.vertices[:] for p in obj.data.polygons], all_triangles=True)

    border, visual, solid = map(tree, (frame, mesh, proxy))
    # A positive control rules out an absent/misplaced open frame.
    jamb = (g.west, -g.z - (g.width + g.post) / 2, g.height / 2)
    if border.ray_cast(jamb, (1, 0, 0), g.east - g.west)[0] is None:
        raise ValueError("Missing frame beside opening")
    results = {}
    for route, center, width, height in (("gap", g.z, g.width, g.height),
                                         ("main", g.axis, g.lane, g.lane_height)):
        counts = dict(open=0, mesh=0, collision=0)
        rays = 0
        # Centre, edges and corners, one millimetre inside each clearance.
        for offset in (-width / 2 + .001, 0, width / 2 - .001):
            for up in (.001, height / 2, height - .001):
                for start, direction in ((g.west, 1), (g.east, -1)):
                    origin = (start, -center - offset, up)
                    for key, bvh in zip(counts, (border, visual, solid)):
                        hit = bvh.ray_cast(origin, (direction, 0, 0), g.east - g.west)[0]
                        counts[key] += int(hit is not None)
                    rays += 1
        results[route] = {"rays": rays, "hits": counts}
        print(f"RAYS route={route} rays={rays} hits={counts}")
        expected = rays if route == "gap" else 0
        if counts != dict(open=0, mesh=expected, collision=expected):
            raise ValueError(f"Unexpected {route} occlusion: {counts}")
    return results


def render_pair(out, g, frame, palette):
    scene = bpy.context.scene
    span = g.width + 2 * g.post
    pitch = span * 1.45
    floor = pg.Kit(palette)
    for shift in (0, pitch):
        y = -g.z + shift
        floor.box((g.x, y, -.05), (2 * span, pitch * .96, .1), "concrete_light")
        floor.box((g.x, y, -.0045), (1.95 * span, g.width * .65, .01), "overall_blue")
    floor.to_object("proof_floor")
    left = frame.copy()
    scene.collection.objects.link(left)
    left.location.y += pitch
    pg_toon.setup_toon(scene, bpy.data.worlds.new("Preview"), transparent=False, bg_strength=.16)
    camera = bpy.data.cameras.new("Pair")
    camera.type = "ORTHO"
    camera.ortho_scale = pitch * 2.45
    scene.camera = bpy.data.objects.new("Pair", camera)
    scene.collection.objects.link(scene.camera)
    target = Vector((g.x, -g.z + pitch / 2, g.height / 2))
    view = Vector((5, .76, -1.35))
    scene.camera.location = target - view
    scene.camera.rotation_euler = view.to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x, scene.render.resolution_y = 1280, 800
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(out / "open-welded.png")
    bpy.ops.render.render(write_still=True)


def export(out, g, obj, palette):
    path = out / (obj.name + ".glb")
    pg.export_glb(str(path), [obj])
    # No production budget class for this proof. Constrain the exported glTF
    # to the descriptor aperture, allowing only weld relief on the depth axis.
    budgets = read(ASSETS / "data/budgets.json")
    budgets["classes"]["probe"] = {
        "max_tris": 2000, "required_nodes": [obj.name],
        "size_m": {"x": [g.depth - .0001, g.depth * 1.5],
                   "y": [g.height - .0001, g.height + .0001],
                   "z": [g.width - .0001, g.width + .0001]},
    }
    report = glb_lint.lint(str(path), "probe", budgets, palette.data)
    report["file"] = path.name
    if not report["pass"]:
        raise ValueError(report)
    for axis, center in enumerate((g.x, g.height / 2, g.z)):
        if abs((report["aabb_min"][axis] + report["aabb_max"][axis]) / 2 - center) > .0001:
            raise ValueError(f"Misplaced GLB: {report}")
    print(f"GLB {path.name} geo_hash={report['geo_hash']} tris={report['tris']}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args(sys.argv[sys.argv.index("--") + 1:]).out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    pg.reset_scene()
    palette = pg.Palette(ASSETS / "data/palettes/stage1.json")
    g = Layout()
    mesh = insert(g, palette, collision=False)
    proxy = insert(g, palette, collision=True)
    frame = fixture(g, palette)
    report = {
        "blender": bpy.app.version_string,
        "placement": "gap.x, +Z of route.main with a half-gap divider; glTF metres",
        "layout_m": {k: v for k, v in vars(g).items() if k != "welded"},
        "rays": check_rays(g, frame, mesh, proxy),
        "exports": {obj.name: export(out, g, obj, palette) for obj in (mesh, proxy)},
    }
    proxy.hide_render = True
    render_pair(out, g, frame, palette)
    (out / "geometry.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"WELDED_GAP_OK {out}")


if __name__ == "__main__":
    main()
