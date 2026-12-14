"""The guard files copied into pig-game-base must be byte-identical to the canon here.

The base checkout is searched at ../pig-game-base or at $PIG_BASE_PATH; without
one the test is skipped.
"""
import os
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COPIES = (".claude/hooks/guard.sh", ".claude/hooks/guard_bash.py",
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

    def test_main_audit_is_gone_from_both(self):
        """The main audit was retired on 12.12.2026 together with tools/merge."""
        base = find_base()
        roots = [REPO] + ([base] if base is not None else [])
        for root in roots:
            for rel in (".github/workflows/main-audit.yml", ".github/scripts/main_audit.py",
                        "docs/team/audit-exceptions.txt"):
                with self.subTest(root=str(root), file=rel):
                    self.assertFalse((root / rel).exists(), f"{root}: {rel} должен быть удалён")

    def test_base_settings_wire_the_same_hook(self):
        base = find_base()
        if base is None:
            self.skipTest("pig-game-base не найден рядом (../pig-game-base или PIG_BASE_PATH)")
        import json
        settings = json.loads((base / ".claude/settings.json").read_text(encoding="utf-8"))
        dev = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"]["PreToolUse"], dev["hooks"]["PreToolUse"])
        self.assertIn("stop_gate.py", json.dumps(dev["hooks"]["Stop"]))
        self.assertNotIn("Stop", settings["hooks"])
        self.assertTrue(set(dev["permissions"]["deny"]) <= set(settings["permissions"]["deny"]))
        for rule in ("Bash(git push * main)", "Bash(git push *:main)", "Bash(git push --force*)",
                     "Bash(git push --no-v*)", "Bash(git config core.hooksPath *)"):
            for config in (dev, settings):
                self.assertIn(rule, config["permissions"]["deny"])


if __name__ == "__main__":
    unittest.main()
