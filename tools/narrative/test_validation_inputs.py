#!/usr/bin/env python3
"""Regression tests for issue #1572: unhashable items and missing/extra CSV columns."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "narrative"))
sys.path.insert(0, str(ROOT / "tools" / "loc"))
sys.path.insert(0, str(ROOT / "tools"))

import check_strings  # noqa: E402
import lint_event  # noqa: E402
import verify_event_catalog as vec  # noqa: E402
from checks import versions_manifest  # noqa: E402

HEADER = "key,context,max_chars,en,ru,origin_en,origin_ru,status\n"
VALID_ROW = "ui.a.b,ctx,40,Hi,Привет,human,human,draft\n"


def valid_manifest() -> dict:
    return json.loads((ROOT / "tools" / "versions.json").read_text(encoding="utf-8"))


class VerifyEventCatalogUnhashableTests(unittest.TestCase):
    def test_phases_unhashable_element_reports_type_error_not_exception(self):
        for bad in [[{}], [[]], [{"a": 1}]]:
            with self.subTest(phases=bad):
                problems = []
                vec.check_event({"phases": bad}, 0, 1, problems)
                phase_problems = [p for p in problems if p["pointer"].startswith("/events/0/phases")]
                self.assertEqual([p["code"] for p in phase_problems], ["type"])
                self.assertEqual(phase_problems[0]["pointer"], "/events/0/phases/0")

    def test_phases_unhashable_mixed_with_duplicates_reports_both(self):
        problems = []
        vec.check_event({"phases": [{}, "phase.a", "phase.a", "phase.a"]}, 0, 1, problems)
        phase_problems = [p for p in problems if p["pointer"].startswith("/events/0/phases")]
        self.assertEqual([p["code"] for p in phase_problems], ["type", "duplicate_phase"])

    def test_phases_string_duplicates_still_reported_once(self):
        problems = []
        vec.check_event({"phases": ["phase.a", "phase.a", "phase.a"]}, 0, 1, problems)
        phase_problems = [p for p in problems if p["pointer"].startswith("/events/0/phases")]
        self.assertEqual([p["code"] for p in phase_problems], ["duplicate_phase"])

    def test_play_modes_unhashable_element_reports_play_mode_not_exception(self):
        for bad in [[{}], [[]], [{"mode": "solo"}]]:
            with self.subTest(playModes=bad):
                problems = []
                vec.check_event({"playModes": bad}, 0, 1, problems)
                mode_problems = [p for p in problems if p["pointer"].startswith("/events/0/playModes")]
                self.assertEqual([p["code"] for p in mode_problems], ["play_mode"])
                self.assertEqual(mode_problems[0]["pointer"], "/events/0/playModes/0")

    def test_play_modes_unhashable_mixed_with_duplicates_reports_both(self):
        problems = []
        vec.check_event({"playModes": [{}, "solo", "solo"]}, 0, 1, problems)
        mode_problems = [p for p in problems if p["pointer"].startswith("/events/0/playModes")]
        self.assertEqual([p["code"] for p in mode_problems], ["play_mode", "duplicate_play_mode"])

    def test_play_modes_string_duplicates_still_reported_once(self):
        problems = []
        vec.check_event({"playModes": ["solo", "solo", "coop", "coop"]}, 0, 1, problems)
        mode_problems = [p for p in problems if p["pointer"].startswith("/events/0/playModes")]
        self.assertEqual([p["code"] for p in mode_problems], ["duplicate_play_mode"])


class LintEventLoadKeysTests(unittest.TestCase):
    def test_missing_key_column_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "no_key.csv"
            path.write_text("foo,en,ru\n1,hi,привет\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing 'key' column"):
                lint_event.load_keys(str(path))

    def test_empty_csv_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.csv"
            path.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing 'key' column"):
                lint_event.load_keys(str(path))

    def test_directory_with_bad_csv_raises_value_error_naming_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "good.csv").write_text("key,en,ru\nui.a.b,hi,привет\n", encoding="utf-8")
            bad = root / "bad.csv"
            bad.write_text("id,en,ru\nui.c.d,hi,привет\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"bad\.csv.*missing 'key' column"):
                lint_event.load_keys(str(root))

    def test_valid_csv_with_bom_loads_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "valid.csv"
            path.write_text("\ufeffkey,en,ru\n ui.a.b ,hi,привет\n", encoding="utf-8")
            self.assertEqual(lint_event.load_keys(str(path)), {"ui.a.b"})

    def test_cli_reports_tool_error_on_missing_key_column(self):
        try:
            import jsonschema  # noqa: F401
        except ImportError:
            self.skipTest("jsonschema not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / "events"
            events.mkdir()
            bad_csv = root / "bad.csv"
            bad_csv.write_text("foo,en,ru\n1,hi,привет\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "tools" / "narrative" / "lint_event.py"),
                 str(events), "--strings", str(bad_csv)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("missing 'key' column", proc.stderr)


class CheckStringsExtraColumnTests(unittest.TestCase):
    def test_extra_column_reported_as_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.csv"
            path.write_text(HEADER + VALID_ROW.rstrip("\n") + ",EXTRA\n", encoding="utf-8")
            rep = check_strings.Report()
            stats = {"rows": 0, "plural_rows": 0, "en": 0, "ru": 0}
            check_strings.check_file(str(path), rep, {}, None, 4, False, [], stats)
            extra = [f for f in rep.findings if f["code"] == "extra_column"]
            self.assertEqual(len(extra), 1, rep.findings)
            self.assertEqual(extra[0]["severity"], "error")
            self.assertEqual(extra[0]["line"], 2)
            self.assertEqual(extra[0]["key"], "ui.a.b")

    def test_multiple_extra_columns_count_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.csv"
            path.write_text(HEADER + VALID_ROW.rstrip("\n") + ",E1,E2\n", encoding="utf-8")
            rep = check_strings.Report()
            stats = {"rows": 0, "plural_rows": 0, "en": 0, "ru": 0}
            check_strings.check_file(str(path), rep, {}, None, 4, False, [], stats)
            extra = [f for f in rep.findings if f["code"] == "extra_column"]
            self.assertEqual(len(extra), 1, rep.findings)
            self.assertIn("2", extra[0]["message"])

    def test_cli_fails_on_extra_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.csv"
            path.write_text(HEADER + VALID_ROW.rstrip("\n") + ",EXTRA\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "tools" / "loc" / "check_strings.py"), str(path)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "fail")
            self.assertEqual(report["summary"]["codes"].get("extra_column"), 1)

    def test_valid_row_has_no_extra_column_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.csv"
            path.write_text(HEADER + VALID_ROW, encoding="utf-8")
            rep = check_strings.Report()
            stats = {"rows": 0, "plural_rows": 0, "en": 0, "ru": 0}
            check_strings.check_file(str(path), rep, {}, None, 4, False, [], stats)
            self.assertEqual([f for f in rep.findings if f["code"] == "extra_column"], [])


class VersionsManifestRequiredForTests(unittest.TestCase):
    def test_required_for_unhashable_or_non_str_returns_validation_error(self):
        for bad in [[{}], ["ci", []], ["ci", 123], [None]]:
            with self.subTest(required_for=bad):
                data = valid_manifest()
                data["tools"][0]["required_for"] = bad
                errors = versions_manifest.validate_manifest(data)
                self.assertTrue(any("'required_for'" in e for e in errors), errors)

    def test_valid_required_for_passes(self):
        self.assertEqual(versions_manifest.validate_manifest(valid_manifest()), [])


if __name__ == "__main__":
    unittest.main()
