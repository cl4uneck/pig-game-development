import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import kb_lookup  # noqa: E402
import log_trim  # noqa: E402
import unity_meta_check  # noqa: E402


class TestUnityLogsAndKB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_unity_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unity_meta_detects_missing_orphan_and_duplicate_guid(self) -> None:
        assets = self.tmp / "Assets"
        assets.mkdir()
        (assets / "Player.cs").write_text("class Player {}", encoding="utf-8")
        (assets / "Player.cs.meta").write_text("fileFormatVersion: 2\nguid: 11111111111111111111111111111111\n", encoding="utf-8")
        (assets / "Enemy.cs").write_text("class Enemy {}", encoding="utf-8")
        (assets / "Enemy.cs.meta").write_text("fileFormatVersion: 2\nguid: 11111111111111111111111111111111\n", encoding="utf-8")
        (assets / "NoMeta.cs").write_text("class NoMeta {}", encoding="utf-8")
        (assets / "Ghost.cs.meta").write_text("fileFormatVersion: 2\nguid: 22222222222222222222222222222222\n", encoding="utf-8")

        res = unity_meta_check.scan_unity_assets(assets)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["missing_meta"], ["NoMeta.cs"])
        self.assertEqual(res["orphan_meta"], ["Ghost.cs.meta"])
        self.assertIn("11111111111111111111111111111111", res["duplicate_guids"])

    def test_log_trim_compresses_noise_and_keeps_errors(self) -> None:
        lines = [f"Info line {i}" for i in range(400)]
        lines[150] = "Assets/Scripts/Pig.cs(42,10): error CS0103: The name 'foo' does not exist"
        lines[399] = "Build FAILED. Exit code: 1"
        trimmed = log_trim.trim_log_lines(lines, context=1, max_lines=50)
        self.assertIn("error CS0103", trimmed)
        self.assertIn("Exit code: 1", trimmed)
        self.assertLess(len(trimmed.splitlines()), 30)

    def test_kb_lookup_index_and_search(self) -> None:
        kb = self.tmp / "kb"
        (kb / "decisions").mkdir(parents=True)
        (kb / "README.md").write_text("# KB\n", encoding="utf-8")
        (kb / "decisions" / "README.md").write_text("| Р12 | Кооп-побег | принято |\n", encoding="utf-8")

        sections = kb_lookup.list_sections(kb)
        self.assertEqual(sections[0]["section"], "decisions")
        hits = kb_lookup.search_kb(kb, "Р12", section="decisions")
        self.assertEqual(len(hits), 1)
        self.assertIn("Кооп-побег", hits[0]["text"])


if __name__ == "__main__":
    unittest.main()
