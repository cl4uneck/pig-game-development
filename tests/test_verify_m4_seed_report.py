"""Тесты валидатора шапки отчёта 5 000 сидов M4 (tools/verify_m4_seed_report.py)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import verify_m4_seed_report  # noqa: E402

BASE_SHA = "a" * 40
DEV_SHA = "b" * 40
CONFIG_SHA = "c" * 64


def valid_report(**overrides) -> dict:
    """Валидная шапка по шаблону (раздел 3), PASS-вариант; overrides — точечные правки."""
    report: dict = {
        "reportSchemaVersion": 1,
        "runId": "m4-seed-run-2026-12-15T00-00-00Z",
        "task": "M4-SEED-REPORT",
        "milestone": "M4",
        "reproducibility": {
            "repoBase": {
                "name": "pig-game-base",
                "commitSha": BASE_SHA,
                "branch": "main",
                "treeDirty": False,
            },
            "repoDevelopment": {
                "name": "pig-game-development",
                "commitSha": DEV_SHA,
                "branch": "main",
                "treeDirty": False,
            },
            "runnerVersion": "m4-seed-runner 1.0.0 (build 0f1e2d3)",
            "simulatorVersion": {
                "contentVersion": "content-42",
                "gameVersion": "game-7",
                "generatorVersion": "gen-3",
            },
            "machine": {
                "model": "s-mac",
                "os": "macOS 15",
                "cpu": "Apple M4",
                "ramGb": 32,
                "parallelLoad": False,
            },
        },
        "config": {
            "configFile": "configs/m4-night.json",
            "configSha256": CONFIG_SHA,
            "scenarioId": "stage-skeleton-a",
            "botPolicy": "adr-008-bots",
            "ticksLimit": 100000,
            "timeoutPerSeedSec": 60,
        },
        "seeds": {
            "count": 5000,
            "specType": "range",
            "range": {"start": 0, "end": 4999},
            "listFile": None,
            "listSha256": None,
            "replaced": [],
        },
        "distribution": {
            "byPlayers": {"1": 1250, "2": 1250, "3": 1250, "4": 1250},
            "byBreed": {"breed.large_white": 1667, "breed.pot_bellied": 1667, "breed.mini_pig": 1666},
        },
        "performance": {
            "wallTimeSec": 3600,
            "seedTimeSecP50": 0.6,
            "seedTimeSecP95": 1.1,
            "generationTimeSecP95": 0.2,
            "simulationTimeSecP95": 0.9,
        },
        "results": {"total": 5000, "passed": 5000, "failed": 0, "anomalous": 0, "failedSeedsFile": "artifacts/failed-seeds.csv"},
        "artifacts": {
            "perSeedReportsDir": "artifacts/per-seed",
            "summaryCsv": "artifacts/summary.csv",
            "runnerLog": "artifacts/runner.log",
        },
        "verdict": {
            "status": "PASS",
            "reason": "все 5000 сидов пройдены",
            "recountBy": "tools/m4_recount.py",
        },
    }
    for path, value in overrides.items():
        keys = path.split(".")
        target = report
        for key in keys[:-1]:
            target = target[key]
        if value is ...:
            del target[keys[-1]]
        else:
            target[keys[-1]] = value
    return report


def set_nested(report: dict, path: str, value) -> dict:
    keys = path.split(".")
    target = report
    for key in keys[:-1]:
        target = target[key]
    if value is ...:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    return report


class ValidReportTests(unittest.TestCase):
    def test_valid_pass_report_has_no_errors(self):
        self.assertEqual(verify_m4_seed_report.verify_report(valid_report()), [])

    def test_valid_fail_report_placeholder_has_no_errors(self):
        # Заполнители шаблона: прогон не выполнялся, вердикт FAIL.
        report = valid_report(
            **{
                "results.passed": 0,
                "results.failed": 0,
                "results.anomalous": 0,
                "artifacts.summaryCsv": "",
                "verdict.status": "FAIL",
                "verdict.recountBy": "",
            }
        )
        self.assertEqual(verify_m4_seed_report.verify_report(report), [])

    def test_non_dict_report_rejected(self):
        self.assertNotEqual(verify_m4_seed_report.verify_report([]), [])
        self.assertNotEqual(verify_m4_seed_report.verify_report("nope"), [])


class HeaderContractTests(unittest.TestCase):
    def assert_single_error(self, report: dict, fragment: str):
        errors = verify_m4_seed_report.verify_report(report)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(fragment, errors[0])

    def test_schema_version_must_be_one(self):
        self.assert_single_error(valid_report(reportSchemaVersion=2), "reportSchemaVersion")

    def test_schema_version_bool_rejected(self):
        self.assert_single_error(valid_report(reportSchemaVersion=True), "reportSchemaVersion")

    def test_base_sha_must_be_full_40_hex(self):
        for sha in ("a" * 39, "a" * 41, "z" * 40, 123, None):
            with self.subTest(sha=sha):
                self.assert_single_error(
                    set_nested(valid_report(), "reproducibility.repoBase.commitSha", sha),
                    "commitSha")

    def test_dev_sha_must_be_full_40_hex(self):
        self.assert_single_error(
            set_nested(valid_report(), "reproducibility.repoDevelopment.commitSha", "b" * 39),
            "commitSha")

    def test_dirty_tree_rejected(self):
        for key in ("reproducibility.repoBase.treeDirty", "reproducibility.repoDevelopment.treeDirty"):
            with self.subTest(key=key):
                self.assert_single_error(set_nested(valid_report(), key, True), "treeDirty")

    def test_missing_repo_name_or_branch_rejected(self):
        for key in ("reproducibility.repoBase.name", "reproducibility.repoDevelopment.branch"):
            with self.subTest(key=key):
                self.assert_single_error(set_nested(valid_report(), key, ""), key.split(".")[-1])

    def test_runner_version_must_be_non_empty(self):
        for value in ("", None):
            with self.subTest(value=value):
                self.assert_single_error(
                    set_nested(valid_report(), "reproducibility.runnerVersion", value),
                    "runnerVersion")

    def test_simulator_version_fields_must_be_non_empty(self):
        for field in ("contentVersion", "gameVersion", "generatorVersion"):
            with self.subTest(field=field):
                self.assert_single_error(
                    set_nested(valid_report(), f"reproducibility.simulatorVersion.{field}", ""),
                    field)

    def test_config_sha256_must_be_64_hex(self):
        for sha in ("c" * 63, "g" * 64, None):
            with self.subTest(sha=sha):
                self.assert_single_error(
                    set_nested(valid_report(), "config.configSha256", sha), "configSha256")

    def test_config_file_must_be_non_empty(self):
        self.assert_single_error(set_nested(valid_report(), "config.configFile", ""), "configFile")


class SeedsTests(unittest.TestCase):
    def test_count_must_be_5000(self):
        for count in (4999, 5001, "5000", None):
            with self.subTest(count=count):
                errors = verify_m4_seed_report.verify_report(
                    set_nested(valid_report(), "seeds.count", count))
                self.assertTrue(any("seeds.count" in e for e in errors), errors)

    def test_replaced_seeds_rejected(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "seeds.replaced", [42]))
        self.assertTrue(any("replaced" in e for e in errors), errors)

    def test_range_must_cover_5000_seeds(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "seeds.range", {"start": 0, "end": 4998}))
        self.assertTrue(any("seeds.range" in e for e in errors), errors)

    def test_list_spec_requires_file_and_sha256(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "seeds.specType", "list"))
        self.assertTrue(any("listFile" in e for e in errors), errors)
        self.assertTrue(any("listSha256" in e for e in errors), errors)

    def test_list_spec_with_file_and_sha256_valid(self):
        report = set_nested(valid_report(), "seeds.specType", "list")
        report["seeds"].pop("range")
        report["seeds"]["listFile"] = "seeds/night.csv"
        report["seeds"]["listSha256"] = "d" * 64
        self.assertEqual(verify_m4_seed_report.verify_report(report), [])


class DistributionTests(unittest.TestCase):
    def test_by_players_sum_must_converge_to_5000(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "distribution.byPlayers",
                       {"1": 1250, "2": 1250, "3": 1250, "4": 1249}))
        self.assertTrue(any("byPlayers" in e and "не сходится" in e for e in errors), errors)

    def test_by_players_needs_rows_for_1_to_4(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "distribution.byPlayers", {"1": 2500, "2": 2500}))
        self.assertTrue(any("byPlayers" in e for e in errors), errors)

    def test_by_breed_sum_must_converge_to_5000(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "distribution.byBreed",
                       {"breed.large_white": 1667, "breed.pot_bellied": 1667, "breed.mini_pig": 1665}))
        self.assertTrue(any("byBreed" in e and "не сходится" in e for e in errors), errors)

    def test_by_breed_needs_three_breeds(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "distribution.byBreed", {"breed.large_white": 5000}))
        self.assertTrue(any("byBreed" in e for e in errors), errors)


class PassVerdictTests(unittest.TestCase):
    def test_pass_rejected_when_total_is_not_5000(self):
        report = valid_report(**{"results.total": 4999, "results.passed": 4999})
        errors = verify_m4_seed_report.verify_report(report)
        self.assertTrue(any("results.total" in e for e in errors), errors)

    def test_pass_rejected_when_passed_plus_failed_is_not_total(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "results.failed", 1))
        self.assertTrue(any("passed" in e and "total" in e for e in errors), errors)

    def test_pass_rejected_when_passed_is_zero(self):
        report = valid_report(**{"results.passed": 0, "results.failed": 5000})
        errors = verify_m4_seed_report.verify_report(report)
        self.assertTrue(any("results.passed" in e for e in errors), errors)

    def test_pass_rejected_with_anomalous_seeds(self):
        report = valid_report(**{"results.anomalous": 2, "results.passed": 4998})
        errors = verify_m4_seed_report.verify_report(report)
        self.assertTrue(any("anomalous" in e for e in errors), errors)

    def test_pass_rejected_without_artifacts(self):
        for field in ("perSeedReportsDir", "summaryCsv", "runnerLog"):
            with self.subTest(field=field):
                errors = verify_m4_seed_report.verify_report(
                    set_nested(valid_report(), f"artifacts.{field}", ""))
                self.assertTrue(any(f"artifacts.{field}" in e for e in errors), errors)

    def test_pass_rejected_without_artifacts_section(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "artifacts", ...))
        self.assertTrue(any("artifacts" in e for e in errors), errors)

    def test_pass_rejected_without_recount_record(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "verdict.recountBy", ""))
        self.assertTrue(any("recountBy" in e for e in errors), errors)


class VerdictFieldTests(unittest.TestCase):
    def test_verdict_status_must_be_pass_or_fail(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "verdict.status", "UNKNOWN"))
        self.assertTrue(any("verdict.status" in e for e in errors), errors)

    def test_verdict_reason_required(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "verdict.reason", ""))
        self.assertTrue(any("verdict.reason" in e for e in errors), errors)

    def test_negative_result_counters_rejected(self):
        errors = verify_m4_seed_report.verify_report(
            set_nested(valid_report(), "results.failed", -1))
        self.assertTrue(any("results.failed" in e for e in errors), errors)


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(TOOLS / "verify_m4_seed_report.py"), *argv],
            capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")

    def write_report(self, report) -> Path:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(Path(tmp.name).unlink)
        json.dump(report, tmp)
        tmp.close()
        return Path(tmp.name)

    def test_help_exits_zero(self):
        proc = self.run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("report", proc.stdout)

    def test_valid_report_exits_zero(self):
        proc = self.run_cli(str(self.write_report(valid_report())))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_invalid_report_exits_one_with_message(self):
        proc = self.run_cli(str(self.write_report(valid_report(reportSchemaVersion=2))))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("reportSchemaVersion", proc.stderr)

    def test_missing_file_exits_two(self):
        proc = self.run_cli("/nonexistent/report.json")
        self.assertEqual(proc.returncode, 2)

    def test_broken_json_exits_two(self):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(Path(tmp.name).unlink)
        tmp.write("{not json")
        tmp.close()
        proc = self.run_cli(tmp.name)
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
