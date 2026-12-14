"""Recount M3 layout evidence.

Input JSON: expected_seeds (unique string/integer IDs), optional expected_seed_count
(default 1000), and candidates. Each candidate has id, seed and status (issued
or rejected). Issued candidates also have validators: {layout: bool, routes:
bool}, and routes: {A: [route IDs], B: [route IDs]}. Route lists contain only
routes confirmed traversable for that physique; matching IDs denote the same
end-to-end route. Rejected attempts need no validator or route evidence.
"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def identifier(value, where):
    if not ((isinstance(value, str) and value.strip()) or type(value) is int):
        raise ValueError(f"{where}: expected a nonempty string or integer ID")
    return value


def recount(data):
    if not isinstance(data, dict):
        raise ValueError("input must be an object")
    seeds = data.get("expected_seeds")
    count = data.get("expected_seed_count", 1000)
    if type(count) is not int or count <= 0:
        raise ValueError("expected_seed_count must be a positive integer")
    if not isinstance(seeds, list) or len(seeds) != count:
        raise ValueError(f"expected_seeds must contain exactly {count} seeds")
    for seed in seeds:
        identifier(seed, "expected_seeds")
    expected = set(seeds)
    if len(expected) != count:
        raise ValueError("duplicate expected seed")
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("candidates must be a nonempty list")
    ids, issued = set(), set()
    rejected = 0
    reasons = []
    for index, candidate in enumerate(candidates):
        where = f"candidates[{index}]"
        if not isinstance(candidate, dict):
            raise ValueError(f"{where}: expected object")
        cid = identifier(candidate.get("id"), f"{where}.id")
        if cid in ids:
            raise ValueError(f"{where}: duplicate candidate ID {cid!r}")
        ids.add(cid)
        seed = identifier(candidate.get("seed"), f"{where}.seed")
        if seed not in expected:
            raise ValueError(f"{where}: unknown seed {seed!r}")
        status = candidate.get("status")
        if status == "rejected":
            rejected += 1
            continue
        if status != "issued":
            raise ValueError(f"{where}.status: expected issued or rejected")
        if seed in issued:
            raise ValueError(f"{where}: duplicate issued layout for seed {seed!r}")
        issued.add(seed)
        validators = candidate.get("validators")
        if not isinstance(validators, dict) or any(type(validators.get(k)) is not bool for k in ("layout", "routes")):
            raise ValueError(f"{where}.validators: both boolean results required")
        for key in ("layout", "routes"):
            if not validators[key]:
                reasons.append(f"{where} ({cid!r}): {key} validator failed")
        routes = candidate.get("routes")
        if not isinstance(routes, dict):
            raise ValueError(f"{where}.routes: evidence for A and B required")
        sets = {}
        for physique in ("A", "B"):
            route_list = routes.get(physique)
            if not isinstance(route_list, list):
                raise ValueError(f"{where}.routes.{physique}: expected list")
            for route in route_list:
                identifier(route, f"{where}.routes.{physique}")
            sets[physique] = set(route_list)
            if len(sets[physique]) < 2:
                reasons.append(f"{where} ({cid!r}): {physique} has fewer than two distinct routes")
        for physique, other in (("A", "B"), ("B", "A")):
            if not sets[physique] - sets[other]:
                reasons.append(f"{where} ({cid!r}): {physique} has no exclusive route")
    missing = expected - issued
    if missing:
        raise ValueError(f"missing issued layouts for seeds: {sorted(missing, key=str)!r}")
    fraction = Fraction(rejected, len(candidates))
    if fraction > Fraction(1, 5):
        reasons.append("rejected candidate fraction exceeds 1/5")
    return {"status": "FAIL" if reasons else "PASS", "rejected_candidates": rejected,
            "total_candidates": len(candidates), "rejection_fraction": str(fraction),
            "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object,
                             parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid number {value}")))
        result = recount(data)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
