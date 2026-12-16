"""Независимая сверка сводки модели 2.15 с исходами из CLI."""

import json
import statistics
import subprocess
import sys
import unittest
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NO_SLEEP = "P7_skill_spam_nosleep"
POLICIES = ("P1_early_stage1", "P3_late_stage3", "P4_full_path_stage4", NO_SLEEP)
BREEDS = ("breed.large_white", "breed.pot_bellied")
SEEDS = 13


class CycleStageStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        output = subprocess.check_output(
            [
                sys.executable, "tools/cycle_model.py", "--include-runs",
                "--base-seed", "0", "--seeds", str(SEEDS),
                "--policies", ",".join(POLICIES), "--breeds", ",".join(BREEDS),
            ],
            cwd=REPO,
        )
        report = json.loads(output)
        cls.summary = report["summary"]
        cls.groups = defaultdict(list)
        for run in report["runs"]:
            cls.groups[run["policy"], run["breed"]].append(run)

    def assert_distribution(self, row, runs):
        stages = Counter(run["end_stage"] for run in runs)
        expected = {str(s): round(stages[s] / len(runs), 4) for s in range(1, 5)}
        self.assertEqual(row["stage_distribution"], expected, "stage_distribution")
        outcomes = Counter(run["outcome"] for run in runs)
        for outcome in ("escape", "slaughter", "observation_end"):
            field = outcome + "_rate"
            self.assertEqual(row[field], round(outcomes[outcome] / len(runs), 4), field)

    def test_group_statistics(self):
        expected = set(product(POLICIES, BREEDS))
        self.assertEqual(set(self.groups), expected)
        self.assertCountEqual([(r["policy"], r["breed"]) for r in self.summary], expected)
        for row in self.summary:
            key = row["policy"], row["breed"]
            with self.subTest(group=key):
                runs = self.groups[key]
                self.assertCountEqual([r["seed"] for r in runs], range(SEEDS))
                self.assertEqual(row["runs"], len(runs))
                self.assert_distribution(row, runs)
                days = [r["calendar_day"] for r in runs]
                sleeps = [r["days_slept"] for r in runs]
                self.assertEqual(row["mean_calendar_day"], round(statistics.mean(days), 2))
                self.assertEqual(row["median_calendar_day"], statistics.median(days))
                self.assertEqual(row["mean_days_slept"], round(statistics.mean(sleeps), 2))

    def test_calendar_boundaries_and_zero_buckets(self):
        days = [r["calendar_day"] for runs in self.groups.values() for r in runs]
        self.assertEqual((min(days), max(days)), (1, 180))
        for (policy, breed), runs in self.groups.items():
            with self.subTest(policy=policy, breed=breed):
                for run in runs:
                    self.assertIn(run["end_stage"], range(1, 5))
                    if run["calendar_day"] == 180:
                        self.assertEqual((run["end_stage"], run["outcome"]), (4, "slaughter"))
                if policy == NO_SLEEP:
                    for run in runs:
                        actual = run["calendar_day"], run["days_slept"], run["end_stage"]
                        self.assertEqual(actual, (1, 0, 1))
                else:
                    self.assertTrue(any(r["days_slept"] > 0 for r in runs))

    def test_single_changed_stage_is_detected(self):
        row = next(r for r in self.summary if r["policy"] == NO_SLEEP)
        runs = self.groups[NO_SLEEP, row["breed"]]
        changed = [dict(r) for r in runs]
        changed[0]["end_stage"] = 2
        self.assert_distribution(row, runs)
        with self.assertRaisesRegex(AssertionError, "stage_distribution"):
            self.assert_distribution(row, changed)
