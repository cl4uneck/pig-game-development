"""Recount M3 condition B12: generation log G1, G2, G2 with countermeasure.

Input JSON (one object):
  records: array of {seed, breed, generation, discovery, traitSource, ability,
    weightBefore, weightAfter, staminaBefore, staminaAfter, countermeasure,
    routeId, timeSeconds, noise}. Variant is derived: generation 1 without
    countermeasure is G1, generation 2 without it is G2, generation 2 with
    a countermeasure is G2+countermeasure. Breeds: large_white (trait
    broad_snout, ability lever), pot_bellied (low_profile, squeeze).
  chanceRuns: array of {seed, ancestorTraitApplied (bool)}.
  expectedChance, tolerance: set by the input itself; tolerance is never
    softened here. expectedChance must also equal the tunable
    lineage.ancestor_trait_chance. Optional expectedChanceRuns (default 1000).

Conventions (assumptions, see issue notes):
  traitSource: "neutral" for G1, "boar" for G2 variants (fixed scenario without
    the 30% ancestor trigger). R32: G2 time on the shared axis is
    min(G1 time * trait time mult, ability time), never their product; noise is
    base noise (ability noise if an ability is used, else G1 noise) times the
    trait noise_mult. The countermeasure record (splint for large_white, grate
    for pot_bellied; other names are rejected) has timeSeconds = full time:
    the R32 G2 action time plus the mandatory 12 s preparation/detour (ZR-12,
    design/breed-progression "Minimum spec 2.12"), and must not be quieter
    than G2. Tunables are read from content/tunables.

Exit codes: 0 PASS, 1 FAIL, 2 invalid input.
"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
BREEDS = {
    "large_white": {"trait": "broad_snout", "ability": "lever", "countermeasure": "splint",
                    "time_mult": ("trait", "broad_snout_latch_time_mult"),
                    "noise_mult": ("trait", "broad_snout_noise_mult")},
    "pot_bellied": {"trait": "low_profile", "ability": "squeeze", "countermeasure": "grate",
                    "time_mult": ("trait", "low_profile_small_gap_time_mult"),
                    "noise_mult": None},
}
# ZR-12: splint preparation / grate detour; not yet a tunable.
COUNTERMEASURE_EXTRA_S = Fraction(12)
VARIANTS = ("G1", "G2", "G2+countermeasure")
FIELDS = ("seed", "breed", "generation", "discovery", "traitSource", "ability",
          "weightBefore", "weightAfter", "staminaBefore", "staminaAfter",
          "countermeasure", "routeId", "timeSeconds", "noise")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def number(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where}: expected a number")
    return Fraction(str(value))


def identifier(value, where):
    if not ((isinstance(value, str) and value.strip()) or type(value) is int):
        raise ValueError(f"{where}: expected a nonempty string or integer ID")
    return value


def tunable(tunables_dir, group, name):
    path = Path(tunables_dir) / group / f"{name}.json"
    try:
        with path.open(encoding="utf-8") as file:
            return number(json.load(file)["value"], str(path))
    except (OSError, KeyError, json.JSONDecodeError) as error:
        raise ValueError(f"tunable {group}/{name}: {error}") from error


def load_tunables(tunables_dir):
    return {
        "lever_time": tunable(tunables_dir, "ability", "lever_time_s"),
        "squeeze_time": tunable(tunables_dir, "ability", "squeeze_time_s"),
        "lever_noise": tunable(tunables_dir, "ability", "lever_noise"),
        "squeeze_noise": tunable(tunables_dir, "ability", "squeeze_noise"),
        "weight_cost": tunable(tunables_dir, "ability", "weight_cost_kg"),
        "stamina_cost": tunable(tunables_dir, "ability", "stamina_cost"),
        "broad_snout_latch_time_mult": tunable(tunables_dir, "trait", "broad_snout_latch_time_mult"),
        "broad_snout_noise_mult": tunable(tunables_dir, "trait", "broad_snout_noise_mult"),
        "low_profile_small_gap_time_mult": tunable(tunables_dir, "trait", "low_profile_small_gap_time_mult"),
        "chance": tunable(tunables_dir, "lineage", "ancestor_trait_chance"),
    }


def parse_record(record, where):
    if not isinstance(record, dict):
        raise ValueError(f"{where}: expected object")
    for field in FIELDS:
        if field not in record:
            raise ValueError(f"{where}: missing field {field}")
    breed = record["breed"]
    if breed not in BREEDS:
        raise ValueError(f"{where}.breed: expected one of {sorted(BREEDS)}")
    generation = record["generation"]
    if type(generation) is not int or generation not in (1, 2):
        raise ValueError(f"{where}.generation: expected 1 or 2")
    identifier(record["seed"], f"{where}.seed")
    identifier(record["routeId"], f"{where}.routeId")
    for field in ("discovery", "ability", "countermeasure"):
        value = record[field]
        if value is not None and not (isinstance(value, str) and value.strip()):
            raise ValueError(f"{where}.{field}: expected null or a nonempty string")
    if not (isinstance(record["traitSource"], str) and record["traitSource"].strip()):
        raise ValueError(f"{where}.traitSource: expected a nonempty string")
    nums = {f: number(record[f], f"{where}.{f}") for f in
            ("weightBefore", "weightAfter", "staminaBefore", "staminaAfter", "timeSeconds", "noise")}
    if generation == 1:
        variant = "G1"
        if record["countermeasure"] is not None:
            raise ValueError(f"{where}: generation 1 cannot have a countermeasure")
    else:
        variant = "G2" if record["countermeasure"] is None else "G2+countermeasure"
    return breed, variant, nums


def fmt(value):
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"


def check_breed(breed, group, tun, reasons):
    spec = BREEDS[breed]
    missing = [v for v in VARIANTS if v not in group]
    if missing:
        reasons.append(f"{breed}: missing records {missing}")
        return
    g1, g2, cm = (group[v] for v in VARIANTS)
    for v in VARIANTS[1:]:
        for field in ("seed", "routeId"):
            if group[v][0][field] != g1[0][field]:
                reasons.append(f"{breed}: {v} {field} differs from G1")
    if g1[0]["traitSource"] != "neutral" or g1[0]["ability"] is not None:
        reasons.append(f"{breed}: G1 must use the neutral trait and no ability")
    for v in VARIANTS[1:]:
        raw = group[v][0]
        if raw["traitSource"] != "boar":
            reasons.append(f"{breed}: {v} traitSource must be boar (fixed scenario without ancestor trigger)")
        if raw["ability"] != spec["ability"]:
            reasons.append(f"{breed}: {v} ability must be {spec['ability']}")
        if not raw["discovery"]:
            reasons.append(f"{breed}: {v} has no discovery")
    for v in VARIANTS:
        raw, n = group[v]
        used = raw["ability"] is not None
        want_weight = tun["weight_cost"] if used else Fraction(0)
        want_stamina = tun["stamina_cost"] if used else Fraction(0)
        if n["weightBefore"] - n["weightAfter"] != want_weight:
            reasons.append(f"{breed}: {v} weight delta is not {fmt(want_weight)}")
        if n["staminaBefore"] - n["staminaAfter"] != want_stamina:
            reasons.append(f"{breed}: {v} stamina delta is not {fmt(want_stamina)}")
    # R32: one axis, minimum allowed time, not the product; trait noise cost kept.
    n1, n2, ncm = g1[1], g2[1], cm[1]
    time_mult = tun[spec["time_mult"][1]]
    ability_time = tun[f"{spec['ability']}_time"]
    expected_time = min(n1["timeSeconds"] * time_mult, ability_time)
    if n2["timeSeconds"] > n1["timeSeconds"]:
        reasons.append(f"{breed}: G2 time {fmt(n2['timeSeconds'])} exceeds G1 time {fmt(n1['timeSeconds'])}")
    if n2["timeSeconds"] != expected_time:
        reasons.append(f"{breed}: G2 time {fmt(n2['timeSeconds'])} is not the minimum {fmt(expected_time)} "
                       f"(G1 x trait mult {fmt(n1['timeSeconds'] * time_mult)}, ability {fmt(ability_time)}); not the product")
    noise_mult = tun[spec["noise_mult"][1]] if spec["noise_mult"] else Fraction(1)
    expected_noise = tun[f"{spec['ability']}_noise"] * noise_mult
    if n2["noise"] != expected_noise:
        reasons.append(f"{breed}: G2 noise {fmt(n2['noise'])} is not ability noise x trait noise_mult = {fmt(expected_noise)}")
    if cm[0]["countermeasure"] != spec["countermeasure"]:
        reasons.append(f"{breed}: unknown countermeasure {cm[0]['countermeasure']!r}, expected {spec['countermeasure']}")
    expected_cm = expected_time + COUNTERMEASURE_EXTRA_S
    if ncm["timeSeconds"] != expected_cm:
        reasons.append(f"{breed}: countermeasure time {fmt(ncm['timeSeconds'])} is not G2 action {fmt(expected_time)} "
                       f"+ {fmt(COUNTERMEASURE_EXTRA_S)} s preparation/detour = {fmt(expected_cm)}")
    if ncm["noise"] < n2["noise"]:
        reasons.append(f"{breed}: countermeasure record is quieter than G2")
    return {"G1": fmt(n1["timeSeconds"]), "G2": fmt(n2["timeSeconds"]),
            "G2+countermeasure": fmt(ncm["timeSeconds"])}


def recount(data, tunables_dir=ROOT / "content" / "tunables"):
    if not isinstance(data, dict):
        raise ValueError("input must be an object")
    records, runs = data.get("records"), data.get("chanceRuns")
    if not isinstance(records, list) or not records:
        raise ValueError("records must be a nonempty list")
    if not isinstance(runs, list) or not runs:
        raise ValueError("chanceRuns must be a nonempty list")
    tun = load_tunables(tunables_dir)
    groups, reasons = {}, []
    for index, record in enumerate(records):
        breed, variant, nums = parse_record(record, f"records[{index}]")
        if variant in groups.setdefault(breed, {}):
            raise ValueError(f"records[{index}]: duplicate {breed} {variant}")
        groups[breed][variant] = (record, nums)
    times = {}
    for breed in BREEDS:
        result = check_breed(breed, groups.get(breed, {}), tun, reasons) if breed in groups else None
        if breed not in groups:
            reasons.append(f"{breed}: missing records {list(VARIANTS)}")
        times[breed] = result
    count = data.get("expectedChanceRuns", 1000)
    if type(count) is not int or count <= 0:
        raise ValueError("expectedChanceRuns must be a positive integer")
    if len(runs) != count:
        raise ValueError(f"chanceRuns must contain exactly {count} runs")
    seen, applied = set(), 0
    for index, run in enumerate(runs):
        where = f"chanceRuns[{index}]"
        if not isinstance(run, dict):
            raise ValueError(f"{where}: expected object")
        seed = identifier(run.get("seed"), f"{where}.seed")
        if seed in seen:
            raise ValueError(f"{where}: duplicate seed {seed!r}")
        seen.add(seed)
        if type(run.get("ancestorTraitApplied")) is not bool:
            raise ValueError(f"{where}.ancestorTraitApplied: expected boolean")
        applied += run["ancestorTraitApplied"]
    if "expectedChance" not in data or "tolerance" not in data:
        raise ValueError("expectedChance and tolerance are required in the input")
    expected = number(data["expectedChance"], "expectedChance")
    tolerance = number(data["tolerance"], "tolerance")
    if not 0 <= expected <= 1 or tolerance < 0:
        raise ValueError("expectedChance must be in [0, 1] and tolerance >= 0")
    observed = Fraction(applied, len(runs))
    if expected != tun["chance"]:
        reasons.append(f"expectedChance {fmt(expected)} differs from tunable lineage.ancestor_trait_chance {fmt(tun['chance'])}")
    if abs(observed - expected) > tolerance:
        reasons.append(f"observed chance {fmt(observed)} is outside {fmt(expected)} +/- {fmt(tolerance)}")
    return {"status": "FAIL" if reasons else "PASS", "times": times,
            "chance_applied": applied, "chance_runs": len(runs),
            "observed_chance": fmt(observed), "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("report", type=Path)
    parser.add_argument("--tunables-dir", type=Path, default=ROOT / "content" / "tunables")
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object,
                             parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid number {value}")))
        result = recount(data, args.tunables_dir)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
