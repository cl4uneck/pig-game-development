"""Offline M3 alt modules, not the game/ runtime resource table.

npm ci --prefix tools
blender --background --factory-startup --python-exit-code 1 \
    --python tools/assets/probes/m3_module_alt_greybox.py -- --out Reports/1137/a --sheet
Repeat with --out Reports/1137/b --compare Reports/1137/a/geometry.json.

Module coordinates: glTF millimetres, Y up. The shared ground is Y=0, not a
second slab inside each module. Proof concerns static free space in the module,
not animation, abilities, neighbouring modules or Unity navigation.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import bpy
from mathutils import Vector

ASSETS = Path(__file__).resolve().parents[1]
DATA = ASSETS.parents[1] / "content/data/modules"
sys.path[:0] = [str(ASSETS / folder) for folder in ("lib", "checks")]
import glb_lint
import pg_style as pg
import pg_toon


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def layout(module, spec):
    if module["footprint"] != {"minMm": [0, 0, -2000], "maxMm": [4000, 2000, 2000]}:
        raise ValueError(f'Unsupported M3 footprint: {module["id"]}')
    variations = {item["variationId"]: item for item in module["variations"]}
    original = variations["greybox"]
    selected = variations.get("alt")
    if selected is not None:
        if any(selected[key] != spec[key] for key in ("geometryRef", "collisionRef")):
            raise ValueError(f'Wrong alt references: {module["id"]}')
        if selected["graph"] != original["graph"]:
            raise ValueError(f'Alt graph diverges from greybox: {module["id"]}')
    graph = (selected or original)["graph"]
    if set(spec.get("viaXZmm", {})) - {edge["id"] for edge in graph["edges"]}:
        raise ValueError(f'Unknown detour edge: {module["id"]}')
    nodes = {node["id"]: node["positionMm"] for node in graph["nodes"]}
    sockets = {item["id"]: item for item in module["sockets"]}
    bindings = [node for node in graph["nodes"] if "socketId" in node]
    ends = {edge[key] for edge in graph["edges"] for key in ("from", "to")}
    if (not sockets or len(sockets) != len(module["sockets"]) or len(nodes) != len(graph["nodes"])
            or ends != set(nodes) or not ends or len({edge["id"] for edge in graph["edges"]}) != len(graph["edges"])
            or sorted(node["socketId"] for node in bindings) != sorted(sockets)):
        raise ValueError(f'Incomplete or ambiguous graph: {module["id"]}')
    for node in bindings:
        if sockets[node["socketId"]]["positionMm"] != node["positionMm"]:
            raise ValueError(f'Unbound socket: {node}')

    blocks = list(spec["blocks"])
    for side, station, center in (("west", 0, 0), ("east", 3900, 4000),
                                  ("north", -2000, -2000), ("south", 1900, 2000)):
        lateral = side in ("west", "east")
        low, high = (-2000, 2000) if lateral else (102, 3898)
        spans = [(low, high)]
        if side in sockets:
            socket = sockets[side]
            expected = [center, 0, 0] if lateral else [2000, 0, center]
            if (socket["direction"], socket["type"], socket["positionMm"]) != (side, "lane", expected):
                raise ValueError(f'Unsupported socket: {socket}')
            left, right = (-750, 750) if lateral else (1250, 2750)
            if side == "north":
                left, right = spec.get("northOpeningMm", (left, right))
            spans = [(low, left), (right, high)]
        for start, end in spans:
            if start == end:
                continue
            bounds = [station, start, station + 100, end] if lateral else [start, station, end, station + 100]
            blocks.append([*bounds, 2000 if side == "north" else 880, spec["wall"]])
    if set(sockets) - {"west", "east", "north", "south"}:
        raise ValueError(f'Unknown socket: {sockets}')
    for index, (left, near, right, far, height, color) in enumerate(blocks):
        if not (0 <= left < right <= 4000 and -2000 <= near < far <= 2000 and 0 < height <= 2000):
            raise ValueError(f'Invalid block: {blocks[index]}')
        for other in blocks[:index]:
            if max(left, other[0]) <= min(right, other[2]) and max(near, other[1]) <= min(far, other[3]):
                raise ValueError(f'Intersecting solids: {blocks[index]}, {other}')
    return graph, nodes, blocks


def distance(start, end, box):
    """Exact segment-to-rectangle minimum: piecewise quadratic between slab crossings."""
    delta = [end[axis] - start[axis] for axis in (0, 1)]
    cuts = {0, 1}
    for axis, step in enumerate(delta):
        if step:
            for bound in (box[axis], box[axis + 2]):
                cut = (bound - start[axis]) / step
                if 0 < cut < 1:
                    cuts.add(cut)
    cuts = sorted(cuts)
    best = math.inf
    for low, high in zip(cuts, cuts[1:]):
        terms = []
        for axis, step in enumerate(delta):
            middle = start[axis] + step * (low + high) / 2
            bound = min(max(middle, box[axis]), box[axis + 2])
            if middle != bound:
                terms.append((start[axis] - bound, step))
        scale = sum(step ** 2 for offset, step in terms)
        minimum = -sum(offset * step for offset, step in terms) / scale if scale else low
        at = min(max(minimum, low), high)
        best = min(best, sum((offset + at * step) ** 2 for offset, step in terms))
    return math.sqrt(best)


def threshold(start, end, edge, blocks):
    """A vertical high step, not a diagonal through the hay or a claim of walkability."""
    ground, loft = sorted((start, end), key=lambda point: point[1])
    center, base, front = ground
    width, height = (edge["clearanceMm"][key] for key in ("width", "height"))
    if (base != 0 or loft[0] != center or loft[2] >= front or loft[1] + height > 2000
            or edge["requirements"] != [{"tagId": "tag.passage.high_threshold"}]
            or edge["routeIds"] != ["route.loft"]):
        raise ValueError("unsupported elevated route")
    left, right = center - width / 2, center + width / 2
    landing = next((block for block in blocks if block[0] <= left < right <= block[2]
                    and block[1] <= loft[2] < block[3] < front and block[4] == loft[1]), None)
    if not landing:
        raise ValueError("no full-width landing at loft height")
    for block in blocks:
        if (min(right, block[2]) > max(left, block[0]) and min(front, block[3]) > max(loft[2], block[1])
                and (block[3] > landing[3] or block[4] > loft[1])):
            raise ValueError(f"blocked step: {block}")
    path = [ground, [center, base, landing[3]], [center, loft[1], landing[3]], loft]
    return {"method": "high step + supported landing", "pathMm": path if start == ground else path[::-1],
            "landingMm": landing[:5], "freeWidthMm": 2 * min(center - landing[0], landing[2] - center),
            "headroomMm": 2000 - loft[1]}


def prove(edge, nodes, blocks, via):
    start, end = nodes[edge["from"]], nodes[edge["to"]]
    width, height = (edge["clearanceMm"][key] for key in ("width", "height"))
    if min(width, height) <= 0 or height > 2000:
        raise ValueError("invalid clearance or insufficient headroom")
    if start[1] or end[1]:
        return threshold(start, end, edge, blocks)
    reverse = f'{edge["to"]}_to_{edge["from"]}'
    bends = via.get(edge["id"], via.get(reverse, [])[::-1])
    path = [start[::2], *bends, end[::2]]
    if any(not (0 <= east <= 4000 and -2000 <= south <= 2000) for east, south in path):
        raise ValueError("path outside footprint")
    segments = list(zip(path, path[1:]))
    if any(first == last for first, last in segments):
        raise ValueError("zero-length segment")
    radius = min(distance(first, last, block) for first, last in segments for block in blocks)
    if 2 * radius < width:
        raise ValueError(f"free width {2 * radius:.3f} mm < {width} mm")
    return {"method": "continuous swept disk within module against floor-standing solids",
            "pathMm": [[east, 0, south] for east, south in path],
            "freeWidthMm": round(2 * radius, 3), "headroomMm": 2000}


def build(resource, blocks, palette, collision, module):
    kit = pg.Kit(palette)
    for left, near, right, far, height, color in blocks:
        first = len(kit.verts)
        center = ((left + right) / 2000, -(near + far) / 2000)
        size = ((right - left) / 1000, (far - near) / 1000)
        if collision:
            kit.box((*center, height / 2000), (*size, height / 1000), "concrete_dark", bevel=0)
        else:
            rim = min(80, height / 5)
            kit.box((*center, (height - rim) / 2000), (*size, (height - rim) / 1000), color)
            trim = {"straw": "straw_shadow", "straw_shadow": "straw", "steel_galv": "steel_dark"}
            kit.box((*center, (height - rim / 2) / 1000), (*size, rim / 1000), trim.get(color, "steel_galv"))
        for axis, low, high in zip(zip(*kit.verts[first:]), (left, -far, 0), (right, -near, height)):
            if abs(min(axis) * 1000 - low) > .001 or abs(max(axis) * 1000 - high) > .001:
                raise ValueError(f"Kit no longer matches proof bounds: {resource}")
    obj = kit.to_object(resource)
    pg.set_provenance(obj, module=module["id"], variation="alt", resource=resource,
                      sockets=module["sockets"], footprint=module["footprint"], ai_generated=True)
    return obj


def check_export(path, obj, blocks, collision):
    """Match actual indexed triangles to the Kit solids, including winding, after Y-up export."""
    document, binary = glb_lint.read_glb(str(path))
    node, = document["nodes"]
    primitive, = document["meshes"][node["mesh"]]["primitives"]
    matrix = glb_lint.node_matrix(node)
    vertices = glb_lint.accessor(document, binary, primitive["attributes"]["POSITION"])
    indices = glb_lint.accessor(document, binary, primitive["indices"])

    def point(coords):
        return tuple(round(value * 1_000_000) for value in coords)

    def triangle(points):
        return min(points, points[1:] + points[:1], points[2:] + points[:2])

    exported = [point(glb_lint.xform(matrix, vertex)) for vertex in vertices]
    actual = Counter(triangle(tuple(exported[index] for index, in indices[offset:offset + 3]))
                     for offset in range(0, len(indices), 3))
    source = [point((vertex.co.x, vertex.co.z, -vertex.co.y)) for vertex in obj.data.vertices]
    expected = Counter(triangle(tuple(source[index] for index in face.vertices)) for face in obj.data.polygons)
    if actual != expected:
        raise ValueError(f"Export changed triangles: {path}")
    shape = hashlib.sha256(json.dumps(sorted(actual.elements())).encode()).hexdigest()
    if collision:
        edges = Counter()
        for face in actual.elements():
            edges.update(zip(face, face[1:] + face[:1]))
        volume = sum(Vector(first).dot(Vector(second).cross(Vector(third)))
                     for first, second, third in actual.elements()) / 6e18
        target = sum((right - left) * (far - near) * height for left, near, right, far, height, color in blocks) / 1e9
        if (len(set(exported)) != 8 * len(blocks) or len(actual) != 12 * len(blocks)
                or any(count != 1 or edges[end, start] != 1 for (start, end), count in edges.items())
                or not math.isclose(volume, target, abs_tol=1e-5)):
            raise ValueError(f"Open or inverted collision: {path}")
        return {"shape_sha256": shape, "closed": True, "solids": len(blocks), "volumeM3": round(volume, 6)}
    return {"shape_sha256": shape}


def export(path, obj, blocks, palette, collision, validator):
    pg.export_glb(str(path), [obj])
    budgets = read(ASSETS / "data/budgets.json")
    budgets["classes"]["probe"] = {"max_tris": 2000, "required_nodes": [obj.name],
                                   "size_m": {axis: [size - .0001, size + .0001]
                                              for axis, size in zip("xyz", (4, 2, 4))}}
    report = glb_lint.lint(str(path), "probe", budgets, palette.data)
    if not report["pass"] or report["aabb_min"] != [0, 0, -2] or report["aabb_max"] != [4, 2, 2]:
        raise ValueError(report)
    result = json.loads(subprocess.check_output(["node", ASSETS / "checks/gltf_validate.js", path, validator]))
    if result["errors"] or result["warnings"]:
        raise ValueError(f"{path}: {result}")
    report.update(check_export(path, obj, blocks, collision), file=path.name, bytes=path.stat().st_size, validator=result)
    return report


def sheet(out, visuals, palette):
    scene = bpy.context.scene
    floor = pg.Kit(palette)
    for index, obj in enumerate(visuals):
        east, north = 5 * (index % 3 - 1), 5 * (1 - index // 3)
        obj.location = (east - 2, north, 0)
        floor.box((east, north, -.06), (4, 4, .12), "concrete_light")
    floor.to_object("preview_floor")
    pg_toon.setup_toon(scene, bpy.data.worlds.new("Preview"), transparent=False, bg_strength=.16)
    camera = bpy.data.cameras.new("Modules")
    camera.type = "ORTHO"
    camera.ortho_scale = 20
    scene.camera = bpy.data.objects.new("Modules", camera)
    scene.collection.objects.link(scene.camera)
    scene.camera.location = Vector((3, -8, 19))
    scene.camera.rotation_euler = (-scene.camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x = scene.render.resolution_y = 1440
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(out / "modules.png")
    bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--sheet", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError(f"Use an empty output directory: {out}")
    if bpy.app.version != (5, 2, 5):
        raise ValueError("Expected Blender 5.2.5 LTS")
    pg.reset_scene()
    palette = pg.Palette(ASSETS / "data/palettes/stage1.json")
    validator = ASSETS.parent / "node_modules/gltf-validator"
    spec = read(Path(__file__).with_suffix(".json"))
    names = "barn feeder_room guard_yard junction lane mud_crossing pen_gate start yard".split()
    if (spec["variationId"] != "alt" or spec["filePattern"] != "{resource}.glb"
            or set(spec["modules"]) != {"module." + name for name in names}):
        raise ValueError("Expected the nine M3 alt modules")
    visuals = []
    report = {"blender": bpy.app.version_string, "modules": {}, "exports": {}, "unproven": []}
    for module_id, item in spec["modules"].items():
        path = DATA / f"{module_id}.module.json"
        module = read(path)
        if module["id"] != module_id:
            raise ValueError(f"Unexpected descriptor: {path}")
        graph, nodes, blocks = layout(module, item)
        proofs = []
        record = {"descriptor": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                  "graphSource": "alt" if any(var["variationId"] == "alt" for var in module["variations"]) else "greybox",
                  "footprint": module["footprint"], "sockets": module["sockets"], "edges": proofs}
        report["modules"][module_id] = record
        for key, suffix in (("geometryRef", "mesh"), ("collisionRef", "collision")):
            resource = item[key]
            if resource != f'resource.{module_id.split(".")[1]}_alt_{suffix}' or resource in report["exports"]:
                raise ValueError(f"Invalid resource: {resource}")
            record[key] = resource
            collision = key == "collisionRef"
            obj = build(resource, blocks, palette, collision, module)
            target = out / spec["filePattern"].format(resource=resource)
            report["exports"][resource] = export(target, obj, blocks, palette, collision, validator)
            obj.hide_render = collision
            if not collision:
                visuals.append(obj)
        for edge in graph["edges"]:
            try:
                evidence = prove(edge, nodes, blocks, item.get("viaXZmm", {}))
                proofs.append({**edge, **evidence, "proven": True})
            except ValueError as error:
                proofs.append({**edge, "proven": False, "reason": str(error)})
                report["unproven"].append(f'{module_id}/{edge["id"]}: {error}')
    if len({entry["shape_sha256"] for entry in report["exports"].values()}) != 18:
        raise ValueError("Duplicate exported geometry independent of resource name or palette")
    if args.compare:
        previous = read(args.compare)
        def hashes(run):
            return {key: (item["geo_hash"], item["shape_sha256"]) for key, item in run["exports"].items()}

        if previous["unproven"] or hashes(previous) != hashes(report):
            raise ValueError("Previous proof failed or resource hashes differ")
        report["matchingHashes"] = len(report["exports"])
    (out / "geometry.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if report["unproven"]:
        raise ValueError(report["unproven"])
    if args.sheet:
        sheet(out, visuals, palette)
    print(f'M3_ALT_OK resources={len(report["exports"])} matching={report.get("matchingHashes")} {out}')


if __name__ == "__main__":
    main()
