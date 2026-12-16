"""Recount M3 B11 from a normalized T0 report and an independent settings snapshot.

Usage: python tools/recount/m3_score_tag.py REPORT.json SETTINGS.json

SETTINGS is an object containing base_escape_score, stage_mult {"stage1": number},
death_score_factor, breed_mult {breed ID: number, breed ID: number},
generation_mult and trait_mult. The two breed IDs come from this snapshot, and
each breed multiplier must be >= 1.

REPORT is an object with nonempty manifest and runs arrays. Manifest entries are
the planned stage-1 results: {seed, breed, outcome, stage}. A seed is an integer
or nonempty string, breed is a nonempty string, outcome is "escape" or "death",
and stage is an integer. The key (seed, breed, outcome) must appear once in the
manifest and once in runs. Each breed must have both outcomes in the manifest.

Each run has the same four fields from the T0 log, its logged raw_score, and a
tag object from the displayed breakdown. The tag has stage, outcome,
base_escape_score, stage_mult, outcome_factor (1 for escape), breed_mult,
generation_mult, trait_mult, total_player_mult, stage_clear_bonus and
full_path_bonus (both 0 on stage 1), and raw_score before presentation rounding.
Use JSON numbers for score components and totals. Normalize to these tag fields
before calling the CLI. Keep the report's log, tag and planned manifest values
independent of the settings snapshot.

Exit codes: 0 PASS, 1 valid evidence that fails B11, 2 invalid JSON or structure.
"""

import argparse
from decimal import Decimal, DecimalException, Inexact, MAX_EMAX, MIN_EMIN, localcontext
import json
from pathlib import Path
import sys


OUTCOMES = ("escape", "death")
PLAYER_FACTORS = ("breed_mult", "generation_mult", "trait_mult")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"invalid number {value}")


def load_json(path):
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file, object_pairs_hook=unique_object, parse_float=Decimal,
                             parse_constant=invalid_constant)
    except (OSError, ValueError, DecimalException, RecursionError) as error:
        raise ValueError(f"{path}: {error}") from error


def object_value(value, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where}: expected object")
    return value


def rows(value, where):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where}: expected nonempty array")
    return value


def number(value, where):
    if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
        raise ValueError(f"{where}: expected finite JSON number")
    return Decimal(value)


def identifier(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: expected nonempty string")
    return value


def stage_value(record, where):
    stage = record.get("stage")
    if type(stage) is not int:
        raise ValueError(f"{where}.stage: expected integer")
    return stage


def outcome_value(record, where):
    outcome = record.get("outcome")
    if outcome not in OUTCOMES:
        raise ValueError(f"{where}.outcome: expected escape or death")
    return outcome


def case_key(record, where):
    seed = record.get("seed")
    if type(seed) is not int:
        identifier(seed, f"{where}.seed")
    return seed, identifier(record.get("breed"), f"{where}.breed"), outcome_value(record, where)


def exact_product(*factors):
    with localcontext(prec=sum(len(factor.as_tuple().digits) for factor in factors),
                      Emax=MAX_EMAX, Emin=MIN_EMIN, clamp=0) as context:
        context.traps[Inexact] = True
        result = factors[0]
        for factor in factors[1:]:
            result *= factor
        return result


def compare(actual, expected, where, reasons):
    if actual != expected:
        reasons.append(f"{where}: expected {expected}, got {actual}")


def read_settings(settings):
    settings = object_value(settings, "settings")
    values = {
        key: number(settings.get(key), f"settings.{key}")
        for key in ("base_escape_score", "death_score_factor", "generation_mult", "trait_mult")
    }
    stages = object_value(settings.get("stage_mult"), "settings.stage_mult")
    values["stage_mult"] = number(stages.get("stage1"), "settings.stage_mult.stage1")
    breeds = object_value(settings.get("breed_mult"), "settings.breed_mult")
    if len(breeds) != 2:
        raise ValueError("settings.breed_mult: expected exactly two breeds")
    breed_multipliers = {}
    for breed, value in breeds.items():
        identifier(breed, "settings.breed_mult key")
        where = f"settings.breed_mult.{breed}"
        multiplier = number(value, where)
        if multiplier < 1:
            raise ValueError(f"{where}: expected multiplier >= 1, got {multiplier}")
        breed_multipliers[breed] = multiplier
    values["breed_mult"] = breed_multipliers
    return values


def read_manifest(manifest, breeds, reasons):
    expected = set()
    combinations = set()
    for index, record in enumerate(rows(manifest, "manifest")):
        where = f"manifest[{index}]"
        record = object_value(record, where)
        key = case_key(record, where)
        _, breed, outcome = key
        compare(stage_value(record, where), 1, f"{where}.stage", reasons)
        if key in expected:
            reasons.append(f"{where}: duplicate manifest entry {key!r}")
        expected.add(key)
        combinations.add((breed, outcome))
        if breed not in breeds:
            reasons.append(f"{where}: breed {breed!r} missing from settings")
    for breed in breeds:
        for outcome in OUTCOMES:
            if (breed, outcome) not in combinations:
                reasons.append(f"missing manifest combination: {breed} / {outcome}")
    return expected


def score_breakdown(settings, breed, outcome):
    components = {
        "base_escape_score": settings["base_escape_score"],
        "stage_mult": settings["stage_mult"],
        "outcome_factor": settings["death_score_factor"] if outcome == "death" else Decimal(1),
        "breed_mult": settings["breed_mult"][breed],
        "generation_mult": settings["generation_mult"],
        "trait_mult": settings["trait_mult"],
        "stage_clear_bonus": Decimal(0),
        "full_path_bonus": Decimal(0),
    }
    player_mult = exact_product(*(components[key] for key in PLAYER_FACTORS))
    escape = exact_product(components["base_escape_score"], components["stage_mult"], player_mult)
    components["total_player_mult"] = player_mult
    components["raw_score"] = exact_product(escape, components["outcome_factor"])
    return components


def read_tag(tag, where, fields):
    tag = object_value(tag, where)
    stage = stage_value(tag, where)
    outcome = outcome_value(tag, where)
    unknown = tag.keys() - fields - {"stage", "outcome"}
    if unknown:
        raise ValueError(f"{where}: unexpected fields {sorted(unknown)!r}")
    components = {key: number(tag.get(key), f"{where}.{key}") for key in fields}
    return stage, outcome, components


def recount(report, settings):
    """Check normalized evidence whose fractional numbers were parsed as Decimal."""
    report = object_value(report, "report")
    settings = read_settings(settings)
    reasons = []
    neutral_fields = ("generation_mult", "trait_mult")
    for field in neutral_fields:
        compare(settings[field], 1, f"settings.{field}", reasons)
    expected = read_manifest(report.get("manifest"), settings["breed_mult"], reasons)
    scores = {
        (breed, outcome): score_breakdown(settings, breed, outcome)
        for breed in settings["breed_mult"]
        for outcome in OUTCOMES
    }
    score_fields = next(iter(scores.values())).keys()

    seen = set()
    checked = 0
    for index, run in enumerate(rows(report.get("runs"), "runs")):
        where = f"runs[{index}]"
        run = object_value(run, where)
        key = case_key(run, where)
        _, breed, outcome = key
        stage = stage_value(run, where)
        raw_score = number(run.get("raw_score"), f"{where}.raw_score")
        tag_where = f"{where}.tag"
        tag_stage, tag_outcome, tag = read_tag(run.get("tag"), tag_where, score_fields)
        if key in seen:
            reasons.append(f"{where}: duplicate run {key!r}")
        seen.add(key)
        if key not in expected:
            reasons.append(f"{where}: {key!r} not in manifest")
        compare(stage, 1, f"{where}.stage", reasons)
        compare(tag_stage, 1, f"{tag_where}.stage", reasons)
        compare(tag_outcome, outcome, f"{tag_where}.outcome", reasons)
        for field in neutral_fields:
            compare(tag[field], 1, f"{tag_where}.{field}", reasons)

        components = scores.get((breed, outcome))
        if components is None:
            continue
        checked += 1
        compare(raw_score, components["raw_score"], f"{where}.raw_score", reasons)
        for field, value in components.items():
            if field not in neutral_fields:
                compare(tag[field], value, f"{tag_where}.{field}", reasons)

    for key in sorted(expected - seen, key=repr):
        reasons.append(f"missing run for {key!r}")
    return {"status": "FAIL" if reasons else "PASS", "checked_runs": checked, "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("settings", type=Path)
    args = parser.parse_args()
    try:
        result = recount(load_json(args.report), load_json(args.settings))
    except (ValueError, DecimalException) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}, ensure_ascii=True))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
