"""Unit-тесты планировщика корпуса M4 и расчётчика метрик/тревог баланса (tools/balance_corpus.py)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import balance_corpus  # noqa: E402


def _make_stratified_records(
    win_rates_by_breed: dict[str, dict[tuple[int, str], tuple[int, int]]],
    *,
    route_cycle: tuple[str | None, ...] = ("common", "detour", "latch"),
    escape_time_base: float = 120.0,
) -> list[dict]:
    """Синтетические записи прогонов для заданных (победы, всего) по стратам (P, composition)."""
    records: list[dict] = []
    seed = 0
    for breed_id in sorted(win_rates_by_breed):
        for (players, comp), (wins, total) in sorted(win_rates_by_breed[breed_id].items()):
            for idx in range(total):
                is_win = idx < wins
                route = route_cycle[idx % len(route_cycle)]
                records.append(
                    {
                        "runSeed": seed,
                        "breedId": breed_id,
                        "players": players,
                        "composition": comp,
                        "outcome": "escape" if is_win else "litter_exhausted",
                        "firstRouteId": route,
                        "availableRoutes": ["common", "detour", "latch"],
                        "attemptedRoutes": [route] if route is not None else [],
                        "winningRouteId": route if (is_win and route is not None) else None,
                        "escapeTimeSeconds": escape_time_base + (idx % 20) if is_win else None,
                        "escapeDay": 2 if is_win else None,
                        "score": 140.0 if is_win else 63.0,
                        "validRouteCount": 2,
                    }
                )
                seed += 1
    return records


def _uniform_breed_grid(
    rates_by_p_and_comp: dict[tuple[int, str], tuple[int, int]],
) -> dict[tuple[int, str], tuple[int, int]]:
    return dict(rates_by_p_and_comp)


class BalanceCorpusPlannerTests(unittest.TestCase):
    def test_no_builtin_hash_in_source(self):
        src = (TOOLS / "balance_corpus.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "hash", "Python hash() запрещён в планировщике")

    def test_plan_manifest_5000_seeds_three_breeds_exact_quotas(self):
        breeds = ["breed.pot_bellied", "breed.large_white", "breed.mangalica"]
        manifest = balance_corpus.plan_manifest(breeds=breeds)

        self.assertEqual(manifest["schemaVersion"], 1)
        self.assertEqual(manifest["plannerSeed"], 1166)
        self.assertEqual(manifest["permutationAlgorithm"], "fisher_yates_splitmix64_v1")
        self.assertEqual(manifest["plannedAttempts"], 5000)
        self.assertEqual(manifest["uniqueSeedsPlanned"], 5000)
        self.assertEqual(manifest["breeds"], sorted(breeds))
        self.assertEqual(
            manifest["profile"],
            {"stage": 1, "generation": 3, "metaProgression": "full", "countermeasures": 2},
        )

        assignments = manifest["assignments"]
        self.assertEqual(len(assignments), 5000)

        seeds = [row["runSeed"] for row in assignments]
        self.assertEqual(len(set(seeds)), 5000)
        self.assertEqual(set(seeds), set(range(5000)))
        for row in assignments:
            self.assertEqual(row["runSeedString"], str(row["runSeed"]))
            self.assertEqual(row["botPolicy"], "exploring")

        cells = manifest["cells"]
        self.assertEqual(len(cells), 12)
        counts = [cell["assigned"] for cell in cells]
        self.assertEqual(counts, [417] * 8 + [416] * 4)
        self.assertEqual(sum(counts), 5000)

        expected_order = [(b, p) for b in sorted(breeds) for p in (1, 2, 3, 4)]
        actual_order = [(cell["breedId"], cell["players"]) for cell in cells]
        self.assertEqual(actual_order, expected_order)

        for cell in cells:
            n = cell["assigned"]
            expected_same = (n + 1) // 2
            expected_split = n // 2
            self.assertEqual(cell["compositions"]["same_roles"], expected_same)
            self.assertEqual(cell["compositions"]["split_roles"], expected_split)

        for row in assignments:
            self.assertEqual(len(row["controllerRoles"]), row["players"])
            if row["players"] == 1:
                self.assertEqual(row["controllerRoles"], ["primary"])
            elif row["composition"] == "same_roles":
                self.assertEqual(len(set(row["controllerRoles"])), 1)
            else:
                self.assertEqual(len(set(row["controllerRoles"])), row["players"])

    def test_plan_manifest_six_breeds_exact_quotas(self):
        breeds = [f"breed.b{i}" for i in range(6)]
        manifest = balance_corpus.plan_manifest(breeds=breeds)
        cells = manifest["cells"]
        self.assertEqual(len(cells), 24)
        self.assertEqual([c["assigned"] for c in cells], [209] * 8 + [208] * 16)
        self.assertEqual(sum(c["assigned"] for c in cells), 5000)

    def test_determinism_independent_of_pythonhashseed(self):
        m1 = balance_corpus.plan_manifest(breeds=["breed.a", "breed.b", "breed.c"])
        m2 = balance_corpus.plan_manifest(breeds=["breed.c", "breed.a", "breed.b"])
        self.assertEqual(m1["assignmentsHash"], m2["assignmentsHash"])
        self.assertEqual(m1["manifestHash"], m2["manifestHash"])
        self.assertEqual(m1["assignments"], m2["assignments"])

        m_other = balance_corpus.plan_manifest(breeds=["breed.a", "breed.b", "breed.c"], planner_seed=1167)
        self.assertNotEqual(m1["assignmentsHash"], m_other["assignmentsHash"])

        cmd = [
            sys.executable,
            "-B",
            str(TOOLS / "balance_corpus.py"),
            "--plan-manifest",
            "--breeds",
            "breed.a,breed.b,breed.c",
            "--include-assignments",
        ]
        env1 = {**os.environ, "PYTHONHASHSEED": "1"}
        env2 = {**os.environ, "PYTHONHASHSEED": "987654"}
        out1 = json.loads(subprocess.check_output(cmd, env=env1, text=True))
        out2 = json.loads(subprocess.check_output(cmd, env=env2, text=True))
        self.assertEqual(out1["assignmentsHash"], out2["assignmentsHash"])
        self.assertEqual(out1["manifestHash"], out2["manifestHash"])
        self.assertEqual(out1["assignments"], out2["assignments"])

    def test_cyclic_trait_and_ability_distribution_in_halves(self):
        manifest = balance_corpus.plan_manifest(breeds=["breed.a", "breed.b", "breed.c"])
        solo_same = sorted(
            (r for r in manifest["assignments"]
             if r["breedId"] == "breed.a" and r["players"] == 1 and r["composition"] == "same_roles"),
            key=lambda r: r["halfIndex"],
        )
        solo_split = sorted(
            (r for r in manifest["assignments"]
             if r["breedId"] == "breed.a" and r["players"] == 1 and r["composition"] == "split_roles"),
            key=lambda r: r["halfIndex"],
        )
        same_loadouts = [(r["traitSet"], r["ability"]) for r in solo_same]
        split_loadouts = [(r["traitSet"], r["ability"]) for r in solo_split]
        self.assertEqual(len(same_loadouts), 209)
        self.assertEqual(len(split_loadouts), 208)
        # В соло обе половины используют одинаковую циклическую раскладку без фиктивного напарника.
        self.assertEqual(same_loadouts[:208], split_loadouts)
        abilities_seen = {a for _, a in same_loadouts}
        traits_seen = {tuple(t) for t, _ in same_loadouts}
        self.assertEqual(abilities_seen, {"A", "B", "C"})
        self.assertEqual(traits_seen, {("neutral",), ("T1",), ("T2",), ("T3",)})


class BalanceCorpusMetricsTests(unittest.TestCase):
    def test_wilson_interval_95(self):
        self.assertIsNone(balance_corpus.wilson_interval_95(0, 0))
        with self.assertRaises(ValueError):
            balance_corpus.wilson_interval_95(5, 4)

        w0 = balance_corpus.wilson_interval_95(0, 100)
        self.assertEqual(w0["low"], 0.0)
        self.assertGreater(w0["high"], 0.03)
        self.assertLess(w0["high"], 0.04)

        w100 = balance_corpus.wilson_interval_95(100, 100)
        self.assertEqual(w100["high"], 1.0)
        self.assertGreater(w100["low"], 0.96)

        w50 = balance_corpus.wilson_interval_95(50, 100)
        self.assertAlmostEqual(w50["low"], 0.4038, places=3)
        self.assertAlmostEqual(w50["high"], 0.5962, places=3)

    def test_nearest_rank_p90(self):
        self.assertIsNone(balance_corpus.nearest_rank_p90([]))
        self.assertEqual(balance_corpus.nearest_rank_p90([42.0]), 42.0)
        # N=10 -> ceil(0.9*10) = 9 -> 9th element (1-based) = 90
        self.assertEqual(balance_corpus.nearest_rank_p90([10 * i for i in range(1, 11)]), 90)
        # N=11 -> ceil(0.9*11) = ceil(9.9) = 10 -> 10th element (1-based) = 100
        self.assertEqual(balance_corpus.nearest_rank_p90([10 * i for i in range(1, 12)]), 100)
        # N=100 -> rank 90
        self.assertEqual(balance_corpus.nearest_rank_p90(list(range(1, 101))), 90)

    def test_standardized_winrate_equal_weights_differs_from_raw(self):
        # Неравные размеры страт: P=1 (900 попыток, 0% побед), P=2..4 (по 100 попыток, 80% побед).
        # Сырой винрейт = 240 / 1200 = 0.20, стандартизованный = 0.25*(0 + 0.8 + 0.8 + 0.8) = 0.60.
        grid = {
            (1, "same_roles"): (0, 450),
            (1, "split_roles"): (0, 450),
            (2, "same_roles"): (40, 50),
            (2, "split_roles"): (40, 50),
            (3, "same_roles"): (40, 50),
            (3, "split_roles"): (40, 50),
            (4, "same_roles"): (40, 50),
            (4, "split_roles"): (40, 50),
        }
        # Второй состав в P=2: проверим 1/2 веса составов при разных размерах половин
        grid[(2, "same_roles")] = (10, 100)   # 0.10
        grid[(2, "split_roles")] = (90, 100)  # 0.90 -> среднее по P=2 равно 0.50 (а не (10+90)/200=0.50; изменим размеры!)
        grid[(2, "same_roles")] = (0, 100)    # 0.00
        grid[(2, "split_roles")] = (25, 25)   # 1.00 -> среднее по P=2 равно 0.50 (сырой был бы 25/125=0.20)

        records = _make_stratified_records({"breed.alpha": grid})
        report = balance_corpus.analyze_corpus(
            records,
            expected_breeds=["breed.alpha", "breed.unimplemented"],
            expected_routes=["common", "detour", "latch"],
            bootstrap_samples=100,
        )
        by_breed = {row["breedId"]: row for row in report["balance"]["breeds"]}
        alpha = by_breed["breed.alpha"]
        # P1=0.0, P2=0.5, P3=0.8, P4=0.8 -> (0 + 0.5 + 0.8 + 0.8)/4 = 0.525
        self.assertAlmostEqual(alpha["standardizedWinrate"], 0.525, places=6)
        raw_expected = (0 + 25 + 80 + 80) / (900 + 125 + 100 + 100)
        self.assertAlmostEqual(alpha["rawWinrate"], raw_expected, places=6)
        self.assertNotAlmostEqual(alpha["standardizedWinrate"], alpha["rawWinrate"], places=2)

        unimpl = by_breed["breed.unimplemented"]
        self.assertEqual(unimpl["status"], "not_measured")
        self.assertIsNone(unimpl["standardizedWinrate"])
        self.assertIsNone(unimpl["rawWinrate"])

    def test_first_route_share_denominator_includes_all_assigned_and_no_selection(self):
        grid = {
            (p, comp): (50, 100)
            for p in (1, 2, 3, 4)
            for comp in ("same_roles", "split_roles")
        }
        records = _make_stratified_records(
            {"breed.a": grid},
            route_cycle=("common", "common", "detour", None),
        )
        # 800 записей: common=400 (50%), detour=200 (25%), no_selection=200 (25%), latch=0 (0%)
        report = balance_corpus.analyze_corpus(
            records,
            expected_routes=["common", "detour", "latch"],
            bootstrap_samples=0,
        )
        routes = {r["routeId"]: r for r in report["routes"]["global"]}
        self.assertEqual(routes["common"]["chosen"], 400)
        self.assertEqual(routes["common"]["assigned"], 800)
        self.assertAlmostEqual(routes["common"]["chosenShare"], 0.5, places=6)
        self.assertAlmostEqual(routes["detour"]["chosenShare"], 0.25, places=6)
        self.assertAlmostEqual(routes["latch"]["chosenShare"], 0.0, places=6)
        self.assertEqual(report["routes"]["noSelection"]["chosen"], 200)
        self.assertAlmostEqual(report["routes"]["noSelection"]["chosenShare"], 0.25, places=6)
        total_share = sum(r["chosenShare"] for r in report["routes"]["global"]) + report["routes"]["noSelection"]["chosenShare"]
        self.assertAlmostEqual(total_share, 1.0, places=9)

        alert_codes = {a["code"] for a in report["alerts"]}
        self.assertIn("route_share_lt_5pct", alert_codes)

    def test_escape_time_ignores_failures_and_uses_nearest_rank_p90(self):
        records = []
        # 10 побед (10..100 с) и 90 неуспехов
        for i in range(100):
            is_win = i < 10
            records.append(
                {
                    "runSeed": i,
                    "breedId": "breed.a",
                    "players": 1,
                    "composition": "same_roles" if i < 50 else "split_roles",
                    "outcome": "escape" if is_win else "game_limit",
                    "firstRouteId": "common",
                    "escapeTimeSeconds": float((i + 1) * 10) if is_win else None,
                    "escapeDay": 1 if is_win else None,
                    "validRouteCount": 2,
                }
            )
        report = balance_corpus.analyze_corpus(records, bootstrap_samples=0)
        breed_row = report["balance"]["breeds"][0]
        et = breed_row["escapeTimeSeconds"]
        self.assertEqual(et["n"], 10)
        self.assertAlmostEqual(et["mean"], 55.0, places=6)
        self.assertAlmostEqual(et["median"], 55.0, places=6)
        self.assertAlmostEqual(et["p90"], 90.0, places=6)
        self.assertAlmostEqual(breed_row["failureRate"], 0.9, places=6)


class BalanceCorpusAlertsTests(unittest.TestCase):
    def _balanced_cell(self, rate_num: int, total: int = 100) -> dict[tuple[int, str], tuple[int, int]]:
        return {
            (p, comp): (rate_num, total)
            for p in (1, 2, 3, 4)
            for comp in ("same_roles", "split_roles")
        }

    def test_balanced_corpus_triggers_no_alerts(self):
        # 3 породы: 45%, 50%, 55% -> среднее 50%, отклонения +-5 п.п. (<=10), размах 10 п.п. (<=15)
        # В каждой (breed, P) ячейке: 200 сидов (>=100), >=90 побед (>=30), 3 маршрута по ~33% (>=5%)
        records = _make_stratified_records(
            {
                "breed.a": self._balanced_cell(45, 100),
                "breed.b": self._balanced_cell(50, 100),
                "breed.c": self._balanced_cell(55, 100),
            },
            route_cycle=("common", "detour", "latch"),
        )
        report = balance_corpus.analyze_corpus(
            records,
            expected_routes=["common", "detour", "latch"],
            bootstrap_samples=50,
        )
        self.assertEqual(report["alerts"], [])
        self.assertAlmostEqual(report["balance"]["spreadPercentagePoints"], 10.0, places=6)

    def test_deviation_and_spread_boundary_and_triggers(self):
        # Точная граница: 40%, 50%, 60% -> отклонения ровно ±10 п.п., размах ровно 20 п.п. (>15)
        records_edge = _make_stratified_records(
            {
                "breed.a": self._balanced_cell(40, 100),
                "breed.b": self._balanced_cell(50, 100),
                "breed.c": self._balanced_cell(60, 100),
            },
        )
        rep_edge = balance_corpus.analyze_corpus(records_edge, bootstrap_samples=0)
        codes_edge = {a["code"] for a in rep_edge["alerts"]}
        self.assertNotIn("breed_deviation_gt_10pp", codes_edge)
        self.assertIn("breed_spread_gt_15pp", codes_edge)

        # Превышение ±10 п.п.: 35%, 50%, 65% -> отклонение ±15 п.п. (>10)
        records_bad = _make_stratified_records(
            {
                "breed.a": self._balanced_cell(35, 100),
                "breed.b": self._balanced_cell(50, 100),
                "breed.c": self._balanced_cell(65, 100),
            },
        )
        rep_bad = balance_corpus.analyze_corpus(records_bad, bootstrap_samples=0)
        codes_bad = {a["code"] for a in rep_bad["alerts"]}
        self.assertIn("breed_deviation_gt_10pp", codes_bad)
        self.assertIn("breed_spread_gt_15pp", codes_bad)

    def test_unviable_coverage_and_composition_skew_alerts(self):
        # breed.a: 9% (<10%, нежизнеспособна), 50 сидов в ячейке P (<100), <30 побед (<30)
        # breed.b: 50%, при P=2 разброс составов 20 п.п. (>10 п.п.)
        grid_a = {(p, comp): (4, 50) for p in (1, 2, 3, 4) for comp in ("same_roles", "split_roles")}
        grid_b = {(p, comp): (50, 100) for p in (1, 2, 3, 4) for comp in ("same_roles", "split_roles")}
        grid_b[(2, "same_roles")] = (40, 100)
        grid_b[(2, "split_roles")] = (60, 100)
        records = _make_stratified_records({"breed.a": grid_a, "breed.b": grid_b})
        report = balance_corpus.analyze_corpus(records, bootstrap_samples=0)
        codes = {a["code"] for a in report["alerts"]}
        self.assertIn("unviable_breed_lt_10pct", codes)
        self.assertIn("insufficient_seeds_lt_100", codes)
        self.assertIn("insufficient_escapes_lt_30", codes)
        self.assertIn("composition_skew_gt_10pp", codes)

    def test_missing_manifest_reports_restored_as_technical_failure(self):
        manifest = balance_corpus.plan_manifest(breeds=["breed.a", "breed.b", "breed.c"])
        # Подаём только 4990 записей (пропавшие 10 сидов)
        partial_records = []
        for row in manifest["assignments"][:4990]:
            partial_records.append(
                {
                    "runSeed": row["runSeed"],
                    "breedId": row["breedId"],
                    "players": row["players"],
                    "composition": row["composition"],
                    "outcome": "escape",
                    "firstRouteId": "common",
                    "escapeTimeSeconds": 100.0,
                    "validRouteCount": 2,
                }
            )
        report = balance_corpus.analyze_corpus(partial_records, manifest=manifest, bootstrap_samples=0)
        self.assertEqual(report["plannedAttempts"], 5000)
        self.assertEqual(report["reportedAttempts"], 4990)
        self.assertEqual(report["missingAttempts"], 10)
        self.assertEqual(report["totalAttempts"], 5000)
        self.assertEqual(report["technicalFailures"], 10)
        codes = {a["code"] for a in report["alerts"]}
        self.assertIn("correctness_blocker", codes)

    def test_empty_corpus_and_exact_threshold_boundaries(self):
        empty = balance_corpus.analyze_corpus([], expected_breeds=["breed.a"], bootstrap_samples=0)
        self.assertEqual(empty["totalAttempts"], 0)
        self.assertIsNone(empty["balance"]["spreadPercentagePoints"])
        self.assertEqual(empty["balance"]["breeds"][0]["status"], "not_measured")
        self.assertEqual(empty["alerts"], [])

        # Точная граница: 10.0% побед (30/300 в каждой половине), маршрут ровно 5.0% (15/300 -> 5% глобально)
        # Одна порода 10%, вторая 20% -> размах 10 п.п. (<=15), отклонение +-5 п.п. (<=10)
        routes_300 = tuple(["detour"] * 15 + ["common"] * 285)
        recs_a = _make_stratified_records(
            {"breed.a": {(p, c): (30, 300) for p in (1, 2, 3, 4) for c in ("same_roles", "split_roles")}},
            route_cycle=routes_300,
        )
        recs_b = _make_stratified_records(
            {"breed.b": {(p, c): (60, 300) for p in (1, 2, 3, 4) for c in ("same_roles", "split_roles")}},
            route_cycle=routes_300,
        )
        for idx, r in enumerate(recs_a + recs_b):
            r["availableRoutes"] = ["common", "detour"]
        for idx, r in enumerate(recs_b):
            r["runSeed"] = 10000 + idx
        rep_ok = balance_corpus.analyze_corpus(
            recs_a + recs_b, expected_routes=["common", "detour"], bootstrap_samples=0
        )
        self.assertEqual(rep_ok["alerts"], [])

        # Ниже границы: 29/300 = 9.67% (<10%, <30 побед) и маршрут 14/300 = 4.67% (<5%)
        routes_bad = tuple(["detour"] * 14 + ["common"] * 286)
        recs_a_bad = _make_stratified_records(
            {"breed.a": {(p, c): (29, 300) for p in (1, 2, 3, 4) for c in ("same_roles", "split_roles")}},
            route_cycle=routes_bad,
        )
        rep_bad = balance_corpus.analyze_corpus(
            recs_a_bad, expected_routes=["common", "detour"], bootstrap_samples=0
        )
        bad_codes = {a["code"] for a in rep_bad["alerts"]}
        self.assertIn("unviable_breed_lt_10pct", bad_codes)
        self.assertIn("insufficient_escapes_lt_30", bad_codes)
        self.assertIn("route_share_lt_5pct", bad_codes)


class BalanceCorpusCLITests(unittest.TestCase):
    def test_cli_help_and_plan_manifest_and_analyze(self):
        help_res = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "balance_corpus.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(help_res.returncode, 0)
        self.assertIn("--plan-manifest", help_res.stdout)

        plan_res = subprocess.run(
            [
                sys.executable,
                "-B",
                str(TOOLS / "balance_corpus.py"),
                "--plan-manifest",
                "--breeds",
                "breed.large_white,breed.mangalica,breed.pot_bellied",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(plan_res.returncode, 0, plan_res.stderr)
        parsed = json.loads(plan_res.stdout)
        self.assertEqual(parsed["plannerSeed"], 1166)
        self.assertEqual(parsed["uniqueSeedsPlanned"], 5000)
        self.assertEqual([c["assigned"] for c in parsed["cells"]], [417] * 8 + [416] * 4)

        summary_res = subprocess.run(
            [
                sys.executable,
                "-B",
                str(TOOLS / "balance_corpus.py"),
                "--plan-manifest",
                "--format",
                "summary",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(summary_res.returncode, 0, summary_res.stderr)
        self.assertIn("1166", summary_res.stdout)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            runs_path = tmp / "runs.json"
            records = _make_stratified_records(
                {
                    "breed.a": {(p, c): (50, 100) for p in (1, 2, 3, 4) for c in ("same_roles", "split_roles")},
                    "breed.b": {(p, c): (50, 100) for p in (1, 2, 3, 4) for c in ("same_roles", "split_roles")},
                }
            )
            runs_path.write_text(json.dumps(records), encoding="utf-8")
            an_res = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(TOOLS / "balance_corpus.py"),
                    "--analyze",
                    str(runs_path),
                    "--bootstrap-samples",
                    "20",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                encoding="utf-8", errors="replace",
            )
            self.assertEqual(an_res.returncode, 0, an_res.stderr)
            an_json = json.loads(an_res.stdout)
            self.assertEqual(an_json["totalAttempts"], 1600)
            self.assertEqual(an_json["alerts"], [])


if __name__ == "__main__":
    unittest.main()
