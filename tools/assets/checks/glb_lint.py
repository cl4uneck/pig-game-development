#!/usr/bin/env python3
"""glb_lint.py - asset lint for agent-made GLB models (draft, toolkit 2026-12-09).

Pure Python 3 stdlib, no Blender: it checks the exported file, not the generator.

  python3 glb_lint.py <file.glb> --class pig.adult --budgets budgets.json --palette stage1.json [--out lint.json]

Rules (each can be made red, see checks/asset-checks.md):
  tris        triangles <= classes.<class>.max_tris
  size        world AABB size per glTF axis inside classes.<class>.size_m
  pivot       min Y of the AABB within global.pivot_ground_tolerance_m of 0 (stands on the ground)
  palette     every COLOR_0 value within global.max_delta_e2000 (CIEDE2000) of a palette entry
  vertex_colors unique 8-bit sRGB COLOR_0 colors <= global.max_vertex_colors
  color_attr  every primitive has COLOR_0
  materials   material count within global.min_materials..global.max_materials (default 1), no textures or images
  mode        triangles only (primitive mode 4)
  nodes       classes.<class>.required_nodes exist (pivots for interactable parts)
  morph       default morph target weights are 0 (base shape ships as built)
Also reports geo_hash: sha256 over rounded positions (1e-4 m), triangles (canonical order), 8-bit sRGB colours,
morph target deltas and node names. Two builds of the same spec must give the same geo_hash.
Exit code: 0 pass, 1 rule failed, 2 cannot read the file.
"""
import argparse
import hashlib
import json
import math
import struct
import sys

COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
NORM_MAX = {5121: 255.0, 5123: 65535.0, 5120: 127.0, 5122: 32767.0}


def read_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2:
        raise ValueError("not a glTF 2.0 binary")
    off, js, binc = 12, None, b""
    while off < len(data):
        clen, ctype = struct.unpack_from("<II", data, off)
        chunk = data[off + 8: off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            binc = chunk
        off += 8 + clen
    return js, binc


def _read(binc, base, stride, fmt, n, count, ctype=None, normalized=False):
    out = []
    for i in range(count):
        vals = struct.unpack_from("<" + fmt * n, binc, base + i * stride)
        if normalized:
            m = NORM_MAX[ctype]
            vals = tuple(max(v / m, -1.0) for v in vals)
        out.append(list(vals))
    return out


def accessor(js, binc, idx):
    a = js["accessors"][idx]
    fmt, size = COMP[a["componentType"]]
    n = NCOMP[a["type"]]
    count = a["count"]
    if "bufferView" in a:
        bv = js["bufferViews"][a["bufferView"]]
        base = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        out = _read(binc, base, bv.get("byteStride", size * n), fmt, n, count, a["componentType"], a.get("normalized", False))
    else:
        out = [[0.0] * n for _ in range(count)]
    sp = a.get("sparse")
    if sp:  # morph targets are written as sparse accessors by the Blender exporter
        ib = js["bufferViews"][sp["indices"]["bufferView"]]
        ifmt, isz = COMP[sp["indices"]["componentType"]]
        idx_list = _read(binc, ib.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0), isz, ifmt, 1, sp["count"])
        vb = js["bufferViews"][sp["values"]["bufferView"]]
        vals = _read(binc, vb.get("byteOffset", 0) + sp["values"].get("byteOffset", 0), size * n, fmt, n, sp["count"],
                     a["componentType"], a.get("normalized", False))
        for (i,), v in zip(idx_list, vals):
            out[i] = v
    return out


# ---------------------------------------------------------------- maths
def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def node_matrix(n):
    if "matrix" in n:
        m = n["matrix"]  # column-major
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    t = n.get("translation", [0, 0, 0])
    x, y, z, w = n.get("rotation", [0, 0, 0, 1])
    s = n.get("scale", [1, 1, 1])
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[0][0] * s[0], r[0][1] * s[1], r[0][2] * s[2], t[0]],
            [r[1][0] * s[0], r[1][1] * s[1], r[1][2] * s[2], t[1]],
            [r[2][0] * s[0], r[2][1] * s[1], r[2][2] * s[2], t[2]],
            [0, 0, 0, 1]]


def xform(m, p):
    return [m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3] for i in range(3)]


def lin_to_srgb(c):
    c = min(max(c, 0.0), 1.0)
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def srgb_to_lab(rgb):
    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.0
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def de2000(lab1, lab2):
    """CIEDE2000 (Sharma, Wu, Dalal 2005), kL=kC=kH=1."""
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if C1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if C2p else 0.0
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    elif abs(h2p - h1p) <= 180:
        dhp = h2p - h1p
    elif h2p - h1p > 180:
        dhp = h2p - h1p - 360
    else:
        dhp = h2p - h1p + 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2))
    Lbp = (L1 + L2) / 2
    Cbp = (C1p + C2p) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbp = (h1p + h2p + 360) / 2
    else:
        hbp = (h1p + h2p - 360) / 2
    T = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dtheta = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7))
    Sl = 1 + 0.015 * (Lbp - 50) ** 2 / math.sqrt(20 + (Lbp - 50) ** 2)
    Sc = 1 + 0.045 * Cbp
    Sh = 1 + 0.015 * Cbp * T
    Rt = -math.sin(math.radians(2 * dtheta)) * Rc
    return math.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


# ---------------------------------------------------------------- lint
def lint(path, cls, budgets, palette, require_morphs=()):
    js, binc = read_glb(path)
    g = budgets["global"]
    cb = budgets["classes"][cls]
    pal = [(c["name"], tuple(int(c["hex"].lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))) for c in palette["colors"]]
    pal_lab = [(n, srgb_to_lab(rgb)) for n, rgb in pal]

    tris, bad_modes, prims_no_color = 0, 0, 0
    mins, maxs = [math.inf] * 3, [-math.inf] * 3
    color_hist = {}
    morph_names = set()
    morph_nonzero = []
    h = hashlib.sha256()
    node_names = []

    def visit(ni, parent_m):
        nonlocal tris, bad_modes, prims_no_color
        n = js["nodes"][ni]
        m = mat_mul(parent_m, node_matrix(n))
        node_names.append(n.get("name", f"node{ni}"))
        h.update(n.get("name", "").encode())
        if "mesh" in n:
            mesh = js["meshes"][n["mesh"]]
            for tn in (mesh.get("extras", {}) or {}).get("targetNames", []):
                morph_names.add(tn)
            for wv in (n.get("weights") or mesh.get("weights") or []):
                if abs(wv) > 1e-6:
                    morph_nonzero.append(wv)
            for prim in mesh["primitives"]:
                if prim.get("mode", 4) != 4:
                    bad_modes += 1
                pos = accessor(js, binc, prim["attributes"]["POSITION"])
                if "indices" in prim:
                    idx = [i[0] for i in accessor(js, binc, prim["indices"])]
                else:
                    idx = list(range(len(pos)))
                tris += len(idx) // 3
                for p in pos:
                    w = xform(m, p)
                    for k in range(3):
                        mins[k] = min(mins[k], w[k])
                        maxs[k] = max(maxs[k], w[k])
                h.update(struct.pack("<%di" % (len(pos) * 3), *[round(c * 1e4) for p in pos for c in xform(m, p)]))
                # triangle order is not stable in the Blender 5.2 exporter (n-gon fills), so hash a
                # canonical list: each triangle rotated to its smallest index (winding kept), then sorted
                tri_list = sorted(min((idx[i], idx[i + 1], idx[i + 2]), (idx[i + 1], idx[i + 2], idx[i]),
                                      (idx[i + 2], idx[i], idx[i + 1])) for i in range(0, len(idx) - 2, 3))
                h.update(struct.pack("<%dI" % (len(tri_list) * 3), *[v for t in tri_list for v in t]))
                if "COLOR_0" in prim["attributes"]:
                    cols = accessor(js, binc, prim["attributes"]["COLOR_0"])
                    q = []
                    for c in cols:
                        s = tuple(round(lin_to_srgb(v) * 255) for v in c[:3])
                        q.extend(s)
                        color_hist[s] = color_hist.get(s, 0) + 1
                    h.update(bytes(q))
                else:
                    prims_no_color += 1
                for t in prim.get("targets", []):
                    if "POSITION" in t:
                        d = accessor(js, binc, t["POSITION"])
                        h.update(struct.pack("<%di" % (len(d) * 3), *[round(c * 1e4) for p in d for c in p]))
        for c in n.get("children", []):
            visit(c, m)

    ident = [[1 if i == j else 0 for j in range(4)] for i in range(4)]
    scene = js["scenes"][js.get("scene", 0)]
    for ni in scene["nodes"]:
        visit(ni, ident)

    size = [maxs[k] - mins[k] for k in range(3)]
    # palette conformance
    worst, off = 0.0, []
    usage = {}
    for s, cnt in color_hist.items():
        lab = srgb_to_lab(tuple(v / 255 for v in s))
        best = min(((de2000(lab, pl), n) for n, pl in pal_lab))
        worst = max(worst, best[0])
        usage[best[1]] = usage.get(best[1], 0) + cnt
        if best[0] > g["max_delta_e2000"]:
            off.append({"srgb": "#%02X%02X%02X" % s, "nearest": best[1], "dE2000": round(best[0], 2), "verts": cnt})

    checks = []

    def rule(name, ok, value, limit):
        checks.append({"rule": name, "pass": bool(ok), "value": value, "limit": limit})

    rule("tris", tris <= cb["max_tris"], tris, cb["max_tris"])
    for k, ax in enumerate("xyz"):
        lo, hi = cb["size_m"][ax]
        rule(f"size_{ax}", lo <= size[k] <= hi, round(size[k], 4), [lo, hi])
    rule("pivot_ground", abs(mins[1]) <= g["pivot_ground_tolerance_m"], round(mins[1], 4), g["pivot_ground_tolerance_m"])
    rule("color_attr", prims_no_color == 0, prims_no_color, 0)
    rule("palette", not off and bool(color_hist), round(worst, 3), g["max_delta_e2000"])
    max_colors = g.get("max_vertex_colors", 16)
    rule("vertex_colors", len(color_hist) <= max_colors, len(color_hist), max_colors)
    nmat = len(js.get("materials", []))
    min_mat = g.get("min_materials", 1)
    max_mat = g["max_materials"]
    mat_limit = max_mat if min_mat == max_mat else [min_mat, max_mat]
    rule("materials", min_mat <= nmat <= max_mat, nmat, mat_limit)
    rule("no_textures", not js.get("textures") and not js.get("images"), len(js.get("images", [])), 0)
    rule("mode_triangles", bad_modes == 0, bad_modes, 0)
    rule("morph_default_zero", not morph_nonzero, morph_nonzero[:4], 0)
    req = cb.get("required_nodes", [])
    missing = [r for r in req if r not in node_names]
    rule("required_nodes", not missing, missing, req)
    if require_morphs:  # rigged R1 pig: thin/fat must survive skinning and export (toolkit-fix 2026-12-09)
        miss_m = [m for m in require_morphs if m not in morph_names]
        rule("required_morphs", not miss_m, sorted(morph_names), list(require_morphs))

    return {
        "file": path, "class": cls, "pass": all(c["pass"] for c in checks), "checks": checks,
        "tris": tris, "materials": nmat, "size_m": [round(v, 4) for v in size],
        "aabb_min": [round(v, 4) for v in mins], "aabb_max": [round(v, 4) for v in maxs],
        "nodes": node_names, "morph_targets": sorted(morph_names),
        "palette": {"id": palette["id"], "max_dE2000": round(worst, 3), "unique_colors": len(color_hist),
                    "usage_verts": dict(sorted(usage.items())), "off_palette": off[:20]},
        "geo_hash": h.hexdigest(),
        "generator": js.get("asset", {}).get("generator"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("glb")
    ap.add_argument("--class", dest="cls", required=True)
    ap.add_argument("--budgets", required=True)
    ap.add_argument("--palette", required=True)
    ap.add_argument("--out")
    ap.add_argument("--require-morphs", default="", help="comma list of morph target names that must exist, e.g. thin,fat")
    a = ap.parse_args()
    budgets = json.load(open(a.budgets, encoding="utf-8"))
    palette = json.load(open(a.palette, encoding="utf-8"))
    try:
        rep = lint(a.glb, a.cls, budgets, palette, [m for m in a.require_morphs.split(",") if m])
    except Exception as e:  # noqa: BLE001
        rep = {"file": a.glb, "pass": False, "error": f"{type(e).__name__}: {e}"}
        print(json.dumps(rep))
        sys.exit(2)
    text = json.dumps(rep, indent=2, ensure_ascii=False)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    print(json.dumps({"pass": rep["pass"], "tris": rep["tris"], "size_m": rep["size_m"],
                      "failed": [c["rule"] for c in rep["checks"] if not c["pass"]], "geo_hash": rep["geo_hash"][:16]}))
    sys.exit(0 if rep["pass"] else 1)


if __name__ == "__main__":
    main()
