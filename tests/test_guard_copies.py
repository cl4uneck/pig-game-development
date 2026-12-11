"""The guard files copied into pig-game-base must be byte-identical to the canon here.

The base checkout is searched at ../pig-game-base or at $PIG_BASE_PATH; without
one the test is skipped.
"""
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COPIES = (".claude/hooks/guard.sh", ".claude/hooks/guard_bash.py",
          ".github/workflows/main-audit.yml", ".github/scripts/main_audit.py",
          "docs/team/humans.txt", ".codex/rules/guards.rules", ".githooks/pre-push")


def find_base():
    for cand in (os.environ.get("PIG_BASE_PATH"), REPO.parent / "pig-game-base"):
        if cand and (Path(cand) / ".githooks").is_dir() and Path(cand).resolve() != REPO:
            return Path(cand)
    return None


class BaseCopiesTest(unittest.TestCase):
    def test_copies_match_canon(self):
        base = find_base()
        if base is None:
            self.skipTest("pig-game-base не найден рядом (../pig-game-base или PIG_BASE_PATH)")
        for rel in COPIES:
            with self.subTest(file=rel):
                self.assertTrue((base / rel).exists(), f"в базе нет {rel}")
                self.assertEqual((base / rel).read_bytes(), (REPO / rel).read_bytes(),
                                 f"{rel}: копия в базе расходится с каноном")

    def test_base_has_its_own_valid_exceptions_file(self):
        """audit-exceptions.txt is not a copy (each repository lists its own PRs) but must parse."""
        base = find_base()
        if base is None:
            self.skipTest("pig-game-base не найден рядом (../pig-game-base или PIG_BASE_PATH)")
        import importlib.util
        spec = importlib.util.spec_from_file_location("main_audit_copy", REPO / ".github/scripts/main_audit.py")
        audit = importlib.util.module_from_spec(spec)
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(audit)
        finally:
            sys.dont_write_bytecode = keep
        text = (base / "docs/team/audit-exceptions.txt").read_text(encoding="utf-8")
        self.assertEqual(audit.parse_exceptions(text, "cl4uneck/pig-game-base"), {3, 4, 5, 11})
        self.assertEqual(audit.parse_exceptions(text, "cl4uneck/pig-game-development"), set())

    def test_base_settings_wire_the_same_hook(self):
        base = find_base()
        if base is None:
            self.skipTest("pig-game-base не найден рядом (../pig-game-base или PIG_BASE_PATH)")
        import json
        settings = json.loads((base / ".claude/settings.json").read_text(encoding="utf-8"))
        dev = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"], dev["hooks"])
        for rule in dev["permissions"]["deny"]:
            self.assertIn(rule, settings["permissions"]["deny"])


if __name__ == "__main__":
    unittest.main()
