"""Воспроизводимость диапазонов сидов через CLI модели цикла (2.15.1)."""

import json
import subprocess
import sys
import unittest
from itertools import product
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
POLICIES = ("P4_full_path_stage4", "P7_skill_spam_nosleep")
BREEDS = ("breed.large_white", "breed.pot_bellied")


def run_window(start, stop, policies=POLICIES, breeds=BREEDS):
    result = subprocess.run(
        [
            sys.executable, "tools/cycle_model.py",
            "--base-seed", str(start), "--seeds", str(stop - start),
            "--policies", ",".join(policies), "--breeds", ",".join(breeds),
            "--include-runs", "--format", "json",
        ],
        cwd=REPO, check=True, stdout=subprocess.PIPE, text=True, timeout=30,
        encoding="utf-8", errors="replace",
    )
    return json.loads(result.stdout)["runs"]


class CycleSeedWindowTests(unittest.TestCase):
    def index_runs(self, runs):
        indexed = {(r["policy"], r["breed"], r["seed"]): r for r in runs}
        self.assertEqual(len(indexed), len(runs), "Повтор ключа (policy, breed, seed)")
        return indexed

    def setUp(self):
        self.full = self.index_runs(run_window(37, 48))
        self.assertEqual(len(self.full), 44)
        self.assertEqual(self.full.keys(), set(product(POLICIES, BREEDS, range(37, 48))))

    def assert_same_runs(self, runs):
        actual = self.index_runs(runs)
        self.assertEqual(actual.keys(), self.full.keys())
        for key, expected in self.full.items():
            with self.subTest(key=key):
                self.assertEqual(actual[key], expected)

    def test_split_reproduces_every_run(self):
        self.assert_same_runs(run_window(37, 41) + run_window(41, 48))

    def test_group_order_preserves_every_run(self):
        self.assert_same_runs(run_window(37, 48, POLICIES[::-1], BREEDS[::-1]))

    def test_shifted_second_window_has_gap_and_extra_seed_per_group(self):
        shifted = self.index_runs(run_window(37, 41) + run_window(42, 49))
        self.assertEqual(self.full.keys() - shifted.keys(), set(product(POLICIES, BREEDS, [41])))
        self.assertEqual(shifted.keys() - self.full.keys(), set(product(POLICIES, BREEDS, [48])))
