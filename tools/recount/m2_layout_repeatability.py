"""Recount recorded B4 evidence: python m2_layout_repeatability.py report.json.

UTF-8 JSON {"runs": [...]} in capture order. Each fresh process supplies:
  id (unique nonblank string), manifest, exit_code (int), wall_ns (positive
  integer wall time for generation including L1), results, set_sha256.
Manifest: build (build ID), runtime (version), jobs (int), context (nonempty
object of actual inputs, not just a digest), plus the five shared descriptor
fields in SHARED. Represent fractional context quantities as exact strings
with units or scaled integers. JSON floating point literals are not accepted.
Each result: seed (int), generation ("ok", "error" or "timeout"), l1 (bool),
descriptor (layout.schema.json v1 payload without editor $schema), sha256.
Failed generation may omit descriptor, sha256 and l1. Normalize any process
error/timeout to nonzero exit_code. L1 is recorded evidence, not rerun here.

B4 SHA-256 v1: hash compact UTF-8 JSON without BOM/newline, ordinal ASCII
keys, slots by slotId and conditions by id. Hash the set as 1000 concatenated
fixed-width records in ascending seed order: uint32 big-endian seed followed
by the 32 raw digest bytes. Both claims are lowercase hex strings.
Exit: 0 PASS, 1 criterion failed, 2 unreadable/invalid report.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


SHARED = ("schemaVersion", "generatorVersion", "contentVersion", "generationContextHash", "stageId")
HEX = "[0-9a-f]{64}"
ID = "[a-z0-9_]+"
SEEDS = set(range(1, 1001))


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def invalid_number(value):
    raise ValueError(f"expected integer, got {value}")


def require(condition, where):
    if not condition:
        raise ValueError(f"invalid or missing {where}")


def fields(obj, names, where):
    require(isinstance(obj, dict) and obj.keys() == set(names.split()), where + " fields")


def string(value, where, pattern=None):
    require(isinstance(value, str) and value.strip() and
            (pattern is None or re.fullmatch(pattern, value)), where)


def shared_fields(obj, where):
    require(type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1, where + ".schemaVersion")
    string(obj["generatorVersion"], where + ".generatorVersion", ID)
    string(obj["stageId"], where + ".stageId", r"stage(\.[a-z0-9_]+)+")
    for key in ("contentVersion", "generationContextHash"):
        string(obj[key], where + "." + key, HEX)


def ordered(items, key, where):
    require(isinstance(items, list), where)
    seen = set()
    for item in items:
        require(isinstance(item, dict), where)
        string(item.get(key), where + "." + key)
        require(item[key] not in seen, where + " duplicate " + key)
        seen.add(item[key])
    return sorted(items, key=lambda item: item[key])


def normalize(desc, where):
    fields(desc, " ".join(SHARED) + " runSeed slots conditions", where)
    shared_fields(desc, where)
    string(desc["runSeed"], where + ".runSeed", "0|[1-9][0-9]{0,19}")
    slots = ordered(desc["slots"], "slotId", where + ".slots")
    require(slots, where + ".slots")
    for slot in slots:
        fields(slot, "slotId moduleId variationId rotation", where + ".slot")
        string(slot["slotId"], where + ".slotId", ID)
        string(slot["moduleId"], where + ".moduleId", r"module(\.[a-z0-9_]+)+")
        string(slot["variationId"], where + ".variationId", ID)
        require(type(slot["rotation"]) is int and 0 <= slot["rotation"] <= 3, where + ".rotation")
    conditions = ordered(desc["conditions"], "id", where + ".conditions")
    for condition in conditions:
        fields(condition, "id params", where + ".condition")
        params = condition["params"]
        if condition["id"] == "weather.rain":
            fields(params, "intensity", where + ".params")
            require(type(params["intensity"]) is int, where + ".intensity")
        else:
            require(condition["id"] == "countermeasure.welded_gap_v1", where + ".condition.id")
            fields(params, "slotId", where + ".params")
            string(params["slotId"], where + ".params.slotId", ID)
    return dict(desc, slots=slots, conditions=conditions)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def difference(a, b):
    return next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), min(len(a), len(b)))


def check_run(run, reference, fail):
    name = f"run {run['id']}"
    rows = run["results"]
    seeds = set()
    duplicates = set()
    for row in rows:
        require(isinstance(row, dict) and type(row.get("seed")) is int, name + ".seed")
        seed = row["seed"]
        if seed in seeds:
            duplicates.add(seed)
        seeds.add(seed)
    for seed in sorted(duplicates):
        fail(f"{name} seed {seed}: duplicate seed")
    if seeds != SEEDS:
        fail(f"{name}: missing {sorted(SEEDS - seeds)}, unexpected {sorted(seeds - SEEDS)}")

    aggregate = hashlib.sha256()
    complete = not duplicates and seeds == SEEDS
    for row in sorted(rows, key=lambda row: row["seed"]):
        seed = row["seed"]
        where = f"{name} seed {seed}"
        require(row.get("generation") in ("ok", "error", "timeout"), where + ".generation")
        if row["generation"] != "ok":
            fail(where + ": generation " + row["generation"])
            complete = False
            continue
        fields(row, "seed generation l1 descriptor sha256", where)
        require(type(row["l1"]) is bool, where + ".l1")
        if not row["l1"]:
            fail(where + ": L1 failed")
        desc = normalize(row["descriptor"], where)
        if desc["runSeed"] != str(seed):
            fail(where + ": descriptor.runSeed mismatch")
        for key in SHARED:
            if desc[key] != run["manifest"][key]:
                fail(where + ": descriptor." + key + " differs from manifest")
        raw = encode(desc)
        digest = hashlib.sha256(raw).digest()
        previous, baseline = reference.setdefault(seed, (desc, raw))
        if desc != previous or raw != baseline:
            fail(f"{where}: descriptor differs at byte {difference(baseline, raw)} (zero-based)")
        string(row["sha256"], where + ".sha256", HEX)
        if digest.hex() != row["sha256"]:
            fail(f"{where}: sha256 differs at hex digit {difference(digest.hex(), row['sha256'])}")
        if complete:
            aggregate.update(seed.to_bytes(4, "big") + digest)
    if complete and aggregate.hexdigest() != run["set_sha256"]:
        fail(name + ": set_sha256 mismatch")


def recount(data):
    fields(data, "runs", "report")
    runs = data["runs"]
    require(isinstance(runs, list) and runs, "runs")
    reasons = []
    times = []
    ids = set()
    reference = {}
    if len(runs) != 10:
        reasons.append(f"expected 10 runs, got {len(runs)}")
    for index, run in enumerate(runs):
        fields(run, "id manifest exit_code wall_ns results set_sha256", f"runs[{index}]")
        string(run["id"], "run id")
        name = f"run {run['id']}"
        if run["id"] in ids:
            reasons.append(name + ": duplicate run id")
        ids.add(run["id"])
        manifest = run["manifest"]
        fields(manifest, " ".join(SHARED) + " build runtime jobs context", name + ".manifest")
        shared_fields(manifest, name + ".manifest")
        for key in ("build", "runtime"):
            string(manifest[key], name + "." + key)
        require(isinstance(manifest["context"], dict) and manifest["context"], name + ".context")
        require(type(manifest["jobs"]) is int, name + ".jobs")
        if manifest["jobs"] != 8:
            reasons.append(name + ": expected jobs=8")
        if encode(manifest) != encode(runs[0]["manifest"]):
            reasons.append(name + ": manifest differs from first run")
        require(type(run["exit_code"]) is int, name + ".exit_code")
        if run["exit_code"]:
            reasons.append(f"{name}: exit_code={run['exit_code']}")
        ns = run["wall_ns"]
        require(type(ns) is int and ns > 0, name + ".wall_ns")
        times.append({"id": run["id"], "wall_ns": ns})
        if ns > 60_000_000_000:
            reasons.append(f"{name}: {ns} ns exceeds 60 s")
        require(isinstance(run["results"], list), name + ".results")
        string(run["set_sha256"], name + ".set_sha256", HEX)
        check_run(run, reference, reasons.append)
        if run["set_sha256"] != runs[0]["set_sha256"]:
            reasons.append(name + ": set_sha256 differs from first run")
    return {"status": "FAIL" if reasons else "PASS", "times": times, "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as stream:
            result = recount(json.load(stream, object_pairs_hook=unique_object,
                                       parse_float=invalid_number, parse_constant=invalid_number))
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}))
        return 2
    print(json.dumps(result))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
