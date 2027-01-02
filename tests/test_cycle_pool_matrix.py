"""Integration checks for shared litter exhaustion in the cycle model CLI."""

import json
import subprocess
import sys
import unittest
from collections import Counter
from itertools import product
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
POLICIES = ("P1_early_stage1", "P4_full_path_stage4")
BREEDS = ("breed.landrace", "breed.mangalica")
SEEDS = 8


class CyclePoolMatrixTests(unittest.TestCase):
    def test_shared_pool_exhaustion(self):
        for players, reserve in product((2, 3, 4), (0, 1)):
            with self.subTest(players=players, reserve=reserve):
                proc = subprocess.run(
                    [
                        sys.executable, "-B", "tools/cycle_model.py",
                        "--players", str(players), "--litter-size", str(players + reserve),
                        "--policies", ",".join(POLICIES), "--breeds", ",".join(BREEDS),
                        "--base-seed", "0", "--seeds", str(SEEDS),
                        "--include-runs", "--format", "json",
                    ],
                    cwd=REPO, capture_output=True, text=True, timeout=30,
                    encoding="utf-8", errors="replace",
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                report = json.loads(proc.stdout)
                self.assertEqual(report["params"]["players"], players)
                self.assertEqual(report["params"]["litter_size"], players + reserve)
                self.check_pool(report, reserve)

    def check_pool(self, report, reserve):
        runs = report["runs"]
        self.assertCountEqual(
            [(r["policy"], r["breed"], r["seed"]) for r in runs],
            product(POLICIES, BREEDS, range(SEEDS)),
        )
        losses = [r["siblings_lost"] for r in runs]
        self.assertIn(reserve, losses)
        self.assertIn(reserve + 1, losses)
        self.assertGreater(max(losses), reserve + 1)

        # The first unavailable replacement counts once, even after further losses.
        denied = Counter(
            (r["policy"], r["breed"]) for r in runs if r["siblings_lost"] > reserve
        )
        total = sum(denied.values())
        self.assertEqual(report["pool_exhausted_count"], total)
        self.assertEqual(report["pool_exhaustion_rate"], total / len(runs))

        groups = report["summary"]
        self.assertCountEqual(
            [(g["policy"], g["breed"]) for g in groups], product(POLICIES, BREEDS)
        )
        for group in groups:
            key = (group["policy"], group["breed"])
            self.assertEqual(group["pool_exhausted_count"], denied[key], key)
        self.assertEqual(sum(g["pool_exhausted_count"] for g in groups), total)
