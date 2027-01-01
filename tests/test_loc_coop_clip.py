"""M2 2.20.8: co-op cutscene policy is enforced by the import CLI."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "tools/loc/import_strings.py"


class CoopClipTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.content = Path(temp.name) / "content"
        loc = self.content / "loc"
        loc.mkdir(parents=True)
        for name in ("actions.json", "glossary.csv", "death.csv", "electric_fence.cutscene.json"):
            shutil.copyfile(ROOT / "content/loc" / name, loc / name)
        self.spec = loc / "electric_fence.cutscene.json"
        self.clip = self.content / "deathclips/electric_fence.none.json"
        self.clip.parent.mkdir()
        shutil.copyfile(ROOT / "content/deathclips/electric_fence.none.json", self.clip)
        self.original_clip = json.loads(self.clip.read_text(encoding="utf-8"))
        self.output = Path(temp.name) / "projection.json"

    def run_import(self):
        run = subprocess.run(
            [sys.executable, "-X", "utf8", IMPORT, "--content", self.content,
             "--out", self.output], cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60)
        return run, json.loads(run.stdout)

    def test_coop_policy_mismatches(self):
        for file_name, field, value in (
            ("spec", "skip", "everyone"),
            ("spec", "lateJoin", "full_screen"),
            ("clip", "skippable", False),
            ("clip", "coop_visibility", "everyone_fullscreen"),
        ):
            with self.subTest(field=field):
                path = getattr(self, file_name)
                original = path.read_text(encoding="utf-8")
                data = json.loads(original)
                data[field] = value
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                try:
                    run, report = self.run_import()
                    self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                    self.assertIn("clip_mismatch", [f["code"] for f in report["findings"]])
                    self.assertFalse(self.output.exists())
                finally:
                    path.write_text(original, encoding="utf-8")

    def test_original_policy_projects_original_sequence(self):
        run, report = self.run_import()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn("clip_mismatch", [f["code"] for f in report["findings"]])
        scene = json.loads(self.output.read_text(encoding="utf-8"))["cutscene"]
        self.assertEqual(scene["skip"], "local_only")
        self.assertEqual(scene["lateJoin"], "in_world_only")
        self.assertEqual(scene["sequence"], self.original_clip)


if __name__ == "__main__":
    unittest.main()
