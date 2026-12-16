"""Validate a Game Test API v1 report and recompute its timing metrics."""

import argparse
from itertools import chain, pairwise
import json
import math
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

SCHEMA = Path(__file__).resolve().parents[2] / "content" / "schemas" / "report.schema.json"


def as_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"non-finite JSON number {text}")
    return number


def recount(samples, elapsed, frequency, tick_hz):
    ordered = sorted(samples)
    if not ordered:
        return None

    def percentile(percent):
        rank = (percent * len(ordered) + 99) // 100
        return ordered[rank - 1] * 1000 / frequency

    rate = len(ordered) * frequency / elapsed
    return {
        "p50_ms": percentile(50),
        "p95_ms": percentile(95),
        "ticks_per_sec": rate,
        "realtime_factor": rate / tick_hz,
    }


def compare(claimed, calculated, where):
    if claimed is None or calculated is None:
        if claimed != calculated:
            raise ValueError(f"{where}: performance is required only when ticks were measured")
        return

    for key, value in calculated.items():
        if not math.isclose(claimed[key], value, rel_tol=1e-12, abs_tol=0.0):
            raise ValueError(f"{where}/{key}: reported {claimed[key]}, recalculated {value:.12g}")


def validate_report(report):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    error = next(Draft202012Validator(schema).iter_errors(report), None)
    if error is not None:
        where = "/" + "/".join(str(part) for part in error.absolute_path)
        raise ValueError(f"{where}: {error.message}")

    batch = report["run"]
    seeds = batch["seeds"]
    repeat = batch["repeat"]
    runs = batch["runs"]
    frequency = batch["clock_frequency_hz"]
    tick_hz = batch["tick_hz"]

    if len(runs) != len(seeds) * repeat:
        raise ValueError("/run/runs: run count does not equal seeds × repeat")

    for index, run in enumerate(runs):
        where = f"/run/runs/{index}"
        seed_index, repeat_offset = divmod(index, int(repeat))
        if (run["seed"], run["repeat_index"]) != (seeds[seed_index], repeat_offset + 1):
            raise ValueError(f"{where}: unexpected seed or repeat_index")

        samples = run["tick_clock_ticks"]
        elapsed = run["elapsed_clock_ticks"]
        if len(samples) != run["ticks"]:
            raise ValueError(f"{where}: tick sample count does not match ticks")
        if elapsed < sum(samples):
            raise ValueError(f"{where}: elapsed time is shorter than its tick samples")
        checkpoints = [entry["tick"] for entry in run["state_hashes"]]
        if any(tick > run["ticks"] for tick in checkpoints) or any(a >= b for a, b in pairwise(checkpoints)):
            raise ValueError(f"{where}: state hash ticks must increase within the run")
        compare(run["performance"], recount(samples, elapsed, frequency, tick_hz), f"{where}/performance")

    calculated = recount(
        chain.from_iterable(run["tick_clock_ticks"] for run in runs),
        sum(run["elapsed_clock_ticks"] for run in runs),
        frequency, tick_hz,
    )
    compare(batch["performance"], calculated, "/run/performance")
    return calculated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            report = json.load(file, object_pairs_hook=as_object,
                               parse_float=finite_number, parse_constant=finite_number)
        calculated = validate_report(report)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1

    batch = report["run"]
    print(f"OK: schema v1, {len(batch['runs'])} runs, {sum(run['ticks'] for run in batch['runs'])} ticks")
    if calculated is not None:
        print(" ".join(f"{key}={value:.12g}" for key, value in calculated.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
