#!/usr/bin/env python3
"""Unit and CLI tests for tools/save/verify_historical_inventory.py (stdlib only).

Covers the three archive cases of testing/m5-historical-save-fixture-inventory.md
section 4 (4.1 PASS, 4.2 missing build FAIL, 4.3 duplicate + missing FAIL at
equal entry counts), field-format acceptance criteria, and CLI behavior.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_historical_inventory as vhi  # noqa: E402

VALIDATOR_PATH = Path(__file__).resolve().parent / "verify_historical_inventory.py"

BUILD_M3_01 = {
    "buildId": "B-M3-01",
    "gameVersion": "2.12.0-m3.1",
    "commitSha": "1" * 40,
}
BUILD_M3_02 = {
    "buildId": "B-M3-02",
    "gameVersion": "2.12.0-m3.2",
    "commitSha": "2" * 40,
}
BUILD_M4_01 = {
    "buildId": "B-M4-01",
    "gameVersion": "2.13.0-m4.1",
    "commitSha": "3" * 40,
}
SYNTHETIC_BUILDS = [BUILD_M3_01, BUILD_M3_02, BUILD_M4_01]

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


def entry_m3_01(*, fixture_path: str = "fixtures/B-M3-01/host-meta.json") -> dict:
    return {
        "buildId": "B-M3-01",
        "commitSha": "1" * 40,
        "fixturePath": fixture_path,
        "fixtureSha256": SHA_A,
        "schemaVersion": 1,
        "contentVersion": "1",
        "gameVersion": "2.12.0-m3.1",
        "kind": "HostMetaSave",
    }


def entry_m3_02() -> dict:
    return {
        "buildId": "B-M3-02",
        "commitSha": "2" * 40,
        "fixturePath": "fixtures/B-M3-02/run.json",
        "fixtureSha256": SHA_B,
        "schemaVersion": 1,
        "contentVersion": "2",
        "gameVersion": "2.12.0-m3.2",
        "kind": "RunSave",
    }


def entry_m4_01() -> dict:
    return {
        "buildId": "B-M4-01",
        "commitSha": "3" * 40,
        "fixturePath": "fixtures/B-M4-01/guest-journal.json",
        "fixtureSha256": SHA_C,
        "schemaVersion": 2,
        "contentVersion": "2",
        "gameVersion": "2.13.0-m4.1",
        "kind": "GuestJournal",
    }


def builds_doc(builds: list[dict]) -> str:
    return json.dumps({"builds": builds})


def archive_doc(entries: list[dict]) -> str:
    return json.dumps({"entries": entries})


def run_verify(builds: str, archive: str):
    return vhi.verify(builds, archive)


class Case41FullCoverageTest(unittest.TestCase):
    """Contract case 4.1: complete coverage must be PASS."""

    def test_pass_with_three_entries(self):
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), entry_m3_02(), entry_m4_01()]))
        self.assertTrue(ok)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["buildsTotal"], 3)
        self.assertEqual(report["archiveEntries"], 3)
        self.assertEqual(report["uniqueBuilds"], 3)
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["duplicated"], [])
        self.assertEqual(report["errors"], [])

    def test_per_build_all_one_entry(self):
        _, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), entry_m3_02(), entry_m4_01()]))
        self.assertEqual([item["status"] for item in report["perBuild"]], ["one entry"] * 3)


class Case42MissingBuildTest(unittest.TestCase):
    """Contract case 4.2: a missing past build is FAIL even though present fixtures load."""

    def test_fail_when_b_m4_01_absent(self):
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), entry_m3_02()]))
        self.assertFalse(ok)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["buildsTotal"], 3)
        self.assertEqual(report["archiveEntries"], 2)
        self.assertEqual(report["missing"], ["B-M4-01"])
        self.assertEqual(report["duplicated"], [])

    def test_missing_reported_in_errors(self):
        _, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), entry_m3_02()]))
        self.assertTrue(any("missing fixture entry for build B-M4-01" in e for e in report["errors"]))


class Case43DuplicatePlusMissingTest(unittest.TestCase):
    """Contract case 4.3: duplicate plus missing with equal entry counts is FAIL."""

    def test_fail_at_equal_entry_count(self):
        duplicate = entry_m3_01(fixture_path="fixtures/B-M3-01/host-meta-copy.json")
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), duplicate, entry_m3_02()]))
        self.assertFalse(ok)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["buildsTotal"], 3)
        self.assertEqual(report["archiveEntries"], 3)
        self.assertEqual(report["uniqueBuilds"], 2)
        self.assertEqual(report["missing"], ["B-M4-01"])
        self.assertEqual(report["duplicated"], ["B-M3-01"])

    def test_identical_bytes_still_duplicate(self):
        # Same file written twice for one build: hashes equal, still a duplicate.
        duplicate = entry_m3_01()  # same fixturePath and fixtureSha256
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), duplicate, entry_m3_02()]))
        self.assertFalse(ok)
        self.assertIn("B-M3-01", report["duplicated"])


class FieldFormatTest(unittest.TestCase):
    """Acceptance criteria: 40-hex commit SHA, 64-hex SHA-256, ADR-006 fields."""

    def test_commit_sha_must_be_40_hex(self):
        for bad in ("1" * 39, "1" * 41, "G" * 40, "1" * 39 + "G"):
            doc = dict(entry_m3_01(), commitSha=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("commitSha" in e for e in report["errors"]))

    def test_fixture_sha256_must_be_64_hex(self):
        for bad in ("a" * 63, "a" * 65, "A" * 64):
            doc = dict(entry_m3_01(), fixtureSha256=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("fixtureSha256" in e for e in report["errors"]))

    def test_kind_must_be_adr006_value(self):
        for bad in ("UnknownKind", "hostmetasave", ""):
            doc = dict(entry_m3_01(), kind=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("kind" in e for e in report["errors"]))

    def test_all_three_kinds_accepted(self):
        entries = [entry_m3_01(), entry_m3_02(), entry_m4_01()]
        ok, _ = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc(entries))
        self.assertTrue(ok)

    def test_game_version_must_match_builds_catalog(self):
        doc = dict(entry_m3_01(), gameVersion="9.9.9-wrong")
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc, entry_m3_02(), entry_m4_01()]))
        self.assertFalse(ok)
        self.assertTrue(any("gameVersion" in e for e in report["errors"]))

    def test_schema_version_must_be_positive_integer(self):
        for bad in (0, -1, True, "1", 1.5, None):
            doc = dict(entry_m3_01(), schemaVersion=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("schemaVersion" in e for e in report["errors"]))

    def test_schema_version_float_integer_accepted(self):
        doc = dict(entry_m3_01(), schemaVersion=1.0)
        ok, _ = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc, entry_m3_02(), entry_m4_01()]))
        self.assertTrue(ok)

    def test_content_version_must_be_nonempty(self):
        for bad in ("", "   ", None):
            doc = dict(entry_m3_01(), contentVersion=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("contentVersion" in e for e in report["errors"]))

    def test_fixture_path_must_be_relative_posix(self):
        for bad in ("/abs/path.json", "../up.json", "back\\slash.json", "a//b.json", "./here.json"):
            doc = dict(entry_m3_01(), fixturePath=bad)
            ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([doc]))
            self.assertFalse(ok)
            self.assertTrue(any("fixturePath" in e for e in report["errors"]))

    def test_unknown_build_id_in_archive_fails(self):
        extra = dict(entry_m4_01(), buildId="B-M9-99")
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), archive_doc([entry_m3_01(), entry_m3_02(), entry_m4_01(), extra]))
        self.assertFalse(ok)
        self.assertTrue(any("unknown buildId" in e for e in report["errors"]))


class BuildsCatalogTest(unittest.TestCase):
    def test_builds_commit_sha_must_be_40_hex(self):
        bad = dict(BUILD_M3_01, commitSha="short")
        ok, report = run_verify(builds_doc([bad, BUILD_M3_02, BUILD_M4_01]), archive_doc([]))
        self.assertFalse(ok)
        self.assertTrue(any("commitSha" in e for e in report["errors"]))

    def test_duplicate_build_ids_in_catalog_fail(self):
        ok, report = run_verify(builds_doc([BUILD_M3_01, BUILD_M3_01]), archive_doc([entry_m3_01()]))
        self.assertFalse(ok)
        self.assertTrue(any("duplicate build id" in e for e in report["errors"]))

    def test_empty_builds_catalog_fails(self):
        ok, report = run_verify(builds_doc([]), archive_doc([]))
        self.assertFalse(ok)
        self.assertTrue(any("'builds' must be a non-empty array" in e for e in report["errors"]))


class StrictJsonTest(unittest.TestCase):
    def test_duplicate_json_key_rejected(self):
        text = '{"entries": [], "entries": []}'
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), text)
        self.assertFalse(ok)
        self.assertTrue(any("duplicate JSON key" in e for e in report["errors"]))

    def test_nan_constant_rejected(self):
        text = '{"entries": [{"schemaVersion": NaN}]}'
        ok, report = run_verify(builds_doc(SYNTHETIC_BUILDS), text)
        self.assertFalse(ok)

    def test_malformed_builds_json_rejected(self):
        ok, report = run_verify("{not json", archive_doc([]))
        self.assertFalse(ok)
        self.assertTrue(any("builds:" in e for e in report["errors"]))


class CliTest(unittest.TestCase):
    def _write(self, tmp: Path, name: str, text: str) -> Path:
        path = tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def _run_cli(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(VALIDATOR_PATH), *argv],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )

    def test_help_exits_zero(self):
        proc = self._run_cli("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--builds", proc.stdout)
        self.assertIn("--archive", proc.stdout)

    def test_pass_exit_code_and_output(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            archive = self._write(tmp, "archive.json", archive_doc([entry_m3_01(), entry_m3_02(), entry_m4_01()]))
            proc = self._run_cli("--builds", str(builds), "--archive", str(archive))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("verdict: PASS", proc.stdout)

    def test_missing_build_fails_with_exit_one(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            archive = self._write(tmp, "archive.json", archive_doc([entry_m3_01(), entry_m3_02()]))
            proc = self._run_cli("--builds", str(builds), "--archive", str(archive))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("verdict: FAIL", proc.stdout)
            self.assertIn("B-M4-01", proc.stdout)

    def test_duplicate_fails_with_exit_one(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            duplicate = entry_m3_01(fixture_path="fixtures/B-M3-01/host-meta-copy.json")
            archive = self._write(tmp, "archive.json", archive_doc([entry_m3_01(), duplicate, entry_m3_02()]))
            proc = self._run_cli("--builds", str(builds), "--archive", str(archive))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("verdict: FAIL", proc.stdout)
            self.assertIn("B-M3-01", proc.stdout)

    def test_json_report_is_deterministic(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            archive = self._write(tmp, "archive.json", archive_doc([entry_m3_01(), entry_m3_02()]))
            first = self._run_cli("--builds", str(builds), "--archive", str(archive), "--json")
            second = self._run_cli("--builds", str(builds), "--archive", str(archive), "--json")
            self.assertEqual(first.returncode, second.returncode)
            self.assertEqual(first.stdout, second.stdout)
            report = json.loads(first.stdout)
            self.assertEqual(report["verdict"], "FAIL")
            self.assertEqual(report["missing"], ["B-M4-01"])

    def test_missing_input_file_exits_two(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            proc = self._run_cli("--builds", str(builds), "--archive", str(tmp / "nope.json"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR", proc.stderr)

    def test_usage_error_without_args_exits_two(self):
        proc = self._run_cli()
        self.assertEqual(proc.returncode, 2)

    def test_malformed_archive_exits_one(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            builds = self._write(tmp, "builds.json", builds_doc(SYNTHETIC_BUILDS))
            archive = self._write(tmp, "archive.json", "{broken")
            proc = self._run_cli("--builds", str(builds), "--archive", str(archive))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("verdict: FAIL", proc.stdout)


class ScriptConventionsTest(unittest.TestCase):
    def test_starts_with_dont_write_bytecode(self):
        src = VALIDATOR_PATH.read_text(encoding="utf-8")
        self.assertIn("sys.dont_write_bytecode = True", src)


if __name__ == "__main__":
    unittest.main()
