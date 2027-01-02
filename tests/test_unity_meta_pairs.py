import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from checks import unity_meta_pairs  # noqa: E402


class UnityMetaPairsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        (self.repo / "game/Assets").mkdir(parents=True)
        (self.repo / "sim/Sim.Core").mkdir(parents=True)
        self.write_manifest(**{"com.pig.sim": "file:../../sim/Sim.Core", "com.unity.test-framework": "1.0.0"})

    def write(self, path, text=""):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")

    def write_meta(self, target, guid):
        self.write(f"{target}.meta", f"fileFormatVersion: 2\nguid: {guid}\n")

    def write_manifest(self, **dependencies):
        self.write("game/Packages/manifest.json", json.dumps({"dependencies": dependencies}))

    def check(self):
        return unity_meta_pairs.run(self.repo, ci=True)

    def test_sim_source_requires_meta(self):
        source = "sim/Sim.Core/New.cs"
        self.write(source)
        findings = self.check()
        self.assertEqual([(item["severity"], item["path"]) for item in findings], [("error", source)])
        self.assertIn("asset without .meta", findings[0]["message"])

        self.write_meta(source, "1" * 32)
        self.assertEqual(self.check(), [])

    def test_orphan_in_another_local_package(self):
        self.write_manifest(**{
            "com.pig.sim": "file:../../sim/Sim.Core",
            "com.pig.other": "file:../../local/Other",
        })
        target = "local/Other/Removed.cs"
        self.write_meta(target, "2" * 32)
        findings = self.check()
        self.assertEqual([item["path"] for item in findings], [f"{target}.meta"])
        self.assertIn(".meta without its asset", findings[0]["message"])

    def test_duplicate_guid_across_assets_and_local_package(self):
        guid = "ab" * 16
        for target, value in (("game/Assets/A.cs", guid), ("sim/Sim.Core/B.cs", guid.upper())):
            self.write(target)
            self.write_meta(target, value)

        findings = self.check()
        self.assertEqual(len(findings), 1)
        self.assertIn(f"duplicate Unity GUID {guid}", findings[0]["message"])
        self.assertIn("game/Assets/A.cs.meta", findings[0]["message"])
        self.assertIn("sim/Sim.Core/B.cs.meta", findings[0]["message"])

    def test_ignores_build_outputs_and_unity_ignored_entries(self):
        self.write_manifest(**{
            "com.pig.sim": "file:../../sim/Sim.Core",
            "com.pig.generated": "file:../../sim/.artifacts/Generated",
        })
        for entry in (
            "bin/Debug/NoMeta.dll", "obj/Orphan.cs.meta", ".hidden/NoMeta.cs",
            ".hidden-file", "Samples~/NoMeta.cs", "cvs/NoMeta.cs", "ignored.tmp",
        ):
            self.write(f"sim/Sim.Core/{entry}")
        self.write("sim/.artifacts/Generated/NoMeta.dll")
        self.assertEqual(self.check(), [])

    def test_default_cli_path_is_game_assets(self):
        script = self.repo / "tools/unity_meta_check.py"
        script.parent.mkdir()
        shutil.copyfile(TOOLS / script.name, script)
        self.write("assets/Root.cs")
        self.write("game/Assets/Game.cs")

        result = subprocess.run(
            [sys.executable, str(script)], cwd=self.repo, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["missing_meta"], ["Game.cs"])
