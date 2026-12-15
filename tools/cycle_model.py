#!/usr/bin/env python3
"""Детерминированная числовая модель цикла «180 DAYS» (задача 2.15, Б9).

Моделирует прохождение 4 стадий фермы в окне 180 дней с учётом:
- суточного цикла, усталости, веса, сытости и сна (ЗР-11);
- шума, тревоги / настороженности фермы и порога убоя (Р6, Р8, Р16–Р18, GD-02);
- формулы очков, раннего побега и не-доминирования политик (ЗР-10);
- пород, поколений, черт, способностей и контрмер фермы (ЗР-12, breeds.json);
- эстафеты помёта / сиблингов (Р9).

Только стандартная библиотека Python 3.12+.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import hashlib
import json
import random
import statistics
import time
from collections.abc import Generator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BREEDS_PATH = REPO_ROOT / "content" / "data" / "breeds.json"

MAX_FARM_DAYS = 180
STAGES = (1, 2, 3, 4)
STAGE_DAY_WINDOWS: dict[int, tuple[int, int]] = {
    1: (0, 28),
    2: (28, 70),
    3: (70, 110),
    4: (110, 180),
}

# Базовые параметры из ЗР-10, ЗР-11 и ЗР-12.
DEFAULT_CONFIG: dict[str, Any] = {
    "max_days": MAX_FARM_DAYS,
    "playable_days_per_stage": [2, 2, 3, 3],
    # ЗР-10: очки и вероятности
    "base_escape_score": 140.0,
    "death_score_factor": 0.45,
    "stage_mult": [1.0, 1.25, 1.55, 2.0],
    "stage_clear_bonus": 25.0,
    "full_path_bonus": 100.0,
    "escape_success_prob": [0.55, 0.65, 0.75, 0.85],
    "fail_death_prob": [0.80, 0.75, 0.70, 1.0],
    "base_death_prob": [0.08, 0.11, 0.14, 0.17],
    "alert_death_penalty": 0.04,
    "alert_fail_penalty": 0.045,
    "no_sleep_observation_s": 900.0,
    "generation_mult": 1.0,
    "trait_mult": 1.0,
    # ЗР-11: день, фазы, усталость, вес и сытость
    "phases_seconds": {
        "feeding": 90.0,
        "inspection": 90.0,
        "freedom": 240.0,
        "cleaning": 90.0,
    },
    "fatigue_per_minute": {
        "feeding": 2.0,
        "inspection": 4.0,
        "freedom": 5.0,
        "cleaning": 4.0,
        "after_cleaning": 5.0,
        "sprint_extra": 0.5,
    },
    "fatigue_max": 100.0,
    "sleep_recovery": 60.0,
    "fatigue_tiers": [
        {"min": 0.0, "regen": 1.0, "cost": 1.0},
        {"min": 40.0, "regen": 0.85, "cost": 1.1},
        {"min": 70.0, "regen": 0.65, "cost": 1.25},
    ],
    "weight_ratio_boundaries": [0.8, 1.2],
    "weight": {
        "light": {"fatigue": 0.9, "regen": 1.1, "cost": 0.9},
        "normal": {"fatigue": 1.0, "regen": 1.0, "cost": 1.0},
        "heavy": {"fatigue": 1.2, "regen": 0.85, "cost": 1.2},
    },
    "satiety_boundaries": [30.0, 80.0],
    "food": {
        "hungry": {"fatigue": 1.2, "regen": 0.7, "cost": 1.1},
        "normal": {"fatigue": 1.0, "regen": 1.0, "cost": 1.0},
        "overeaten": {"fatigue": 1.1, "regen": 0.85, "cost": 1.1},
    },
    # Масса и пороги убоя по стадиям (кг для базовой породы weight_scale=1.0)
    "birth_weight_kg": 1.3,
    "stage_ref_weight_kg": [5.5, 19.0, 48.0, 90.0],
    "slaughter_weight_kg": 115.0,
    "overweight_cull_ratio": 1.32,
    "skill_weight_cost_kg": 0.5,
    "skill_stamina_cost": 20.0,
    "skill_cooldown_s": 30.0,
    "feed_weight_gain_kg": 1.0,
    "daily_metabolism_satiety_loss": 28.0,
    "noise_alert_threshold": 46.0,
    "noise_decay_per_sleep": 0.45,
}

# Породы по умолчанию (расширяются из content/data/breeds.json)
BUILTIN_BREEDS: dict[str, dict[str, Any]] = {
    "breed.landrace": {
        "id": "breed.landrace",
        "size_class": "medium",
        "score_mult": 1.0,
        "weight_scale": 1.0,
        "noise_mult": 1.0,
        "stealth_bonus": 0.02,
    },
    "breed.mangalica": {
        "id": "breed.mangalica",
        "size_class": "large",
        "score_mult": 1.2,
        "weight_scale": 1.15,
        "noise_mult": 1.08,
        "stealth_bonus": 0.0,
    },
}


@dataclass(frozen=True)
class PolicySpec:
    """Параметры стратегии поведения игрока в 180-дневном цикле."""

    name: str
    first_attempt_stage: int
    feed_portions_per_day: float
    sprint_seconds_per_day: float
    skills_per_day: int
    after_cleaning_delay_s: float
    sleep_enabled: bool
    stealth_focus: float


POLICIES: dict[str, PolicySpec] = {
    "P1_early_stage1": PolicySpec(
        name="P1_early_stage1",
        first_attempt_stage=1,
        feed_portions_per_day=1.1,
        sprint_seconds_per_day=35.0,
        skills_per_day=1,
        after_cleaning_delay_s=0.0,
        sleep_enabled=True,
        stealth_focus=0.5,
    ),
    "P2_balanced_stage2": PolicySpec(
        name="P2_balanced_stage2",
        first_attempt_stage=2,
        feed_portions_per_day=1.1,
        sprint_seconds_per_day=30.0,
        skills_per_day=1,
        after_cleaning_delay_s=0.0,
        sleep_enabled=True,
        stealth_focus=0.65,
    ),
    "P3_late_stage3": PolicySpec(
        name="P3_late_stage3",
        first_attempt_stage=3,
        feed_portions_per_day=1.05,
        sprint_seconds_per_day=25.0,
        skills_per_day=1,
        after_cleaning_delay_s=0.0,
        sleep_enabled=True,
        stealth_focus=0.75,
    ),
    "P4_full_path_stage4": PolicySpec(
        name="P4_full_path_stage4",
        first_attempt_stage=4,
        feed_portions_per_day=1.0,
        sprint_seconds_per_day=20.0,
        skills_per_day=1,
        after_cleaning_delay_s=0.0,
        sleep_enabled=True,
        stealth_focus=0.85,
    ),
    "P5_glutton": PolicySpec(
        name="P5_glutton",
        first_attempt_stage=3,
        feed_portions_per_day=2.1,
        sprint_seconds_per_day=20.0,
        skills_per_day=0,
        after_cleaning_delay_s=15.0,
        sleep_enabled=True,
        stealth_focus=0.35,
    ),
    "P6_ascetic_stealth": PolicySpec(
        name="P6_ascetic_stealth",
        first_attempt_stage=2,
        feed_portions_per_day=0.45,
        sprint_seconds_per_day=5.0,
        skills_per_day=0,
        after_cleaning_delay_s=0.0,
        sleep_enabled=True,
        stealth_focus=0.95,
    ),
    "P7_skill_spam_nosleep": PolicySpec(
        name="P7_skill_spam_nosleep",
        first_attempt_stage=2,
        feed_portions_per_day=1.25,
        sprint_seconds_per_day=95.0,
        skills_per_day=3,
        after_cleaning_delay_s=180.0,
        sleep_enabled=False,
        stealth_focus=0.2,
    ),
}


@dataclass
class RunResult:
    """Итог одного сида прогона."""

    seed: int
    policy: str
    breed: str
    generation: int
    meta_mode: str
    outcome: str  # escape, death, slaughter, observation_end
    death_cause: str | None
    end_stage: int
    calendar_day: int
    playable_days: int
    real_minutes: float
    score: float
    final_weight_kg: float
    final_fatigue: float
    peak_fatigue: float
    final_noise: float
    peak_noise: float
    final_alert: int
    siblings_lost: int
    escape_attempts: int
    countermeasures_active: int
    days_slept: int
    ordinary_skills_used: int
    route: str
    traits: tuple[str, ...]
    ability: str | None
    ability_cooldown_s: float | None
    ability_uses: int
    route_seconds: float
    route_noise: float


BREED_ALIASES = {"large_white": "breed.large_white", "pot_bellied": "breed.pot_bellied"}


class BreedCatalog(dict):
    def __missing__(self, key):
        if key in BREED_ALIASES:
            return {**self[BREED_ALIASES[key]], "_short_alias": True}
        raise KeyError(key)


def load_breeds(breeds_path: Path | None = DEFAULT_BREEDS_PATH) -> dict[str, dict[str, Any]]:
    """Загрузить породы из content/data/breeds.json с сохранением встроенных профилей."""
    breeds = {k: dict(v) for k, v in BUILTIN_BREEDS.items()}
    if breeds_path and breeds_path.is_file():
        data = json.loads(breeds_path.read_text(encoding="utf-8"))
        for item in data.get("items", []):
            bid = item["id"]
            size_class = item.get("sizeClass", "medium")
            scale = {"small": 0.65, "medium": 1.0, "large": 1.15}.get(size_class, 1.0)
            stealth = float(item.get("baseStats", {}).get("stealth", 4))
            base = breeds.get(bid, {})
            breeds[bid] = {
                "id": bid,
                "size_class": size_class,
                "score_mult": float(item.get("scoreMult", base.get("score_mult", 1.0))),
                "weight_scale": float(base.get("weight_scale", scale)),
                "noise_mult": float(base.get("noise_mult", 1.08 if size_class == "large" else 1.0)),
                "stealth_bonus": float(base.get("stealth_bonus", max(0.0, (stealth - 3.0) * 0.015))),
            }
    return BreedCatalog(breeds)


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else value)


def escape_score(stage: int, mult: float, cfg: dict[str, Any] = DEFAULT_CONFIG) -> float:
    """Формула очков полной концовки со стадии s (ЗР-10)."""
    bonus = cfg["full_path_bonus"] if stage == 4 else 0.0
    base = cfg["base_escape_score"] + cfg["stage_clear_bonus"] * (stage - 1) + bonus
    return round(base * cfg["stage_mult"][stage - 1] * mult, 2)


def death_score(stage: int, mult: float, cfg: dict[str, Any] = DEFAULT_CONFIG) -> float:
    """Формула очков смерти на стадии s (ЗР-10)."""
    return round(
        cfg["base_escape_score"] * cfg["stage_mult"][stage - 1] * cfg["death_score_factor"] * mult,
        2,
    )


# Q1 (design/m4-economy-progression-invariants.md §13–14): коэффициенты в сотых.
GENERATION_MULT_CENTI_TABLE: dict[int, int] = {0: 100, 1: 102, 2: 104, 3: 106, 4: 110}
TRAIT_BONUS_CENTI: dict[str, int] = {"neutral": 0, "T1": 10, "T2": 10, "T3": 5}
TRAIT_MULT_MAX_CENTI = 120
Q1_SCALE = 10**10
Q1_ROUNDING_HALF = 5_000_000_000


def generation_mult_centi(best_escape_stage: int) -> int:
    """Множитель поколения по рекорду побега §14 (в сотых).

    Рекорд вне таблицы отклоняем, не экстраполируем.
    """
    if best_escape_stage not in GENERATION_MULT_CENTI_TABLE:
        raise ValueError("best_escape_stage должен быть в диапазоне 0..4")
    return GENERATION_MULT_CENTI_TABLE[best_escape_stage]


def trait_mult_centi(traits: tuple[str, ...] | list[str], meta_mode: str) -> int:
    """Множитель черт по действующим пакетам §13.3–13.4 (в сотых).

    Повтор одного ID считается один раз; сумма надбавок с пределом 120.
    Режим `off` подавляет пакеты и их надбавки: нейтральный 100.
    """
    if meta_mode == "off":
        return 100
    total = 0
    for trait in dict.fromkeys(traits):
        if trait not in TRAIT_BONUS_CENTI:
            raise ValueError(f"Неизвестный пакет черт: {trait}")
        total += TRAIT_BONUS_CENTI[trait]
    return min(TRAIT_MULT_MAX_CENTI, 100 + total)


def q1_score(
    stage: int,
    outcome: str,
    breed_mult_centi: int,
    generation_mult_centi: int,
    trait_mult_centi: int,
    *,
    cfg: dict[str, Any] = DEFAULT_CONFIG,
) -> int:
    """Единое целочисленное округление очков §13.5–13.7.

    Числитель N = (сумма слагаемых) × пять коэффициентов в сотых точно;
    `score = (N + 5 000 000 000) div 10^10` — одно округление до ближайшего
    целого, половины от нуля. Для Death/Slaughter оба бонуса равны нулю,
    коэффициент исхода — `death_score_factor_centi`.
    """
    if stage not in STAGES:
        raise ValueError(f"Стадия должна быть в диапазоне 1..4, получена: {stage}")
    if outcome == "escape":
        base = int(cfg["base_escape_score"]) + int(cfg["stage_clear_bonus"]) * (stage - 1)
        if stage == STAGES[-1]:
            base += int(cfg["full_path_bonus"])
        outcome_centi = 100
    elif outcome in ("death", "slaughter"):
        base = int(cfg["base_escape_score"])
        outcome_centi = round(float(cfg["death_score_factor"]) * 100)
    else:
        raise ValueError(f"Неизвестный исход: {outcome}")
    stage_centi = round(float(cfg["stage_mult"][stage - 1]) * 100)
    numerator = (
        base * stage_centi * outcome_centi
        * int(breed_mult_centi) * int(generation_mult_centi) * int(trait_mult_centi)
    )
    return (numerator + Q1_ROUNDING_HALF) // Q1_SCALE


def _weight_tier(weight_kg: float, ref_weight_kg: float, cfg: dict[str, Any]) -> str:
    ratio = weight_kg / max(ref_weight_kg, 0.1)
    lo, hi = cfg["weight_ratio_boundaries"]
    if ratio < lo:
        return "light"
    if ratio <= hi:
        return "normal"
    return "heavy"


def _food_tier(satiety: float, cfg: dict[str, Any]) -> str:
    lo, hi = cfg["satiety_boundaries"]
    if satiety < lo:
        return "hungry"
    if satiety < hi:
        return "normal"
    return "overeaten"


def _fatigue_tier(fatigue: float, cfg: dict[str, Any]) -> dict[str, float]:
    best = cfg["fatigue_tiers"][0]
    for tier in cfg["fatigue_tiers"]:
        if fatigue >= tier["min"]:
            best = tier
    return best


@dataclass(frozen=True)
class Route:
    breed_id: str | None = None
    native_ability: str | None = None
    ability_noise: float = 20.0
    temperature: str | None = None
    allowed_sizes: tuple[str, ...] = ()


# Two common paths remain available regardless of inheritance. The specialized
# paths stand for actual objects (a latch, a slidable gate, or a small gap).
ROUTES = {
    "common": Route(),
    "detour": Route(),
    "latch": Route("breed.large_white", "lever", 25.0),
    "gate": Route("breed.mangalica", "brace", 25.0, temperature="cold", allowed_sizes=("medium", "large")),
    "small_gap": Route("breed.pot_bellied", "squeeze", 10.0, allowed_sizes=("small",)),
}
TRAITS = ("neutral", "T1", "T2", "T3")
ABILITIES = ("A", "bait_call", "feign_sleep")


def _derive_seed(seed: int, policy_name: str, breed_id: str) -> int:
    payload = f"{seed}|{policy_name}|{breed_id}".encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "little")


def _inherited_traits(
    sire_trait: str, ancestor_trait: str, generation: int, meta_mode: str, ancestor_roll: float
) -> tuple[str, ...]:
    if generation == 1 or meta_mode == "off":
        return ()
    if meta_mode == "reduced" or ancestor_roll >= 0.30 or ancestor_trait == "neutral":
        return () if sire_trait == "neutral" else (sire_trait,)
    if sire_trait in ("neutral", ancestor_trait) or {sire_trait, ancestor_trait} == {"T1", "T2"}:
        return (ancestor_trait,)
    return (sire_trait, ancestor_trait)


@dataclass(frozen=True)
class RouteTraversal:
    seconds: float
    noise: float
    audible_noise: float
    stationary_seconds: float
    patrol_penalty: float
    weight_kg: float
    stamina: float
    uses: int


def _traverse_route(
    route: Route,
    route_name: str,
    breed_id: str,
    traits: tuple[str, ...],
    ability: str | None,
    cooldown_s: float | None,
    countermeasures: int,
    siblings_left: int,
    weight_kg: float,
    stamina: float,
    min_weight: float,
    stamina_cost: float,
    freedom_seconds: float,
    alert: int,
    patrol_rolls: tuple[float, float],
    cfg: dict[str, Any],
    legacy_full_id: bool = False,
) -> RouteTraversal:
    """Resolve two route obstacles, with the second planned 45 s after the first."""
    path_seconds = 90.0 if route_name != "detour" else 102.0
    route_noise = audible_noise = countermeasures * 20.0
    patrol_penalty = tactical_delay = 0.0
    uses = 0
    ready_at = 0.0
    native_trait = "T1" in traits and route.breed_id == breed_id and not legacy_full_id
    quick_action = native_trait and route_name in ("latch", "small_gap")
    time_penalty = 1.25 if "T2" in traits else 1.0
    noise_factor = 0.8 if "T2" in traits else 1.0
    if "T1" in traits and breed_id == "breed.pot_bellied" and route_name == "detour" and not legacy_full_id:
        # Ограниченный низкий профиль помогает в лазе, но мешает на высоком пороге.
        path_seconds += 3.0
    if native_trait and route_name == "latch":
        noise_factor *= 1.25

    ordinary_action_seconds = 9.6 if quick_action else 12.0
    ordinary_duration = path_seconds + countermeasures * 12.0 + 2 * ordinary_action_seconds * time_penalty
    tactical_pause = {"bait_call": 2.0, "feign_sleep": 8.0}.get(ability, 0.0)
    watch_chance = min(0.45, 0.15 + alert * 0.03 + countermeasures * 0.05)
    for obstacle, patrol_roll in enumerate(patrol_rolls):
        action_start = obstacle * 45.0 + tactical_delay
        if obstacle < countermeasures:
            # Preparation or bypass of the blocked object remains mandatory.
            path_seconds += 12.0
            action_start += 12.0
        action_seconds = ordinary_action_seconds
        action_noise = 20.0
        bait_noise = 0.0
        evades_patrol = False
        cost_weight = cfg["skill_weight_cost_kg"]
        use_ability = (
            ability is not None
            and cooldown_s is not None
            and action_start >= ready_at
            and stamina >= stamina_cost
            and weight_kg - cost_weight >= min_weight
            and (ability != "brace" or siblings_left > 1)
            and (
                not tactical_pause
                or ordinary_duration + tactical_delay + tactical_pause * time_penalty <= freedom_seconds
            )
        )
        if use_ability:
            if ability == route.native_ability and ability != "brace":
                action_seconds = min(action_seconds, 8.0)
                action_noise = route.ability_noise
            elif ability == "brace":
                action_seconds += 8.0
                action_noise += route.ability_noise
            elif tactical_pause:
                action_seconds += tactical_pause
                tactical_delay += tactical_pause * time_penalty
                if ability == "bait_call":
                    bait_noise = 40.0
                # Approximate patrol timing and line of sight per obstacle.
                # A call can reach a worker outside the short pass-by window.
                watching = patrol_roll < watch_chance
                patrol_window = 0.90 if bait_noise else 0.85
                evades_patrol = not watching and patrol_roll < patrol_window
                if evades_patrol:
                    patrol_penalty -= 0.06
                elif watching and bait_noise:
                    patrol_penalty += 0.06
            weight_kg -= cost_weight
            stamina -= stamina_cost
            uses += 1
            ready_at = action_start + action_seconds * time_penalty + cooldown_s
        path_seconds += action_seconds * time_penalty
        route_noise += (action_noise + bait_noise) * noise_factor
        if not evades_patrol:
            audible_noise += action_noise * noise_factor

    return RouteTraversal(
        path_seconds, route_noise, audible_noise, tactical_delay, patrol_penalty,
        weight_kg, stamina, uses,
    )


@dataclass
class _Party:
    free: int
    alert: int = 0
    lost: int = 0
    final_day_roll: float | None = None

    def replace_pig(self) -> bool:
        self.lost += 1
        if not self.free:
            return False
        self.free -= 1
        return True


def simulate_run(
    seed: int,
    policy: PolicySpec,
    breed: dict[str, Any],
    *,
    generation: int = 1,
    meta_mode: str = "full",
    litter_size: int = 1,
    players: int = 1,
    sire_trait: str = "neutral",
    ancestor_trait: str = "neutral",
    ability: str | None = "A",
    route: str = "common",
    farm_memory: tuple[str, ...] = (),
    q1_mode: bool = False,
    best_escape_stage: int = 0,
    cfg: dict[str, Any] = DEFAULT_CONFIG,
) -> RunResult:
    """Прогнать партию одной породы и политики с общей тревогой и помётом.

    Побег хотя бы одного игрока даёт успех партии. Остальные доигрывают
    до своего исхода. Забой и конец наблюдения — отдельные границы модели.

    Черты и способность передаются из уже открытого каталога. Одинаковые
    сид, политика и порода используют общие броски при смене поколения,
    режима и памяти. Повтор маршрута в памяти ставит вторую контрмеру.

    Q1-режим (`q1_mode=True`) выводит множители поколения и черт из
    `best_escape_stage` и набора черт (§13–14) вместо фиксированных 1.0
    конфига и считает очки единым целочисленным округлением. Рекорд
    учитывается во всех трёх режимах; `off` подавляет только черты.
    По умолчанию (M3) оба множителя берутся из конфига, как раньше.
    """
    if type(players) is not int or players not in range(1, 5) or litter_size < players:
        raise ValueError("Нужно 1–4 игрока и litter_size >= players")
    party = _Party(litter_size - players)
    active = [
        _play_days(seed, policy, breed, party, slot, players, generation, meta_mode,
                   sire_trait, ancestor_trait, ability, route, farm_memory,
                   q1_mode, best_escape_stage, cfg)
        for slot in range(players)
    ]
    # Один ход на игрока за день. При одновременных потерях приоритет по слоту.
    finished = []
    while active:
        tomorrow = []
        for player in active:
            try:
                next(player)
                tomorrow.append(player)
            except StopIteration as end:
                finished.append(end.value)
        active = tomorrow

    # Показатели тела и маршрута относятся к первому беглецу либо последнему
    # выжившему. Выбывание без замены завершает партию только по R24.
    representative = next((r for r in finished if r.outcome == "escape"), None)
    if representative is None:
        representative = next((r for r in reversed(finished) if r.outcome != "death"), finished[-1])
    return replace(representative, siblings_lost=party.lost, final_alert=party.alert,
                   real_minutes=max(r.real_minutes for r in finished))


def _play_days(
    seed: int, policy: PolicySpec, breed: dict[str, Any], party: _Party, slot: int,
    players: int, generation: int, meta_mode: str, sire_trait: str, ancestor_trait: str,
    ability: str | None, route: str, farm_memory: tuple[str, ...],
    q1_mode: bool, best_escape_stage: int, cfg: dict[str, Any],
) -> Generator[None, None, RunResult]:
    if meta_mode not in ("off", "reduced", "full"):
        raise ValueError(f"Неизвестный режим мета-прогрессии: {meta_mode}")
    if q1_mode:
        # Рекорд вне таблицы отклоняем до расчёта (§14, пределы R12).
        generation_mult_centi(best_escape_stage)
    if generation not in range(1, 11):
        raise ValueError("generation должен быть в диапазоне 1..10")
    if sire_trait not in TRAITS or ancestor_trait not in TRAITS:
        raise ValueError("Неизвестная наследственная черта")
    if ability is not None and ability not in ABILITIES:
        raise ValueError(f"Неизвестная способность: {ability}")
    if route not in ROUTES or len(farm_memory) > 2 or any(path not in ROUTES for path in farm_memory):
        raise ValueError("Нужен известный маршрут и не более двух записей памяти фермы")
    route_spec = ROUTES[route]
    if route_spec.allowed_sizes and breed["size_class"] not in route_spec.allowed_sizes:
        raise ValueError(f"Маршрут {route} недоступен для размера {breed['size_class']}")

    stream = policy.name if slot == 0 else f"{policy.name}:slot:{slot}"
    # В эталонном solo полные ID M3 не совпадали с короткими ID маршрутов.
    legacy_full_id = players == 1 and breed["id"] in BREED_ALIASES.values() and not breed.get("_short_alias")
    rng = random.Random(_derive_seed(seed, stream, breed["id"]))
    traits = _inherited_traits(sire_trait, ancestor_trait, generation, meta_mode, rng.random())
    if generation == 1 or meta_mode == "off":
        selected_ability = None
    elif ability == "A":
        selected_ability = next(
            (spec.native_ability for spec in ROUTES.values() if spec.breed_id == breed["id"] and not legacy_full_id),
            None,
        )
    else:
        selected_ability = ability
    route_ability = selected_ability
    if ability == "A" and selected_ability != route_spec.native_ability:
        route_ability = None
    cooldown = None
    if selected_ability is not None:
        cooldown = 60.0 if meta_mode == "reduced" else float(cfg["skill_cooldown_s"])
        if "T3" in traits:
            cooldown *= 1.25
    countermeasures = farm_memory.count(route)
    score_mult = float(breed["score_mult"]) * float(cfg["generation_mult"]) * float(cfg["trait_mult"])
    if q1_mode:
        # Q1: множители выводятся из черт и рекорда, а не из конфига.
        breed_mult_centi = round(float(breed["score_mult"]) * 100)
        q1_generation_centi = generation_mult_centi(best_escape_stage)
        q1_trait_centi = trait_mult_centi(traits, meta_mode)

    weight_scale = float(breed["weight_scale"])
    slaughter_limit = float(cfg["slaughter_weight_kg"]) * weight_scale
    weight_kg = float(cfg["birth_weight_kg"]) * weight_scale
    satiety, fatigue, stamina, noise = 55.0, 0.0, 100.0, 0.0
    peak_fatigue = peak_noise = elapsed_seconds = 0.0
    escape_attempts = playable_days = days_slept = 0
    ordinary_skills_used = ability_uses = 0
    route_seconds = route_noise = 0.0
    calendar_day = 1
    max_days = int(cfg["max_days"])

    phases = cfg["phases_seconds"]
    fpm = cfg["fatigue_per_minute"]
    base_day_seconds = sum(phases.values())
    after_cleaning = policy.after_cleaning_delay_s
    if not policy.sleep_enabled:
        after_cleaning = max(after_cleaning, cfg["no_sleep_observation_s"] - base_day_seconds)
    day_seconds = base_day_seconds + after_cleaning
    before_freedom = phases["feeding"] + phases["inspection"]
    before_freedom_fatigue = (phases["feeding"] * fpm["feeding"] + phases["inspection"] * fpm["inspection"]) / 60.0
    sprint_seconds = min(policy.sprint_seconds_per_day, phases["freedom"])
    base_fatigue_gain = (
        sum(phases[phase] * fpm[phase] for phase in phases)
        + after_cleaning * fpm["after_cleaning"]
    ) / 60.0
    noise_multiplier = float(breed["noise_mult"]) * (1.15 - 0.3 * policy.stealth_focus)

    def add_noise(rise: float) -> None:
        nonlocal noise, peak_noise
        noise += rise * noise_multiplier
        peak_noise = max(peak_noise, noise)
        if noise >= float(cfg["noise_alert_threshold"]):
            party.alert += 1
            noise *= 0.65

    def finish(outcome: str, cause: str | None = None) -> RunResult:
        score = 0.0
        if outcome == "escape":
            if q1_mode:
                score = float(q1_score(stage, "escape", breed_mult_centi,
                                       q1_generation_centi, q1_trait_centi, cfg=cfg))
            else:
                score = escape_score(stage, score_mult, cfg)
        elif outcome in ("death", "slaughter"):
            if q1_mode:
                score = float(q1_score(stage, outcome, breed_mult_centi,
                                       q1_generation_centi, q1_trait_centi, cfg=cfg))
            else:
                score = death_score(stage, score_mult, cfg)
        return RunResult(
            seed=seed,
            policy=policy.name,
            breed=breed["id"],
            generation=generation,
            meta_mode=meta_mode,
            outcome=outcome,
            death_cause=cause,
            end_stage=stage,
            calendar_day=calendar_day,
            playable_days=playable_days,
            real_minutes=round(elapsed_seconds / 60.0, 2),
            score=score,
            final_weight_kg=round(weight_kg, 2),
            final_fatigue=round(fatigue, 2),
            peak_fatigue=round(peak_fatigue, 2),
            final_noise=round(noise, 2),
            peak_noise=round(peak_noise, 2),
            final_alert=party.alert,
            siblings_lost=party.lost,
            escape_attempts=escape_attempts,
            countermeasures_active=len(farm_memory),
            days_slept=days_slept,
            ordinary_skills_used=ordinary_skills_used,
            route=route,
            traits=traits,
            ability=selected_ability,
            ability_cooldown_s=cooldown,
            ability_uses=ability_uses,
            route_seconds=round(route_seconds, 2),
            route_noise=round(route_noise, 2),
        )

    def lose_sibling(ref_weight: float, weight_roll: float, fatigue_roll: float) -> bool:
        nonlocal weight_kg, satiety, fatigue, stamina
        if party.replace_pig():
            weight_kg = ref_weight * (0.85 + 0.25 * weight_roll)
            satiety = 55.0
            fatigue = 5.0 + 20.0 * fatigue_roll
            stamina = 90.0
            return True
        return False

    # Fixed draws keep different policies for abilities and their control runs paired.
    def draw_day_events() -> tuple[float, ...]:
        return tuple(rng.random() for _ in range(9))

    day_events = draw_day_events()
    for stage in STAGES:
        stage_days_count = int(cfg["playable_days_per_stage"][stage - 1])
        win_start, win_end = STAGE_DAY_WINDOWS[stage]
        ref_weight = float(cfg["stage_ref_weight_kg"][stage - 1]) * weight_scale
        prev_ref = (
            float(cfg["birth_weight_kg"]) if stage == 1 else float(cfg["stage_ref_weight_kg"][stage - 2])
        ) * weight_scale
        per_day_target = max(weight_scale, ref_weight - prev_ref) / stage_days_count
        calendar_step = max(1, (win_end - win_start) // stage_days_count)

        for day_idx in range(stage_days_count):
            if calendar_day >= max_days:
                return finish("slaughter", "day_180_limit")
            playable_days += 1
            last_day = day_idx == stage_days_count - 1
            attempt_escape = last_day and stage >= policy.first_attempt_stage

            noise_roll, hazard_roll, escape_roll, fail_roll = day_events[:4]
            hazard_sibling, escape_sibling = day_events[5:7], day_events[7:9]

            weight_kg += per_day_target * 0.55 + policy.feed_portions_per_day * (
                per_day_target * 0.48 + float(cfg["feed_weight_gain_kg"]) * 0.15 * weight_scale
            )
            satiety = _clamp(
                satiety - float(cfg["daily_metabolism_satiety_loss"]) + policy.feed_portions_per_day * 32.0,
                0.0,
                100.0,
            )

            w_tier = _weight_tier(weight_kg, ref_weight, cfg)
            f_tier = _food_tier(satiety, cfg)
            w_mod, f_mod = cfg["weight"][w_tier], cfg["food"][f_tier]
            fatigue_multiplier = w_mod["fatigue"] * f_mod["fatigue"]
            if weight_kg >= slaughter_limit:
                elapsed_seconds += phases["feeding"]
                fatigue = min(cfg["fatigue_max"], fatigue + phases["feeding"] * fpm["feeding"] / 60 * fatigue_multiplier)
                peak_fatigue = max(peak_fatigue, fatigue)
                return finish("slaughter", "weight_limit")

            elapsed_seconds += before_freedom
            fatigue = min(cfg["fatigue_max"], fatigue + before_freedom_fatigue * fatigue_multiplier)
            fat_mod = _fatigue_tier(fatigue, cfg)
            stamina = min(100.0, stamina + 35.0 * w_mod["regen"] * f_mod["regen"] * fat_mod["regen"])
            effective_cost = w_mod["cost"] * f_mod["cost"] * fat_mod["cost"]
            min_weight = max(0.8 * weight_scale, ref_weight * 0.45)
            skill_w_cost = float(cfg["skill_weight_cost_kg"]) * weight_scale
            skill_s_cost = float(cfg["skill_stamina_cost"]) * effective_cost
            if "T3" in traits:
                skill_s_cost *= 0.8
            skills_used = 0
            for _ in range(policy.skills_per_day):
                if weight_kg - skill_w_cost < min_weight or stamina < skill_s_cost:
                    break
                weight_kg -= skill_w_cost
                stamina -= skill_s_cost
                skills_used += 1
            ordinary_skills_used += skills_used

            base_noise = skills_used * 14.0 + (8.0 if w_tier == "heavy" else 0.0) + noise_roll * 10.0
            freedom_elapsed = sprint_elapsed = stationary_seconds = 0.0
            if attempt_escape:
                ability_cost = skill_s_cost
                if "T1" in traits and route_spec.temperature == "cold" and breed["id"] == "breed.mangalica":
                    ability_cost *= 0.8
                patrol_rng = random.Random(_derive_seed(seed, f"{stream}:patrol:{stage}", breed["id"]))
                traversal = _traverse_route(
                    route_spec, route, breed["id"], traits, route_ability, cooldown,
                    countermeasures, party.free + 1, weight_kg, stamina, min_weight, ability_cost,
                    phases["freedom"], party.alert, (patrol_rng.random(), patrol_rng.random()), cfg, legacy_full_id,
                )
                if traversal.seconds <= phases["freedom"]:
                    freedom_elapsed = traversal.seconds
                    stationary_seconds = traversal.stationary_seconds
                    sprint_elapsed = min(sprint_seconds, freedom_elapsed - stationary_seconds)
                    route_seconds += freedom_elapsed
                    route_noise += traversal.noise
                    ability_uses += traversal.uses
                    weight_kg, stamina = traversal.weight_kg, traversal.stamina
                    elapsed_seconds += freedom_elapsed
                    fatigue = min(
                        cfg["fatigue_max"],
                        fatigue + (freedom_elapsed * fpm["freedom"] + sprint_elapsed * fpm["sprint_extra"])
                        / 60.0 * fatigue_multiplier,
                    )
                    peak_fatigue = max(peak_fatigue, fatigue)
                    add_noise(base_noise + sprint_elapsed * 0.28 + traversal.audible_noise)
                    base_noise = 0.0
                    escape_attempts += 1
                    fatigue_penalty = 0.06 if fatigue >= 70.0 else (0.02 if fatigue >= 40.0 else 0.0)
                    route_exposure_penalty = (freedom_elapsed - 114.0) / 600.0 + traversal.patrol_penalty
                    p_escape = _clamp(
                        cfg["escape_success_prob"][stage - 1] - party.alert * cfg["alert_fail_penalty"]
                        + breed["stealth_bonus"] - fatigue_penalty - route_exposure_penalty,
                        0.05,
                        0.98,
                    )
                    if escape_roll < p_escape:
                        return finish("escape")
                    if stage == STAGES[-1] and players == 1:
                        party.lost += 1
                        return finish("death", "escape_failed")
                    if stage == STAGES[-1] or fail_roll < cfg["fail_death_prob"][stage - 1]:
                        if not lose_sibling(ref_weight, *escape_sibling):
                            return finish("death", "escape_failed")
                    party.alert += 1

            elapsed_seconds += day_seconds - before_freedom - freedom_elapsed
            remaining_sprint = min(sprint_seconds, phases["freedom"] - stationary_seconds) - sprint_elapsed
            remaining_fatigue = base_fatigue_gain - before_freedom_fatigue + (
                remaining_sprint * fpm["sprint_extra"] - freedom_elapsed * fpm["freedom"]
            ) / 60.0
            fatigue = min(cfg["fatigue_max"], fatigue + remaining_fatigue * fatigue_multiplier)
            peak_fatigue = max(peak_fatigue, fatigue)
            if base_noise or remaining_sprint:
                add_noise(base_noise + remaining_sprint * 0.28)

            overweight_risk = max(0.0, weight_kg / ref_weight - cfg["overweight_cull_ratio"]) * 0.28
            fatigue_risk = 0.04 if fatigue >= 70.0 else (0.015 if fatigue >= 40.0 else 0.0)
            hungry_risk = 0.025 if f_tier == "hungry" else 0.0
            daily_death_prob = _clamp(
                cfg["base_death_prob"][stage - 1] / stage_days_count
                + party.alert * cfg["alert_death_penalty"] * 0.35
                + overweight_risk + fatigue_risk + hungry_risk - breed["stealth_bonus"] * 0.2,
                0.005,
                0.95,
            )
            if hazard_roll < daily_death_prob:
                if not lose_sibling(ref_weight, *hazard_sibling):
                    return finish("death", "caught_or_hazard")

            if not policy.sleep_enabled:
                return finish("observation_end")

            fatigue = max(0.0, fatigue - cfg["sleep_recovery"])
            noise *= cfg["noise_decay_per_sleep"]
            days_slept += 1
            # The compressed calendar advances at sleep boundaries only.
            next_day = win_start + (day_idx + 1) * calendar_step
            day_events = draw_day_events()
            opens_final_day = (stage == 4 and day_idx == stage_days_count - 2) or (
                stage == 3 and last_day and cfg["playable_days_per_stage"][-1] == 1
            )
            if opens_final_day:
                # The final shift can open on the slaughter date. Use its
                # reserved calendar draw before any actions in that shift.
                if party.final_day_roll is None:
                    party.final_day_roll = day_events[4]
                next_day = max(next_day, STAGE_DAY_WINDOWS[4][1] - 4 + int(party.final_day_roll * 7))
            yield
            calendar_day = min(max_days, max(calendar_day + 1, next_day))
            if calendar_day >= max_days:
                if opens_final_day:
                    stage = STAGES[-1]
                return finish("slaughter", "day_180_limit")

    # A policy that never attempts escape is still bounded by the model horizon.
    return finish("observation_end")


def summarize_group(runs: list[RunResult]) -> dict[str, Any]:
    """Свести статистику для пары (политика, порода)."""
    n = len(runs)
    scores = [r.score for r in runs]
    minutes = [r.real_minutes for r in runs]
    days = [r.calendar_day for r in runs]
    escapes = sum(1 for r in runs if r.outcome == "escape")
    slaughters = sum(1 for r in runs if r.outcome == "slaughter")
    observed = sum(1 for r in runs if r.outcome == "observation_end")
    mean_score = statistics.fmean(scores)
    mean_min = statistics.fmean(minutes)
    return {
        "policy": runs[0].policy,
        "breed": runs[0].breed,
        "runs": n,
        "escape_rate": round(escapes / n, 4),
        "slaughter_rate": round(slaughters / n, 4),
        "observation_end_rate": round(observed / n, 4),
        "mean_days_slept": round(statistics.fmean(r.days_slept for r in runs), 2),
        "mean_ability_uses": round(statistics.fmean(r.ability_uses for r in runs), 2),
        "mean_route_seconds": round(statistics.fmean(r.route_seconds for r in runs), 2),
        "mean_route_noise": round(statistics.fmean(r.route_noise for r in runs), 2),
        "mean_score": round(mean_score, 2),
        "median_score": round(statistics.median(scores), 2),
        "score_sd": round(statistics.pstdev(scores), 2),
        "max_score": round(max(scores), 2),
        "mean_minutes": round(mean_min, 2),
        "ev_per_minute": round(mean_score / mean_min if mean_min > 0 else 0.0, 3),
        "mean_calendar_day": round(statistics.fmean(days), 2),
        "median_calendar_day": round(statistics.median(days), 2),
        "mean_final_weight_kg": round(statistics.fmean(r.final_weight_kg for r in runs), 2),
        "mean_peak_fatigue": round(statistics.fmean(r.peak_fatigue for r in runs), 2),
        "mean_peak_noise": round(statistics.fmean(r.peak_noise for r in runs), 2),
        "mean_alert": round(statistics.fmean(r.final_alert for r in runs), 3),
        "stage_distribution": {
            str(s): round(sum(1 for r in runs if r.end_stage == s) / n, 4) for s in STAGES
        },
    }


def check_balance_invariants(summaries: list[dict[str, Any]]) -> list[str]:
    """Проверить базовые инварианты баланса (ЗР-10: ни одна политика не доминирует абсолютно)."""
    errors: list[str] = []
    by_breed: dict[str, dict[str, dict[str, Any]]] = {}
    for row in summaries:
        by_breed.setdefault(row["breed"], {})[row["policy"]] = row

    for breed_id, pol_map in by_breed.items():
        if "P1_early_stage1" in pol_map and "P4_full_path_stage4" in pol_map:
            p1 = pol_map["P1_early_stage1"]
            p4 = pol_map["P4_full_path_stage4"]
            if p4["mean_score"] <= p1["mean_score"]:
                errors.append(f"{breed_id}: P4 mean_score ({p4['mean_score']}) <= P1 ({p1['mean_score']})")
            if p4["mean_minutes"] <= p1["mean_minutes"]:
                errors.append(f"{breed_id}: P4 mean_minutes ({p4['mean_minutes']}) <= P1 ({p1['mean_minutes']})")
            if p4["score_sd"] <= p1["score_sd"]:
                errors.append(f"{breed_id}: P4 score_sd ({p4['score_sd']}) <= P1 ({p1['score_sd']})")
    return errors


def run_benchmark(
    *,
    seeds_count: int = 1000,
    base_seed: int = 0,
    policy_names: list[str] | None = None,
    breed_ids: list[str] | None = None,
    generation: int = 1,
    meta_mode: str = "full",
    litter_size: int = 1,
    players: int = 1,
    sire_trait: str = "neutral",
    ancestor_trait: str = "neutral",
    ability: str | None = "A",
    route: str = "common",
    farm_memory: tuple[str, ...] = (),
    q1_mode: bool = False,
    best_escape_stage: int = 0,
    include_runs: bool = False,
    breeds_path: Path | None = DEFAULT_BREEDS_PATH,
) -> dict[str, Any]:
    """Запустить прогон модели на `seeds_count` сидах и вернуть детерминированный JSON-отчёт."""
    if seeds_count <= 0:
        raise ValueError("seeds_count должен быть > 0")
    breeds_catalog = load_breeds(breeds_path)
    selected_breeds = breed_ids or ["breed.landrace", "breed.mangalica"]
    selected_breeds = list(dict.fromkeys(BREED_ALIASES.get(b, b) for b in selected_breeds))
    for bid in selected_breeds:
        if bid not in breeds_catalog:
            raise ValueError(f"Неизвестная порода: {bid}")

    selected_policies = policy_names or list(POLICIES.keys())
    for pname in selected_policies:
        if pname not in POLICIES:
            raise ValueError(f"Неизвестная политика: {pname}")

    t0 = time.perf_counter()
    summaries: list[dict[str, Any]] = []
    all_runs: list[dict[str, Any]] = []

    exhausted = 0
    for pname in selected_policies:
        pol = POLICIES[pname]
        for bid in selected_breeds:
            breed = breeds_catalog[bid]
            group_runs = [
                simulate_run(
                    base_seed + idx,
                    pol,
                    breed,
                    generation=generation,
                    meta_mode=meta_mode,
                    litter_size=litter_size,
                    players=players,
                    sire_trait=sire_trait,
                    ancestor_trait=ancestor_trait,
                    ability=ability,
                    route=route,
                    farm_memory=farm_memory,
                    q1_mode=q1_mode,
                    best_escape_stage=best_escape_stage,
                )
                for idx in range(seeds_count)
            ]
            # Q6 §6: первая смерть без замены, даже если партнёр ещё жив.
            count = sum(r.siblings_lost > litter_size - players for r in group_runs)
            exhausted += count
            row = summarize_group(group_runs)
            if players > 1:
                row["pool_exhausted_count"] = count
                row["pool_exhaustion_rate"] = count / seeds_count
            summaries.append(row)
            if include_runs:
                all_runs.extend(asdict(r) for r in group_runs)

    elapsed_s = round(time.perf_counter() - t0, 4)
    invariant_errors = check_balance_invariants(summaries)
    canonical = json.dumps(summaries, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    result_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    report: dict[str, Any] = {
        "schema_version": 1,
        "model": "180-days-cycle-2.15",
        "params": {
            "seeds": seeds_count,
            "base_seed": base_seed,
            "policies": selected_policies,
            "breeds": selected_breeds,
            "generation": generation,
            "meta_mode": meta_mode,
            "litter_size": litter_size,
            "players": players,
            "sire_trait": sire_trait,
            "ancestor_trait": ancestor_trait,
            "ability": ability,
            "route": route,
            "farm_memory": list(farm_memory),
            "q1_mode": q1_mode,
            "best_escape_stage": best_escape_stage,
            "no_sleep_observation_s": DEFAULT_CONFIG["no_sleep_observation_s"],
            "max_farm_days": MAX_FARM_DAYS,
        },
        "timing": {
            "elapsed_seconds": elapsed_s,
            "total_simulated_runs": seeds_count * len(selected_policies) * len(selected_breeds),
            "budget_seconds": 60.0,
            "within_budget": elapsed_s <= 60.0,
        },
        "result_hash": result_hash,
        "balance_invariants_ok": len(invariant_errors) == 0,
        "balance_invariant_errors": invariant_errors,
        "summary": summaries,
    }
    report["pool_exhausted_count"] = exhausted
    report["pool_exhaustion_rate"] = exhausted / report["timing"]["total_simulated_runs"]
    if include_runs:
        report["runs"] = all_runs
    return report


def _format_summary_table(report: dict[str, Any]) -> str:
    lines = [
        f"Model: {report['model']} | seeds={report['params']['seeds']} | "
        f"runs={report['timing']['total_simulated_runs']} | "
        f"elapsed={report['timing']['elapsed_seconds']:.4f}s "
        f"(budget <= {report['timing']['budget_seconds']:.0f}s) | "
        f"hash={report['result_hash'][:16]}",
        f"players={report['params']['players']} pool_exhaustion_rate={report['pool_exhaustion_rate']:.6%}",
        "policy                 breed            P(esc)  P(obs)  EV/run  EV/min   days  wt_kg  fat_pk  noise_pk  alert",
    ]
    for row in report["summary"]:
        lines.append(
            f"{row['policy']:22s} {row['breed']:16s} "
            f"{row['escape_rate']:6.3f}  {row['observation_end_rate']:6.3f}  "
            f"{row['mean_score']:6.1f}  {row['ev_per_minute']:6.2f}  "
            f"{row['mean_calendar_day']:5.1f}  {row['mean_final_weight_kg']:5.1f}  "
            f"{row['mean_peak_fatigue']:6.1f}  {row['mean_peak_noise']:8.1f}  {row['mean_alert']:5.2f}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(
        prog="cycle_model.py",
        description="Числовая модель цикла 180 DAYS на Python с политиками игроков (задача 2.15).",
    )
    parser.add_argument("--seeds", type=int, default=1000, help="число сидов на каждую пару (политика, порода)")
    parser.add_argument("--base-seed", type=int, default=0, help="начальный сид")
    parser.add_argument("--policies", help="список политик через запятую")
    parser.add_argument("--breeds", help="список ID пород через запятую")
    parser.add_argument("--all-breeds", action="store_true", help="прогнать все известные породы")
    parser.add_argument("--generation", type=int, choices=range(1, 11), default=1, help="поколение G1..G10 (ЗР-12)")
    parser.add_argument("--meta-mode", choices=("off", "reduced", "full"), default="full", help="режим мета-прогресса")
    parser.add_argument("--sire-trait", choices=TRAITS, default="neutral", help="черта выбранного хряка")
    parser.add_argument("--ancestor-trait", choices=TRAITS, default="neutral", help="черта предка для броска 30%%")
    parser.add_argument("--ability", choices=(*ABILITIES, "none"), default="A", help="A породы, B, C или пустой слот")
    parser.add_argument("--route", choices=tuple(ROUTES), default="common", help="выбранный маршрут побега")
    parser.add_argument(
        "--farm-memory", action="append", choices=tuple(ROUTES), default=[],
        help="маршрут с контрмерой, до двух записей (можно повторить для двух препятствий)",
    )
    parser.add_argument("--players", type=int, default=1, help="число игроков одного помёта (1–4)")
    parser.add_argument("--litter-size", type=int, default=1, help="размер помёта / число сиблингов (Р9)")
    parser.add_argument(
        "--q1-mode", action="store_true",
        help="Q1-режим §13–14: множители поколения и черт из рекорда и черт, целочисленное округление очков",
    )
    parser.add_argument(
        "--best-escape-stage", type=int, default=0, choices=sorted(GENERATION_MULT_CENTI_TABLE),
        help="рекорд побега предыдущих помётов породы 0–4 (§14, только с --q1-mode)",
    )
    parser.add_argument("--include-runs", action="store_true", help="включить сырые исходы всех сидов в JSON")
    parser.add_argument("--json-out", type=Path, help="записать JSON-отчёт в файл")
    parser.add_argument("--format", choices=("json", "summary"), default="json", help="формат вывода на stdout")
    parser.add_argument("--check-bounds", action="store_true", help="вернуть код 1 при нарушении инвариантов или времени")
    args = parser.parse_args(argv)

    policy_list = [p.strip() for p in args.policies.split(",") if p.strip()] if args.policies else None
    if args.all_breeds:
        breed_list = sorted(load_breeds().keys())
    elif args.breeds:
        breed_list = [b.strip() for b in args.breeds.split(",") if b.strip()]
    else:
        breed_list = None

    try:
        report = run_benchmark(
            seeds_count=args.seeds,
            base_seed=args.base_seed,
            policy_names=policy_list,
            breed_ids=breed_list,
            generation=args.generation,
            meta_mode=args.meta_mode,
            litter_size=args.litter_size,
            players=args.players,
            sire_trait=args.sire_trait,
            ancestor_trait=args.ancestor_trait,
            ability=None if args.ability == "none" else args.ability,
            route=args.route,
            farm_memory=tuple(args.farm_memory),
            q1_mode=args.q1_mode,
            best_escape_stage=args.best_escape_stage,
            include_runs=args.include_runs,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.format == "summary":
        print(_format_summary_table(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))

    if args.check_bounds and (not report["timing"]["within_budget"] or not report["balance_invariants_ok"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
