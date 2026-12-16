"""Recount M3 B10 paint dependencies from normalized JSON.

Supply the fixed seed lists in manifest.B1 (1,000 distinct integer seeds)
and manifest.B2 (two body type names, each mapped to 200 distinct integer
seeds). Seed lists may overlap. The runs array contains exactly one object
per manifest entry. Each run has series (B1 or B2) and seed. B2 also requires
body_type. For B1, body_type is omitted or null because B1 checks the layout.

Every run has three arrays named actions, route_conditions, and
capture_consequences. Each entry has a nonempty string id and a boolean
depends_on_paint. Mark paint application, transfer or removal, a route
condition that checks the mark, and a capture consequence that varies with
the mark as true in their respective categories. An explicit empty array
confirms there were no entries for the category. A cosmetic colour reference
can appear as an entry with depends_on_paint set to false.

The recount uses only the supplied manifest and category entries. It checks
evidence coverage against that manifest and counts each true entry. Exit 0
means complete coverage and three zero counts, 1 means dependencies found,
and 2 means invalid input or incomplete evidence.
"""

import argparse
import json
import math
from pathlib import Path
import sys


SERIES_SEED_COUNTS = {"B1": 1000, "B2": 200}
CATEGORIES = ("actions", "route_conditions", "capture_consequences")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def reject_constant(token):
    raise ValueError(f"non-finite JSON number: {token}")


def finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        reject_constant(token)
    return value


def seed_list(value, count, where):
    if (not isinstance(value, list) or len(value) != count
            or any(type(seed) is not int for seed in value) or len(set(value)) != count):
        raise ValueError(f"{where}: expected {count} distinct integer seeds")
    return value


def expected_runs(manifest):
    if not isinstance(manifest, dict) or manifest.keys() != SERIES_SEED_COUNTS.keys():
        raise ValueError("manifest: expected seed lists for B1 and B2")
    b1 = seed_list(manifest["B1"], SERIES_SEED_COUNTS["B1"], "manifest.B1")
    b2 = manifest["B2"]
    if (not isinstance(b2, dict) or len(b2) != 2
            or any(not isinstance(body, str) or not body.strip() for body in b2)):
        raise ValueError("manifest.B2: expected two distinct nonempty body type names")
    expected = {("B1", None, seed) for seed in b1}
    for body, seeds in b2.items():
        for seed in seed_list(seeds, SERIES_SEED_COUNTS["B2"], f"manifest.B2[{body!r}]"):
            expected.add(("B2", body, seed))
    return expected


def run_key(run, where):
    if not isinstance(run, dict):
        raise ValueError(f"{where}: expected run object")
    series, body, seed = run.get("series"), run.get("body_type"), run.get("seed")
    if series not in ("B1", "B2"):
        raise ValueError(f"{where}.series: expected B1 or B2")
    if type(seed) is not int:
        raise ValueError(f"{where}.seed: expected integer")
    if series == "B1" and body is not None:
        raise ValueError(f"{where}.body_type: expected no body type for B1")
    if series == "B2" and (not isinstance(body, str) or not body.strip()):
        raise ValueError(f"{where}.body_type: expected a body type name for B2")
    return series, body, seed


def paint_dependency_ids(entries, where):
    if not isinstance(entries, list):
        raise ValueError(f"{where}: expected explicit evidence array")
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"{where}[{index}]: expected evidence object")
        entry_id, depends = entry.get("id"), entry.get("depends_on_paint")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError(f"{where}[{index}].id: expected nonempty string")
        if type(depends) is not bool:
            raise ValueError(f"{where}[{index}].depends_on_paint: expected boolean")
        if depends:
            yield entry_id


def recount(data):
    if not isinstance(data, dict):
        raise ValueError("input must be an object")
    expected = expected_runs(data.get("manifest"))
    runs = data.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ValueError("runs: expected nonempty array")

    seen = set()
    counts = dict.fromkeys(CATEGORIES, 0)
    violations = []
    for index, run in enumerate(runs):
        where = f"runs[{index}]"
        series, body, seed = key = run_key(run, where)
        if key not in expected:
            raise ValueError(f"{where}: unexpected run {key!r}")
        if key in seen:
            raise ValueError(f"{where}: duplicate run {key!r}")
        seen.add(key)

        location = {"series": series, "seed": seed}
        if body is not None:
            location["body_type"] = body
        for category in CATEGORIES:
            for entry_id in paint_dependency_ids(run.get(category), f"{where}.{category}"):
                counts[category] += 1
                violations.append({**location, "category": category, "id": entry_id})

    missing = expected - seen
    if missing:
        raise ValueError(f"runs: missing {len(missing)} expected run(s), first {min(missing)!r}")
    return {
        "status": "FAIL" if violations else "PASS",
        "runs_checked": len(seen),
        "counts": counts,
        "violations": violations,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object,
                             parse_constant=reject_constant, parse_float=finite_float)
        result = recount(data)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
