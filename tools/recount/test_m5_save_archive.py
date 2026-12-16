"""Unit and CLI tests for tools/recount/m5_save_archive.py."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import m5_save_archive as m5


def _synthetic_catalog() -> dict:
    return {
        "builds": [
            {
                "buildId": "B-M3-01",
                "gameVersion": "2.12.0-m3.1",
                "commitSha": "1" * 40,
            },
            {
                "buildId": "B-M3-02",
                "gameVersion": "2.12.0-m3.2",
                "commitSha": "2" * 40,
            },
            {
                "buildId": "B-M4-01",
                "gameVersion": "2.13.0-m4.1",
                "commitSha": "3" * 40,
            },
        ]
    }


def _synthetic_entries() -> list[dict]:
    return [
        {
            "buildId": "B-M3-01",
            "gameVersion": "2.12.0-m3.1",
            "commitSha": "1" * 40,
            "fixturePath": "fixtures/B-M3-01/host-meta.json",
            "fileSha256": "a" * 64,
            "schemaVersion": 1,
            "contentVersion": 1,
            "kind": "HostMetaSave",
            "checksum": "chk-b-m3-01",
            "loadStatus": "PASS",
            "migrationStatus": "not_run",
        },
        {
            "buildId": "B-M3-02",
            "gameVersion": "2.12.0-m3.2",
            "commitSha": "2" * 40,
            "fixturePath": "fixtures/B-M3-02/run.json",
            "fileSha256": "b" * 64,
            "schemaVersion": 1,
            "contentVersion": 2,
            "kind": "RunSave",
            "checksum": "chk-b-m3-02",
            "loadStatus": "PASS",
            "migrationStatus": "not_run",
        },
        {
            "buildId": "B-M4-01",
            "gameVersion": "2.13.0-m4.1",
            "commitSha": "3" * 40,
            "fixturePath": "fixtures/B-M4-01/guest-journal.json",
            "fileSha256": "c" * 64,
            "schemaVersion": 2,
            "contentVersion": 2,
            "kind": "GuestJournal",
            "checksum": "chk-b-m4-01",
            "loadStatus": "PASS",
            "migrationStatus": "not_run",
        },
    ]


class M5SaveArchiveUnitTests(unittest.TestCase):
    def test_scenario_4_1_full_coverage_pass(self):
        report = m5.validate_archive(_synthetic_catalog(), {"entries": _synthetic_entries()})
        self.assertEqual(report["completenessStatus"], "PASS")
        self.assertEqual(report["catalogBuildCount"], 3)
        self.assertEqual(report["archiveRecordCount"], 3)
        self.assertEqual(report["uniqueMatchedBuildCount"], 3)
        self.assertEqual(report["missingBuilds"], [])
        self.assertEqual(report["duplicateBuilds"], [])
        self.assertEqual(report["unknownBuilds"], [])
        self.assertEqual(report["errors"], [])

    def test_scenario_4_2_missing_build_b_m4_01_fails_even_if_loads_pass(self):
        entries = [e for e in _synthetic_entries() if e["buildId"] != "B-M4-01"]
        for entry in entries:
            entry["loadStatus"] = "PASS"
            entry["migrationStatus"] = "PASS"

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "FAIL")
        self.assertEqual(report["catalogBuildCount"], 3)
        self.assertEqual(report["archiveRecordCount"], 2)
        self.assertEqual(report["uniqueMatchedBuildCount"], 2)
        self.assertEqual(report["missingBuilds"], ["B-M4-01"])
        self.assertEqual(report["duplicateBuilds"], [])
        self.assertEqual(report["migrationSummary"]["byMigrationStatus"], {"PASS": 2})

    def test_scenario_4_3_duplicate_b_m3_01_plus_missing_b_m4_01_with_3_rows_fails(self):
        entries = _synthetic_entries()
        copy_entry = dict(entries[0])
        copy_entry["fixturePath"] = "fixtures/B-M3-01/host-meta-copy.json"
        entries[2] = copy_entry  # Replace B-M4-01 with duplicate B-M3-01

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "FAIL")
        self.assertEqual(report["catalogBuildCount"], 3)
        self.assertEqual(report["archiveRecordCount"], 3)
        self.assertEqual(report["uniqueMatchedBuildCount"], 2)
        self.assertEqual(report["missingBuilds"], ["B-M4-01"])
        self.assertEqual(report["duplicateBuilds"], ["B-M3-01"])

    def test_completeness_does_not_mix_with_migration_failure(self):
        entries = _synthetic_entries()
        entries[0]["migrationStatus"] = "FAIL"
        entries[1]["migrationStatus"] = "PASS"
        entries[2]["migrationStatus"] = "PASS"

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "PASS")
        self.assertEqual(
            report["migrationSummary"]["byMigrationStatus"],
            {"FAIL": 1, "PASS": 2},
        )

    def test_rejects_unknown_kind_and_invalid_sha_format(self):
        entries = _synthetic_entries()
        entries[0]["kind"] = "UnknownSaveKind"
        entries[1]["fileSha256"] = "not-a-sha256"

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "FAIL")
        joined = "\n".join(report["errors"])
        self.assertIn("unsupported kind", joined)
        self.assertIn("64-char hex SHA-256", joined)

    def test_rejects_bool_as_int_for_versions(self):
        entries = _synthetic_entries()
        entries[0]["schemaVersion"] = True
        entries[1]["contentVersion"] = False

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "FAIL")
        joined = "\n".join(report["errors"])
        self.assertIn("schemaVersion", joined)
        self.assertIn("contentVersion", joined)

    def test_rejects_metadata_mismatch_unknown_build_and_path_traversal(self):
        entries = _synthetic_entries()
        entries[0]["gameVersion"] = "9.9.9-wrong"
        entries[1]["commitSha"] = "f" * 40
        entries[2]["fixturePath"] = "../escape/guest.json"
        entries.append(
            {
                "buildId": "B-UNKNOWN-99",
                "gameVersion": "0.0.1",
                "commitSha": "4" * 40,
                "fixturePath": "fixtures/B-UNKNOWN-99/run.json",
                "fileSha256": "d" * 64,
                "schemaVersion": 1,
                "contentVersion": 1,
                "kind": "RunSave",
                "checksum": "chk-unknown",
            }
        )

        report = m5.validate_archive(_synthetic_catalog(), {"entries": entries})
        self.assertEqual(report["completenessStatus"], "FAIL")
        self.assertEqual(report["unknownBuilds"], ["B-UNKNOWN-99"])
        joined = "\n".join(report["errors"])
        self.assertIn("gameVersion", joined)
        self.assertIn("commitSha", joined)
        self.assertIn("path traversal", joined)

    def test_rejects_duplicate_json_keys_and_non_finite_constants(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            m5.loads_strict('{"a": 1, "a": 2}')
        with self.assertRaisesRegex(ValueError, "non-finite JSON constant"):
            m5.loads_strict('{"a": NaN}')

    def test_on_disk_fixtures_sha256_and_envelope_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries = _synthetic_entries()
            for entry in entries:
                fixture_file = root / entry["fixturePath"]
                fixture_file.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "format": "pig-save",
                    "kind": entry["kind"],
                    "schemaVersion": entry["schemaVersion"],
                    "contentVersion": entry["contentVersion"],
                    "gameVersion": entry["gameVersion"],
                    "createdUtc": "2026-12-13T00:00:00Z",
                    "payload": {"ok": True},
                    "checksum": entry["checksum"],
                }
                raw = json.dumps(payload, sort_keys=True).encode("utf-8")
                fixture_file.write_bytes(raw)
                entry["fileSha256"] = hashlib.sha256(raw).hexdigest()

            ok_report = m5.validate_archive(
                _synthetic_catalog(),
                {"entries": entries},
                archive_root=root,
                require_files=True,
            )
            self.assertEqual(ok_report["completenessStatus"], "PASS")

            # Tamper fileSha256
            bad_sha_entries = [dict(e) for e in entries]
            bad_sha_entries[0]["fileSha256"] = "0" * 64
            bad_sha_report = m5.validate_archive(
                _synthetic_catalog(),
                {"entries": bad_sha_entries},
                archive_root=root,
                require_files=True,
            )
            self.assertEqual(bad_sha_report["completenessStatus"], "FAIL")
            self.assertIn("mismatch", "\n".join(bad_sha_report["errors"]))

            # Tamper envelope kind on disk
            first_file = root / entries[0]["fixturePath"]
            tampered_env = json.loads(first_file.read_text(encoding="utf-8"))
            tampered_env["kind"] = "BadKind"
            tampered_raw = json.dumps(tampered_env).encode("utf-8")
            first_file.write_bytes(tampered_raw)
            entries[0]["fileSha256"] = hashlib.sha256(tampered_raw).hexdigest()
            bad_env_report = m5.validate_archive(
                _synthetic_catalog(),
                {"entries": entries},
                archive_root=root,
                require_files=True,
            )
            self.assertEqual(bad_env_report["completenessStatus"], "FAIL")
            self.assertIn("unsupported kind", "\n".join(bad_env_report["errors"]))


class M5SaveArchiveCliTests(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = m5.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_exit_codes_0_1_2_and_deterministic_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = root / "catalog.json"
            archive_pass_path = root / "archive_pass.json"
            archive_fail_path = root / "archive_fail.json"
            dup_key_path = root / "dup_key.json"
            out_json_path = root / "report.json"

            catalog_path.write_text(json.dumps(_synthetic_catalog()), encoding="utf-8")
            archive_pass_path.write_text(
                json.dumps({"entries": _synthetic_entries()}), encoding="utf-8"
            )
            archive_fail_path.write_text(
                json.dumps({"entries": _synthetic_entries()[:2]}), encoding="utf-8"
            )
            dup_key_path.write_text('{"entries": [], "entries": []}', encoding="utf-8")

            # Exit 0 + deterministic JSON
            code1, out1, err1 = self._run_cli(
                [
                    "--catalog",
                    str(catalog_path),
                    "--archive",
                    str(archive_pass_path),
                    "--json",
                    "--output",
                    str(out_json_path),
                ]
            )
            code2, out2, err2 = self._run_cli(
                [
                    "--catalog",
                    str(catalog_path),
                    "--archive",
                    str(archive_pass_path),
                    "--json",
                ]
            )
            self.assertEqual(code1, 0, err1)
            self.assertEqual(code2, 0, err2)
            self.assertEqual(out1, out2)
            self.assertEqual(out_json_path.read_text(encoding="utf-8"), out1)
            parsed = json.loads(out1)
            self.assertEqual(parsed["completenessStatus"], "PASS")

            # Exit 1 on missing build
            code_fail, out_fail, _ = self._run_cli(
                ["--catalog", str(catalog_path), "--archive", str(archive_fail_path), "--json"]
            )
            self.assertEqual(code_fail, 1)
            self.assertEqual(json.loads(out_fail)["completenessStatus"], "FAIL")

            # Exit 1 on duplicate JSON key
            code_dup, out_dup, _ = self._run_cli(
                ["--catalog", str(catalog_path), "--archive", str(dup_key_path), "--json"]
            )
            self.assertEqual(code_dup, 1)
            self.assertIn("duplicate JSON key", json.loads(out_dup)["errors"][0])

            # Exit 2 on missing file
            code_io, _, err_io = self._run_cli(
                [
                    "--catalog",
                    str(catalog_path),
                    "--archive",
                    str(root / "nonexistent.json"),
                ]
            )
            self.assertEqual(code_io, 2)
            self.assertIn("ERROR:", err_io)

            # Exit 2 on invalid CLI arguments
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    m5.main(["--unknown-flag"])
            self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
