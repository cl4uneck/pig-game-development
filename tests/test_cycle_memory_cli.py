"""Передача повторных контрмер фермы через CLI модели цикла 2.15."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import cycle_model  # noqa: E402


ROUTE = "latch"
POLICY = "P1_early_stage1"
BREED = "breed.large_white"
SEEDS = range(1, 5)


def run_cli(count, *extra):
    return subprocess.run(
        [
            sys.executable, str(TOOLS / "cycle_model.py"),
            "--seeds", str(len(SEEDS)), "--base-seed", str(SEEDS.start),
            "--policies", POLICY, "--breeds", BREED, "--route", ROUTE,
            "--include-runs", *(["--farm-memory", ROUTE] * count), *extra,
        ],
        capture_output=True, encoding="utf-8", timeout=30,
    )


class CycleMemoryCliTests(unittest.TestCase):
    def test_repeated_route_matches_api_by_seed(self):
        for count in range(3):
            with self.subTest(count=count):
                result = run_cli(count)
                self.assertEqual(result.returncode, 0, result.stderr)
                actual = json.loads(result.stdout)
                expected = cycle_model.run_benchmark(
                    seeds_count=len(SEEDS), base_seed=SEEDS.start,
                    policy_names=[POLICY], breed_ids=[BREED], route=ROUTE,
                    farm_memory=(ROUTE,) * count, include_runs=True,
                )
                self.assertEqual(actual["params"]["farm_memory"], [ROUTE] * count)
                self.assertEqual(actual["params"], expected["params"])
                self.assertCountEqual([run["seed"] for run in actual["runs"]], SEEDS)
                by_seed = {run["seed"]: run for run in expected["runs"]}
                for run in actual["runs"]:
                    with self.subTest(seed=run["seed"]):
                        reference = by_seed[run["seed"]]
                        self.assertEqual(run["route"], ROUTE)
                        self.assertEqual(run["countermeasures_active"], count)
                        for field in ("countermeasures_active", "route_seconds", "route_noise"):
                            self.assertEqual(run[field], reference[field], field)

    def test_third_entry_rejected_before_writing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            result = run_cli(3, "--json-out", str(output))
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("не более двух записей памяти фермы", result.stderr)
            self.assertFalse(output.exists())
