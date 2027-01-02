"""Тесты числовой модели цикла 180 DAYS (tools/cycle_model.py, задача 2.15)."""

from __future__ import annotations

import hashlib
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
    def test_solo_full_ids_match_2daa986(self):
        # SHA-256 записей и result_hash получены из 2daa986, seeds 0–9.
        cases = [
            ('breed.large_white', 'latch', 'A', 'neutral', '6482fc4095cbd3903eda54fd6751e15e173dd8790e3cc6f3d1ade7625fdb364b', 'ea37520b8dc4a873e000dc1b0cb37a33be2540f7c1da1e5839098a70d9b04fa2'),
            ('breed.pot_bellied', 'small_gap', 'A', 'neutral', 'f5c2478b908c08d6b6608e1ee6f043a2aff2ff5ae3671d895b5baa17851c5636', 'd5612f8a9bfae249b902802afcc89947787bde8654ef2c333df4c614a1b063d8'),
            ('breed.large_white', 'latch', None, 'T1', 'fc644683e5a53d463f0bd6b63adc356b68bac5a59d197053c71caac1d0d88c60', 'ea37520b8dc4a873e000dc1b0cb37a33be2540f7c1da1e5839098a70d9b04fa2'),
            ('breed.pot_bellied', 'small_gap', None, 'T1', '0f9b7a485ad1d67e163ea9160bafab929295ee62a70493b587582a42f42213c2', 'd5612f8a9bfae249b902802afcc89947787bde8654ef2c333df4c614a1b063d8'),
            ('breed.pot_bellied', 'detour', None, 'T1', '6d348c952f942566449984d34be72d8214ec961b11e397b273742ed3a2852434', 'f54789562616c81079d0b19ded6097de3a42c186a4f3bf27d9c6c2afc549d1b7'),
        ]
        for breed, route, ability, trait, records_hash, result_hash in cases:
            with self.subTest(breed=breed, route=route, ability=ability):
                report = cycle_model.run_benchmark(seeds_count=10, breed_ids=[breed], generation=3,
                    litter_size=8, route=route, ability=ability, sire_trait=trait, include_runs=True)
                records = json.dumps(report['runs'], sort_keys=True, separators=(',', ':')).encode()
                self.assertEqual(hashlib.sha256(records).hexdigest(), records_hash)
                self.assertEqual(report['result_hash'], result_hash)

    def test_solo_hash_and_m3_aliases(self):
        ids = ["breed.large_white", "breed.pot_bellied"]
        opts = dict(seeds_count=10, litter_size=8, include_runs=True)
        solo = cycle_model.run_benchmark(breed_ids=ids, **opts)
        aliases = cycle_model.run_benchmark(players=1, breed_ids=["large_white", "pot_bellied", *ids], **opts)
        self.assertEqual(aliases["runs"], solo["runs"])
        self.assertEqual(aliases["params"]["breeds"], ids)
        self.assertEqual(aliases["result_hash"], "e5d718707405b0891f34ca5b182e124318ac3e8a3ba170b70c39ca00f3233bd6")
        self.assertEqual(set(cycle_model.load_breeds()), {"breed.landrace", "breed.mangalica", *ids})

    def test_party_size_bounds(self):
        for players, size in [(0, 8), (5, 8), (3, 2)]:
            with self.assertRaises(ValueError):
                cycle_model.run_benchmark(players=players, litter_size=size, seeds_count=1)

    def test_one_replacement_for_two_deaths_then_last_player_continues(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        policy = cycle_model.POLICIES["P4_full_path_stage4"]
        cfg = dict(cycle_model.DEFAULT_CONFIG, base_death_prob=[100] * 4)
        run = cycle_model.simulate_run(0, policy, breed, players=2, litter_size=3, cfg=cfg)
        self.assertEqual((run.outcome, run.siblings_lost, run.playable_days), ("death", 3, 2))
        self.assertEqual(cycle_model.simulate_run(0, policy, breed, players=2,
                                                 litter_size=2, cfg=cfg).playable_days, 1)

    def test_shared_alert_changes_second_players_risk(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        policy = cycle_model.POLICIES["P7_skill_spam_nosleep"]

        def party(penalty):
            cfg = dict(cycle_model.DEFAULT_CONFIG, noise_alert_threshold=0,
                       alert_death_penalty=penalty, base_death_prob=[0] * 4)
            return cycle_model.simulate_run(1, policy, breed, players=2, litter_size=2, cfg=cfg)

        self.assertEqual(party(0).siblings_lost, 0)
        self.assertEqual(party(0).final_alert, 2)
        # Броски 0.681 и 0.496: при локальной тревоге 1 оба пережили бы день.
        self.assertEqual(party(1).siblings_lost, 1)
        self.assertEqual(party(1).outcome, "observation_end")
        self.assertEqual(party(3).outcome, "death")

    def test_coop_report_counts_first_denial_even_when_a_player_survives(self):
        opts = dict(players=3, litter_size=4, seeds_count=30, include_runs=True)
        report = cycle_model.run_benchmark(**opts)
        self.assertEqual(report["result_hash"], cycle_model.run_benchmark(**opts)["result_hash"])
        runs = report["runs"]
        denied = [r for r in runs if r["siblings_lost"] > 1]
        self.assertTrue(any(r["outcome"] == "escape" for r in denied))
        self.assertTrue(any(r["siblings_lost"] == 1 for r in runs))
        self.assertTrue(all(r["siblings_lost"] == 4 for r in runs if r["outcome"] == "death"))
        self.assertEqual(report["pool_exhaustion_rate"], len(denied) / len(runs))
        self.assertEqual(sum(r["pool_exhausted_count"] for r in report["summary"]), len(denied))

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
        run = cycle_model.simulate_run(0, early, breed)
        self.assertEqual((run.outcome, run.death_cause, run.escape_attempts), ("death", "escape_failed", 1))
        self.assertEqual((run.calendar_day, run.playable_days, run.days_slept), (14, 2, 1))
        # One complete day, then feeding, inspection and the route in freedom.
        self.assertEqual(run.real_minutes, (510 + 90 + 90 + 114) / 60)
        self.assertEqual(run.final_fatigue, 18.79)

        retry = cycle_model.simulate_run(5, early, breed)
        self.assertEqual((retry.outcome, retry.escape_attempts, retry.end_stage), ("escape", 2, 2))
        self.assertEqual((retry.playable_days, retry.days_slept), (4, 3))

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
        full = cycle_model.simulate_run(1, pol, breed, **opts)
        reduced = cycle_model.simulate_run(1, pol, breed, meta_mode="reduced", **opts)
        off = cycle_model.simulate_run(1, pol, breed, meta_mode="off", **opts)
        self.assertEqual((full.ability, full.ability_cooldown_s, full.ability_uses), ("lever", 30.0, 2))
        self.assertEqual((reduced.ability_cooldown_s, reduced.ability_uses), (60.0, 1))
        self.assertEqual((off.traits, off.ability_uses, off.route_seconds), ((), 0, 114.0))
        self.assertEqual((full.route_seconds, full.route_noise), (106.0, 62.5))
        g10 = cycle_model.simulate_run(1, pol, breed, **dict(opts, generation=10))
        self.assertEqual(asdict(g10), dict(asdict(full), generation=10))

        for mode in ("full", "reduced", "off"):
            clean = cycle_model.simulate_run(1, pol, breed, meta_mode=mode, **opts)
            remembered = cycle_model.simulate_run(1, pol, breed, meta_mode=mode, farm_memory=("latch", "latch"), **opts)
            self.assertEqual(remembered.countermeasures_active, 2)
            self.assertEqual(remembered.route_seconds - clean.route_seconds, 24.0)
        hardy = cycle_model.simulate_run(1, pol, breed, meta_mode="reduced", **dict(opts, sire_trait="T3"))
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
            cycle_model.simulate_run(1, pol, breed, generation=3, route="small_gap")
        detour = cycle_model.simulate_run(1, pol, breed, generation=3, route="detour", farm_memory=("latch",))
        self.assertEqual(detour.ability_uses, 0)
        self.assertEqual(detour.route_seconds, 126.0)

    def test_slaughter_precedes_escape_and_final_capture_ends_litter(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        pol = cycle_model.POLICIES["P4_full_path_stage4"]
        cfg = dict(cycle_model.DEFAULT_CONFIG, base_death_prob=[0.0] * 4)
        tactical = {"generation": 3, "litter_size": 3, "ability": "feign_sleep"}
        early = cycle_model.POLICIES["P1_early_stage1"]
        weight = cycle_model.simulate_run(0, early, breed, **tactical, cfg=dict(cfg, slaughter_weight_kg=5.0))
        self.assertEqual((weight.outcome, weight.death_cause, weight.escape_attempts), ("slaughter", "weight_limit", 0))
        self.assertEqual((weight.route_seconds, weight.route_noise, weight.ability_uses), (0.0, 0.0, 0))
        self.assertGreaterEqual(weight.final_weight_kg, 5.0)
        self.assertEqual((weight.playable_days, weight.days_slept, weight.real_minutes), (2, 1, 10.0))

        calendar = cycle_model.simulate_run(0, pol, breed, litter_size=3, cfg=dict(cfg, max_days=120))
        self.assertEqual((calendar.outcome, calendar.death_cause, calendar.escape_attempts), ("slaughter", "day_180_limit", 0))
        self.assertEqual(calendar.calendar_day, 120)
        for seed in (2, 18):
            with self.subTest(seed=seed):
                calendar = cycle_model.simulate_run(seed, pol, breed, **tactical)
                self.assertEqual((calendar.outcome, calendar.death_cause), ("slaughter", "day_180_limit"))
                self.assertEqual((calendar.end_stage, calendar.calendar_day, calendar.playable_days), (4, 180, 9))
                self.assertEqual((calendar.escape_attempts, calendar.ability_uses), (0, 0))
                self.assertEqual((calendar.route_seconds, calendar.route_noise), (0.0, 0.0))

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

    def test_tactical_abilities_avoid_patrols_at_a_cost(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        pol = cycle_model.POLICIES["P1_early_stage1"]
        baseline = cycle_model.simulate_run(6, pol, breed, generation=3, ability=None)
        self.assertEqual((baseline.outcome, baseline.final_alert), ("death", 1))
        for ability, pause, noise_per_use in (("bait_call", 2.0, 40.0), ("feign_sleep", 8.0, 0.0)):
            with self.subTest(ability=ability):
                run = cycle_model.simulate_run(6, pol, breed, generation=3, ability=ability)
                self.assertEqual((run.outcome, run.escape_attempts, run.final_alert), ("escape", 1, 0))
                self.assertGreater(run.ability_uses, 0)
                self.assertEqual(run.route_seconds, baseline.route_seconds + pause * run.ability_uses)
                self.assertEqual(run.route_noise, baseline.route_noise + noise_per_use * run.ability_uses)
                self.assertGreater(run.final_fatigue, baseline.final_fatigue)
                self.assertAlmostEqual(run.final_weight_kg, baseline.final_weight_kg - 0.5 * run.ability_uses)

                cfg = dict(cycle_model.DEFAULT_CONFIG, phases_seconds=dict(
                    cycle_model.DEFAULT_CONFIG["phases_seconds"], freedom=114.0,
                ))
                short_window = cycle_model.simulate_run(6, pol, breed, generation=3, ability=ability, cfg=cfg)
                self.assertEqual((short_window.escape_attempts, short_window.ability_uses), (1, 0))
                self.assertEqual(short_window.route_seconds, baseline.route_seconds)
                self.assertEqual(short_window.route_noise, baseline.route_noise)

    def test_tactical_abilities_do_not_break_direct_detection(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        pol = cycle_model.POLICIES["P4_full_path_stage4"]
        opts = {"litter_size": 3, "generation": 3}
        baseline = cycle_model.simulate_run(705, pol, breed, ability=None, **opts)
        self.assertEqual(baseline.outcome, "escape")
        for ability in ("bait_call", "feign_sleep"):
            with self.subTest(ability=ability):
                run = cycle_model.simulate_run(705, pol, breed, ability=ability, **opts)
                self.assertGreater(run.ability_uses, 0)
                self.assertEqual((run.outcome, run.death_cause), ("death", "escape_failed"))
                self.assertEqual(run.final_alert, baseline.final_alert)

        baseline = cycle_model.simulate_run(256, pol, breed, ability=None, **opts)
        feign = cycle_model.simulate_run(256, pol, breed, ability="feign_sleep", **opts)
        self.assertEqual((baseline.outcome, feign.outcome), ("escape", "escape"))
        self.assertLess(feign.final_alert, baseline.final_alert)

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


class Q1ScoringTests(unittest.TestCase):
    """Q1-граница модели 2.15: design/m4-economy-progression-invariants.md §13.7 и §14."""

    def test_generation_mult_centi_table_from_14(self):
        table = [cycle_model.generation_mult_centi(s) for s in range(5)]
        self.assertEqual(table, [100, 102, 104, 106, 110])
        # Рекорд вне таблицы отклоняем, не экстраполируем (§14, пределы R12).
        for bad in (-1, 5, 10):
            with self.assertRaises(ValueError):
                cycle_model.generation_mult_centi(bad)

    def test_trait_mult_centi_table_from_133_and_134(self):
        f = cycle_model.trait_mult_centi
        # Нет действующих пакетов или off — нейтральный 100.
        self.assertEqual(f((), "full"), 100)
        self.assertEqual(f(("neutral",), "full"), 100)
        self.assertEqual(f(("T1", "T3"), "off"), 100)
        # Один пакет: T3 -> 105, T1 или T2 -> 110.
        self.assertEqual(f(("T3",), "reduced"), 105)
        self.assertEqual(f(("T1",), "full"), 110)
        self.assertEqual(f(("T2",), "full"), 110)
        # Сумма разных групп и предел 120.
        self.assertEqual(f(("T1", "T3"), "full"), 115)
        self.assertEqual(f(("T2", "T3"), "full"), 115)
        self.assertEqual(f(("T1", "T2", "T3"), "full"), 120)
        # Повтор одного ID считается один раз.
        self.assertEqual(f(("T1", "T1"), "full"), 110)
        # Неизвестный пакет — ошибка данных, не молчаливый ноль.
        with self.assertRaises(ValueError):
            f(("T9",), "full")

    def test_q1_score_reproduces_137_boundary_examples(self):
        # Побег со стадий 1–4 при 100/100/100: 140; 206; 295; 630.
        self.assertEqual(
            [cycle_model.q1_score(s, "escape", 100, 100, 100) for s in (1, 2, 3, 4)],
            [140, 206, 295, 630],
        )
        # Смерть, стадия 3, мангалица, рекорд 1, T3: 125, не 126.
        death = cycle_model.q1_score(3, "death", 120, 102, 105)
        self.assertEqual(death, 125)
        self.assertNotEqual(death, 126)
        # Бойня, стадия 3, рекорд 3, off: 104.
        self.assertEqual(cycle_model.q1_score(3, "slaughter", 100, 106, 100), 104)

    def test_q1_score_reproduces_14_transition_examples(self):
        # Мангалица T1+T3 в full без прошлого побега: 869; следующий помёт с рекордом 4: 956.
        self.assertEqual(cycle_model.q1_score(4, "escape", 120, 100, 115), 869)
        self.assertEqual(cycle_model.q1_score(4, "escape", 120, 110, 115), 956)

    def test_q1_mode_derives_multipliers_in_simulate_run(self):
        breed = cycle_model.load_breeds()["breed.landrace"]
        # Гарантированный побег на стадии 1: 140 × gen × trait.
        cfg = dict(cycle_model.DEFAULT_CONFIG, escape_success_prob=[1.0] * 4)
        pol = cycle_model.POLICIES["P1_early_stage1"]

        # reduced + T3 (G3): trait 105; рекорд 3: gen 106 -> 140 × 1,06 × 1,05 = 155,82 -> 156.
        run = cycle_model.simulate_run(0, pol, breed, generation=3, meta_mode="reduced", sire_trait="T3",
                                       q1_mode=True, best_escape_stage=3, cfg=cfg)
        self.assertEqual(run.outcome, "escape")
        self.assertEqual(run.traits, ("T3",))
        self.assertEqual(run.score, 156.0)

        # off подавляет черты, но не учёт достижений: 140 × 1,06 = 148,4 -> 148.
        off = cycle_model.simulate_run(0, pol, breed, meta_mode="off", sire_trait="T3",
                                       q1_mode=True, best_escape_stage=3, cfg=cfg)
        self.assertEqual((off.outcome, off.traits, off.score), ("escape", (), 148.0))

        # Без рекорда и без черт — базовые 140.
        plain = cycle_model.simulate_run(0, pol, breed, q1_mode=True, cfg=cfg)
        self.assertEqual(plain.score, 140.0)

        # Некорректный рекорд отклоняем до расчёта.
        with self.assertRaises(ValueError):
            cycle_model.simulate_run(0, pol, breed, q1_mode=True, best_escape_stage=5)

    def test_default_m3_mode_keeps_fixed_multipliers_and_hashes(self):
        # Без q1_mode множители остаются фиксированными 1.0 из конфига.
        breed = cycle_model.load_breeds()["breed.landrace"]
        cfg = dict(cycle_model.DEFAULT_CONFIG, escape_success_prob=[1.0] * 4)
        pol = cycle_model.POLICIES["P1_early_stage1"]
        run = cycle_model.simulate_run(0, pol, breed, meta_mode="reduced", sire_trait="T3",
                                       best_escape_stage=3, cfg=cfg)
        self.assertEqual(run.score, 140.0)
        # Без q1_mode рекорд игнорируется: M3 сохраняет фиксированные 1.0 из
        # конфига и прежний result_hash (пиннед-хэши M3 проверяют тесты выше).
        opts = dict(seeds_count=10, policy_names=["P1_early_stage1"], breed_ids=["breed.landrace"])
        self.assertEqual(
            cycle_model.run_benchmark(**opts)["result_hash"],
            cycle_model.run_benchmark(best_escape_stage=4, **opts)["result_hash"],
        )


class CycleModelCliTests(unittest.TestCase):
    def test_cli_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "cycle_model.py"), "--help"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--seeds", proc.stdout)

    def test_cli_rejects_gate_for_small_breed(self):
        proc = subprocess.run(
            [
                sys.executable, "-B", str(TOOLS / "cycle_model.py"), "--seeds", "1",
                "--base-seed", "0", "--policies", "P1_early_stage1", "--breeds", "pot_bellied",
                "--generation", "3", "--meta-mode", "off", "--route", "gate",
            ],
            cwd=REPO,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"gate", proc.stderr)
        self.assertIn(b"small", proc.stderr)
        self.assertEqual(proc.stdout, b"")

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
                encoding="utf-8", errors="replace",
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
