"""M2 2.20.5 — visible length of an input glyph alongside a parameter."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECK = Path(__file__).resolve().parents[1] / "tools/loc/check_strings.py"
KEY = "ui.hint.interact"


class GlyphBudgetTest(unittest.TestCase):
    def check_budget(self, ph_len, expected_exit):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "actions.json").write_text('["interact"]', encoding="utf-8")
            (root / "ui.csv").write_text(
                "key,context,max_chars,en,ru,origin_en,origin_ru,status\n"
                f"{KEY},Hint,10,"
                "{input:interact} {player},{input:interact}{player},human,human,draft\n",
                encoding="utf-8",
            )
            run = subprocess.run(
                [sys.executable, "-X", "utf8", CHECK, "ui.csv", "--actions", "actions.json",
                 "--ph-len", str(ph_len)],
                cwd=root, capture_output=True, encoding="utf-8",
                timeout=60,
            )
        self.assertEqual(run.returncode, expected_exit, run.stdout + run.stderr)
        report = json.loads(run.stdout)
        return [(f["severity"], f["code"], f["key"], f["column"]) for f in report["findings"]]

    def test_exact_fit_only_pseudo_overflows(self):
        # English: glyph (2) + space (1) + player (7) = 10.
        self.assertCountEqual(self.check_budget(7, 0), [
            ("warning", "pseudo_over_max", KEY, "en"),
        ])

    def test_one_extra_character_only_overflows_english(self):
        # Russian has no space and still fits exactly at 2 + 8 = 10.
        self.assertCountEqual(self.check_budget(8, 1), [
            ("warning", "pseudo_over_max", KEY, "en"),
            ("error", "over_max_chars", KEY, "en"),
        ])
