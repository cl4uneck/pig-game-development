"""M2 2.20.3: report changes to locked translations across CSV updates."""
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
    def check_update(self, rows, expected_exit, expected_findings, baseline_rows=(LOCKED,)):
        with tempfile.TemporaryDirectory() as tmp:
            write_table(Path(tmp) / "baseline", baseline_rows)
            write_table(Path(tmp) / "current", rows)
            run = subprocess.run(
                [sys.executable, "-X", "utf8", CHECK, "current", "--baseline", "baseline", "--strict"],
                cwd=tmp, capture_output=True, encoding="utf-8",
                timeout=60,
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
                self.check_update([{**LOCKED, language: text}], 0,
                                  [("info", "legal_locked_changed", KEY)])

    def test_lock_removed_without_text_change(self):
        self.check_update([dict(LOCKED, notes="")], 0,
                          [("info", "legal_locked_changed", KEY)])

    def test_key_removed(self):
        self.check_update([], 0, [("info", "legal_locked_removed", KEY)])

    def test_missing_translation_still_fails(self):
        self.check_update([dict(LOCKED, ru="")], 1, [
            ("info", "legal_locked_changed", KEY), ("error", "missing_ru", KEY)])

    def test_strict_still_rejects_warnings(self):
        self.check_update([dict(LOCKED, context="")], 1, [("warning", "missing_context", KEY)])

    def test_duplicate_key_in_local_baseline_fails(self):
        self.check_update([LOCKED], 1, [("error", "no_baseline", None)], baseline_rows=[LOCKED, LOCKED])
