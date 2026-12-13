"""Тесты числовой модели цикла 180 DAYS (tools/cycle_model.py, задача 2.15)."""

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

import cycle_model  # noqa: E402


class CycleModelUnitTests(unittest.TestCase):
    def test_scoring_matches_zr10_formula(self):
        self.assertEqual(cycle_model.escape_score(1, 1.0), 140.0)
        self.assertEqual(cycle_model.death_score(1, 1.0), 63.0)
        self.assertEqual(cycle_model.escape_score(2, 1.0), 206.25)
        self.assertEqual(cycle_model.death_score(3, 1.0), 97.65)
        self.assertEqual(cycle_model.escape_score(4, 1.0), 630.0)
        self.assertEqual(cycle_model.escape_score(4, 1.2), 756.0)

    def test_loads_breeds_from_content_json(self):
        breeds = cycle_model.load_breeds()
        self.assertIn("breed.landrace", breeds)
        self.assertIn("breed.mangalica", breeds)
        self.assertEqual(breeds["breed.landrace"]["score_mult"], 1.0)
        self.assertEqual(breeds["breed.mangalica"]["score_mult"], 1.2)

    def test_determinism_same_seeds_identical_hash(self):
        rep1 = cycle_model.run_benchmark(seeds_count=40, base_seed=100)
        rep2 = cycle_model.run_benchmark(seeds_count=40, base_seed=100)
        self.assertEqual(rep1["result_hash"], rep2["result_hash"])
        self.assertEqual(rep1["summary"], rep2["summary"])

        rep3 = cycle_model.run_benchmark(seeds_count=40, base_seed=999)
        self.assertNotEqual(rep1["result_hash"], rep3["result_hash"])

    def test_day_bounds_and_behavioral_differentiation(self):
        rep = cycle_model.run_benchmark(seeds_count=120, include_runs=True)
        for run in rep["runs"]:
            self.assertGreaterEqual(run["calendar_day"], 1)
            self.assertLessEqual(run["calendar_day"], cycle_model.MAX_FARM_DAYS)
            self.assertIn(run["end_stage"], cycle_model.STAGES)
            self.assertGreaterEqual(run["final_weight_kg"], 0.5)

        by_key = {(row["policy"], row["breed"]): row for row in rep["summary"]}
        bal = by_key[("P2_balanced_stage2", "breed.landrace")]
        nosleep = by_key[("P7_skill_spam_nosleep", "breed.landrace")]
        glutton = by_key[("P5_glutton", "breed.landrace")]
        ascetic = by_key[("P6_ascetic_stealth", "breed.landrace")]

        self.assertGreater(nosleep["mean_peak_fatigue"], bal["mean_peak_fatigue"] + 30.0)
        self.assertGreater(nosleep["mean_peak_noise"], bal["mean_peak_noise"] + 40.0)
        self.assertGreater(nosleep["mean_alert"], bal["mean_alert"] + 1.0)
        self.assertGreater(glutton["mean_final_weight_kg"], ascetic["mean_final_weight_kg"] * 2.0)

    def test_generations_meta_modes_and_litter_relay(self):
        breeds = cycle_model.load_breeds()
        pol = cycle_model.POLICIES["P2_balanced_stage2"]
        breed = breeds["breed.landrace"]

        g1 = cycle_model.simulate_run(7, pol, breed, generation=1, meta_mode="full")
        g2_off = cycle_model.simulate_run(7, pol, breed, generation=2, meta_mode="off")
        g2_full = cycle_model.simulate_run(7, pol, breed, generation=2, meta_mode="full")
        g10_full = cycle_model.simulate_run(7, pol, breed, generation=10, meta_mode="full")

        self.assertEqual(g1.countermeasures_active, 0)
        self.assertEqual(g2_off.countermeasures_active, 0)
        self.assertEqual(g2_full.countermeasures_active, 1)
        self.assertEqual(g10_full.countermeasures_active, 2)

        single = cycle_model.run_benchmark(
            seeds_count=150, policy_names=["P3_late_stage3"], breed_ids=["breed.landrace"], litter_size=1
        )["summary"][0]
        litter = cycle_model.run_benchmark(
            seeds_count=150, policy_names=["P3_late_stage3"], breed_ids=["breed.landrace"], litter_size=3
        )["summary"][0]
        self.assertGreater(litter["escape_rate"], single["escape_rate"])

    def test_balance_invariants_red_and_green(self):
        rep = cycle_model.run_benchmark(seeds_count=100)
        self.assertTrue(rep["balance_invariants_ok"])
        self.assertEqual(rep["balance_invariant_errors"], [])

        broken = [dict(row) for row in rep["summary"]]
        for row in broken:
            if row["policy"] == "P4_full_path_stage4" and row["breed"] == "breed.landrace":
                row["mean_score"] = 10.0
        errors = cycle_model.check_balance_invariants(broken)
        self.assertTrue(any("P4 mean_score" in err for err in errors))

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            cycle_model.run_benchmark(seeds_count=0)
        with self.assertRaises(ValueError):
            cycle_model.run_benchmark(seeds_count=5, policy_names=["unknown"])
        with self.assertRaises(ValueError):
            cycle_model.run_benchmark(seeds_count=5, breed_ids=["unknown"])


class CycleModelCliTests(unittest.TestCase):
    def test_cli_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "cycle_model.py"), "--help"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--seeds", proc.stdout)

    def test_cli_1000_seeds_json_within_budget(self):
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "report.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(TOOLS / "cycle_model.py"),
                    "--seeds",
                    "1000",
                    "--check-bounds",
                    "--json-out",
                    str(out_path),
                    "--format",
                    "summary",
                ],
                cwd=REPO,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertTrue(out_path.is_file())
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(report["params"]["seeds"], 1000)
            self.assertTrue(report["timing"]["within_budget"])
            self.assertLessEqual(report["timing"]["elapsed_seconds"], 60.0)
            self.assertTrue(report["balance_invariants_ok"])
            self.assertEqual(len(report["result_hash"]), 64)
            self.assertEqual(len(report["summary"]), 14)


if __name__ == "__main__":
    unittest.main()
