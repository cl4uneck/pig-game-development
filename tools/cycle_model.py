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
from dataclasses import asdict, dataclass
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
    "stage_minutes": [9.0, 11.0, 13.0, 18.0],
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
    "large_white": {
        "id": "large_white",
        "size_class": "large",
        "score_mult": 1.0,
        "weight_scale": 1.1,
        "noise_mult": 1.1,
        "stealth_bonus": 0.0,
    },
    "pot_bellied": {
        "id": "pot_bellied",
        "size_class": "small",
        "score_mult": 1.1,
        "weight_scale": 0.65,
        "noise_mult": 0.88,
        "stealth_bonus": 0.03,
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
    outcome: str  # "escape" | "death" | "slaughter"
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
    return breeds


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


def _countermeasure_count(generation: int, meta_mode: str) -> int:
    if generation <= 1 or meta_mode == "off":
        return 0
    return min(generation - 1, 2)


def _derive_seed(seed: int, policy_name: str, breed_id: str, generation: int, meta_mode: str) -> int:
    payload = f"{seed}|{policy_name}|{breed_id}|{generation}|{meta_mode}".encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "little")


def simulate_run(
    seed: int,
    policy: PolicySpec,
    breed: dict[str, Any],
    *,
    generation: int = 1,
    meta_mode: str = "full",
    litter_size: int = 1,
    cfg: dict[str, Any] = DEFAULT_CONFIG,
) -> RunResult:
    """Прогнать один детерминированный забег модели цикла 180 дней."""
    if meta_mode not in ("off", "reduced", "full"):
        raise ValueError(f"Неизвестный режим мета-прогрессии: {meta_mode}")
    if litter_size < 1:
        raise ValueError("litter_size должен быть >= 1")

    rng = random.Random(_derive_seed(seed, policy.name, breed["id"], generation, meta_mode))
    countermeasures = _countermeasure_count(generation, meta_mode)
    has_ability = generation > 1 and meta_mode != "off"
    trait_mult = float(cfg["trait_mult"])
    generation_mult = float(cfg["generation_mult"])
    score_mult = float(breed["score_mult"]) * generation_mult * trait_mult

    weight_scale = float(breed["weight_scale"])
    slaughter_limit = float(cfg["slaughter_weight_kg"]) * weight_scale
    weight_kg = float(cfg["birth_weight_kg"]) * weight_scale
    satiety = 55.0
    fatigue = 0.0
    stamina = 100.0
    noise = 0.0
    alert = 0

    peak_fatigue = 0.0
    peak_noise = 0.0
    siblings_left = litter_size
    siblings_lost = 0
    escape_attempts = 0
    playable_days = 0
    calendar_day = 0
    real_minutes = 0.0
    max_days = int(cfg["max_days"])

    phases = cfg["phases_seconds"]
    fpm = cfg["fatigue_per_minute"]
    base_day_seconds = sum(phases.values())

    for stage in STAGES:
        stage_days_count = int(cfg["playable_days_per_stage"][stage - 1])
        win_start, win_end = STAGE_DAY_WINDOWS[stage]
        ref_weight = float(cfg["stage_ref_weight_kg"][stage - 1]) * weight_scale
        prev_ref = (
            float(cfg["birth_weight_kg"]) * weight_scale
            if stage == 1
            else float(cfg["stage_ref_weight_kg"][stage - 2]) * weight_scale
        )
        target_stage_gain = max(1.0 * weight_scale, ref_weight - prev_ref)
        per_day_target = target_stage_gain / max(stage_days_count, 1)
        calendar_step = max(1, (win_end - win_start) // max(stage_days_count, 1))
        stage_min_per_day = float(cfg["stage_minutes"][stage - 1]) / max(stage_days_count, 1)

        for day_idx in range(stage_days_count):
            playable_days += 1
            calendar_day = min(max_days, win_start + (day_idx + 1) * calendar_step)
            if stage == 4 and day_idx == stage_days_count - 1:
                calendar_day = min(max_days, max(calendar_day, win_end - 4 + rng.randint(0, 6)))

            # 1) Кормление и естественный набор веса (Р1, ЗР-11)
            weight_kg += (
                per_day_target * 0.55
                + policy.feed_portions_per_day * (per_day_target * 0.48 + float(cfg["feed_weight_gain_kg"]) * 0.15 * weight_scale)
            )
            satiety = _clamp(
                satiety - float(cfg["daily_metabolism_satiety_loss"]) + policy.feed_portions_per_day * 32.0,
                0.0,
                100.0,
            )

            # 2) Определение порогов веса, сытости и усталости (ЗР-11)
            w_tier = _weight_tier(weight_kg, ref_weight, cfg)
            f_tier = _food_tier(satiety, cfg)
            w_mod = cfg["weight"][w_tier]
            f_mod = cfg["food"][f_tier]

            base_fatigue_gain = (
                phases["feeding"] * fpm["feeding"]
                + phases["inspection"] * fpm["inspection"]
                + phases["freedom"] * fpm["freedom"]
                + phases["cleaning"] * fpm["cleaning"]
                + policy.after_cleaning_delay_s * fpm["after_cleaning"]
                + policy.sprint_seconds_per_day * fpm["sprint_extra"]
            ) / 60.0
            fatigue = min(float(cfg["fatigue_max"]), fatigue + base_fatigue_gain * w_mod["fatigue"] * f_mod["fatigue"])
            if fatigue > peak_fatigue:
                peak_fatigue = fatigue

            fat_mod = _fatigue_tier(fatigue, cfg)
            effective_regen = 1.0 * w_mod["regen"] * f_mod["regen"] * fat_mod["regen"]
            effective_cost = 1.0 * w_mod["cost"] * f_mod["cost"] * fat_mod["cost"]
            stamina = _clamp(stamina + 35.0 * effective_regen, 0.0, 100.0)

            # 3) Навыки и способности за вес/стамину (ЗР-12)
            skills_used = 0
            skill_w_cost = float(cfg["skill_weight_cost_kg"]) * weight_scale
            skill_s_cost = float(cfg["skill_stamina_cost"]) * effective_cost
            cooldown_factor = 1.0 if meta_mode != "reduced" else 0.7
            target_skills = int(round(policy.skills_per_day * cooldown_factor))
            for _ in range(target_skills):
                if weight_kg - skill_w_cost >= max(0.8 * weight_scale, ref_weight * 0.45) and stamina >= skill_s_cost:
                    weight_kg -= skill_w_cost
                    stamina -= skill_s_cost
                    skills_used += 1

            # 4) Шум и тревога фермы (Р17, Р18, ЗР-12)
            day_noise = (
                (policy.sprint_seconds_per_day * 0.28)
                + skills_used * (18.0 if has_ability else 14.0)
                + countermeasures * 5.0
                + (8.0 if w_tier == "heavy" else 0.0)
                + (10.0 if not policy.sleep_enabled else 0.0)
                + rng.uniform(0.0, 10.0)
            ) * float(breed["noise_mult"]) * (1.15 - 0.3 * policy.stealth_focus)
            noise = max(0.0, noise + day_noise)
            if noise > peak_noise:
                peak_noise = noise

            if noise >= float(cfg["noise_alert_threshold"]):
                alert += 1
                noise *= 0.65

            day_minutes = stage_min_per_day * ((base_day_seconds + policy.after_cleaning_delay_s + countermeasures * 12.0) / base_day_seconds)
            real_minutes += day_minutes

            # 5) Проверка порога убоя / 180 дней / гибели дня (Р8, ЗР-10)
            overweight_ratio = weight_kg / max(ref_weight, 0.1)
            slaughter_hit = weight_kg >= slaughter_limit or calendar_day >= max_days
            overweight_risk = max(0.0, overweight_ratio - float(cfg["overweight_cull_ratio"])) * 0.28
            fatigue_risk = 0.04 if fatigue >= 70.0 else (0.015 if fatigue >= 40.0 else 0.0)
            hungry_risk = 0.025 if f_tier == "hungry" else 0.0
            daily_death_prob = _clamp(
                (float(cfg["base_death_prob"][stage - 1]) / stage_days_count)
                + alert * float(cfg["alert_death_penalty"]) * 0.35
                + overweight_risk
                + fatigue_risk
                + hungry_risk
                + (0.45 if slaughter_hit else 0.0)
                - float(breed["stealth_bonus"]) * 0.2,
                0.005,
                0.95,
            )

            if rng.random() < daily_death_prob:
                siblings_left -= 1
                siblings_lost += 1
                cause = "slaughter" if slaughter_hit or overweight_risk > 0.05 else "caught_or_hazard"
                if siblings_left <= 0:
                    return RunResult(
                        seed=seed,
                        policy=policy.name,
                        breed=breed["id"],
                        generation=generation,
                        meta_mode=meta_mode,
                        outcome="slaughter" if cause == "slaughter" else "death",
                        death_cause=cause,
                        end_stage=stage,
                        calendar_day=calendar_day,
                        playable_days=playable_days,
                        real_minutes=round(real_minutes, 2),
                        score=death_score(stage, score_mult, cfg),
                        final_weight_kg=round(weight_kg, 2),
                        final_fatigue=round(fatigue, 2),
                        peak_fatigue=round(peak_fatigue, 2),
                        final_noise=round(noise, 2),
                        peak_noise=round(peak_noise, 2),
                        final_alert=alert,
                        siblings_lost=siblings_lost,
                        escape_attempts=escape_attempts,
                        countermeasures_active=countermeasures,
                    )
                # Эстафета помёта (Р9): сиблинг продолжает с собственным состоянием
                weight_kg = ref_weight * rng.uniform(0.85, 1.1)
                satiety = 55.0
                fatigue = rng.uniform(5.0, 25.0)
                stamina = 90.0

            # 6) Сон и ночное сохранение (ЗР-11, Р6, Р13)
            if policy.sleep_enabled:
                fatigue = max(0.0, fatigue - float(cfg["sleep_recovery"]))
                noise *= float(cfg["noise_decay_per_sleep"])
            else:
                # Отказ от сна удерживает усталость и повышает остаточный шум
                noise *= 0.8

        # Конец стадии: попытка побега по политике (ЗР-10)
        if stage >= policy.first_attempt_stage:
            escape_attempts += 1
            prep_bonus = (0.04 if has_ability else 0.0) + float(breed["stealth_bonus"])
            fatigue_penalty = 0.06 if fatigue >= 70.0 else (0.02 if fatigue >= 40.0 else 0.0)
            p_escape = _clamp(
                float(cfg["escape_success_prob"][stage - 1])
                - alert * float(cfg["alert_fail_penalty"])
                + prep_bonus
                - fatigue_penalty
                - countermeasures * 0.02,
                0.05,
                0.98,
            )
            if rng.random() < p_escape:
                return RunResult(
                    seed=seed,
                    policy=policy.name,
                    breed=breed["id"],
                    generation=generation,
                    meta_mode=meta_mode,
                    outcome="escape",
                    death_cause=None,
                    end_stage=stage,
                    calendar_day=calendar_day,
                    playable_days=playable_days,
                    real_minutes=round(real_minutes, 2),
                    score=escape_score(stage, score_mult, cfg),
                    final_weight_kg=round(weight_kg, 2),
                    final_fatigue=round(fatigue, 2),
                    peak_fatigue=round(peak_fatigue, 2),
                    final_noise=round(noise, 2),
                    peak_noise=round(peak_noise, 2),
                    final_alert=alert,
                    siblings_lost=siblings_lost,
                    escape_attempts=escape_attempts,
                    countermeasures_active=countermeasures,
                )

            # Провал попытки побега: смерть с вероятностью fail_death_prob[s] или возврат + тревога
            if rng.random() < float(cfg["fail_death_prob"][stage - 1]):
                siblings_left -= 1
                siblings_lost += 1
                if siblings_left <= 0:
                    return RunResult(
                        seed=seed,
                        policy=policy.name,
                        breed=breed["id"],
                        generation=generation,
                        meta_mode=meta_mode,
                        outcome="death",
                        death_cause="escape_failed",
                        end_stage=stage,
                        calendar_day=calendar_day,
                        playable_days=playable_days,
                        real_minutes=round(real_minutes, 2),
                        score=death_score(stage, score_mult, cfg),
                        final_weight_kg=round(weight_kg, 2),
                        final_fatigue=round(fatigue, 2),
                        peak_fatigue=round(peak_fatigue, 2),
                        final_noise=round(noise, 2),
                        peak_noise=round(peak_noise, 2),
                        final_alert=alert,
                        siblings_lost=siblings_lost,
                        escape_attempts=escape_attempts,
                        countermeasures_active=countermeasures,
                    )
                weight_kg = ref_weight * rng.uniform(0.85, 1.1)
                satiety = 55.0
                fatigue = rng.uniform(10.0, 30.0)
            alert += 1

    # Запасной выход после 4 стадий (достигнут предел 180 дней)
    return RunResult(
        seed=seed,
        policy=policy.name,
        breed=breed["id"],
        generation=generation,
        meta_mode=meta_mode,
        outcome="slaughter",
        death_cause="day_180_limit",
        end_stage=4,
        calendar_day=max_days,
        playable_days=playable_days,
        real_minutes=round(real_minutes, 2),
        score=death_score(4, score_mult, cfg),
        final_weight_kg=round(weight_kg, 2),
        final_fatigue=round(fatigue, 2),
        peak_fatigue=round(peak_fatigue, 2),
        final_noise=round(noise, 2),
        peak_noise=round(peak_noise, 2),
        final_alert=alert,
        siblings_lost=siblings_lost,
        escape_attempts=escape_attempts,
        countermeasures_active=countermeasures,
    )


def summarize_group(runs: list[RunResult]) -> dict[str, Any]:
    """Свести статистику для пары (политика, порода)."""
    n = len(runs)
    scores = [r.score for r in runs]
    minutes = [r.real_minutes for r in runs]
    days = [r.calendar_day for r in runs]
    escapes = sum(1 for r in runs if r.outcome == "escape")
    slaughters = sum(1 for r in runs if r.outcome == "slaughter")
    mean_score = statistics.fmean(scores)
    mean_min = statistics.fmean(minutes)
    return {
        "policy": runs[0].policy,
        "breed": runs[0].breed,
        "runs": n,
        "escape_rate": round(escapes / n, 4),
        "slaughter_rate": round(slaughters / n, 4),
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
    include_runs: bool = False,
    breeds_path: Path | None = DEFAULT_BREEDS_PATH,
) -> dict[str, Any]:
    """Запустить прогон модели на `seeds_count` сидах и вернуть детерминированный JSON-отчёт."""
    if seeds_count <= 0:
        raise ValueError("seeds_count должен быть > 0")
    breeds_catalog = load_breeds(breeds_path)
    selected_breeds = breed_ids or ["breed.landrace", "breed.mangalica"]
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
                )
                for idx in range(seeds_count)
            ]
            summaries.append(summarize_group(group_runs))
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
        "policy                 breed            P(esc)  EV/run  EV/min   days  wt_kg  fat_pk  noise_pk  alert",
    ]
    for row in report["summary"]:
        lines.append(
            f"{row['policy']:22s} {row['breed']:16s} "
            f"{row['escape_rate']:6.3f}  {row['mean_score']:6.1f}  {row['ev_per_minute']:6.2f}  "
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
    parser.add_argument("--generation", type=int, default=1, help="поколение G1..G10 (ЗР-12)")
    parser.add_argument("--meta-mode", choices=("off", "reduced", "full"), default="full", help="режим мета-прогресса")
    parser.add_argument("--litter-size", type=int, default=1, help="размер помёта / число сиблингов (Р9)")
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

    report = run_benchmark(
        seeds_count=args.seeds,
        base_seed=args.base_seed,
        policy_names=policy_list,
        breed_ids=breed_list,
        generation=args.generation,
        meta_mode=args.meta_mode,
        litter_size=args.litter_size,
        include_runs=args.include_runs,
    )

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
