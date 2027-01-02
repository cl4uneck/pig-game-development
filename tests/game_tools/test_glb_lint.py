"""Asset lint v0 (roadmap 1.13+, Б3/П12): red and green runs of tools/assets/checks/glb_lint.py on synthetic GLBs
(pure stdlib, no Blender), geo_hash stability under triangle reordering, and *.glb routed to LFS by .gitattributes.
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LINT = REPO / "tools" / "assets" / "checks" / "glb_lint.py"
BUDGETS = REPO / "tools" / "assets" / "data" / "budgets.json"
PALETTE = REPO / "tools" / "assets" / "data" / "palettes" / "stage1.json"
sys.dont_write_bytecode = True

BOX_TRIS = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
            (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]


def _srgb_to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def make_glb(size=(1.5, 0.3, 0.5), y0=0.0, tris=None, color="#EDEBE4", with_color=True, node="trough") -> bytes:
    """Box (x, y, z in glTF metres) with its bottom at y0; vertex colour COLOR_0 linear float."""
    sx, sy, sz = size
    pos = [(x, y0 + y, z) for y in (0, sy) for (x, z) in ((0, 0), (sx, 0), (sx, sz), (0, sz))]
    tris = BOX_TRIS if tris is None else tris
    rgb = [_srgb_to_lin(int(color[i:i + 2], 16) / 255) for i in (1, 3, 5)]
    pos_b = b"".join(struct.pack("<3f", *p) for p in pos)
    col_b = b"".join(struct.pack("<3f", *rgb) for _ in pos)
    idx_b = b"".join(struct.pack("<3H", *t) for t in tris)
    idx_b += b"\0" * (-len(idx_b) % 4)
    binc = pos_b + col_b + idx_b
    attrs = {"POSITION": 0}
    accs = [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3",
             "min": [0, y0, 0], "max": [sx, y0 + sy, sz]}]
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b)}]
    if with_color:
        attrs["COLOR_0"] = 1
        accs.append({"bufferView": 1, "componentType": 5126, "count": 8, "type": "VEC3"})
        views.append({"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(col_b)})
    else:
        accs.append({"bufferView": 1, "componentType": 5126, "count": 8, "type": "VEC3"})
        views.append({"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(col_b)})
    accs.append({"bufferView": 2, "componentType": 5123, "count": len(tris) * 3, "type": "SCALAR"})
    views.append({"buffer": 0, "byteOffset": len(pos_b) + len(col_b), "byteLength": len(tris) * 6})
    js = {"asset": {"version": "2.0", "generator": "test"}, "scene": 0, "scenes": [{"nodes": [0]}],
          "nodes": [{"name": node, "mesh": 0}], "materials": [{"name": "m"}],
          "meshes": [{"primitives": [{"attributes": attrs, "indices": 2, "material": 0}]}],
          "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(binc)}]}
    jb = json.dumps(js, separators=(",", ":")).encode()
    jb += b" " * (-len(jb) % 4)
    total = 12 + 8 + len(jb) + 8 + len(binc)
    return (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(jb), 0x4E4F534A) + jb
            + struct.pack("<II", len(binc), 0x004E4942) + binc)


class GlbLintTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_lint(self, data: bytes, cls="prop.trough", name="a.glb"):
        f = self.dir / name
        f.write_bytes(data)
        out = self.dir / (name + ".json")
        p = subprocess.run([sys.executable, "-B", str(LINT), str(f), "--class", cls, "--budgets", str(BUDGETS),
                            "--palette", str(PALETTE), "--out", str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        rep = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else json.loads(p.stdout)
        return p.returncode, rep

    def failed(self, rep):
        return [c["rule"] for c in rep["checks"] if not c["pass"]]

    def test_green_box_in_budget(self):
        code, rep = self.run_lint(make_glb())
        self.assertEqual((code, self.failed(rep)), (0, []))
        self.assertEqual(rep["tris"], 12)

    def test_red_too_big_floating_off_palette_no_color(self):
        code, rep = self.run_lint(make_glb(size=(4.0, 0.3, 0.5)))
        self.assertEqual((code, self.failed(rep)), (1, ["size_x"]))
        code, rep = self.run_lint(make_glb(y0=0.5))
        self.assertEqual((code, self.failed(rep)), (1, ["pivot_ground"]))
        code, rep = self.run_lint(make_glb(color="#FF00FF"))
        self.assertEqual((code, self.failed(rep)), (1, ["palette"]))
        code, rep = self.run_lint(make_glb(with_color=False))
        self.assertEqual(code, 1)
        self.assertIn("color_attr", self.failed(rep))

    def test_red_missing_required_nodes(self):
        code, rep = self.run_lint(make_glb(size=(2.0, 1.0, 0.1), node="bale"), cls="prop.gate")
        self.assertEqual(code, 1)
        self.assertIn("required_nodes", self.failed(rep))

    def test_red_corrupt_glb_exit_2(self):
        code, rep = self.run_lint(make_glb()[:40])
        self.assertEqual(code, 2)
        self.assertFalse(rep["pass"])

    def test_geo_hash_ignores_triangle_order_and_catches_geometry(self):
        _, a = self.run_lint(make_glb())
        _, b = self.run_lint(make_glb(tris=list(reversed(BOX_TRIS))), name="b.glb")
        rot = [(t[1], t[2], t[0]) for t in BOX_TRIS]  # same triangles, rotated start index
        _, c = self.run_lint(make_glb(tris=rot), name="c.glb")
        _, d = self.run_lint(make_glb(size=(1.6, 0.3, 0.5)), name="d.glb")
        self.assertEqual(a["geo_hash"], b["geo_hash"])
        self.assertEqual(a["geo_hash"], c["geo_hash"])
        self.assertNotEqual(a["geo_hash"], d["geo_hash"])


@unittest.skipUnless(shutil.which("git"), "git is missing")
class GlbLfsTest(unittest.TestCase):
    def attr(self, path):
        p = subprocess.run(["git", "-C", str(REPO), "check-attr", "filter", "--", path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return p.stdout.strip().rsplit(": ", 1)[-1]

    def test_glb_and_gltf_go_to_lfs_in_any_case(self):
        for name in ("assets/source/a.glb", "assets/source/A.GLB", "x/b.gltf", "x/B.Gltf"):
            self.assertEqual(self.attr(name), "lfs", name)

    def test_red_text_source_is_not_lfs(self):
        self.assertNotEqual(self.attr("tools/assets/build_models.py"), "lfs")


if __name__ == "__main__":
    unittest.main()
