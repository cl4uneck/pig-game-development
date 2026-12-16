#!/usr/bin/env python3
"""Unit and CLI tests for tools/save/verify_m5_cloud_transfer.py (stdlib only)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_m5_cloud_transfer as vm5  # noqa: E402

SCRIPT_PATH = Path(__file__).resolve().parent / "verify_m5_cloud_transfer.py"


def _make_valid_blank() -> dict:
    return {
        "resultSchemaVersion": 1,
        "runId": "M5-S1-20261215-01",
        "scenario": "S1",
        "build": {
            "repoDevelopmentSha": "a" * 40,
            "gameVersion": "0.5.0-m5test",
            "contentVersion": "c-0007",
            "schemaVersion": 3,
            "appId": 3141590,
            "branch": "m5-ea-rc1",
            "steamClientVersion": "1734000000",
            "cloudDevOnlyFlag": True,
        },
        "slot": {
            "runId": "run-7test",
            "seed": 42,
            "slotCount": 1,
        },
        "accounts": {
            "host": "acc-H-7test",
            "guest": None,
        },
        "machines": {
            "a": {
                "name": "AMAC-test",
                "os": "macOS 15",
                "role": "host",
                "observables": {
                    "farmId": "farm.alpha",
                    "boundary": "night-4",
                    "stage": 2,
                    "lastCompletedRunOrdinal": 3,
                    "contentVersion": "c-0007",
                },
            },
            "b": {
                "name": "BPC-test",
                "os": "Windows 11",
                "role": "host",
                "observables": {
                    "farmId": "farm.alpha",
                    "boundary": "night-4",
                    "stage": 2,
                    "lastCompletedRunOrdinal": 3,
                    "contentVersion": "c-0007",
                },
            },
        },
        "sync": {
            "files": [
                {
                    "kind": "HostMetaSave",
                    "cloudScope": "host-account",
                    "appearedOnOtherMachine": True,
                    "schemaVersion": 3,
                    "checksum": "1111222233334444",
                },
                {
                    "kind": "RunSave",
                    "cloudScope": "host-account",
                    "appearedOnOtherMachine": True,
                    "schemaVersion": 3,
                    "checksum": "5555666677778888",
                },
                {
                    "kind": "GuestJournal",
                    "cloudScope": "open-question-v1",
                    "appearedOnOtherMachine": None,
                    "schemaVersion": None,
                    "checksum": None,
                },
            ],
            "runContinued": True,
            "observables": {
                "farmId": "farm.alpha",
                "boundary": "night-4",
                "stage": 2,
                "lastCompletedRunOrdinal": 3,
                "contentVersion": "c-0007",
            },
        },
        "verdict": "PASS",
        "artifacts": [
            "artifacts/s1-03-slot-a.png",
            "artifacts/s1-06-slot-b.png",
            "artifacts/s1-10-compare.png",
        ],
    }


def _make_template_blank() -> dict:
    return {
        "resultSchemaVersion": 1,
        "runId": "<M5-S1-yyyymmdd-nn>",
        "scenario": "S1",
        "build": {
            "repoDevelopmentSha": "<40 hex>",
            "gameVersion": "<...>",
            "contentVersion": "<...>",
            "schemaVersion": None,
            "appId": None,
            "branch": "<...>",
            "steamClientVersion": "<...>",
            "cloudDevOnlyFlag": None,
        },
        "slot": {"runId": "<...>", "seed": None, "slotCount": 1},
        "accounts": {"host": "acc-H-<label>", "guest": None},
        "machines": {
            "a": {"name": "<...>", "os": "<...>", "role": "host"},
            "b": {"name": "<...>", "os": "<...>", "role": "host"},
        },
        "sync": {
            "files": [
                {
                    "kind": "HostMetaSave",
                    "cloudScope": "host-account",
                    "appearedOnOtherMachine": None,
                    "schemaVersion": None,
                    "checksum": None,
                },
                {
                    "kind": "RunSave",
                    "cloudScope": "host-account",
                    "appearedOnOtherMachine": None,
                    "schemaVersion": None,
                    "checksum": None,
                },
                {
                    "kind": "GuestJournal",
                    "cloudScope": "open-question-v1",
                    "appearedOnOtherMachine": None,
                    "schemaVersion": None,
                    "checksum": None,
                },
            ],
            "runContinued": None,
            "observables": {
                "farmId": None,
                "boundary": None,
                "stage": None,
                "lastCompletedRunOrdinal": None,
                "contentVersion": None,
            },
        },
        "verdict": "NOT_RUN",
        "artifacts": [],
    }


class VerifyM5CloudTransferUnitTests(unittest.TestCase):
    def test_valid_pass_blank_succeeds(self) -> None:
        errors = vm5.validate_blank(_make_valid_blank())
        self.assertEqual(errors, [])

    def test_rejects_appid_480_int_and_str(self) -> None:
        for bad_app_id in (480, "480"):
            blank = _make_valid_blank()
            blank["build"]["appId"] = bad_app_id
            errors = vm5.validate_blank(blank)
            self.assertTrue(
                any("480" in err for err in errors),
                f"Expected AppID 480 error for {bad_app_id!r}, got: {errors}",
            )

    def test_rejects_appid_480_even_with_allow_not_run(self) -> None:
        blank = _make_template_blank()
        blank["build"]["appId"] = 480
        errors = vm5.validate_blank(blank, allow_not_run=True)
        self.assertTrue(any("480" in err for err in errors), errors)

    def test_rejects_missing_separate_host_meta_or_run_save(self) -> None:
        blank_no_run = _make_valid_blank()
        blank_no_run["sync"]["files"] = [
            f for f in blank_no_run["sync"]["files"] if f["kind"] != "RunSave"
        ]
        errors_no_run = vm5.validate_blank(blank_no_run)
        self.assertTrue(any("RunSave" in err for err in errors_no_run), errors_no_run)

        blank_no_meta = _make_valid_blank()
        blank_no_meta["sync"]["files"] = [
            f for f in blank_no_meta["sync"]["files"] if f["kind"] != "HostMetaSave"
        ]
        errors_no_meta = vm5.validate_blank(blank_no_meta)
        self.assertTrue(any("HostMetaSave" in err for err in errors_no_meta), errors_no_meta)

    def test_rejects_null_appeared_on_other_machine_for_host_or_run(self) -> None:
        blank = _make_valid_blank()
        blank["sync"]["files"][1]["appearedOnOtherMachine"] = None
        errors = vm5.validate_blank(blank)
        self.assertTrue(any("RunSave" in err for err in errors), errors)

    def test_rejects_pass_when_run_did_not_continue(self) -> None:
        blank = _make_valid_blank()
        blank["sync"]["runContinued"] = False
        errors = vm5.validate_blank(blank)
        self.assertTrue(any("runContinued" in err for err in errors), errors)

    def test_rejects_non_anonymized_account_labels(self) -> None:
        for bad_host in ("serafym@example.com", "76561198000000000", "acc-G-wrongprefix", "my_steam_login"):
            blank = _make_valid_blank()
            blank["accounts"]["host"] = bad_host
            errors = vm5.validate_blank(blank)
            self.assertTrue(
                any("accounts.host" in err for err in errors),
                f"Expected accounts.host error for {bad_host!r}, got: {errors}",
            )

        blank_bad_guest = _make_valid_blank()
        blank_bad_guest["accounts"]["guest"] = "guest@example.com"
        errors_guest = vm5.validate_blank(blank_bad_guest)
        self.assertTrue(any("accounts.guest" in err for err in errors_guest), errors_guest)

        blank_good_guest = _make_valid_blank()
        blank_good_guest["accounts"]["guest"] = "acc-G-buddy1"
        self.assertEqual(vm5.validate_blank(blank_good_guest), [])

    def test_rejects_same_machine_name_and_invalid_slot_count(self) -> None:
        blank = _make_valid_blank()
        blank["machines"]["b"]["name"] = blank["machines"]["a"]["name"]
        blank["slot"]["slotCount"] = 2
        errors = vm5.validate_blank(blank)
        self.assertTrue(any("machines" in err for err in errors), errors)
        self.assertTrue(any("slotCount" in err for err in errors), errors)

    def test_rejects_not_run_by_default_and_accepts_with_flag(self) -> None:
        tpl = _make_template_blank()
        errors_default = vm5.validate_blank(tpl)
        self.assertTrue(any("NOT_RUN" in err for err in errors_default), errors_default)
        errors_allowed = vm5.validate_blank(tpl, allow_not_run=True)
        self.assertEqual(errors_allowed, [])

    def test_rejects_farm_id_content_version_and_ordinal_mismatch_between_a_and_b(self) -> None:
        obs_a = {
            "farmId": "farm.alpha",
            "contentVersion": "c-0007",
            "lastCompletedRunOrdinal": 3,
        }
        obs_b_farm = {
            "farmId": "farm.beta",
            "contentVersion": "c-0007",
            "lastCompletedRunOrdinal": 3,
        }
        errors_farm = vm5.compare_machine_observables(obs_a, obs_b_farm)
        self.assertTrue(any("farmId" in err for err in errors_farm), errors_farm)

        obs_b_ver = {
            "farmId": "farm.alpha",
            "contentVersion": "c-0008",
            "lastCompletedRunOrdinal": 3,
        }
        errors_ver = vm5.compare_machine_observables(obs_a, obs_b_ver)
        self.assertTrue(any("contentVersion" in err for err in errors_ver), errors_ver)

        obs_b_ord = {
            "farmId": "farm.alpha",
            "contentVersion": "c-0007",
            "lastCompletedRunOrdinal": 2,
        }
        errors_ord = vm5.compare_machine_observables(obs_a, obs_b_ord)
        self.assertTrue(any("lastCompletedRunOrdinal" in err for err in errors_ord), errors_ord)

    def test_embedded_machine_farm_id_mismatch_is_rejected_in_validate_blank(self) -> None:
        blank = _make_valid_blank()
        blank["machines"]["b"]["observables"]["farmId"] = "farm.other"
        errors = vm5.validate_blank(blank)
        self.assertTrue(any("farmId" in err for err in errors), errors)


class VerifyM5CloudTransferCliTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
        )

    def test_cli_pass_with_machine_a_and_machine_b_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            blank_path = tmp / "blank.json"
            a_path = tmp / "machine_a.json"
            b_path = tmp / "machine_b.json"

            blank = _make_valid_blank()
            blank_path.write_text(json.dumps(blank), encoding="utf-8")

            # Support both envelope-style and flat-observables payloads
            a_payload = {
                "format": "pig-save",
                "kind": "HostMetaSave",
                "schemaVersion": 3,
                "contentVersion": "c-0007",
                "payload": {
                    "farmId": "farm.alpha",
                    "farmMemory": {"lastCompletedRunOrdinal": 3},
                },
            }
            b_payload = {
                "farmId": "farm.alpha",
                "contentVersion": "c-0007",
                "lastCompletedRunOrdinal": 3,
            }
            a_path.write_text(json.dumps(a_payload), encoding="utf-8")
            b_path.write_text(json.dumps(b_payload), encoding="utf-8")

            proc = self._run_cli(
                str(blank_path),
                "--machine-a",
                str(a_path),
                "--machine-b",
                str(b_path),
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertTrue(report["ok"])
            self.assertEqual(report["errors"], [])

    def test_cli_fails_on_farm_id_mismatch_and_emits_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            a_path = tmp / "a.json"
            b_path = tmp / "b.json"
            a_path.write_text(
                json.dumps(
                    {
                        "farmId": "farm.alpha",
                        "contentVersion": "c-0007",
                        "lastCompletedRunOrdinal": 3,
                    }
                ),
                encoding="utf-8",
            )
            b_path.write_text(
                json.dumps(
                    {
                        "farmId": "farm.mismatch",
                        "contentVersion": "c-0007",
                        "lastCompletedRunOrdinal": 3,
                    }
                ),
                encoding="utf-8",
            )
            proc = self._run_cli("--machine-a", str(a_path), "--machine-b", str(b_path), "--json")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertFalse(report["ok"])
            self.assertTrue(any("farmId" in err for err in report["errors"]))

    def test_cli_returns_exit_2_on_missing_args_or_partial_machines(self) -> None:
        proc_empty = self._run_cli()
        self.assertEqual(proc_empty.returncode, 2)

        with tempfile.TemporaryDirectory() as td:
            a_path = Path(td) / "a.json"
            a_path.write_text("{}", encoding="utf-8")
            proc_one = self._run_cli("--machine-a", str(a_path))
            self.assertEqual(proc_one.returncode, 2)


if __name__ == "__main__":
    unittest.main()
