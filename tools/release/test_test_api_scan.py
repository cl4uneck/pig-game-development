#!/usr/bin/env python3
"""Unit and CLI tests for tools/release/test_api_scan.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
SCANNER_SCRIPT = Path(__file__).resolve().parent / "test_api_scan.py"
if str(SCANNER_SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCANNER_SCRIPT.parent))

import test_api_scan  # noqa: E402


VALID_METADATA = {
    "commitSha": "a" * 40,
    "buildId": "rel-2031",
    "version": "1.0.0",
    "platform": "Windows x86_64",
}


class TestReleaseTestApiScan(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _write_bytes(self, name: str, data: bytes) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(SCANNER_SCRIPT), *args],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )

    def test_clean_artifact_pass_no_false_positives(self) -> None:
        # Benign game strings that share substrings with ADR-008 words must not trigger.
        payload = (
            b"MZ\x90\x00\x03\x00\x00\x00PE\x00\x00"
            b"random_seed\x00load_level\x00save_game\x00state_machine\x00"
            b"input_manager\x00step_size\x00robot_ai\x00export_report\x00"
            b"support_port\x00validate_mesh\x00screenshot_dir\x00metrics_pool\x00"
            b"quit_button\x00--bot-not-really\x00foo--bot\x00"
        )
        artifact = self._write_bytes("PigGame-1.0.0-win64.exe", payload)
        expected_sha = hashlib.sha256(payload).hexdigest()

        code, report = test_api_scan.run_scan(
            artifact,
            VALID_METADATA,
            scanned_at_utc="2026-12-13T10:00:00Z",
        )
        self.assertEqual(code, test_api_scan.EXIT_PASS)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["artifactSha256"], expected_sha)
        self.assertEqual(report["artifactSizeBytes"], len(payload))
        self.assertEqual(report["findings"], [])
        self.assertEqual(
            report["checks"],
            {
                "gameApiEntrypoints": "absent",
                "adr008CliArguments": "absent",
                "commandTransport": "absent",
            },
        )
        self.assertEqual(report["releaseCandidate"], VALID_METADATA)

    def test_detects_cli_flag_utf8_and_utf16le(self) -> None:
        utf8_bin = self._write_bytes(
            "with_bot_utf8.exe",
            b"MZ\x00\x00init\x00--bot\x00TestBotArgumentHandler\x00",
        )
        code, report = test_api_scan.run_scan(utf8_bin, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_FAIL)
        self.assertEqual(report["verdict"], "FAIL")
        values = {f["value"] for f in report["findings"]}
        self.assertIn("--bot", values)
        self.assertIn("TestBotArgumentHandler", values)
        self.assertEqual(report["checks"]["adr008CliArguments"], "detected")
        self.assertEqual(report["checks"]["gameApiEntrypoints"], "detected")

        utf16_bin = self._write_bytes(
            "with_netprofile_utf16.exe",
            b"MZ\x00\x00" + "--netprofile".encode("utf-16-le") + b"\x00\x00",
        )
        code16, report16 = test_api_scan.run_scan(utf16_bin, VALID_METADATA)
        self.assertEqual(code16, test_api_scan.EXIT_FAIL)
        self.assertEqual(report16["findings"][0]["value"], "--netprofile")
        self.assertEqual(report16["findings"][0]["encoding"], "utf-16le")

    def test_detects_other_adr008_flags_symbols_and_transport(self) -> None:
        payload = (
            b'{"cmd": "step", "n": 5}\n'
            b"GameTestApi.setCondition\n"
            b"ENABLE_TEST_API\n"
            b"--lobby-key=secret --test-session=s1\n"
            b"TestApiSocket\n"
        )
        artifact = self._write_bytes("leaked.bin", payload)
        code, report = test_api_scan.run_scan(artifact, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_FAIL)
        self.assertEqual(report["checks"]["gameApiEntrypoints"], "detected")
        self.assertEqual(report["checks"]["adr008CliArguments"], "detected")
        self.assertEqual(report["checks"]["commandTransport"], "detected")
        found_vals = {f["value"] for f in report["findings"]}
        self.assertIn("--lobby-key", found_vals)
        self.assertIn("--test-session", found_vals)
        self.assertIn("GameTestApi", found_vals)
        self.assertIn("setCondition", found_vals)
        self.assertIn("ENABLE_TEST_API", found_vals)
        self.assertIn("TestApiSocket", found_vals)

    def test_directory_and_zip_archive_scanning(self) -> None:
        clean_dir = self.tmp / "clean_dir"
        self._write_bytes("clean_dir/Game.exe", b"MZclean_binary_payload")
        self._write_bytes("clean_dir/data/levels.dat", b"level_01_data")
        code, report = test_api_scan.run_scan(clean_dir, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_PASS)
        self.assertEqual(report["artifactType"], "directory")

        dirty_dir = self.tmp / "dirty_dir"
        self._write_bytes("dirty_dir/Game.exe", b"MZclean_binary_payload")
        self._write_bytes("dirty_dir/GameTestApi.dll", b"stub")
        code_dirty, report_dirty = test_api_scan.run_scan(dirty_dir, VALID_METADATA)
        self.assertEqual(code_dirty, test_api_scan.EXIT_FAIL)
        self.assertTrue(
            any(f["ruleId"] == "file.test_api_artifact" for f in report_dirty["findings"])
        )

        clean_zip = self.tmp / "release_clean.zip"
        with zipfile.ZipFile(clean_zip, "w") as zf:
            zf.writestr("bin/PigGame.exe", b"MZclean_binary_payload")
        code_z_clean, report_z_clean = test_api_scan.run_scan(clean_zip, VALID_METADATA)
        self.assertEqual(code_z_clean, test_api_scan.EXIT_PASS)
        self.assertEqual(report_z_clean["artifactType"], "archive")

        dirty_zip = self.tmp / "release_dirty.zip"
        with zipfile.ZipFile(dirty_zip, "w") as zf:
            zf.writestr("bin/PigGame.exe", b"MZ\x00--test-session\x00")
        code_z_dirty, report_z_dirty = test_api_scan.run_scan(dirty_zip, VALID_METADATA)
        self.assertEqual(code_z_dirty, test_api_scan.EXIT_FAIL)
        self.assertEqual(report_z_dirty["findings"][0]["location"], "bin/PigGame.exe")

    def test_directory_nested_archive_is_inconclusive(self) -> None:
        directory = self.tmp / "release"
        directory.mkdir()
        with zipfile.ZipFile(directory / "data.zip", "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("Game.bin", b"\0--bot\0")
        code, report = test_api_scan.run_scan(directory, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertIn("Nested archive", report["errors"][0])

    def test_directory_symlink_is_inconclusive(self) -> None:
        directory = self.tmp / "release"
        directory.mkdir()
        target = self.tmp / "frameworks"
        target.mkdir()
        (target / "Game.bin").write_bytes(b"\0--bot\0")
        try:
            (directory / "Frameworks").symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        code, report = test_api_scan.run_scan(directory, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertIn("Symbolic link", report["errors"][0])

    def test_duplicate_zip_names_are_scanned_individually(self) -> None:
        import warnings
        archive = self.tmp / "duplicate.zip"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("Game.bin", b"\0--bot\0")
                zf.writestr("Game.bin", b"clean")
        code, report = test_api_scan.run_scan(archive, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_FAIL)
        self.assertTrue(any(f["value"] == "--bot" for f in report["findings"]))

    def test_utf16le_regex_transport(self) -> None:
        artifact = self._write_bytes("transport.bin", b"x" + '{"cmd": "step"}'.encode("utf-16-le"))
        code, report = test_api_scan.run_scan(artifact, VALID_METADATA)
        self.assertEqual(code, test_api_scan.EXIT_FAIL)
        finding = next(f for f in report["findings"] if f["ruleId"] == "transport.json_command")
        self.assertEqual((finding["encoding"], finding["offset"]), ("utf-16le", 3))
        self.assertEqual(finding["value"], '"cmd": "step"')

    def test_inconclusive_on_errors_and_missing_metadata(self) -> None:
        # Missing file
        code_missing, rep_missing = test_api_scan.run_scan(
            self.tmp / "does_not_exist.exe", VALID_METADATA
        )
        self.assertEqual(code_missing, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertEqual(rep_missing["verdict"], "INCONCLUSIVE")
        self.assertTrue(rep_missing["errors"])

        # Empty (0-byte) file
        empty_file = self._write_bytes("empty.exe", b"")
        code_empty, rep_empty = test_api_scan.run_scan(empty_file, VALID_METADATA)
        self.assertEqual(code_empty, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertEqual(rep_empty["verdict"], "INCONCLUSIVE")

        # Corrupted zip
        bad_zip = self._write_bytes("broken.zip", b"not_a_zip_archive")
        code_bad_zip, rep_bad_zip = test_api_scan.run_scan(bad_zip, VALID_METADATA)
        self.assertEqual(code_bad_zip, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertEqual(rep_bad_zip["verdict"], "INCONCLUSIVE")

        # Missing metadata fields on a clean file must never be PASS
        clean_file = self._write_bytes("clean.exe", b"MZclean_binary")
        incomplete_meta = {"commitSha": "a" * 40, "buildId": "rel-1", "version": "", "platform": "win64"}
        code_meta, rep_meta = test_api_scan.run_scan(clean_file, incomplete_meta)
        self.assertEqual(code_meta, test_api_scan.EXIT_INCONCLUSIVE)
        self.assertEqual(rep_meta["verdict"], "INCONCLUSIVE")
        self.assertEqual(rep_meta["checks"]["adr008CliArguments"], "not_run")

    def test_custom_rules_and_deterministic_report(self) -> None:
        rules_file = self._write_bytes(
            "rules.json",
            json.dumps(
                {
                    "rulesVersion": "custom-test-1",
                    "includeDefaults": False,
                    "rules": [
                        {
                            "id": "custom.cheat_menu",
                            "category": "gameApiEntrypoints",
                            "pattern": "OPEN_CHEAT_MENU",
                            "type": "literal",
                        }
                    ],
                }
            ).encode("utf-8"),
        )
        target = self._write_bytes("game.bin", b"hdr\x00OPEN_CHEAT_MENU\x00end")
        code1, rep1 = test_api_scan.run_scan(
            target,
            VALID_METADATA,
            rules_path=rules_file,
            command_argv=["release-test-api-scan", "--artifact", "game.bin"],
            scanned_at_utc="2026-12-13T10:00:00Z",
        )
        code2, rep2 = test_api_scan.run_scan(
            target,
            VALID_METADATA,
            rules_path=rules_file,
            command_argv=["release-test-api-scan", "--artifact", "game.bin"],
            scanned_at_utc="2026-12-13T10:00:00Z",
        )
        self.assertEqual(code1, test_api_scan.EXIT_FAIL)
        self.assertEqual(rep1["rulesVersion"], "custom-test-1")
        self.assertEqual(
            json.dumps(rep1, sort_keys=True),
            json.dumps(rep2, sort_keys=True),
        )

    def test_cli_end_to_end_pass_fail_inconclusive(self) -> None:
        meta_path = self._write_bytes("meta.json", json.dumps(VALID_METADATA).encode("utf-8"))

        # 1. PASS (0)
        clean_bin = self._write_bytes("cli_clean.exe", b"MZclean_release_binary")
        pass_report = self.tmp / "pass_report.json"
        res_pass = self._run_cli(
            "--artifact",
            str(clean_bin),
            "--metadata",
            str(meta_path),
            "--report",
            str(pass_report),
            "--timestamp-utc",
            "2026-12-13T10:00:00Z",
        )
        self.assertEqual(res_pass.returncode, 0, res_pass.stderr)
        pass_data = json.loads(pass_report.read_text(encoding="utf-8"))
        self.assertEqual(pass_data["verdict"], "PASS")
        self.assertEqual(pass_data["artifactSha256"], hashlib.sha256(b"MZclean_release_binary").hexdigest())

        # 2. FAIL (1)
        dirty_bin = self._write_bytes("cli_dirty.exe", b"MZrelease\x00--bot\x00end")
        fail_report = self.tmp / "fail_report.json"
        res_fail = self._run_cli(
            "--artifact",
            str(dirty_bin),
            "--commit-sha",
            VALID_METADATA["commitSha"],
            "--build-id",
            VALID_METADATA["buildId"],
            "--version",
            VALID_METADATA["version"],
            "--platform",
            VALID_METADATA["platform"],
            "--report",
            str(fail_report),
        )
        self.assertEqual(res_fail.returncode, 1, res_fail.stderr)
        fail_data = json.loads(fail_report.read_text(encoding="utf-8"))
        self.assertEqual(fail_data["verdict"], "FAIL")
        self.assertEqual(fail_data["findings"][0]["value"], "--bot")

        # 3. INCONCLUSIVE (2)
        inc_report = self.tmp / "inc_report.json"
        res_inc = self._run_cli(
            "--artifact",
            str(self.tmp / "missing.exe"),
            "--metadata",
            str(meta_path),
            "--report",
            str(inc_report),
        )
        self.assertEqual(res_inc.returncode, 2)
        inc_data = json.loads(inc_report.read_text(encoding="utf-8"))
        self.assertEqual(inc_data["verdict"], "INCONCLUSIVE")


if __name__ == "__main__":
    unittest.main()
