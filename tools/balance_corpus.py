#!/usr/bin/env python3
"""Планировщик корпуса 5 000 сидов M4 и расчётчик метрик/тревог баланса пород.

Реализует контракты:
- design/m4-breed-balance-corpus.md
- testing/m4-breed-balance-metrics.md

Только стандартная библиотека Python 3.12+. Без использования Python hash().
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
PLANNER_SEED = 1166
MAIN_CAMPAIGN_SEEDS = 5000
PERMUTATION_ALGORITHM = "fisher_yates_splitmix64_v1"
PERMUTATION_VERSION = 1

PLAYERS_STRATA = (1, 2, 3, 4)
COMPOSITIONS = ("same_roles", "split_roles")
SPLIT_ROLE_NAMES = ("scout", "heavy", "support", "runner")
DEFAULT_M4_BREEDS = ("breed.large_white", "breed.mangalica", "breed.pot_bellied")
DEFAULT_ABILITIES = ("A", "B", "C")
DEFAULT_TRAIT_SETS = (("neutral",), ("T1",), ("T2",), ("T3",))
TERMINAL_OUTCOMES = frozenset({"escape", "litter_exhausted", "game_limit", "technical_failure"})

ADDITIONAL_MATRIX_SEEDS = range(5000, 5100)
CONFIRMATION_SEEDS = range(5100, 5200)

DEFAULT_PROFILE = {
    "stage": 1,
    "generation": 3,
    "metaProgression": "full",
    "countermeasures": 2,
}

# Рабочие пороги v0 (оспоримы по Р34).
THRESHOLDS_V0 = {
    "status": "working_proposal",
    "bandApproved": False,
    "breedDeviationPp": 10.0,
    "maxSpreadPp": 15.0,
    "unviableWinrate": 0.10,
    "cellLagPp": 15.0,
    "compositionSkewPp": 10.0,
    "dominanceMarginPp": 10.0,
    "routeMinimumShare": 0.05,
    "minIndependentSeeds": 100,
    "minEscapesForTime": 30,
    "minValidRoutes": 2,
}

_MASK64 = (1 << 64) - 1
_UINT64_SPACE = 1 << 64
_Z_95 = 1.959963984540054
_EPS = 1e-9
_RATE_EPS = 1e-12


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _sha256_hex(obj: Any) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _splitmix64_step(state: int) -> tuple[int, int]:
    state = (state + 0x9E3779B97F4A7C15) & _MASK64
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    z = z ^ (z >> 31)
    return state, z


def _splitmix64_randbelow(state: int, bound: int) -> tuple[int, int]:
    if bound <= 1:
        return state, 0
    threshold = _UINT64_SPACE - (_UINT64_SPACE % bound)
    while True:
        state, val = _splitmix64_step(state)
        if val < threshold:
            return state, val % bound


def permute_seeds(
    total_seeds: int = MAIN_CAMPAIGN_SEEDS,
    planner_seed: int = PLANNER_SEED,
    start_seed: int = 0,
) -> list[int]:
    """Детерминированная перестановка [start_seed .. start_seed + total_seeds - 1] без Python hash()."""
    if total_seeds <= 0:
        raise ValueError("total_seeds должен быть > 0")
    if start_seed < 0:
        raise ValueError("start_seed должен быть >= 0")
    seeds = list(range(start_seed, start_seed + total_seeds))
    state = planner_seed & _MASK64
    for i in range(total_seeds - 1, 0, -1):
        state, j = _splitmix64_randbelow(state, i + 1)
        seeds[i], seeds[j] = seeds[j], seeds[i]
    return seeds


def _normalize_breeds(breeds: list[str] | tuple[str, ...] | None) -> list[str]:
    raw = list(DEFAULT_M4_BREEDS if breeds is None else breeds)
    cleaned = [b.strip() for b in raw if b and b.strip()]
    if not cleaned:
        raise ValueError("Список пород не должен быть пустым")
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("Список пород содержит дубликаты")
    return sorted(cleaned)


def _normalize_trait_sets(
    trait_sets: list[list[str] | tuple[str, ...] | str] | tuple[Any, ...] | None,
) -> list[list[str]]:
    raw = list(DEFAULT_TRAIT_SETS if trait_sets is None else trait_sets)
    if not raw:
        raise ValueError("trait_sets не должен быть пустым")
    out: list[list[str]] = []
    for item in raw:
        if isinstance(item, str):
            out.append([item])
        else:
            out.append(list(item))
    return out


def _controller_roles_for(players: int, composition: str) -> list[str]:
    if players == 1:
        # В соло составы совпадают без фиктивного напарника.
        return ["primary"]
    if composition == "same_roles":
        return ["shared_generalist"] * players
    return list(SPLIT_ROLE_NAMES[:players])


def plan_manifest(
    *,
    breeds: list[str] | tuple[str, ...] | None = None,
    total_seeds: int = MAIN_CAMPAIGN_SEEDS,
    planner_seed: int = PLANNER_SEED,
    start_seed: int = 0,
    campaign_id: str = "m4-breed-balance-5000",
    trait_sets: list[Any] | tuple[Any, ...] | None = None,
    abilities: list[str] | tuple[str, ...] | None = None,
    bot_policy: str = "exploring",
    include_assignments: bool = True,
) -> dict[str, Any]:
    """Сформировать версионированный манифест назначений сидов для корпуса M4."""
    sorted_breeds = _normalize_breeds(breeds)
    norm_traits = _normalize_trait_sets(trait_sets)
    norm_abilities = list(DEFAULT_ABILITIES if abilities is None else abilities)
    if not norm_abilities:
        raise ValueError("abilities не должен быть пустым")

    permuted_seeds = permute_seeds(total_seeds=total_seeds, planner_seed=planner_seed, start_seed=start_seed)
    num_cells = len(sorted_breeds) * len(PLAYERS_STRATA)
    base_count, remainder = divmod(total_seeds, num_cells)
    combos = [(t_set, ab) for t_set in norm_traits for ab in norm_abilities]

    assignments: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    cursor = 0
    cell_index = 0

    for breed_id in sorted_breeds:
        for players in PLAYERS_STRATA:
            cell_count = base_count + (1 if cell_index < remainder else 0)
            cell_index += 1
            cell_seeds = permuted_seeds[cursor : cursor + cell_count]
            cursor += cell_count

            same_count = (cell_count + 1) // 2
            split_count = cell_count - same_count
            halves = (
                ("same_roles", cell_seeds[:same_count]),
                ("split_roles", cell_seeds[same_count:]),
            )

            for composition, half_seeds in halves:
                roles = _controller_roles_for(players, composition)
                for idx, run_seed in enumerate(half_seeds):
                    trait_set, ability = combos[idx % len(combos)]
                    assignments.append(
                        {
                            "attemptId": f"{campaign_id}-{run_seed:04d}",
                            "runSeed": run_seed,
                            "runSeedString": str(run_seed),
                            "breedId": breed_id,
                            "players": players,
                            "composition": composition,
                            "halfIndex": idx,
                            "controllerRoles": roles,
                            "traitSet": list(trait_set),
                            "ability": ability,
                            "botPolicy": bot_policy,
                            "profile": dict(DEFAULT_PROFILE),
                        }
                    )

            cells.append(
                {
                    "breedId": breed_id,
                    "players": players,
                    "assigned": cell_count,
                    "compositions": {
                        "same_roles": same_count,
                        "split_roles": split_count,
                    },
                }
            )

    assignments.sort(key=lambda row: row["runSeed"])
    assignments_hash = _sha256_hex(assignments)

    manifest_core: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "campaignId": campaign_id,
        "plannerSeed": planner_seed,
        "permutationAlgorithm": PERMUTATION_ALGORITHM,
        "permutationVersion": PERMUTATION_VERSION,
        "seedRange": {"start": start_seed, "endInclusive": start_seed + total_seeds - 1},
        "plannedAttempts": total_seeds,
        "uniqueSeedsPlanned": total_seeds,
        "breeds": sorted_breeds,
        "playersStrata": list(PLAYERS_STRATA),
        "compositions": list(COMPOSITIONS),
        "profile": dict(DEFAULT_PROFILE),
        "botPolicy": bot_policy,
        "traitSets": norm_traits,
        "abilities": norm_abilities,
        "cells": cells,
        "assignmentsHash": assignments_hash,
        "assignments": assignments,
    }
    manifest_hash = _sha256_hex(manifest_core)
    manifest_core["manifestHash"] = manifest_hash
    if not include_assignments:
        manifest_core.pop("assignments")
        manifest_core["assignmentsIncluded"] = False
    else:
        manifest_core["assignmentsIncluded"] = True
    return manifest_core


def wilson_interval_95(successes: int, total: int, z: float = _Z_95) -> dict[str, float] | None:
    """95% доверительный интервал Уилсона для доли successes / total."""
    if total < 0 or successes < 0 or successes > total:
        raise ValueError(f"Некорректные значения для Уилсона: successes={successes}, total={total}")
    if total == 0:
        return None
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p)) / total + z2 / (4.0 * total * total))) / denom
    return {
        "low": 0.0 if successes == 0 else max(0.0, center - margin),
        "high": 1.0 if successes == total else min(1.0, center + margin),
    }


def nearest_rank_percentile(values: list[float] | tuple[float, ...], num: int, den: int) -> float | None:
    """Ближайший ранг ceil((num / den) * N) в упорядоченной выборке."""
    n = len(values)
    if n == 0:
        return None
    ordered = sorted(values)
    rank = (num * n + den - 1) // den
    rank = max(1, min(n, rank))
    return ordered[rank - 1]


def nearest_rank_p90(values: list[float] | tuple[float, ...]) -> float | None:
    """90-й процентиль по ближайшему рангу ceil(0.9 * N)."""
    return nearest_rank_percentile(values, 9, 10)


def _summarize_numeric(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "p90": None}
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "p90": nearest_rank_p90(values),
    }


def _extract_seed(rec: dict[str, Any]) -> int:
    raw = rec.get("runSeed", rec.get("seed"))
    if raw is None or isinstance(raw, bool):
        raise ValueError("Запись прогона должна содержать runSeed или seed")
    seed = int(raw)
    if seed < 0:
        raise ValueError(f"Отрицательный runSeed: {seed}")
    return seed


def _extract_first_route(rec: dict[str, Any]) -> str | None:
    for key in ("firstRouteId", "first_route", "firstChosenRoute", "selectedRouteId"):
        if key in rec:
            val = rec[key]
            return str(val) if val not in (None, "") else None
    route = rec.get("route")
    if isinstance(route, list):
        return str(route[0]) if route and route[0] not in (None, "") else None
    if isinstance(route, str) and route:
        return route
    return None


def _normalize_record(rec: dict[str, Any]) -> dict[str, Any]:
    seed = _extract_seed(rec)
    breed_id = rec.get("breedId", rec.get("breed", rec.get("breedContentId")))
    if not breed_id or not isinstance(breed_id, str):
        raise ValueError(f"Запись seed={seed} не содержит breedId")

    players_raw = rec.get("players", rec.get("P"))
    if players_raw is None or isinstance(players_raw, bool):
        raise ValueError(f"Запись seed={seed} не содержит players")
    players = int(players_raw)
    if players not in PLAYERS_STRATA:
        raise ValueError(f"Некорректное players={players} для seed={seed}")

    composition = rec.get("composition")
    if composition not in COMPOSITIONS:
        raise ValueError(f"Некорректный composition={composition!r} для seed={seed}")

    outcome = rec.get("outcome")
    if outcome not in TERMINAL_OUTCOMES:
        raise ValueError(f"Некорректный outcome={outcome!r} для seed={seed}")

    first_route = _extract_first_route(rec)
    winning_route = rec.get("winningRouteId", rec.get("successRouteId"))
    if winning_route is None and outcome == "escape":
        winning_route = first_route

    deaths_by_cause: dict[str, int] = {}
    if isinstance(rec.get("deathsByCause"), dict):
        for cause, cnt in rec["deathsByCause"].items():
            deaths_by_cause[str(cause)] = deaths_by_cause.get(str(cause), 0) + int(cnt)
    elif isinstance(rec.get("deaths"), list):
        for item in rec["deaths"]:
            cause = item.get("cause") if isinstance(item, dict) else item
            if cause:
                deaths_by_cause[str(cause)] = deaths_by_cause.get(str(cause), 0) + 1

    escape_time = rec.get("escapeTimeSeconds", rec.get("escape_time_seconds"))
    escape_day = rec.get("escapeDay", rec.get("escape_day"))
    score = rec.get("score")

    return {
        "runSeed": seed,
        "breedId": breed_id,
        "players": players,
        "composition": composition,
        "outcome": outcome,
        "firstRouteId": first_route,
        "availableRoutes": [str(r) for r in rec.get("availableRoutes", []) if r],
        "attemptedRoutes": [str(r) for r in rec.get("attemptedRoutes", []) if r],
        "winningRouteId": str(winning_route) if winning_route not in (None, "") else None,
        "routeSwitched": bool(rec.get("routeSwitched", False)),
        "escapeTimeSeconds": float(escape_time) if (outcome == "escape" and escape_time is not None) else None,
        "escapeDay": float(escape_day) if (outcome == "escape" and escape_day is not None) else None,
        "allSlotsEscaped": rec.get("allSlotsEscaped"),
        "escapersCount": rec.get("escapersCount"),
        "initialLitterSize": rec.get("initialLitterSize"),
        "deathsByCause": deaths_by_cause,
        "siblingSwitches": rec.get("siblingSwitches"),
        "exposureSeconds": float(rec["exposureSeconds"]) if rec.get("exposureSeconds") is not None else None,
        "score": float(score) if score is not None else None,
        "missingReport": bool(rec.get("missingReport", False)),
        "invalidLayout": bool(rec.get("invalidLayout", False)),
        "stuck": bool(rec.get("stuck", False)),
        "hashMismatch": bool(rec.get("hashMismatch", False)),
        "forbiddenAction": bool(rec.get("forbiddenAction", False)),
        "validRouteCount": rec.get("validRouteCount"),
    }


def _apply_manifest(
    normalized: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> tuple[list[dict[str, Any]], int, int]:
    """Сверить записи с манифестом и восстановить пропавшие отчёты как technical_failure."""
    assignments = manifest.get("assignments")
    if not isinstance(assignments, list):
        raise ValueError("Манифест должен содержать список assignments для сверки отчётов")

    by_seed: dict[int, list[dict[str, Any]]] = {}
    for row in normalized:
        by_seed.setdefault(row["runSeed"], []).append(row)

    merged: list[dict[str, Any]] = list(normalized)
    missing_count = 0
    for assignment in assignments:
        seed = int(assignment["runSeed"])
        if seed not in by_seed:
            missing_count += 1
            merged.append(
                {
                    "runSeed": seed,
                    "breedId": assignment["breedId"],
                    "players": int(assignment["players"]),
                    "composition": assignment["composition"],
                    "outcome": "technical_failure",
                    "firstRouteId": None,
                    "availableRoutes": [],
                    "attemptedRoutes": [],
                    "winningRouteId": None,
                    "routeSwitched": False,
                    "escapeTimeSeconds": None,
                    "escapeDay": None,
                    "allSlotsEscaped": False,
                    "escapersCount": 0,
                    "initialLitterSize": None,
                    "deathsByCause": {},
                    "siblingSwitches": None,
                    "exposureSeconds": None,
                    "score": None,
                    "missingReport": True,
                    "invalidLayout": False,
                    "stuck": False,
                    "hashMismatch": False,
                    "forbiddenAction": False,
                    "validRouteCount": None,
                }
            )
    return merged, len(assignments), missing_count


def _stratified_bootstrap_winrate(
    strata_records: dict[tuple[int, str], list[dict[str, Any]]],
    *,
    samples: int,
    seed: int,
) -> dict[str, Any] | None:
    if samples <= 0:
        return None
    # Группируем записи по независимому runSeed внутри каждой страты (P, composition).
    strata_seed_outcomes: list[list[tuple[int, int]]] = []
    for p in PLAYERS_STRATA:
        for comp in COMPOSITIONS:
            recs = strata_records.get((p, comp), [])
            if not recs:
                return None
            by_seed: dict[int, list[int]] = {}
            for r in recs:
                by_seed.setdefault(r["runSeed"], []).append(1 if r["outcome"] == "escape" else 0)
            strata_seed_outcomes.append([(sum(vals), len(vals)) for vals in by_seed.values()])

    state = seed & _MASK64
    estimates: list[float] = []
    for _ in range(samples):
        total_p = 0.0
        for p_idx in range(len(PLAYERS_STRATA)):
            comp_sum = 0.0
            for c_idx in range(len(COMPOSITIONS)):
                seed_pairs = strata_seed_outcomes[p_idx * 2 + c_idx]
                k_seeds = len(seed_pairs)
                wins = 0
                attempts = 0
                for _ in range(k_seeds):
                    state, pick = _splitmix64_randbelow(state, k_seeds)
                    w, t = seed_pairs[pick]
                    wins += w
                    attempts += t
                comp_sum += wins / attempts
            total_p += 0.5 * comp_sum
        estimates.append(0.25 * total_p)

    estimates.sort()
    return {
        "samples": samples,
        "seed": seed,
        "low": nearest_rank_percentile(estimates, 25, 1000),
        "high": nearest_rank_percentile(estimates, 975, 1000),
    }


def _aggregate_cell(records: list[dict[str, Any]], breed_id: str, players: int, composition: str) -> dict[str, Any]:
    assigned = len(records)
    if assigned == 0:
        return {
            "breedId": breed_id,
            "players": players,
            "composition": composition,
            "assigned": 0,
            "independentSeeds": 0,
            "escapes": None,
            "escapeRate": None,
            "escapeRateWilson95": None,
            "litterExhausted": None,
            "gameLimit": None,
            "technicalFailures": None,
            "allSlotsEscapeRate": None,
            "escapeTimeSeconds": {"n": 0, "mean": None, "median": None, "p90": None},
            "escapeDayMean": None,
            "failureRate": None,
            "score": {"n": 0, "mean": None, "median": None, "p90": None},
            "deathsByCause": {},
            "status": "not_measured",
        }

    escapes = sum(1 for r in records if r["outcome"] == "escape")
    litter_exh = sum(1 for r in records if r["outcome"] == "litter_exhausted")
    game_lim = sum(1 for r in records if r["outcome"] == "game_limit")
    tech_fail = sum(1 for r in records if r["outcome"] == "technical_failure")
    indep_seeds = len({r["runSeed"] for r in records})

    all_slots_vals = [r["allSlotsEscaped"] for r in records if r["allSlotsEscaped"] is not None]
    all_slots_rate = (
        sum(1 for v in all_slots_vals if v) / len(all_slots_vals) if all_slots_vals else None
    )
    esc_times = [r["escapeTimeSeconds"] for r in records if r["outcome"] == "escape" and r["escapeTimeSeconds"] is not None]
    esc_days = [r["escapeDay"] for r in records if r["outcome"] == "escape" and r["escapeDay"] is not None]
    scores = [r["score"] for r in records if r["score"] is not None]

    deaths: dict[str, int] = {}
    for r in records:
        for cause, cnt in r["deathsByCause"].items():
            deaths[cause] = deaths.get(cause, 0) + cnt

    return {
        "breedId": breed_id,
        "players": players,
        "composition": composition,
        "assigned": assigned,
        "independentSeeds": indep_seeds,
        "escapes": escapes,
        "escapeRate": escapes / assigned,
        "escapeRateWilson95": wilson_interval_95(escapes, assigned),
        "litterExhausted": litter_exh,
        "gameLimit": game_lim,
        "technicalFailures": tech_fail,
        "allSlotsEscapeRate": all_slots_rate,
        "escapeTimeSeconds": _summarize_numeric(esc_times),
        "escapeDayMean": statistics.fmean(esc_days) if esc_days else None,
        "failureRate": 1.0 - (escapes / assigned),
        "score": _summarize_numeric(scores),
        "deathsByCause": dict(sorted(deaths.items())),
        "status": "measured",
    }


def _aggregate_routes(
    records: list[dict[str, Any]],
    expected_routes: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    assigned = len(records)
    route_ids: set[str] = set(expected_routes or ())
    for r in records:
        if r["firstRouteId"] is not None:
            route_ids.add(r["firstRouteId"])
        route_ids.update(r["availableRoutes"])
        route_ids.update(r["attemptedRoutes"])
        if r["winningRouteId"] is not None:
            route_ids.add(r["winningRouteId"])

    if assigned == 0:
        return {
            "assigned": 0,
            "routes": [
                {
                    "routeId": rid,
                    "assigned": 0,
                    "available": None,
                    "availableRate": None,
                    "chosen": None,
                    "chosenShare": None,
                    "chosenAmongAvailableRate": None,
                    "attempted": None,
                    "attemptedShare": None,
                    "succeeded": None,
                    "successPerAssigned": None,
                    "successPerAttempt": None,
                    "successPerEscapes": None,
                }
                for rid in sorted(route_ids)
            ],
            "noSelection": {"chosen": None, "assigned": 0, "chosenShare": None},
        }

    total_escapes = sum(1 for r in records if r["outcome"] == "escape")
    no_sel = sum(1 for r in records if r["firstRouteId"] is None)
    rows: list[dict[str, Any]] = []
    for rid in sorted(route_ids):
        avail = sum(1 for r in records if rid in r["availableRoutes"])
        chosen = sum(1 for r in records if r["firstRouteId"] == rid)
        attempted = sum(1 for r in records if rid in r["attemptedRoutes"])
        succeeded = sum(1 for r in records if r["outcome"] == "escape" and r["winningRouteId"] == rid)
        rows.append(
            {
                "routeId": rid,
                "assigned": assigned,
                "available": avail,
                "availableRate": avail / assigned,
                "chosen": chosen,
                "chosenShare": chosen / assigned,
                "chosenAmongAvailableRate": (chosen / avail) if avail > 0 else None,
                "attempted": attempted,
                "attemptedShare": attempted / assigned,
                "succeeded": succeeded,
                "successPerAssigned": succeeded / assigned,
                "successPerAttempt": (succeeded / attempted) if attempted > 0 else None,
                "successPerEscapes": (succeeded / total_escapes) if total_escapes > 0 else None,
            }
        )

    return {
        "assigned": assigned,
        "routes": rows,
        "noSelection": {
            "chosen": no_sel,
            "assigned": assigned,
            "chosenShare": no_sel / assigned,
        },
    }


def _evaluate_alerts(
    *,
    breed_rows: list[dict[str, Any]],
    p_cell_rows: list[dict[str, Any]],
    cell_rows: list[dict[str, Any]],
    global_routes: dict[str, Any],
    spread_pp: float | None,
    missing_attempts: int,
    technical_failures: int,
    invalid_layouts: int,
    hash_mismatches: int,
    forbidden_actions: int,
    min_valid_routes_observed: int | None,
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []

    if (
        missing_attempts > 0
        or technical_failures > 0
        or invalid_layouts > 0
        or hash_mismatches > 0
        or forbidden_actions > 0
        or (min_valid_routes_observed is not None and min_valid_routes_observed < THRESHOLDS_V0["minValidRoutes"])
    ):
        alerts.append(
            {
                "code": "correctness_blocker",
                "category": "correctness",
                "severity": "blocker",
                "scope": "global",
                "message": "Обнаружены сбои, потерянные отчёты, невалидные раскладки или расхождение хэшей",
                "details": {
                    "missingAttempts": missing_attempts,
                    "technicalFailures": technical_failures,
                    "invalidLayouts": invalid_layouts,
                    "hashMismatches": hash_mismatches,
                    "forbiddenActions": forbidden_actions,
                    "minValidRoutesObserved": min_valid_routes_observed,
                },
            }
        )

    if spread_pp is not None and spread_pp > THRESHOLDS_V0["maxSpreadPp"] + _EPS:
        alerts.append(
            {
                "code": "breed_spread_gt_15pp",
                "category": "balance",
                "severity": "warning",
                "scope": "global",
                "message": f"Размах стандартизованного винрейта между породами {spread_pp:.2f} п.п. > 15 п.п.",
                "details": {"spreadPercentagePoints": spread_pp, "thresholdPp": THRESHOLDS_V0["maxSpreadPp"]},
            }
        )

    measured_std = [b for b in breed_rows if b["standardizedWinrate"] is not None]
    for row in breed_rows:
        bid = row["breedId"]
        dev = row["deviationFromMeanPp"]
        if dev is not None and abs(dev) > THRESHOLDS_V0["breedDeviationPp"] + _EPS:
            alerts.append(
                {
                    "code": "breed_deviation_gt_10pp",
                    "category": "balance",
                    "severity": "warning",
                    "scope": bid,
                    "message": f"Отклонение породы {bid} от среднего {dev:+.2f} п.п. выходит за ±10 п.п.",
                    "details": {"deviationPp": dev, "thresholdPp": THRESHOLDS_V0["breedDeviationPp"]},
                }
            )

        wr = row["standardizedWinrate"] if row["standardizedWinrate"] is not None else row["rawWinrate"]
        if wr is not None and wr < THRESHOLDS_V0["unviableWinrate"] - _RATE_EPS:
            alerts.append(
                {
                    "code": "unviable_breed_lt_10pct",
                    "category": "viability",
                    "severity": "warning",
                    "scope": bid,
                    "message": f"Порода {bid} имеет винрейт {wr * 100.0:.2f}% < 10%",
                    "details": {
                        "winrate": wr,
                        "escapes": row["escapes"],
                        "assigned": row["assigned"],
                        "zeroEscapes": row["escapes"] == 0,
                    },
                }
            )

        if row["standardizedWinrate"] is not None and len(measured_std) >= 2:
            others = [o["standardizedWinrate"] for o in measured_std if o["breedId"] != bid]
            margin_pp = (row["standardizedWinrate"] - max(others)) * 100.0
            if margin_pp > THRESHOLDS_V0["dominanceMarginPp"] + _EPS:
                alerts.append(
                    {
                        "code": "dominant_breed_gt_10pp",
                        "category": "balance",
                        "severity": "warning",
                        "scope": bid,
                        "message": f"Порода {bid} опережает каждую альтернативу на {margin_pp:.2f} п.п. > 10 п.п.",
                        "details": {"marginPp": margin_pp, "thresholdPp": THRESHOLDS_V0["dominanceMarginPp"]},
                    }
                )

    # Породы x P: покрытие, нежизнеспособность ячейки и перекос составов.
    by_players: dict[int, list[dict[str, Any]]] = {}
    for p_cell in p_cell_rows:
        if p_cell["assigned"] > 0:
            by_players.setdefault(p_cell["players"], []).append(p_cell)

    for p_cell in p_cell_rows:
        if p_cell["assigned"] == 0:
            continue
        scope = f"{p_cell['breedId']}:P={p_cell['players']}"
        if p_cell["independentSeeds"] < THRESHOLDS_V0["minIndependentSeeds"]:
            alerts.append(
                {
                    "code": "insufficient_seeds_lt_100",
                    "category": "coverage",
                    "severity": "insufficient_data",
                    "scope": scope,
                    "message": f"В ячейке {scope} {p_cell['independentSeeds']} независимых сидов < 100",
                    "details": {
                        "independentSeeds": p_cell["independentSeeds"],
                        "threshold": THRESHOLDS_V0["minIndependentSeeds"],
                    },
                }
            )
        if p_cell["escapes"] < THRESHOLDS_V0["minEscapesForTime"]:
            alerts.append(
                {
                    "code": "insufficient_escapes_lt_30",
                    "category": "coverage",
                    "severity": "insufficient_data",
                    "scope": scope,
                    "message": f"В ячейке {scope} {p_cell['escapes']} побед < 30 для сравнения времени",
                    "details": {
                        "escapes": p_cell["escapes"],
                        "threshold": THRESHOLDS_V0["minEscapesForTime"],
                    },
                }
            )

        cell_wr = p_cell["balancedWinrate"] if p_cell["balancedWinrate"] is not None else p_cell["rawWinrate"]
        peer_wrs = [
            (c["balancedWinrate"] if c["balancedWinrate"] is not None else c["rawWinrate"])
            for c in by_players[p_cell["players"]]
        ]
        peer_mean = statistics.fmean(peer_wrs) if peer_wrs else cell_wr
        lag_pp = (peer_mean - cell_wr) * 100.0
        if cell_wr < THRESHOLDS_V0["unviableWinrate"] - _RATE_EPS or lag_pp > THRESHOLDS_V0["cellLagPp"] + _EPS:
            alerts.append(
                {
                    "code": "unviable_cell",
                    "category": "viability",
                    "severity": "warning",
                    "scope": scope,
                    "message": f"Ячейка {scope}: винрейт {cell_wr * 100.0:.2f}%, отставание {lag_pp:.2f} п.п.",
                    "details": {
                        "winrate": cell_wr,
                        "lagFromPeerMeanPp": lag_pp,
                        "escapes": p_cell["escapes"],
                        "zeroEscapes": p_cell["escapes"] == 0,
                    },
                }
            )

        comp_delta = p_cell["compositionDeltaPp"]
        if p_cell["players"] > 1 and comp_delta is not None and comp_delta > THRESHOLDS_V0["compositionSkewPp"] + _EPS:
            alerts.append(
                {
                    "code": "composition_skew_gt_10pp",
                    "category": "balance",
                    "severity": "warning",
                    "scope": scope,
                    "message": f"Перекос составов в {scope}: {comp_delta:.2f} п.п. > 10 п.п.",
                    "details": {"compositionDeltaPp": comp_delta, "thresholdPp": THRESHOLDS_V0["compositionSkewPp"]},
                }
            )

    for cell in cell_rows:
        if cell["assigned"] == 0:
            continue
        c_scope = f"{cell['breedId']}:P={cell['players']}:{cell['composition']}"
        if cell["independentSeeds"] < THRESHOLDS_V0["minIndependentSeeds"]:
            alerts.append(
                {
                    "code": "insufficient_seeds_lt_100",
                    "category": "coverage",
                    "severity": "insufficient_data",
                    "scope": c_scope,
                    "message": f"В ячейке {c_scope} {cell['independentSeeds']} независимых сидов < 100",
                    "details": {
                        "independentSeeds": cell["independentSeeds"],
                        "threshold": THRESHOLDS_V0["minIndependentSeeds"],
                    },
                }
            )
        if cell["escapes"] < THRESHOLDS_V0["minEscapesForTime"]:
            alerts.append(
                {
                    "code": "insufficient_escapes_lt_30",
                    "category": "coverage",
                    "severity": "insufficient_data",
                    "scope": c_scope,
                    "message": f"В ячейке {c_scope} {cell['escapes']} побед < 30 для сравнения времени",
                    "details": {
                        "escapes": cell["escapes"],
                        "threshold": THRESHOLDS_V0["minEscapesForTime"],
                    },
                }
            )

    if global_routes["assigned"] > 0:
        for r_row in global_routes["routes"]:
            share = r_row["chosenShare"]
            if share is not None and share < THRESHOLDS_V0["routeMinimumShare"] - _RATE_EPS:
                alerts.append(
                    {
                        "code": "route_share_lt_5pct",
                        "category": "routes",
                        "severity": "warning",
                        "scope": r_row["routeId"],
                        "message": (
                            f"Первый маршрут {r_row['routeId']} выбран в {share * 100.0:.2f}% "
                            f"назначенных попыток (< 5%)"
                        ),
                        "details": {
                            "chosen": r_row["chosen"],
                            "assigned": r_row["assigned"],
                            "chosenShare": share,
                            "thresholdShare": THRESHOLDS_V0["routeMinimumShare"],
                        },
                    }
                )

    return alerts


def analyze_corpus(
    records: list[dict[str, Any]],
    *,
    manifest: dict[str, Any] | None = None,
    expected_breeds: list[str] | tuple[str, ...] | None = None,
    expected_routes: list[str] | tuple[str, ...] | None = None,
    bootstrap_samples: int = 1000,
    bootstrap_seed: int = PLANNER_SEED,
) -> dict[str, Any]:
    """Рассчитать метрики баланса пород и сигналы тревог по набору прогонов."""
    normalized = [_normalize_record(rec) for rec in records]
    planned_attempts: int | None = None
    missing_attempts = 0
    manifest_breeds: list[str] = []

    if manifest is not None:
        normalized, planned_attempts, missing_attempts = _apply_manifest(normalized, manifest)
        manifest_breeds = list(manifest.get("breeds", []))

    reported_attempts = len(records)
    breed_set = set(manifest_breeds) | set(expected_breeds or ()) | {r["breedId"] for r in normalized}
    ordered_breeds = sorted(breed_set)

    by_cell: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
    by_breed: dict[str, list[dict[str, Any]]] = {b: [] for b in ordered_breeds}
    for r in normalized:
        by_cell.setdefault((r["breedId"], r["players"], r["composition"]), []).append(r)
        by_breed.setdefault(r["breedId"], []).append(r)

    cells: list[dict[str, Any]] = []
    p_cell_rows: list[dict[str, Any]] = []
    breed_rows: list[dict[str, Any]] = []

    for bid in ordered_breeds:
        b_records = by_breed[bid]
        b_strata: dict[tuple[int, str], list[dict[str, Any]]] = {}
        p_rates: list[float] = []
        p_winrate_map: dict[int, float] = {}

        for p in PLAYERS_STRATA:
            same_recs = by_cell.get((bid, p, "same_roles"), [])
            split_recs = by_cell.get((bid, p, "split_roles"), [])
            b_strata[(p, "same_roles")] = same_recs
            b_strata[(p, "split_roles")] = split_recs

            c_same = _aggregate_cell(same_recs, bid, p, "same_roles")
            c_split = _aggregate_cell(split_recs, bid, p, "split_roles")
            cells.extend([c_same, c_split])

            p_recs = same_recs + split_recs
            p_assigned = len(p_recs)
            p_escapes = sum(1 for r in p_recs if r["outcome"] == "escape")
            p_indep = len({r["runSeed"] for r in p_recs})
            if c_same["escapeRate"] is not None and c_split["escapeRate"] is not None:
                balanced_p_wr = 0.5 * (c_same["escapeRate"] + c_split["escapeRate"])
                comp_delta_pp = abs(c_same["escapeRate"] - c_split["escapeRate"]) * 100.0
                p_rates.append(balanced_p_wr)
                p_winrate_map[p] = balanced_p_wr
            else:
                balanced_p_wr = None
                comp_delta_pp = None

            p_cell_rows.append(
                {
                    "breedId": bid,
                    "players": p,
                    "assigned": p_assigned,
                    "independentSeeds": p_indep,
                    "escapes": p_escapes if p_assigned > 0 else None,
                    "rawWinrate": (p_escapes / p_assigned) if p_assigned > 0 else None,
                    "balancedWinrate": balanced_p_wr,
                    "compositionDeltaPp": comp_delta_pp,
                }
            )

        b_assigned = len(b_records)
        if b_assigned == 0:
            breed_rows.append(
                {
                    "breedId": bid,
                    "status": "not_measured",
                    "assigned": 0,
                    "independentSeeds": 0,
                    "escapes": None,
                    "rawWinrate": None,
                    "rawWinrateWilson95": None,
                    "standardizedWinrate": None,
                    "standardizedWinrateBootstrap95": None,
                    "deviationFromMeanPp": None,
                    "escapeTimeSeconds": {"n": 0, "mean": None, "median": None, "p90": None},
                    "failureRate": None,
                    "score": {"n": 0, "mean": None, "median": None, "p90": None},
                    "coopDeltaVsSoloPp": {},
                    "routes": [],
                    "noSelection": {"chosen": None, "assigned": 0, "chosenShare": None},
                }
            )
            continue

        b_escapes = sum(1 for r in b_records if r["outcome"] == "escape")
        b_indep = len({r["runSeed"] for r in b_records})
        std_wr = (0.25 * sum(p_rates)) if len(p_rates) == len(PLAYERS_STRATA) else None
        std_ci = (
            _stratified_bootstrap_winrate(b_strata, samples=bootstrap_samples, seed=bootstrap_seed)
            if std_wr is not None
            else None
        )
        b_routes = _aggregate_routes(b_records, expected_routes=expected_routes)
        esc_times = [
            r["escapeTimeSeconds"] for r in b_records if r["outcome"] == "escape" and r["escapeTimeSeconds"] is not None
        ]
        scores = [r["score"] for r in b_records if r["score"] is not None]
        solo_wr = p_winrate_map.get(1)
        coop_delta = {
            f"P={p}": (p_winrate_map[p] - solo_wr) * 100.0
            for p in (2, 3, 4)
            if solo_wr is not None and p in p_winrate_map
        }

        breed_rows.append(
            {
                "breedId": bid,
                "status": "measured" if std_wr is not None else "incomplete_strata",
                "assigned": b_assigned,
                "independentSeeds": b_indep,
                "escapes": b_escapes,
                "rawWinrate": b_escapes / b_assigned,
                "rawWinrateWilson95": wilson_interval_95(b_escapes, b_assigned),
                "standardizedWinrate": std_wr,
                "standardizedWinrateBootstrap95": std_ci,
                "deviationFromMeanPp": None,
                "escapeTimeSeconds": _summarize_numeric(esc_times),
                "failureRate": 1.0 - (b_escapes / b_assigned),
                "score": _summarize_numeric(scores),
                "coopDeltaVsSoloPp": coop_delta,
                "routes": b_routes["routes"],
                "noSelection": b_routes["noSelection"],
            }
        )

    measured_std = [b["standardizedWinrate"] for b in breed_rows if b["standardizedWinrate"] is not None]
    if measured_std:
        eq_mean = statistics.fmean(measured_std)
        min_wr = min(measured_std)
        max_wr = max(measured_std)
        spread_pp = (max_wr - min_wr) * 100.0 if len(measured_std) >= 2 else 0.0
        std_dev_pp = statistics.pstdev([w * 100.0 for w in measured_std]) if len(measured_std) >= 2 else 0.0
        for b in breed_rows:
            if b["standardizedWinrate"] is not None:
                b["deviationFromMeanPp"] = (b["standardizedWinrate"] - eq_mean) * 100.0
    else:
        eq_mean = None
        min_wr = None
        max_wr = None
        spread_pp = None
        std_dev_pp = None

    global_routes = _aggregate_routes(normalized, expected_routes=expected_routes)
    tech_failures = sum(1 for r in normalized if r["outcome"] == "technical_failure")
    invalid_layouts = sum(1 for r in normalized if r["invalidLayout"])
    hash_mismatches = sum(1 for r in normalized if r["hashMismatch"])
    forbidden_actions = sum(1 for r in normalized if r["forbiddenAction"])
    valid_route_counts = [int(r["validRouteCount"]) for r in normalized if r["validRouteCount"] is not None]
    min_valid_routes = min(valid_route_counts) if valid_route_counts else None

    alerts = _evaluate_alerts(
        breed_rows=breed_rows,
        p_cell_rows=p_cell_rows,
        cell_rows=cells,
        global_routes=global_routes,
        spread_pp=spread_pp,
        missing_attempts=missing_attempts,
        technical_failures=tech_failures,
        invalid_layouts=invalid_layouts,
        hash_mismatches=hash_mismatches,
        forbidden_actions=forbidden_actions,
        min_valid_routes_observed=min_valid_routes,
    )

    alert_codes = sorted({a["code"] for a in alerts})
    dominant_breeds = [a["scope"] for a in alerts if a["code"] == "dominant_breed_gt_10pp"]
    unviable_breeds = [a["scope"] for a in alerts if a["code"] == "unviable_breed_lt_10pct"]

    return {
        "schemaVersion": SCHEMA_VERSION,
        "campaignId": manifest.get("campaignId") if manifest else None,
        "manifestHash": manifest.get("manifestHash") if manifest else None,
        "plannedAttempts": planned_attempts,
        "reportedAttempts": reported_attempts,
        "missingAttempts": missing_attempts,
        "totalAttempts": len(normalized),
        "independentSeeds": len({r["runSeed"] for r in normalized}),
        "technicalFailures": tech_failures,
        "correctness": {
            "missingAttempts": missing_attempts,
            "technicalFailures": tech_failures,
            "invalidLayouts": invalid_layouts,
            "hashMismatches": hash_mismatches,
            "forbiddenActions": forbidden_actions,
            "minValidRoutesObserved": min_valid_routes,
        },
        "balance": {
            "equalWeightedMeanWinrate": eq_mean,
            "minStandardizedWinrate": min_wr,
            "maxStandardizedWinrate": max_wr,
            "spreadPercentagePoints": spread_pp,
            "stdDevPercentagePoints": std_dev_pp,
            "dominantBreeds": dominant_breeds,
            "unviableBreeds": unviable_breeds,
            "breeds": breed_rows,
        },
        "playersCells": p_cell_rows,
        "cells": cells,
        "routes": {
            "assigned": global_routes["assigned"],
            "global": global_routes["routes"],
            "noSelection": global_routes["noSelection"],
        },
        "thresholds": dict(THRESHOLDS_V0),
        "alerts": alerts,
        "alertsSummary": {
            "count": len(alerts),
            "hasAlerts": len(alerts) > 0,
            "hasCorrectnessBlockers": any(a["severity"] == "blocker" for a in alerts),
            "hasInsufficientCoverage": any(a["category"] == "coverage" for a in alerts),
            "codes": alert_codes,
        },
    }


def _load_records_file(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()], None
    payload = json.loads(text)
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict) and isinstance(payload.get("runs"), list):
        return payload["runs"], payload.get("manifest")
    raise ValueError(f"Файл {path} должен содержать JSON-массив, JSONL или объект с ключом 'runs'")


def _format_manifest_summary(manifest: dict[str, Any]) -> str:
    lines = [
        f"Campaign: {manifest['campaignId']} | plannerSeed={manifest['plannerSeed']} | "
        f"algo={manifest['permutationAlgorithm']} | total={manifest['uniqueSeedsPlanned']}",
        f"Breeds ({len(manifest['breeds'])}): {', '.join(manifest['breeds'])}",
        f"manifestHash={manifest['manifestHash'][:16]} | assignmentsHash={manifest['assignmentsHash'][:16]}",
        "breedId             P  assigned  same_roles  split_roles",
    ]
    for c in manifest["cells"]:
        lines.append(
            f"{c['breedId']:18s} {c['players']:2d}  {c['assigned']:8d}  "
            f"{c['compositions']['same_roles']:10d}  {c['compositions']['split_roles']:11d}"
        )
    return "\n".join(lines)


def _format_analysis_summary(report: dict[str, Any]) -> str:
    bal = report["balance"]
    spread = bal["spreadPercentagePoints"]
    lines = [
        f"Total attempts: {report['totalAttempts']} (missing={report['missingAttempts']}, "
        f"tech_fail={report['technicalFailures']}) | spread_pp={f'{spread:.2f}' if spread is not None else 'null'} | "
        f"alerts={report['alertsSummary']['count']}",
        "breedId             status             assigned  escapes  raw_wr   std_wr   dev_pp   p90_s",
    ]
    for b in bal["breeds"]:
        raw = f"{b['rawWinrate'] * 100.0:6.2f}%" if b["rawWinrate"] is not None else "   null"
        std = f"{b['standardizedWinrate'] * 100.0:6.2f}%" if b["standardizedWinrate"] is not None else "   null"
        dev = f"{b['deviationFromMeanPp']:+6.2f}" if b["deviationFromMeanPp"] is not None else "  null"
        p90 = f"{b['escapeTimeSeconds']['p90']:6.1f}" if b["escapeTimeSeconds"]["p90"] is not None else "  null"
        esc = f"{b['escapes']:7d}" if b["escapes"] is not None else "   null"
        lines.append(
            f"{b['breedId']:18s}  {b['status']:17s}  {b['assigned']:8d}  {esc}  {raw}  {std}  {dev}  {p90}"
        )
    if report["alerts"]:
        lines.append("Alerts:")
        for a in report["alerts"]:
            lines.append(f"  - [{a['severity']}] {a['code']} ({a['scope']}): {a['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(
        prog="balance_corpus.py",
        description="Планировщик корпуса 5 000 сидов M4 и расчётчик метрик/тревог баланса пород.",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--plan-manifest", action="store_true", help="сгенерировать манифест назначений сидов")
    mode_group.add_argument("--analyze", type=Path, help="рассчитать метрики и тревоги по JSON/JSONL отчётам")

    parser.add_argument("--breeds", help="список ID пород через запятую")
    parser.add_argument("--seeds", type=int, default=MAIN_CAMPAIGN_SEEDS, help="количество уникальных сидов (по умолчанию 5000)")
    parser.add_argument("--start-seed", type=int, default=0, help="начальный runSeed (по умолчанию 0)")
    parser.add_argument("--planner-seed", type=int, default=PLANNER_SEED, help="сид перестановки планировщика (по умолчанию 1166)")
    parser.add_argument("--campaign-id", default="m4-breed-balance-5000", help="идентификатор кампании")
    parser.add_argument("--include-assignments", action="store_true", help="включить полный массив assignments в stdout JSON")

    parser.add_argument("--manifest", type=Path, help="путь к манифесту для сверки пропусков при --analyze")
    parser.add_argument("--routes", help="ожидаемые routeId через запятую для проверки >= 5%%")
    parser.add_argument("--bootstrap-samples", type=int, default=1000, help="число бутстрэп-повторов (0 — отключить)")
    parser.add_argument("--bootstrap-seed", type=int, default=PLANNER_SEED, help="сид стратифицированного бутстрэпа")
    parser.add_argument("--fail-on-alerts", action="store_true", help="вернуть код 1 при наличии тревог")

    parser.add_argument("--json-out", type=Path, help="записать полный JSON-результат в файл")
    parser.add_argument("--format", choices=("json", "summary"), default="json", help="формат вывода в stdout")
    args = parser.parse_args(argv)

    breed_list = [b.strip() for b in args.breeds.split(",") if b.strip()] if args.breeds else None
    route_list = [r.strip() for r in args.routes.split(",") if r.strip()] if args.routes else None

    try:
        if args.plan_manifest:
            full_manifest = plan_manifest(
                breeds=breed_list,
                total_seeds=args.seeds,
                planner_seed=args.planner_seed,
                start_seed=args.start_seed,
                campaign_id=args.campaign_id,
                include_assignments=True,
            )
            if args.json_out:
                args.json_out.parent.mkdir(parents=True, exist_ok=True)
                args.json_out.write_text(
                    json.dumps(full_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            stdout_payload = dict(full_manifest)
            if not args.include_assignments:
                stdout_payload.pop("assignments", None)
                stdout_payload["assignmentsIncluded"] = False
            if args.format == "summary":
                print(_format_manifest_summary(full_manifest))
            else:
                print(json.dumps(stdout_payload, ensure_ascii=False, indent=2))
            return 0

        records, embedded_manifest = _load_records_file(args.analyze)
        manifest_obj = json.loads(args.manifest.read_text(encoding="utf-8")) if args.manifest else embedded_manifest
        report = analyze_corpus(
            records,
            manifest=manifest_obj,
            expected_breeds=breed_list,
            expected_routes=route_list,
            bootstrap_samples=args.bootstrap_samples,
            bootstrap_seed=args.bootstrap_seed,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.format == "summary":
        print(_format_analysis_summary(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))

    if args.fail_on_alerts and report["alertsSummary"]["hasAlerts"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
