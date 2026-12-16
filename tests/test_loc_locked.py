"""M2 2.20.3: protect locked translations across CSV updates."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECK = Path(__file__).resolve().parents[1] / "tools/loc/check_strings.py"
KEY = "legal.test.notice"
LOCKED = dict(key=KEY, context="Test", slot="body", max_chars=80,
              en="Test notice", ru="Тестовое сообщение", origin_en="human",
              origin_ru="human", status="accepted", notes="legal-locked")


def write_table(directory, rows):
    directory.mkdir()
    with (directory / "legal.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=LOCKED.keys())
        writer.writeheader()
        writer.writerows(rows)


class LockedStringsTest(unittest.TestCase):
    def check_update(self, rows, expected_exit, expected_findings):
        with tempfile.TemporaryDirectory() as tmp:
            write_table(Path(tmp) / "baseline", [LOCKED])
            write_table(Path(tmp) / "current", rows)
            run = subprocess.run(
                [sys.executable, "-X", "utf8", CHECK, "current", "--baseline", "baseline"],
                cwd=tmp, capture_output=True, encoding="utf-8",
            )
        self.assertEqual(run.returncode, expected_exit, run.stdout + run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["summary"]["rows"], len(rows))
        findings = [(f["severity"], f["code"], f["key"]) for f in report["findings"]]
        self.assertEqual(findings, expected_findings, run.stdout)

    def test_unchanged(self):
        self.check_update([LOCKED], 0, [])

    def test_translation_changed(self):
        for language, text in (("ru", "Другой текст"), ("en", "Different text")):
            with self.subTest(language=language):
                self.check_update([{**LOCKED, language: text}], 1,
                                  [("error", "legal_locked_changed", KEY)])

    def test_lock_removed_without_text_change(self):
        self.check_update([dict(LOCKED, notes="")], 1,
                          [("error", "legal_locked_changed", KEY)])

    def test_key_removed(self):
        self.check_update([], 1, [("error", "legal_locked_removed", KEY)])

    def test_synthetic_approval_claim_warns(self):
        updated = dict(LOCKED, ru="Другой текст", notes="legal-locked legal-approved:O")
        self.check_update([updated], 0, [("warning", "legal_approval_claimed", KEY)])
