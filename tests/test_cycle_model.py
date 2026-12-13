"""Тесты числовой модели цикла 180 DAYS (tools/cycle_model.py, задача 2.15)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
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

        self.assertGreater(nosleep["mean_peak_fatigue"], bal["mean_peak_fatigue"])
        self.assertEqual(nosleep["mean_days_slept"], 0.0)
        self.assertGreater(nosleep["observation_end_rate"], 0.9)
        self.assertGreater(glutton["mean_final_weight_kg"], ascetic["mean_final_weight_kg"] * 2.0)

    def test_elapsed_phases_and_calendar_require_sleep(self):
        cfg = dict(cycle_model.DEFAULT_CONFIG, base_death_prob=[0.0] * 4)
        breed = cycle_model.load_breeds()["breed.landrace"]
        early = cycle_model.POLICIES["P1_early_stage1"]
        run = cycle_model.simulate_run(0, early, breed, cfg=cfg)
        self.assertGreaterEqual(run.real_minutes, 17.0)
        self.assertGreaterEqual(run.days_slept, 2)

        no_sleep = cycle_model.POLICIES["P7_skill_spam_nosleep"]
        run = cycle_model.simulate_run(7, no_sleep, breed, cfg=cfg)
        self.assertEqual(run.outcome, "observation_end")
        self.assertEqual(run.score, 0.0)
        self.assertEqual((run.end_stage, run.calendar_day, run.playable_days, run.days_slept), (1, 1, 1, 0))
        self.assertEqual(run.real_minutes, 15.0)
        self.assertEqual(run.final_fatigue, 61.46)

    def test_generation_and_meta_leave_common_events_paired(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        pol = cycle_model.POLICIES["P7_skill_spam_nosleep"]
        opts = {"farm_memory": ("common", "latch")}
        baseline = asdict(cycle_model.simulate_run(7, pol, breed, **opts))
        self.assertEqual(baseline["countermeasures_active"], 2)
        self.assertGreater(baseline["ordinary_skills_used"], 0)
        for generation in (1, 3, 10):
            for mode in ("off", "reduced", "full"):
                with self.subTest(generation=generation, mode=mode):
                    run = cycle_model.simulate_run(7, pol, breed, generation=generation, meta_mode=mode, **opts)
                    self.assertEqual(asdict(run), dict(baseline, generation=generation, meta_mode=mode))

    def test_route_memory_and_inherited_cooldown(self):
        breed = cycle_model.load_breeds()["large_white"]
        pol = replace(cycle_model.POLICIES["P1_early_stage1"], skills_per_day=0)
        opts = {"generation": 3, "route": "latch", "sire_trait": "T1"}
        full = cycle_model.simulate_run(0, pol, breed, **opts)
        reduced = cycle_model.simulate_run(0, pol, breed, meta_mode="reduced", **opts)
        off = cycle_model.simulate_run(0, pol, breed, meta_mode="off", **opts)
        self.assertEqual((full.ability, full.ability_cooldown_s, full.ability_uses), ("lever", 30.0, 2))
        self.assertEqual((reduced.ability_cooldown_s, reduced.ability_uses), (60.0, 1))
        self.assertEqual((off.traits, off.ability_uses, off.route_seconds), ((), 0, 114.0))
        self.assertEqual((full.route_seconds, full.route_noise), (106.0, 62.5))
        g10 = cycle_model.simulate_run(0, pol, breed, **dict(opts, generation=10))
        self.assertEqual(asdict(g10), dict(asdict(full), generation=10))

        for mode in ("full", "reduced", "off"):
            clean = cycle_model.simulate_run(0, pol, breed, meta_mode=mode, **opts)
            remembered = cycle_model.simulate_run(0, pol, breed, meta_mode=mode, farm_memory=("latch", "latch"), **opts)
            self.assertEqual(remembered.countermeasures_active, 2)
            self.assertEqual(remembered.route_seconds - clean.route_seconds, 24.0)
        hardy = cycle_model.simulate_run(0, pol, breed, meta_mode="reduced", **dict(opts, sire_trait="T3"))
        self.assertEqual(hardy.ability_cooldown_s, 75.0)
        paired = [
            (
                cycle_model.simulate_run(seed, pol, breed, ancestor_trait="T2", **opts),
                cycle_model.simulate_run(seed, pol, breed, ancestor_trait="T2", meta_mode="reduced", **opts),
            )
            for seed in range(20)
        ]
        self.assertIn(("T2",), [run.traits for run, _ in paired])
        self.assertIn(("T1",), [run.traits for run, _ in paired])
        self.assertTrue(all(run.traits == ("T1",) for _, run in paired))
        with self.assertRaises(ValueError):
            cycle_model.simulate_run(0, pol, breed, generation=3, route="small_gap")
        detour = cycle_model.simulate_run(0, pol, breed, generation=3, route="detour", farm_memory=("latch",))
        self.assertEqual(detour.ability_uses, 0)
        self.assertEqual(detour.route_seconds, 126.0)

    def test_slaughter_precedes_escape_and_final_capture_ends_litter(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        pol = cycle_model.POLICIES["P4_full_path_stage4"]
        cfg = dict(cycle_model.DEFAULT_CONFIG, base_death_prob=[0.0] * 4)
        weight = cycle_model.simulate_run(0, pol, breed, litter_size=3, cfg=dict(cfg, slaughter_weight_kg=15.0))
        self.assertEqual((weight.outcome, weight.death_cause, weight.escape_attempts), ("slaughter", "weight_limit", 0))
        self.assertGreaterEqual(weight.final_weight_kg, 15.0)

        calendar = cycle_model.simulate_run(0, pol, breed, litter_size=3, cfg=dict(cfg, max_days=120))
        self.assertEqual((calendar.outcome, calendar.death_cause, calendar.escape_attempts), ("slaughter", "day_180_limit", 0))
        self.assertEqual(calendar.calendar_day, 120)

        # Find a terminal attempt in the fixed seed range that fails with living siblings.
        attempts = [
            cycle_model.simulate_run(
                seed, pol, breed, litter_size=3, cfg=dict(cfg, escape_success_prob=[0.0] * 4)
            )
            for seed in range(20)
        ]
        captures = [run for run in attempts if run.outcome == "death" and run.end_stage == 4]
        self.assertTrue(captures)
        for run in captures:
            self.assertEqual((run.death_cause, run.escape_attempts), ("escape_failed", 1))
            self.assertLess(run.siblings_lost, 3)
            self.assertLess(run.calendar_day, cycle_model.MAX_FARM_DAYS)

    def test_litter_relay_improves_survival(self):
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
