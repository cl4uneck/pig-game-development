"""Synthetic B11 scoring evidence and CLI tests."""

from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_score_tag import recount


def sample():
    settings = {
        "base_escape_score": 140,
        "stage_mult": {"stage1": 1},
        "death_score_factor": 0.45,
        "breed_mult": {"breed.alpha": 1, "breed.beta": 1.2},
        "generation_mult": 1,
        "trait_mult": 1,
    }
    manifest, runs = [], []
    for seed, breed, outcome, score in (
        (101, "breed.alpha", "escape", 140),
        (102, "breed.alpha", "death", 63),
        (101, "breed.beta", "escape", 168),
        (102, "breed.beta", "death", 75.6),
    ):
        case = {"seed": seed, "breed": breed, "outcome": outcome, "stage": 1}
        multiplier = settings["breed_mult"][breed]
        tag = {
            "stage": 1,
            "outcome": outcome,
            "base_escape_score": 140,
            "stage_mult": 1,
            "outcome_factor": 1 if outcome == "escape" else 0.45,
            "breed_mult": multiplier,
            "generation_mult": 1,
            "trait_mult": 1,
            "total_player_mult": multiplier,
            "stage_clear_bonus": 0,
            "full_path_bonus": 0,
            "raw_score": score,
        }
        manifest.append(case)
        runs.append(dict(case, raw_score=score, tag=tag))
    return {"manifest": manifest, "runs": runs}, settings


def as_decimals(data):
    return json.loads(json.dumps(data), parse_float=Decimal)


class RecountTests(unittest.TestCase):
    def assert_failed(self, report, settings, reason):
        result = recount(report, settings)
        self.assertEqual(result["status"], "FAIL", result)
        self.assertIn(reason, "\n".join(result["reasons"]))

    def test_zr10_exact_results(self):
        report, settings = map(as_decimals, sample())
        result = recount(report, settings)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["checked_runs"], 4)

    def test_zero_breed_multiplier_with_matching_zero_scores(self):
        report, settings = map(as_decimals, sample())
        settings["breed_mult"]["breed.beta"] = 0
        for run in report["runs"]:
            if run["breed"] == "breed.beta":
                run["raw_score"] = 0
                run["tag"].update(breed_mult=0, total_player_mult=0, raw_score=0)

        with self.assertRaisesRegex(ValueError, r"settings\.breed_mult\.breed\.beta: .*>= 1"):
            recount(report, settings)

    def test_tag_changes_with_correct_log(self):
        for field, value in (
            ("raw_score", 76),
            ("base_escape_score", 139),
            ("breed_mult", 1),
            ("stage_mult", 2),
            ("outcome_factor", 1),
            ("total_player_mult", 1),
            ("full_path_bonus", 100),
            ("stage_clear_bonus", 25),
            ("stage", 4),
            ("outcome", "escape"),
        ):
            with self.subTest(field=field):
                report, settings = map(as_decimals, sample())
                report["runs"][3]["tag"][field] = value
                self.assert_failed(report, settings, f"tag.{field}")

    def test_wrong_log_even_with_correct_tag(self):
        report, settings = map(as_decimals, sample())
        report["runs"][3]["raw_score"] = Decimal("75.60000000000000000000000000000001")
        self.assert_failed(report, settings, "runs[3].raw_score")

    def test_non_neutral_factors_in_snapshot_or_tag(self):
        for factors in (
            {"generation_mult": 2},
            {"trait_mult": Decimal("0.5")},
            {"generation_mult": 2, "trait_mult": Decimal("0.5")},
        ):
            for source in ("settings", "tag"):
                with self.subTest(factors=factors, source=source):
                    report, settings = map(as_decimals, sample())
                    data = settings if source == "settings" else report["runs"][3]["tag"]
                    data.update(factors)
                    for field in factors:
                        self.assert_failed(report, settings, f"{source}.{field}")

    def test_manifest_and_run_coverage(self):
        for target, change, reason in (
            ("manifest", "missing", "missing manifest combination"),
            ("manifest", "duplicate", "duplicate manifest entry"),
            ("manifest", "stage", "stage: expected 1"),
            ("runs", "missing", "missing run"),
            ("runs", "duplicate", "duplicate run"),
            ("runs", "seed", "not in manifest"),
            ("runs", "stage", "stage: expected 1"),
        ):
            with self.subTest(target=target, change=change):
                report, settings = map(as_decimals, sample())
                rows = report[target]
                if change == "missing":
                    rows.pop()
                elif change == "duplicate":
                    rows.append(deepcopy(rows[-1]))
                else:
                    rows[-1][change] = 4
                self.assert_failed(report, settings, reason)

    def test_manifest_allows_another_fixed_seed_for_same_combination(self):
        report, settings = map(as_decimals, sample())
        report["manifest"].append(dict(report["manifest"][0], seed="retry"))
        report["runs"].append(dict(report["runs"][0], seed="retry"))
        result = recount(report, settings)
        self.assertEqual((result["status"], result["checked_runs"]), ("PASS", 5))

    def test_decimal_products_exceeding_default_precision(self):
        report, settings = map(as_decimals, sample())
        base = Decimal("1.234567890123456789012345678901")
        settings["base_escape_score"] = base
        for row, expected in zip(report["runs"], (
            base,
            Decimal("0.55555555055555555505555555550545"),
            Decimal("1.4814814681481481468148148146812"),
            Decimal("0.666666660666666666066666666606540"),
        )):
            row["raw_score"] = expected
            row["tag"].update(base_escape_score=base, raw_score=expected)
        result = recount(report, settings)
        self.assertEqual(result["status"], "PASS", result)
        report["runs"][3]["tag"]["raw_score"] = Decimal("0.666666660666666666066666666606541")
        self.assert_failed(report, settings, "tag.raw_score")

    def test_bad_structure(self):
        report, settings = map(as_decimals, sample())
        for data, snapshot in (
            ({}, settings),
            (dict(report, runs=[]), settings),
            (dict(report, manifest=[]), settings),
            (report, {}),
            (report, dict(settings, breed_mult={"breed.alpha": 1})),
            (report, dict(settings, generation_mult=True)),
            (report, dict(settings, death_score_factor="0.45")),
            (report, dict(settings, base_escape_score=Decimal("Infinity"))),
            (dict(report, runs=[dict(report["runs"][0], stage=True)]), settings),
            (dict(report, runs=[dict(report["runs"][0], raw_score="140")]), settings),
            (dict(report, runs=[dict(report["runs"][0], tag={})]), settings),
        ):
            with self.subTest(data=data, snapshot=snapshot), self.assertRaises(ValueError):
                recount(data, snapshot)

    def test_cli_exit_codes_and_json_validation(self):
        script = Path(__file__).with_name("m3_score_tag.py")
        report, settings = sample()
        good_report, good_settings = json.dumps(report), json.dumps(settings)
        report["runs"][3]["tag"]["raw_score"] = 76
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "report.json"
            settings_path = Path(directory) / "settings.json"
            for data, snapshot, code, reason in (
                (good_report, good_settings, 0, None),
                (json.dumps(report), good_settings, 1, "tag.raw_score"),
                ("", good_settings, 2, "Expecting value"),
                ("{", good_settings, 2, "Expecting property name"),
                ('{"x":{"a":1,"a":2}}', good_settings, 2, "duplicate JSON key: a"),
                (good_report, '{"x":1,"x":2}', 2, "duplicate JSON key: x"),
                (good_report, good_settings.replace("0.45", "NaN"), 2, "invalid number NaN"),
                (good_report, good_settings.replace("0.45", "Infinity"), 2, "invalid number Infinity"),
                (good_report, good_settings.replace("0.45", "-Infinity"), 2, "invalid number -Infinity"),
                (good_report, good_settings.replace("0.45", '"0.45"'), 2, "settings.death_score_factor"),
                (good_report, good_settings.replace("0.45", "true"), 2, "settings.death_score_factor"),
            ):
                with self.subTest(code=code, reason=reason):
                    report_path.write_text(data, encoding="utf-8")
                    settings_path.write_text(snapshot, encoding="utf-8")
                    proc = subprocess.run(
                        [sys.executable, "-B", str(script), str(report_path), str(settings_path)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
                    result = json.loads(proc.stdout)
                    self.assertEqual(result["status"], {0: "PASS", 1: "FAIL", 2: "ERROR"}[code])
                    if reason is not None:
                        self.assertIn(reason, "\n".join(result["reasons"]))

    def test_cli_json_diagnostics_with_redirected_cp1251_stdout(self):
        script = Path(__file__).with_name("m3_score_tag.py")
        report, settings = sample()
        report["manifest"][0] = dict(report["manifest"][0], breed="\u732b")
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "report.json"
            settings_path = Path(directory) / "settings.json"
            settings_path.write_text(json.dumps(settings), encoding="utf-8")
            for data, code, status, reason in (
                (json.dumps(report), 1, "FAIL", "'\u732b' missing from settings"),
                (r'{"\u732b":1,"\u732b":2}', 2, "ERROR", "duplicate JSON key: \u732b"),
            ):
                with self.subTest(status=status):
                    report_path.write_text(data, encoding="utf-8")
                    proc = subprocess.run(
                        [sys.executable, "-B", str(script), str(report_path), str(settings_path)],
                        env={**os.environ, "PYTHONIOENCODING": "cp1251:strict"},
                        capture_output=True, check=False,
                    )
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    result = json.loads(proc.stdout.decode("ascii"))
                    self.assertEqual(result["status"], status)
                    self.assertIn(reason, "\n".join(result["reasons"]))


if __name__ == "__main__":
    unittest.main()
