"""Tests of the Blender -> glTF pipeline (roadmap 1.13, A7): cube export, glTF-Validator, --changed mapping,
provenance gate on a .glb. Tests that need Blender or the validator are skipped when they are missing
(install the validator with 'npm ci' in tools/). Stdlib unittest only.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "assets"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_models  # noqa: E402
from checks import gltf_validate, provenance  # noqa: E402
from checks.common import sha256_bytes  # noqa: E402
from test_checks import TempRepo, errors  # noqa: E402

BLENDER = build_models.BLENDER
HAVE_BLENDER = os.path.isfile(BLENDER)
HAVE_VALIDATOR = bool(shutil.which("node")) and (TOOLS / "node_modules" / "gltf-validator").is_dir()
JOBS = TOOLS / "assets" / "data" / "jobs.models.json"
_cube: dict = {}


def cube_glb() -> bytes:
    """A Blender-exported cube (tools/assets/smoke_export.py), built once per test run."""
    if "bytes" not in _cube:
        tmp = Path(tempfile.mkdtemp(prefix="pig-cube-"))
        out = tmp / "cube.glb"
        proc = subprocess.run(build_models.blender_cmd(str(TOOLS / "assets" / "smoke_export.py"), [str(out)]),
                              capture_output=True, text=True, timeout=180, encoding="utf-8", errors="replace")
        assert proc.returncode == 0 and out.is_file(), proc.stdout + proc.stderr
        _cube["bytes"] = out.read_bytes()
        shutil.rmtree(tmp, ignore_errors=True)
    return _cube["bytes"]


class MapChangedTest(unittest.TestCase):
    """--changed picks only the jobs a changed file touches (no Blender needed)."""

    def setUp(self):
        self.jobs = json.loads(JOBS.read_text(encoding="utf-8"))
        base = JOBS.parent
        self.res = lambda p: str(next(c for c in (base / p, TOOLS / "assets" / p, REPO / p) if c.exists()))
        self.pal = str(base / "palettes" / "stage1.json")
        self.bud = str(base / "budgets.json")

    def map(self, *files):
        return build_models.map_changed(self.jobs, str(JOBS), self.res, self.pal, self.bud, list(files))

    def test_spec_maps_to_its_job_only(self):
        info, err = self.map(str(TOOLS / "assets" / "data" / "props" / "straw_bale.json"))
        self.assertIsNone(err)
        self.assertEqual(info["ids"], ["prop_straw_bale"])

    def test_generator_maps_to_all_its_jobs(self):
        info, err = self.map(str(TOOLS / "assets" / "gen_prop.py"))
        self.assertIsNone(err)
        self.assertGreaterEqual(len(info["ids"]), 3)
        self.assertLess(len(info["ids"]), len(self.jobs["green"]))

    def test_shared_code_and_palette_map_to_everything(self):
        for f in (TOOLS / "assets" / "lib" / "pg_style.py", Path(self.pal)):
            info, err = self.map(str(f))
            self.assertIsNone(err)
            self.assertEqual(len(info["ids"]), len(self.jobs["green"]))

    def test_red_unknown_spec_and_unrelated_file(self):
        info, err = self.map(str(TOOLS / "assets" / "data" / "props" / "no_such_prop.json"))
        self.assertIn("used by no job", err)
        _, err = self.map(str(REPO / "README.md"))
        self.assertIn("no changed file maps to a job", err)

    def test_checks_folder_maps_to_everything(self):
        info, err = self.map(str(TOOLS / "assets" / "checks" / "gltf_validate.js"))
        self.assertIsNone(err)
        self.assertEqual(len(info["ids"]), len(self.jobs["green"]))


def triangle_gltf() -> dict:
    return {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"uri": "tri.bin", "byteLength": 36}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36, "target": 34962}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                           "min": [0, 0, 0], "max": [1, 1, 0]}]}


@unittest.skipUnless(HAVE_VALIDATOR, "run 'npm ci' in tools/")
class ExternalResourceTest(unittest.TestCase):
    """A .gltf with a relative .bin: valid when the .bin sits next to it, a real error when it does not."""

    def run_wrapper(self, folder: Path) -> subprocess.CompletedProcess:
        return subprocess.run(["node", str(TOOLS / "assets" / "checks" / "gltf_validate.js"), str(folder / "tri.gltf"),
                               str(TOOLS / "node_modules" / "gltf-validator")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)

    def folder(self, with_bin: bool) -> Path:
        out = Path(tempfile.mkdtemp(prefix="pig-gltf-ext-"))
        self.addCleanup(shutil.rmtree, out, True)
        (out / "tri.gltf").write_text(json.dumps(triangle_gltf()), encoding="utf-8")
        if with_bin:
            (out / "tri.bin").write_bytes(struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0))
        return out

    def test_gltf_with_bin_is_valid(self):
        proc = self.run_wrapper(self.folder(True))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip().splitlines()[-1])["errors"], 0)

    def test_gltf_without_bin_is_an_error(self):
        proc = self.run_wrapper(self.folder(False))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertGreater(json.loads(proc.stdout.strip().splitlines()[-1])["errors"], 0)


class LfsPointerTest(TempRepo):
    def test_pointer_is_skipped_locally_and_an_error_in_ci(self):
        pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 1234\n"
        self.write("assets/models/m.glb", pointer)
        self.assertEqual(errors(gltf_validate.run(self.root, False)), [])
        self.assertEqual([f["path"] for f in errors(gltf_validate.run(self.root, True))], ["assets/models/m.glb"])


class ModelGeneratorTest(TempRepo):
    def setUp(self):
        super().setUp()
        for rel in (provenance.SCHEMA, provenance.ALLOWLIST):
            self.write(rel, (REPO / rel).read_bytes())
        self.model = "assets/models/pig.glb"
        self.write(self.model, b"model")
        self.record = {"path": self.model, "sha256": sha256_bytes(b"model"), "tool": "blender-bpy",
                       "license": "project-owned", "ai_generated": False,
                       "created_utc": "2026-12-13T00:00:00Z", "author_agent": "test"}

    def check(self):
        self.write(provenance.REGISTRY, json.dumps(self.record) + "\n")
        provenance.fix_credits(self.root)
        return errors(provenance.run(self.root, False))

    def test_missing_and_escaping_generators_are_rejected(self):
        for script in (None, "", "missing.py", "../outside.py", "/tmp/outside.py", "C:\\outside.py", "assets"):
            with self.subTest(script=script):
                self.record["script"] = script
                found = self.check()
                self.assertTrue(any(f["path"] == provenance.REGISTRY + ":1" and self.model in f["message"]
                                    and "script" in f["message"] for f in found), found)

    def test_existing_scripts_and_wrappers_are_not_executed(self):
        for script in ("tools/generate.py", "tools/rig.sh"):
            self.write(script, "raise an error if executed")
            self.record["script"] = script
            self.assertEqual(self.check(), [])
        self.record["path"] = "assets/models/pig.FBX"
        self.write(self.record["path"], b"model")
        (self.root / self.model).unlink()
        self.assertEqual(self.check(), [])

    def test_symlink_outside_is_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "generate.py"
            target.write_text("generator", encoding="utf-8")
            link = self.root / "generator.py"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symlinks unavailable")
            self.record["script"] = "generator.py"
            self.assertTrue(any("script" in f["message"] for f in self.check()))

    def test_other_assets_and_third_party_models_need_no_generator(self):
        self.record["license"] = "CC0-1.0"
        self.assertEqual(self.check(), [])
        self.record["license"] = "project-owned"
        self.record["path"] = "assets/models/data.json"
        self.write(self.record["path"], b"model")
        (self.root / self.model).unlink()
        self.assertEqual(self.check(), [])


@unittest.skipUnless(HAVE_BLENDER, "Blender not installed")
class CubeExportTest(unittest.TestCase):
    def test_cube_exports_to_glb(self):
        data = cube_glb()
        self.assertEqual(data[:4], b"glTF")

    @unittest.skipUnless(HAVE_VALIDATOR, "run 'npm ci' in tools/")
    def test_cube_passes_validator_with_json_report(self):
        out = Path(tempfile.mkdtemp(prefix="pig-gltf-"))
        self.addCleanup(shutil.rmtree, out, True)
        (out / "cube.glb").write_bytes(cube_glb())
        proc = subprocess.run(["node", str(TOOLS / "assets" / "checks" / "gltf_validate.js"), str(out / "cube.glb"),
                               str(TOOLS / "node_modules" / "gltf-validator")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(report["errors"], 0)


@unittest.skipUnless(HAVE_BLENDER and HAVE_VALIDATOR, "needs Blender and 'npm ci' in tools/")
class GltfCheckAndProvenanceTest(TempRepo):
    ASSET = "assets/models/cube.glb"

    def setUp(self):
        super().setUp()
        for rel in (provenance.SCHEMA, provenance.ALLOWLIST, gltf_validate.WRAPPER):
            self.write(rel, (REPO / rel).read_bytes())
        (self.root / "tools").mkdir(exist_ok=True)
        shutil.copytree(TOOLS / "node_modules" / "gltf-validator", self.root / gltf_validate.MODULE)  # no symlink: Windows
        self.glb = cube_glb()
        self.write(self.ASSET, self.glb)
        self.write("tools/generator.py", "# generator")

    def record(self, **overrides) -> dict:
        record = {"path": self.ASSET, "sha256": sha256_bytes(self.glb), "tool": "blender-bpy", "license": "project-owned",
                  "ai_generated": False, "created_utc": "2026-12-13T00:00:00Z", "author_agent": "claude",
                  "script": "tools/generator.py"}
        record.update(overrides)
        return record

    def registry(self, *records: dict) -> list[dict]:
        self.write(provenance.REGISTRY, "".join(json.dumps(r) + "\n" for r in records))
        provenance.fix_credits(self.root)
        return errors(provenance.run(self.root, False))

    def test_red_glb_without_record_then_green(self):
        found = self.registry()
        self.assertEqual([f["path"] for f in found], [self.ASSET])
        self.assertEqual(self.registry(self.record()), [])

    def test_red_glb_with_denied_license_then_green(self):
        found = self.registry(self.record(license="CC-BY-NC-4.0"))
        self.assertTrue(any("denied" in f["message"] for f in found), found)
        self.assertEqual(self.registry(self.record()), [])

    def test_validator_check_green_with_report(self):
        report = self.root / "report.json"
        os.environ["PIG_GLTF_REPORT"] = str(report)
        self.addCleanup(os.environ.pop, "PIG_GLTF_REPORT", None)
        self.assertEqual(errors(gltf_validate.run(self.root, True)), [])
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual([(f["path"], f["errors"]) for f in data["files"]], [(self.ASSET, 0)])

    def test_validator_check_red_on_broken_glb(self):
        broken = bytearray(self.glb)
        broken[12:16] = b"\xff\xff\xff\x7f"  # first chunk length lies
        self.write(self.ASSET, bytes(broken))
        found = errors(gltf_validate.run(self.root, True))
        self.assertEqual([f["path"] for f in found], [self.ASSET])
        self.write(self.ASSET, self.glb)
        self.assertEqual(errors(gltf_validate.run(self.root, True)), [])


if __name__ == "__main__":
    unittest.main()
