"""Независимая проверка статистики очков CLI модели цикла (2.15.3)."""

import json
import math
import subprocess
import sys
import unittest
from itertools import product
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
POLICIES = ("P1_early_stage1", "P4_full_path_stage4")
BREEDS = ("breed.large_white", "breed.pot_bellied")


class CycleScoreStatsTests(unittest.TestCase):
    def check_report(self, count):
        output = subprocess.check_output(
            [
                sys.executable, "tools/cycle_model.py", "--include-runs",
                "--base-seed", "0", "--seeds", str(count),
                "--policies", ",".join(POLICIES), "--breeds", ",".join(BREEDS),
            ],
            cwd=REPO,
        )
        report = json.loads(output)
        groups = {key: [] for key in product(POLICIES, BREEDS)}
        for run in report["runs"]:
            groups[run["policy"], run["breed"]].append(run)
        self.assertCountEqual(
            [(row["policy"], row["breed"]) for row in report["summary"]], groups.keys()
        )

        for row in report["summary"]:
            key = row["policy"], row["breed"]
            with self.subTest(group=key):
                runs = groups[key]
                self.assertCountEqual([run["seed"] for run in runs], range(count))
                scores = sorted(run["score"] for run in runs)
                minutes = [run["real_minutes"] for run in runs]
                total = math.fsum(scores)
                mean = total / count
                median = (scores[(count - 1) // 2] + scores[count // 2]) / 2
                variance = math.fsum((score - mean) ** 2 for score in scores) / count
                ev = total / math.fsum(minutes)

                self.assertEqual(row["mean_score"], round(mean, 2))
                self.assertEqual(row["median_score"], round(median, 2))
                self.assertEqual(row["max_score"], round(scores[-1], 2))
                self.assertEqual(row["score_sd"], round(math.sqrt(variance), 2))
                self.assertEqual(row["ev_per_minute"], round(ev, 3))

                if count > 1:
                    self.assertGreater(len(set(minutes)), 1)
                    individual_mean = math.fsum(
                        run["score"] / run["real_minutes"] for run in runs
                    ) / count
                    self.assertNotEqual(round(individual_mean, 3), round(ev, 3))

    def test_single_run_per_group(self):
        self.check_report(1)

    def test_even_sample_with_different_durations(self):
        self.check_report(6)
