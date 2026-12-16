"""Recount M3 criterion 4 from one normalized JSON summary.

Schema v1 fields:
  schema_version: 1
  expected_seeds: 200 distinct uint64 seeds from criterion 2
  round_trips: [{body_type, seed, before_hash, after_hash}, ...]
  expected_migrations: [{fixture, from_version}, ...]
  migrations: [{fixture, from_version, to_version, succeeded}, ...]
  expected_corrupt_saves: [fixture, ...]
  corrupt_saves: [{fixture, outcome}, ...]

Both "large" and "small" must cover the same seed manifest. Hashes use the
Game Test API spelling (1–64 lowercase ASCII hex digits). Use null for a
hash or destination version that the run failed to produce. A successful
migration must reach from_version + 1. Report succeeded only after checking
the rewritten envelope, checksum, and stable reloaded state. Corrupt-save
outcomes are "handled_error", "handled_recovery" (logged recovery), "crash",
"timeout", or "unexpected_load".

Supply the expected manifests fixed before the run and results from one
build and runtime. The recount reads the summary only. It prints a JSON
verdict and exits 0 for pass, 1 for failed evidence, or 2 for invalid input.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys


BODY_TYPES = {"large", "small"}
SEED_COUNT = 200
STATE_HASH = re.compile(r"[0-9a-f]{1,64}")
CORRUPT_OUTCOMES = {"handled_error", "handled_recovery", "crash", "timeout", "unexpected_load"}


def require(condition, where, message):
    if not condition:
        raise ValueError(f"{where}: {message}")


def fields(value, where, names):
    require(isinstance(value, dict) and value.keys() == set(names.split()),
            where, f"expected an object with fields {names}")


def rows(value, where):
    require(isinstance(value, list), where, "expected an array")
    for index, row in enumerate(value):
        yield row, f"{where}/{index}"


def check_seed(value, where):
    require(type(value) is int and 0 <= value < 2**64, where, "expected a uint64 seed")


def check_version(value, where):
    require(type(value) is int and value >= 0, where, "expected a nonnegative integer version")


def check_fixture(value, where):
    require(isinstance(value, str) and bool(value.strip()), where, "expected a fixture name")


def check_choice(value, choices, where):
    require(isinstance(value, str) and value in choices,
            where, f"expected one of {', '.join(sorted(choices))}")


def summarize(expected, results):
    """Count only expected cases with exactly one successful result."""
    counts = Counter(key for key, _ in results)
    observed = counts.keys()
    missing = sorted(expected - observed)
    unexpected = sorted(observed - expected)
    duplicates = sorted(key for key in counts if counts[key] > 1)
    passed = sum(key in expected and counts[key] == 1 and ok for key, ok in results)
    return {
        "expected": len(expected),
        "passed": passed,
        "missing": missing,
        "unexpected": unexpected,
        "duplicates": duplicates,
        "failed": sorted({key for key, ok in results if key in expected and not ok}),
        "ok": bool(expected) and passed == len(expected) and not unexpected,
    }


def recount_round_trips(report):
    seeds = set()
    for seed, where in rows(report["expected_seeds"], "/expected_seeds"):
        check_seed(seed, where)
        require(seed not in seeds, where, "duplicate expected seed")
        seeds.add(seed)
    require(len(seeds) == SEED_COUNT, "/expected_seeds", f"expected {SEED_COUNT} seeds")

    results = {body_type: [] for body_type in sorted(BODY_TYPES)}
    for row, where in rows(report["round_trips"], "/round_trips"):
        fields(row, where, "body_type seed before_hash after_hash")
        body_type = row["body_type"]
        check_choice(body_type, BODY_TYPES, f"{where}/body_type")
        seed = row["seed"]
        check_seed(seed, f"{where}/seed")
        for name in ("before_hash", "after_hash"):
            value = row[name]
            require(value is None or isinstance(value, str) and STATE_HASH.fullmatch(value),
                    f"{where}/{name}", "expected 1–64 lowercase hex digits or null")
        before, after = row["before_hash"], row["after_hash"]
        results[body_type].append((seed, before is not None and before == after))

    return {body_type: summarize(seeds, runs) for body_type, runs in results.items()}


def recount_migrations(report):
    expected = {}
    for row, where in rows(report["expected_migrations"], "/expected_migrations"):
        fields(row, where, "fixture from_version")
        fixture, version = row["fixture"], row["from_version"]
        check_fixture(fixture, f"{where}/fixture")
        check_version(version, f"{where}/from_version")
        require(fixture not in expected, where, "duplicate expected migration fixture")
        expected[fixture] = version

    results = []
    for row, where in rows(report["migrations"], "/migrations"):
        fields(row, where, "fixture from_version to_version succeeded")
        fixture, source, target = row["fixture"], row["from_version"], row["to_version"]
        check_fixture(fixture, f"{where}/fixture")
        check_version(source, f"{where}/from_version")
        if target is not None:
            check_version(target, f"{where}/to_version")
        succeeded = row["succeeded"]
        require(type(succeeded) is bool, f"{where}/succeeded", "expected a boolean")
        results.append((fixture, succeeded and source == expected.get(fixture)
                        and target == source + 1))
    return summarize(expected.keys(), results)


def recount_corrupt_saves(report):
    expected = set()
    for fixture, where in rows(report["expected_corrupt_saves"], "/expected_corrupt_saves"):
        check_fixture(fixture, where)
        require(fixture not in expected, where, "duplicate expected corrupt-save fixture")
        expected.add(fixture)

    results = []
    crashes = 0
    for row, where in rows(report["corrupt_saves"], "/corrupt_saves"):
        fields(row, where, "fixture outcome")
        fixture, outcome = row["fixture"], row["outcome"]
        check_fixture(fixture, f"{where}/fixture")
        check_choice(outcome, CORRUPT_OUTCOMES, f"{where}/outcome")
        results.append((fixture, outcome in {"handled_error", "handled_recovery"}))
        crashes += outcome in {"crash", "timeout"}
    return {**summarize(expected, results), "crashes": crashes}


def recount(report):
    """Validate schema v1 and return the independently computed verdict."""
    fields(report, "/", "schema_version expected_seeds round_trips expected_migrations "
                        "migrations expected_corrupt_saves corrupt_saves")
    require(type(report["schema_version"]) is int and report["schema_version"] == 1,
            "/schema_version", "expected schema version 1")

    round_trips = recount_round_trips(report)
    migrations = recount_migrations(report)
    corrupt_saves = recount_corrupt_saves(report)
    ok = all(result["ok"] for result in round_trips.values()) and (
        migrations["ok"] and corrupt_saves["ok"]
    )
    return {
        "verdict": "PASS" if ok else "FAIL",
        "round_trips": round_trips,
        "migrations": migrations,
        "corrupt_saves": corrupt_saves,
    }


def as_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON", f"duplicate key {key!r}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"JSON: invalid constant {value}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.summary.open(encoding="utf-8") as file:
            report = json.load(file, object_pairs_hook=as_object, parse_constant=reject_constant)
        result = recount(report)
    except (OSError, ValueError, RecursionError) as error:
        print(f"Invalid M3 save summary: {error}", file=sys.stderr)
        return 2

    print(json.dumps(result, sort_keys=True))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
