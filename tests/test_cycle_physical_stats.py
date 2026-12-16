"""Сверка физических показателей отчёта CLI с сырыми прогонами (2.15.8)."""

import json
import math
import subprocess
import sys
import unittest
from collections import defaultdict
from itertools import product
from pathlib import Path
from statistics import mean

MODEL = Path(__file__).resolve().parents[1] / "tools" / "cycle_model.py"
BREEDS = ("breed.landrace", "breed.mangalica")
POLICIES = ("P1_early_stage1", "P4_full_path_stage4")
SEEDS = 7
METRICS = (
    ("final_weight_kg", "mean_final_weight_kg", 2),
    ("peak_fatigue", "mean_peak_fatigue", 2),
    ("peak_noise", "mean_peak_noise", 2),
    ("final_alert", "mean_alert", 3),
)


class CyclePhysicalStatsTests(unittest.TestCase):
    def test_physical_stats_by_policy_and_breed(self):
        for ability in ("none", "A"):
            with self.subTest(ability=ability):
                output = subprocess.check_output([
                    sys.executable, str(MODEL), "--include-runs", "--format", "json",
                    "--seeds", str(SEEDS), "--base-seed", "0", "--ability", ability,
                    # В G1 способности выключены. На gate мангалица получает brace.
                    "--generation", "3", "--route", "gate", "--litter-size", "3",
                    "--breeds", ",".join(BREEDS), "--policies", ",".join(POLICIES),
                ])
                report = json.loads(output)
                self.check_report(report, None if ability == "none" else ability)

    def check_report(self, report, ability):
        groups = defaultdict(list)
        for run in report["runs"]:
            key = (run["policy"], run["breed"])
            groups[key].append(run)
            if run["breed"] == "breed.mangalica":
                self.assertEqual(run["ability"], "brace" if ability else None)
            for field, _, _ in METRICS:
                self.assertTrue(math.isfinite(run[field]), (key, run["seed"], field))
            self.assertGreater(run["final_weight_kg"], 0)
            self.assertGreaterEqual(run["peak_fatigue"], 0)
            self.assertGreaterEqual(run["peak_noise"], 0)

        self.assertCountEqual(groups.keys(), product(POLICIES, BREEDS))
        summary = report["summary"]
        self.assertCountEqual([(s["policy"], s["breed"]) for s in summary], groups.keys())
        for row in summary:
            key = (row["policy"], row["breed"])
            runs = groups[key]
            self.assertCountEqual([r["seed"] for r in runs], range(SEEDS))
            for field, column, digits in METRICS:
                with self.subTest(group=key, metric=column):
                    expected = round(mean(r[field] for r in runs), digits)
                    self.assertTrue(math.isfinite(row[column]))
                    self.assertEqual(row[column], expected)
