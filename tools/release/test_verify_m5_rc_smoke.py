#!/usr/bin/env python3
"""Unit tests for tools/release/verify_m5_rc_smoke.py (M5-TOOLS-RC-SMOKE-CHECK).

All fixtures are synthetic; no real RC builds, Steam IDs or incident data.
Matrix mirrors pig-game-base/testing/m5-rc-smoke-rollback-checklist.md:
the build-card and rollback-record examples of section 2, placeholder and
sha rules of the S1 gate.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.release import verify_m5_rc_smoke as checker

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "release" / "verify_m5_rc_smoke.py"

SHA_A = "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a8"
SHA_B = "b3f5a1c8d7e2f0b4a6c8d0e2f4a6b8c0d2e4f6a8"

BUILD_CARD = {
    "build": "m5-rc-2026-12-15",
    "gitTag": "m5-rc-1",
    "gitSha256": SHA_A,
    "gameVersion": "0.5.0-m5",
    "contentVersion": "content-2026-12-14",
    "netProtocolVersion": "2",
    "steamBuildId": "2001847",
    "depotId": "2001848",
    "rollbackTo": {"gitSha256": SHA_B, "steamBuildId": "2001790"},
    "saveCompatLimits": "",
}

ROLLBACK_RECORD = {
    "incident": "rollback",
    "detectedAtUtc": "2026-12-15T18:40:00Z",
    "failedCheck": "R4",
    "rcSteamBuildId": "2001847",
    "rolledBackToSteamBuildId": "2001790",
    "issue": "https://github.com/cl4uneck/pig-game-development/issues/1300",
    "note": "R4: фикстура сборки 0.4.2 не загружается в RC",
}


def run_cli(args, stdin_text=None):
    env = dict(os.environ)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT)] + args,
        input=stdin_text, capture_output=True, text=True, env=env, cwd=str(ROOT),
    )


class BuildCardTests(unittest.TestCase):
    def test_valid_card_passes(self):
        report, code = checker.check(copy.deepcopy(BUILD_CARD))
        self.assertEqual(0, code)
        self.assertEqual("PASS", report["status"])
        self.assertEqual("build", report["kind"])
        self.assertEqual([], report["findings"])

    def test_empty_save_compat_limits_allowed(self):
        card = copy.deepcopy(BUILD_CARD)
        card["saveCompatLimits"] = ""
        report, code = checker.check(card)
        self.assertEqual(0, code)

    def test_nonempty_save_compat_limits_allowed(self):
        card = copy.deepcopy(BUILD_CARD)
        card["saveCompatLimits"] = "сейвы 0.4.x читаются, миграция 0.4.x → 0.5 без потерь"
        report, code = checker.check(card)
        self.assertEqual(0, code)

    def test_extra_fields_ignored(self):
        card = copy.deepcopy(BUILD_CARD)
        card["artifactId"] = "m5-rc-2026-12-15-win-x64-0007"
        report, code = checker.check(card)
        self.assertEqual(0, code)

    def test_placeholder_in_top_level_field_fails(self):
        for field in ("build", "gitTag", "gameVersion", "contentVersion",
                      "netProtocolVersion", "steamBuildId", "depotId"):
            card = copy.deepcopy(BUILD_CARD)
            card[field] = "<...>"
            report, code = checker.check(card)
            self.assertEqual(1, code, field)
            self.assertEqual("FAIL", report["status"], field)
            self.assertTrue(any(f["field"] == field for f in report["findings"]), field)

    def test_placeholder_with_text_fails(self):
        card = copy.deepcopy(BUILD_CARD)
        card["gameVersion"] = "<gameVersion>"
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any("placeholder" in f["reason"] for f in report["findings"]))

    def test_placeholder_in_rollback_to_fails(self):
        card = copy.deepcopy(BUILD_CARD)
        card["rollbackTo"]["steamBuildId"] = "<ID предыдущей сборки>"
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "rollbackTo.steamBuildId" for f in report["findings"]))

    def test_invalid_git_sha256_variants_fail(self):
        for bad in ("", "12345", "9d17c0ff", "z" * 40, SHA_A[:-1] + "g", "A" * 39,
                    SHA_A + "0", "9d17c0ff2e8a41b5a0c3d6f7b8e2a5c4d1e0f9a80"):
            card = copy.deepcopy(BUILD_CARD)
            card["gitSha256"] = bad
            report, code = checker.check(card)
            self.assertEqual(1, code, repr(bad))
            self.assertTrue(
                any(f["field"] == "gitSha256" and "sha" in f["reason"] for f in report["findings"]),
                repr(bad))

    def test_uppercase_sha_accepted(self):
        card = copy.deepcopy(BUILD_CARD)
        card["gitSha256"] = SHA_A.upper()
        report, code = checker.check(card)
        self.assertEqual(0, code)

    def test_missing_required_field_fails(self):
        for field in ("build", "gitTag", "gitSha256", "gameVersion", "contentVersion",
                      "netProtocolVersion", "steamBuildId", "depotId", "rollbackTo",
                      "saveCompatLimits"):
            card = copy.deepcopy(BUILD_CARD)
            del card[field]
            report, code = checker.check(card)
            self.assertEqual(1, code, field)
            self.assertTrue(
                any(f["field"] == field and "missing" in f["reason"] for f in report["findings"]),
                field)

    def test_empty_required_string_fails(self):
        card = copy.deepcopy(BUILD_CARD)
        card["gameVersion"] = "   "
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "gameVersion" for f in report["findings"]))

    def test_non_string_field_fails(self):
        card = copy.deepcopy(BUILD_CARD)
        card["steamBuildId"] = 2001847
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "steamBuildId" for f in report["findings"]))

    def test_rollback_to_must_be_object(self):
        card = copy.deepcopy(BUILD_CARD)
        card["rollbackTo"] = "2001790"
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "rollbackTo" for f in report["findings"]))

    def test_rollback_to_missing_subfield_fails(self):
        for field in ("gitSha256", "steamBuildId"):
            card = copy.deepcopy(BUILD_CARD)
            del card["rollbackTo"][field]
            report, code = checker.check(card)
            self.assertEqual(1, code, field)
            self.assertTrue(
                any(f["field"] == f"rollbackTo.{field}" for f in report["findings"]), field)

    def test_rollback_to_bad_sha_fails(self):
        card = copy.deepcopy(BUILD_CARD)
        card["rollbackTo"]["gitSha256"] = "<SHA предыдущей RC>"
        report, code = checker.check(card)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "rollbackTo.gitSha256" for f in report["findings"]))


class RollbackRecordTests(unittest.TestCase):
    def test_valid_record_passes(self):
        report, code = checker.check(copy.deepcopy(ROLLBACK_RECORD))
        self.assertEqual(0, code)
        self.assertEqual("PASS", report["status"])
        self.assertEqual("rollback", report["kind"])

    def test_extra_fields_ignored(self):
        record = copy.deepcopy(ROLLBACK_RECORD)
        record["operator"] = "Serafym-lab"
        report, code = checker.check(record)
        self.assertEqual(0, code)

    def test_wrong_incident_value_rejected(self):
        record = copy.deepcopy(ROLLBACK_RECORD)
        record["incident"] = "hotfix"
        report, code = checker.check(record, kind="rollback")
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "incident" for f in report["findings"]))
        with self.assertRaises(ValueError):
            checker.check(record)

    def test_missing_required_field_fails(self):
        for field in ("detectedAtUtc", "failedCheck", "rcSteamBuildId",
                      "rolledBackToSteamBuildId", "issue", "note"):
            record = copy.deepcopy(ROLLBACK_RECORD)
            del record[field]
            report, code = checker.check(record)
            self.assertEqual(1, code, field)
            self.assertTrue(
                any(f["field"] == field and "missing" in f["reason"] for f in report["findings"]),
                field)

    def test_placeholder_fails(self):
        for field in ("failedCheck", "rcSteamBuildId", "rolledBackToSteamBuildId",
                      "issue", "note"):
            record = copy.deepcopy(ROLLBACK_RECORD)
            record[field] = "<...>"
            report, code = checker.check(record)
            self.assertEqual(1, code, field)
            self.assertTrue(
                any(f["field"] == field and "placeholder" in f["reason"]
                    for f in report["findings"]), field)

    def test_bad_detected_at_utc_fails(self):
        for bad in ("2026-12-15", "2026-12-15 18:40:00", "18:40:00Z",
                    "2026-12-15T18:40:00", "not-a-timestamp"):
            record = copy.deepcopy(ROLLBACK_RECORD)
            record["detectedAtUtc"] = bad
            report, code = checker.check(record)
            self.assertEqual(1, code, repr(bad))
            self.assertTrue(
                any(f["field"] == "detectedAtUtc" for f in report["findings"]), repr(bad))

    def test_detected_at_utc_with_offset_accepted(self):
        record = copy.deepcopy(ROLLBACK_RECORD)
        record["detectedAtUtc"] = "2026-12-15T18:40:00+02:00"
        report, code = checker.check(record)
        self.assertEqual(0, code)

    def test_empty_note_fails(self):
        record = copy.deepcopy(ROLLBACK_RECORD)
        record["note"] = ""
        report, code = checker.check(record)
        self.assertEqual(1, code)
        self.assertTrue(any(f["field"] == "note" for f in report["findings"]))


class DetectKindTests(unittest.TestCase):
    def test_build_card_detected(self):
        self.assertEqual("build", checker.detect_kind(copy.deepcopy(BUILD_CARD)))

    def test_rollback_record_detected(self):
        self.assertEqual("rollback", checker.detect_kind(copy.deepcopy(ROLLBACK_RECORD)))

    def test_unknown_document_is_none(self):
        self.assertIsNone(checker.detect_kind({"foo": "bar"}))
        self.assertIsNone(checker.detect_kind({}))
        self.assertIsNone(checker.detect_kind({"incident": "other"}))

    def test_explicit_kind_mismatch_is_error(self):
        with self.assertRaises(ValueError):
            checker.check(copy.deepcopy(ROLLBACK_RECORD), kind="build")
        with self.assertRaises(ValueError):
            checker.check(copy.deepcopy(BUILD_CARD), kind="rollback")

    def test_non_object_raises(self):
        with self.assertRaises(ValueError):
            checker.check([BUILD_CARD])
        with self.assertRaises(ValueError):
            checker.check("m5-rc-2026-12-15")

    def test_incident_field_non_string_raises(self):
        with self.assertRaises(ValueError):
            checker.check({"incident": 123})


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, document):
        path = self.dir / name
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_valid_build_card_exit_zero(self):
        proc = run_cli([self.write("card.json", BUILD_CARD)])
        self.assertEqual(0, proc.returncode, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual("PASS", report["status"])
        self.assertEqual("build", report["kind"])

    def test_valid_rollback_record_exit_zero(self):
        proc = run_cli([self.write("record.json", ROLLBACK_RECORD)])
        self.assertEqual(0, proc.returncode, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual("PASS", report["status"])
        self.assertEqual("rollback", report["kind"])

    def test_placeholder_card_exit_one(self):
        card = copy.deepcopy(BUILD_CARD)
        card["gitSha256"] = "<SHA коммита, 40 hex>"
        proc = run_cli([self.write("bad.json", card)])
        self.assertEqual(1, proc.returncode)
        report = json.loads(proc.stdout)
        self.assertEqual("FAIL", report["status"])

    def test_malformed_json_exit_two(self):
        path = self.dir / "broken.json"
        path.write_text("{not json", encoding="utf-8")
        proc = run_cli([str(path)])
        self.assertEqual(2, proc.returncode)
        report = json.loads(proc.stdout)
        self.assertEqual("ERROR", report["status"])

    def test_unknown_kind_exit_two(self):
        proc = run_cli([self.write("other.json", {"foo": "bar"})])
        self.assertEqual(2, proc.returncode)
        report = json.loads(proc.stdout)
        self.assertEqual("ERROR", report["status"])

    def test_missing_file_exit_two(self):
        proc = run_cli([str(self.dir / "absent.json")])
        self.assertEqual(2, proc.returncode)

    def test_explicit_kind_flag(self):
        proc = run_cli(["--kind", "build", self.write("card.json", BUILD_CARD)])
        self.assertEqual(0, proc.returncode, proc.stderr)
        proc = run_cli(["--kind", "rollback", self.write("card.json", BUILD_CARD)])
        self.assertEqual(2, proc.returncode)

    def test_stdin_dash(self):
        proc = run_cli(["-"], stdin_text=json.dumps(ROLLBACK_RECORD, ensure_ascii=False))
        self.assertEqual(0, proc.returncode, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual("PASS", report["status"])
        self.assertEqual("rollback", report["kind"])

    def test_single_line_json_output(self):
        proc = run_cli([self.write("card.json", BUILD_CARD)])
        self.assertEqual(1, len(proc.stdout.strip().splitlines()))

    def test_main_return_codes(self):
        path = self.write("card.json", BUILD_CARD)
        self.assertEqual(0, checker.main([path]))
        card = copy.deepcopy(BUILD_CARD)
        card["gitSha256"] = "short"
        self.assertEqual(1, checker.main([self.write("bad.json", card)]))
        self.assertEqual(2, checker.main([str(self.dir / "absent.json")]))


if __name__ == "__main__":
    unittest.main()
