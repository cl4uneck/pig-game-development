"""Compare raw Sim.Runner v1 report seeds with an inclusive range and repeat count."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys


MAX_SEED = (1 << 64) - 1


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def is_seed(value):
    return type(value) is int and 0 <= value <= MAX_SEED


def read_seeds(path):
    """Validate the coverage fields and extract one seed per raw run entry."""
    report = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
    )
    if not isinstance(report, dict):
        raise ValueError("expected a JSON report object")
    version = report.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("/schema_version: expected integer 1")
    batch = report.get("run")
    if not isinstance(batch, dict):
        raise ValueError("/run: expected an object")
    runs = batch.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ValueError("/run/runs: expected a nonempty array")

    seeds = []
    for index, run in enumerate(runs):
        if not isinstance(run, dict):
            raise ValueError(f"/run/runs/{index}: expected an object")
        seed = run.get("seed")
        if not is_seed(seed):
            raise ValueError(f"/run/runs/{index}/seed: expected an unsigned 64-bit integer")
        seeds.append(seed)
    return seeds


def compare_coverage(observed, first, last, repeat):
    missing = []
    excess = []
    unexpected = []
    for seed in range(first, last + 1):
        difference = observed.get(seed, 0) - repeat
        if difference < 0:
            missing.append({"seed": seed, "count": -difference})
        elif difference > 0:
            excess.append({"seed": seed, "count": difference})

    for seed, count in sorted(observed.items()):
        if not first <= seed <= last:
            unexpected.append({"seed": seed, "count": count})

    # An unexpected seed is also an excess because its expected count is zero.
    excess = sorted(excess + unexpected, key=lambda entry: entry["seed"])
    return {
        "ok": not (missing or excess),
        "first_seed": first,
        "last_seed": last,
        "repeat": repeat,
        "expected_runs": (last - first + 1) * repeat,
        "observed_runs": sum(observed.values()),
        "missing": missing,
        "missing_runs": sum(entry["count"] for entry in missing),
        "excess": excess,
        "excess_runs": sum(entry["count"] for entry in excess),
        "unexpected": unexpected,
    }


def seed_range(value):
    if re.fullmatch(r"[0-9]+\.\.[0-9]+", value):
        try:
            first, last = map(int, value.split(".."))
        except ValueError as error:
            raise argparse.ArgumentTypeError("expected unsigned 64-bit seed bounds") from error
        if is_seed(first) and is_seed(last) and first <= last:
            return first, last
    raise argparse.ArgumentTypeError("expected an ascending unsigned 64-bit range FIRST..LAST")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exit codes: 0 for full coverage, 1 for mismatches, 2 for invalid input.",
    )
    parser.add_argument("--seeds", required=True, type=seed_range, metavar="FIRST..LAST")
    parser.add_argument("--repeat", required=True, type=int, help="expected runs per seed")
    parser.add_argument("reports", nargs="+", type=Path, help="raw Sim.Runner JSON reports")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be positive")

    observed = Counter()
    for path in sorted(args.reports):
        try:
            observed.update(read_seeds(path))
        except (OSError, ValueError, RecursionError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            return 2

    result = compare_coverage(observed, *args.seeds, args.repeat)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
