"""Полнота матрицы пород в CLI модели цикла (2.15.2)."""

import json
import subprocess
import sys
import unittest
from itertools import product
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
POLICIES = ("P1_early_stage1", "P4_full_path_stage4")
SEEDS = 3


def run_cli(*args):
    return subprocess.run(
        [
            sys.executable, "tools/cycle_model.py",
            "--policies", ",".join(POLICIES),
            "--seeds", str(SEEDS), "--include-runs", *args,
        ],
        cwd=REPO, capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace",
    )


class CycleBreedMatrixTests(unittest.TestCase):
    def assert_matrix(self, breeds, *args):
        result = run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertCountEqual(report["params"]["breeds"], breeds)
        self.assertCountEqual(
            [(row["policy"], row["breed"], row["runs"]) for row in report["summary"]],
            product(POLICIES, breeds, [SEEDS]),
        )
        self.assertEqual(
            report["timing"]["total_simulated_runs"], len(POLICIES) * len(breeds) * SEEDS
        )
        self.assertCountEqual(
            [(run["policy"], run["breed"], run["seed"]) for run in report["runs"]],
            product(POLICIES, breeds, range(SEEDS)),
        )

    def test_all_breeds_match_content(self):
        path = REPO / "content" / "data" / "breeds.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        self.assert_matrix([item["id"] for item in catalog["items"]], "--all-breeds")

    def test_mixed_aliases_count_each_breed_once(self):
        self.assert_matrix(
            ["breed.large_white", "breed.pot_bellied"],
            "--breeds", "large_white,breed.pot_bellied,breed.large_white,pot_bellied",
        )

    def test_unknown_breed_is_rejected(self):
        result = run_cli("--breeds", "large_white,breed.unknown")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("breed.unknown", result.stderr)
