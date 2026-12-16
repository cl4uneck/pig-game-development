"""Recount M3 bot results from normalized JSON, without running the game.

Input: {"seeds": [200 unique integers], "body_types": [two distinct names],
"runs": [{"body_type": name, "seed": integer, "outcome": "pass"|"fail"|
"timeout"|"error", "stuck_seconds": number, "active_goal": bool,
"scripted_wait": bool}, ...]}. Seconds are game time. Each run describes
its longest interval of no progress in the stated goal/wait state. If a run
has multiple intervals, normalize them into the longest qualifying interval;
never hide an active-goal interval behind a scripted wait.
"""

import argparse
import json
import math
from pathlib import Path
import sys


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def recount(data):
    if not isinstance(data, dict):
        raise ValueError("input must be an object")
    seeds = data.get("seeds")
    bodies = data.get("body_types")
    runs = data.get("runs")
    if (not isinstance(seeds, list) or len(seeds) != 200
            or any(type(seed) is not int for seed in seeds)
            or len(set(seeds)) != 200):
        raise ValueError("seeds must contain 200 distinct integers")
    if (not isinstance(bodies, list) or len(bodies) != 2
            or any(not isinstance(body, str) or not body.strip() for body in bodies)
            or len(set(bodies)) != 2):
        raise ValueError("body_types must contain two distinct non-empty names")
    if not isinstance(runs, list) or not runs:
        raise ValueError("runs must be a non-empty array")
    seed_set, body_set = set(seeds), set(bodies)
    seen = set()
    results = {body: {"passed": 0, "total": 200, "stuck_over_30": 0,
                      "max_active_stuck_seconds": 0} for body in bodies}
    for index, run in enumerate(runs):
        if not isinstance(run, dict):
            raise ValueError(f"runs/{index}: expected object")
        body, seed = run.get("body_type"), run.get("seed")
        if not isinstance(body, str) or body not in body_set or type(seed) is not int or seed not in seed_set:
            raise ValueError(f"runs/{index}: unknown body type or seed")
        key = (body, seed)
        if key in seen:
            raise ValueError(f"runs/{index}: duplicate body type and seed")
        seen.add(key)
        outcome = run.get("outcome")
        if outcome not in ("pass", "fail", "timeout", "error"):
            raise ValueError(f"runs/{index}: invalid outcome")
        duration = run.get("stuck_seconds")
        if (type(duration) not in (int, float) or duration < 0
                or not math.isfinite(duration)):
            raise ValueError(f"runs/{index}: invalid stuck_seconds")
        active, wait = run.get("active_goal"), run.get("scripted_wait")
        if type(active) is not bool or type(wait) is not bool:
            raise ValueError(f"runs/{index}: active_goal and scripted_wait must be boolean")
        result = results[body]
        result["passed"] += outcome == "pass"
        # A wait during an active goal does not excuse lack of progress.
        if active:
            result["max_active_stuck_seconds"] = max(result["max_active_stuck_seconds"], duration)
            result["stuck_over_30"] += duration > 30
    if len(seen) != 200 * len(bodies):
        raise ValueError("missing body type and seed pairs")
    for result in results.values():
        result["route_ok"] = result["passed"] >= 190
        result["stuck_ok"] = result["stuck_over_30"] == 0
        result["verdict"] = "PASS" if result["route_ok"] and result["stuck_ok"] else "FAIL"
    return {"verdict": "PASS" if all(r["verdict"] == "PASS" for r in results.values()) else "FAIL",
            "body_types": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object, parse_constant=reject_constant)
        result = recount(data)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(json.dumps({"verdict": "ERROR", "error": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
