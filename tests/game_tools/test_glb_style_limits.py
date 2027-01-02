"""Style limits tests for tools/assets/checks/glb_lint.py (roadmap 1.13+.2, #1327):
- Max 16 unique 8-bit sRGB COLOR_0 vertex colors across the model (even when all are within dE2000 <= 3).
- Duplicate colors across multiple primitives are counted once (union across model).
- Exactly 1 material required (0 and >1 materials both fail).
- Existing D1 GLB assets pass with exit code 0.
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LINT = REPO / "tools" / "assets" / "checks" / "glb_lint.py"
BUDGETS = REPO / "tools" / "assets" / "data" / "budgets.json"
PALETTE_D1 = REPO / "tools" / "assets" / "data" / "palettes" / "stage1-d1.json"
D1_DIR = REPO / "assets" / "source" / "d1"
sys.dont_write_bytecode = True

D1_ASSETS = [
    ("char_worker.glb", "human"),
    ("pig_landrace_piglet.glb", "pig.piglet"),
    ("prop_drum.glb", "prop.drum"),
    ("prop_feeder_trough.glb", "prop.trough"),
    ("prop_feed_cart.glb", "prop.feed_cart"),
    ("prop_gate_latch.glb", "prop.gate"),
    ("prop_heat_lamp.glb", "prop.heat_lamp"),
    ("prop_straw_bale.glb", "prop.bale"),
]


def _srgb_u8_to_lin(u8: int) -> float:
    c = u8 / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _near_palette_srgb_colors(count: int) -> list[tuple[int, int, int]]:
    """Return `count` distinct 8-bit sRGB colors within dE2000 <= 3 of #C1C4C4 (concrete_light)."""
    base = (193, 196, 196)
    colors: list[tuple[int, int, int]] = []
    for dr in (-1, 0, 1):
        for dg in (-1, 0, 1):
            for db in (-1, 0, 1):
                colors.append((base[0] + dr, base[1] + dg, base[2] + db))
                if len(colors) == count:
                    return colors
    raise ValueError(f"Requested too many nearby colors: {count}")


def make_multi_prim_glb(
    prim_colors: list[list[tuple[int, int, int]]],
    materials_count: int = 1,
    size: tuple[float, float, float] = (1.5, 0.3, 0.5),
) -> bytes:
    """Build a GLB with one triangle per primitive, using the given 8-bit sRGB vertex colors."""
    sx, sy, sz = size
    binc = bytearray()
    accessors = []
    buffer_views = []
    primitives = []

    for colors in prim_colors:
        nverts = max(3, len(colors))
        # Place vertices within [0..sx, 0..sy, 0..sz] so size and pivot_ground pass.
        positions = []
        for i in range(nverts):
            t = i / max(1, nverts - 1)
            x = sx * t
            y = sy if i % 2 else 0.0
            z = sz if (i // 2) % 2 else 0.0
            positions.append((x, y, z))
        # Pad/repeat colors to match vertex count
        vcolors = [colors[i % len(colors)] for i in range(nverts)]
        indices = []
        for i in range(0, nverts - 2):
            indices.extend((0, i + 1, i + 2))
        if not indices:
            indices = [0, 1, 2]

        pos_bytes = b"".join(struct.pack("<3f", *p) for p in positions)
        col_bytes = b"".join(struct.pack("<3f", *(_srgb_u8_to_lin(c) for c in rgb)) for rgb in vcolors)
        idx_bytes = b"".join(struct.pack("<H", idx) for idx in indices)
        idx_bytes += b"\0" * (-len(idx_bytes) % 4)

        pos_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": len(binc), "byteLength": len(pos_bytes)})
        binc.extend(pos_bytes)

        col_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": len(binc), "byteLength": len(col_bytes)})
        binc.extend(col_bytes)

        idx_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": len(binc), "byteLength": len(indices) * 2})
        binc.extend(idx_bytes)

        pos_acc = len(accessors)
        accessors.append({
            "bufferView": pos_bv,
            "componentType": 5126,
            "count": nverts,
            "type": "VEC3",
            "min": [min(p[0] for p in positions), min(p[1] for p in positions), min(p[2] for p in positions)],
            "max": [max(p[0] for p in positions), max(p[1] for p in positions), max(p[2] for p in positions)],
        })
        col_acc = len(accessors)
        accessors.append({
            "bufferView": col_bv,
            "componentType": 5126,
            "count": nverts,
            "type": "VEC3",
        })
        idx_acc = len(accessors)
        accessors.append({
            "bufferView": idx_bv,
            "componentType": 5123,
            "count": len(indices),
            "type": "SCALAR",
        })

        prim: dict = {"attributes": {"POSITION": pos_acc, "COLOR_0": col_acc}, "indices": idx_acc}
        if materials_count > 0:
            prim["material"] = 0
        primitives.append(prim)

    materials = [{"name": f"mat_{i}"} for i in range(materials_count)]
    js = {
        "asset": {"version": "2.0", "generator": "test_glb_style_limits"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "trough", "mesh": 0}],
        "materials": materials,
        "meshes": [{"primitives": primitives}],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(binc)}],
    }
    jb = json.dumps(js, separators=(",", ":")).encode("utf-8")
    jb += b" " * (-len(jb) % 4)
    total = 12 + 8 + len(jb) + 8 + len(binc)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(jb), 0x4E4F534A)
        + jb
        + struct.pack("<II", len(binc), 0x004E4942)
        + bytes(binc)
    )


class GlbStyleLimitsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_lint(self, data: bytes, cls: str = "prop.trough", name: str = "test.glb") -> tuple[int, dict]:
        f = self.dir / name
        f.write_bytes(data)
        return self.run_lint_path(f, cls=cls, out_name=name + ".json")

    def run_lint_path(self, path: Path, cls: str = "prop.trough", out_name: str = "out.json") -> tuple[int, dict]:
        out = self.dir / out_name
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                str(LINT),
                str(path),
                "--class",
                cls,
                "--budgets",
                str(BUDGETS),
                "--palette",
                str(PALETTE_D1),
                "--out",
                str(out),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        rep = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else json.loads(p.stdout)
        return p.returncode, rep

    def check_by_rule(self, rep: dict, rule_name: str) -> dict:
        for c in rep["checks"]:
            if c["rule"] == rule_name:
                return c
        self.fail(f"Rule {rule_name!r} not found in checks: {rep['checks']}")

    def test_16_vertex_colors_within_palette_pass(self):
        colors = _near_palette_srgb_colors(16)
        code, rep = self.run_lint(make_multi_prim_glb([colors]))
        self.assertEqual(code, 0, rep)
        self.assertTrue(rep["pass"])
        self.assertEqual(rep["palette"]["unique_colors"], 16)
        vc = self.check_by_rule(rep, "vertex_colors")
        self.assertEqual((vc["pass"], vc["value"], vc["limit"]), (True, 16, 16))

    def test_17_vertex_colors_within_palette_fail_separate_rule(self):
        colors = _near_palette_srgb_colors(17)
        code, rep = self.run_lint(make_multi_prim_glb([colors]))
        self.assertEqual(code, 1, rep)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["palette"]["unique_colors"], 17)
        # Palette distance check still passes (all 17 colors are within dE2000 <= 3)
        pal_check = self.check_by_rule(rep, "palette")
        self.assertTrue(pal_check["pass"], pal_check)
        # Separate vertex_colors check fails with actual count and limit 16
        vc = self.check_by_rule(rep, "vertex_colors")
        self.assertEqual((vc["pass"], vc["value"], vc["limit"]), (False, 17, 16))

    def test_duplicate_colors_across_primitives_counted_once(self):
        colors16 = _near_palette_srgb_colors(16)
        # Split across two primitives with overlap (10 + 10 = 16 unique)
        prim1 = colors16[:10]
        prim2 = colors16[6:]
        code, rep = self.run_lint(make_multi_prim_glb([prim1, prim2]))
        self.assertEqual(code, 0, rep)
        self.assertEqual(rep["palette"]["unique_colors"], 16)

        # Adding a 17th unique color in the second primitive triggers the limit
        colors17 = _near_palette_srgb_colors(17)
        code2, rep2 = self.run_lint(make_multi_prim_glb([colors17[:10], colors17[6:]]))
        self.assertEqual(code2, 1, rep2)
        vc = self.check_by_rule(rep2, "vertex_colors")
        self.assertEqual((vc["pass"], vc["value"], vc["limit"]), (False, 17, 16))

    def test_zero_materials_rejected(self):
        colors = _near_palette_srgb_colors(3)
        code, rep = self.run_lint(make_multi_prim_glb([colors], materials_count=0))
        self.assertEqual(code, 1, rep)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["materials"], 0)
        mat = self.check_by_rule(rep, "materials")
        self.assertEqual((mat["pass"], mat["value"], mat["limit"]), (False, 0, 1))

    def test_multiple_materials_rejected(self):
        colors = _near_palette_srgb_colors(3)
        code, rep = self.run_lint(make_multi_prim_glb([colors], materials_count=2))
        self.assertEqual(code, 1, rep)
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["materials"], 2)
        mat = self.check_by_rule(rep, "materials")
        self.assertEqual((mat["pass"], mat["value"], mat["limit"]), (False, 2, 1))

    def test_existing_d1_assets_pass(self):
        for filename, cls in D1_ASSETS:
            path = D1_DIR / filename
            if not path.is_file() or path.read_bytes().startswith(b"version https://git-lfs.github.com"):
                self.skipTest(f"LFS asset not materialized: {path}")
            code, rep = self.run_lint_path(path, cls=cls, out_name=f"{filename}.json")
            self.assertEqual(code, 0, f"{filename}: {rep}")
            self.assertTrue(rep["pass"], filename)
            self.assertEqual(rep["materials"], 1, filename)
            self.assertLessEqual(rep["palette"]["unique_colors"], 16, filename)


if __name__ == "__main__":
    unittest.main()
