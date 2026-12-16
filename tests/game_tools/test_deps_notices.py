"""End-to-end fixtures for the Unity dependency notices CLI without Unity."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "tools" / "legal" / "deps_notices.py"
NOTICES = "THIRD_PARTY_NOTICES.md"


class DepsNoticesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "Сборка 日本"
        self.root.mkdir()
        self.manifest = self.root / "manifest.json"
        self.lock = self.root / "packages-lock.json"
        self.licenses = self.root / "лицензии.json"
        self.assets = self.root / "assets.md"
        self.output = self.root / "готовая сборка" / NOTICES
        self.write_json(self.manifest, {"dependencies": {
            "com.example.direct": "1.0.0",
            "com.example.manifest-only": "3.0.0",
        }})
        self.write_json(self.lock, {"dependencies": {
            "com.unity.modules.physics": {"source": "builtin", "version": "1.0.0", "depth": 1},
            "com.example.transport-copy": {"source": "registry", "version": "2.0.0", "depth": 1},
            "com.example.direct": {
                "source": "registry", "version": "1.1.0", "depth": 0,
                "dependencies": {"com.example.transport-copy": "2.0.0", "com.unity.modules.physics": "1.0.0"},
            },
        }})
        self.records = {
            "com.unity.modules.physics": {"1.0.0": {"license": "Fixture-Builtin", "notice": "Fixture built-in terms."}},
            "com.example.direct": {"1.1.0": {"license": "Fixture-Direct", "notice": "Copyright Пример 日本"}},
            "com.example.manifest-only": {"3.0.0": {"license": "Fixture-Local", "notice": "Fixture local terms."}},
            "com.example.transport-copy": {"1.0.0": {"license": "Fixture-Old", "notice": "Older version only."}},
        }
        self.write_json(self.licenses, self.records)
        self.asset_text = "# Third-party notices\n\n## Assets\n\nАтрибуция ассета.\n"
        self.assets.write_text(self.asset_text, encoding="utf-8")

    def write_json(self, path, data):
        path.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *map(str, args)], cwd=self.root,
            env={**os.environ, "PYTHONIOENCODING": "cp1251"}, capture_output=True, check=False,
        )

    def run_check(self, *args):
        return self.invoke(
            "--manifest", self.manifest, "--licenses", self.licenses,
            "--output-dir", self.output.parent, *args,
        )

    def confirm_transport(self):
        self.records["com.example.transport-copy"]["2.0.0"] = {
            "license": "Fixture-Transport", "notice": "Fixture transport terms.",
        }
        self.write_json(self.licenses, self.records)

    def test_red_then_green_and_deterministic(self):
        red = self.run_check("--asset-notices", self.assets)
        self.assertEqual(red.returncode, 1, red.stderr)
        report = json.loads(red.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual(report["errors"], [
            "com.example.transport-copy@2.0.0: missing confirmed license or notice text",
        ])
        self.assertFalse(self.output.exists())

        self.confirm_transport()
        green = self.run_check("--lock", self.lock, "--asset-notices", self.assets)
        self.assertEqual(green.returncode, 0, green.stderr or green.stdout)
        report = json.loads(green.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["errors"], [])
        packages = {package["name"]: package for package in report["packages"]}
        self.assertEqual(list(packages), [
            "com.example.direct", "com.example.manifest-only", "com.example.transport-copy",
            "com.unity.modules.physics",
        ])
        self.assertEqual(packages["com.example.direct"]["version"], "1.1.0")
        self.assertTrue(packages["com.example.direct"]["direct"])
        self.assertEqual(packages["com.example.manifest-only"]["source"], "manifest")
        self.assertFalse(packages["com.example.transport-copy"]["direct"])
        self.assertEqual(packages["com.unity.modules.physics"]["source"], "builtin")

        first_notice = self.output.read_bytes()
        markdown = first_notice.decode("utf-8")
        self.assertTrue(markdown.startswith(self.asset_text + "\n## Unity package notices\n"))
        self.assertIn("Copyright Пример 日本", markdown)
        self.assertIn("Fixture built-in terms.", markdown)
        self.assertIn("Fixture local terms.", markdown)
        self.assertIn("Fixture transport terms.", markdown)

        repeat = self.run_check("--lock", self.lock, "--asset-notices", self.assets)
        self.assertEqual(repeat.returncode, 0, repeat.stderr or repeat.stdout)
        self.assertEqual(repeat.stdout, green.stdout)
        self.assertEqual(self.output.read_bytes(), first_notice)

    def test_builtin_requires_its_own_notice(self):
        self.confirm_transport()
        self.records["com.unity.modules.physics"]["1.0.0"]["notice"] = " "
        self.write_json(self.licenses, self.records)
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("com.unity.modules.physics@1.0.0", json.loads(result.stdout)["errors"][0])
        self.assertFalse(self.output.exists())

    def test_reads_default_asset_notices(self):
        self.confirm_transport()
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        asset_text = (REPO / NOTICES).read_text(encoding="utf-8").rstrip("\n")
        self.assertTrue(self.output.read_text(encoding="utf-8").startswith(asset_text + "\n\n"))

    def test_unicode_input_error_is_ascii_json(self):
        self.confirm_transport()
        missing_assets = self.root / "нет-уведомлений-日本.md"
        result = self.run_check("--asset-notices", missing_assets)
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout.decode("ascii"))
        self.assertIn(missing_assets.name, report["errors"][0])
        self.assertFalse(self.output.exists())

    def test_help_works_with_cp1251(self):
        result = self.invoke("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"--output-dir", result.stdout)
        self.assertIn(b"resolved-version", result.stdout)
