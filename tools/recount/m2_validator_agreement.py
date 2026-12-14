"""Recount normalized M2 probe 2.4 evidence, independently of Unity.

JSON object with three arrays (all identifiers except runSeed are nonblank strings):
  manifest: 200 unique {runSeed: int, layoutHash, contexts: [
      {sizeClass, generationContextHash}, ...]} rows, fixed before execution.
  pairs: one {input, L1, L2} per expected context. Each input (common and
      observed) contains runSeed, layoutHash, sizeClass, generationContextHash.
      Each side contains input, executionStatus (completed, missing_report,
      run_error or skipped), exitCode (integer when available), checksComplete
      (boolean confirming no skipped checks), verdict (pass, fail or null).
      Missing sides/inputs/verdicts or unconfirmed checks are incomplete.
  transfers: 20 unique {transferId, deliveryStatus, hostLayoutHash,
      guestLayoutHash} rows. Only completed delivery with both hashes counts.

Run with a UTF-8 JSON path. Exit 0 PASS, 1 FAIL/INCOMPLETE, 2 invalid input.
"""

import argparse
import json
from pathlib import Path


SEEDS = 200
MIN_AGREED = 198
TRANSFERS = 20


def unique_object(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def invalid_number(value):
    raise ValueError(f"expected integer, got {value}")


def rows(obj, key):
    values = obj.get(key)
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise ValueError(f"{key}: expected array of objects")
    return values


def identifier(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key}: expected nonempty string")
    return value


def seed_id(obj):
    if type(obj.get("runSeed")) is not int:
        raise ValueError("runSeed: expected integer")
    return obj["runSeed"]


def context(obj):
    return identifier(obj, "sizeClass"), identifier(obj, "generationContextHash")


def identity(obj):
    if not isinstance(obj, dict):
        raise ValueError("input: expected object")
    return seed_id(obj), identifier(obj, "layoutHash"), *context(obj)


def compare_side(side, expected):
    if side is None:
        return "missing_report"
    if not isinstance(side, dict):
        raise ValueError("validator result must be an object")
    status = side.get("executionStatus")
    if status not in ("completed", "missing_report", "run_error", "skipped"):
        raise ValueError("invalid executionStatus")
    if "exitCode" in side and type(side["exitCode"]) is not int:
        raise ValueError("exitCode: expected integer")
    verdict = side.get("verdict")
    if verdict not in ("pass", "fail", None):
        raise ValueError("invalid verdict")
    if type(side.get("checksComplete", False)) is not bool:
        raise ValueError("checksComplete: expected boolean")
    actual = identity(side["input"]) if side.get("input") is not None else None
    if status != "completed":
        return status
    if actual != expected:
        return "input_mismatch"
    if not side.get("checksComplete"):
        return "skipped_check"
    if verdict is None:
        return "missing_verdict"
    return None


def validators(manifest, pairs):
    expected = {}
    for row in manifest:
        seed = seed_id(row)
        layout = identifier(row, "layoutHash")
        contexts = rows(row, "contexts")
        keys = {(seed, layout, *context(c)) for c in contexts}
        if not keys or len(keys) != len(contexts) or seed in expected:
            raise ValueError("manifest requires unique seeds and unique nonempty contexts")
        expected[seed] = keys

    observed = {}
    for pair in pairs:
        key = identity(pair.get("input"))
        errors = {}
        for name in ("L1", "L2"):
            reason = compare_side(pair.get(name), key)
            if reason:
                errors[name] = reason
        if key in observed:
            observed[key] = "duplicate_pair"
        elif errors:
            observed[key] = errors
        else:
            observed[key] = pair["L1"]["verdict"] + "/" + pair["L2"]["verdict"]

    counts = dict.fromkeys(("pass/pass", "fail/fail", "pass/fail", "fail/pass"), 0)
    incomplete = []
    disagreements = []
    agreed = disagreed = 0
    for keys in expected.values():
        complete = True
        matches = True
        for key in sorted(keys):
            result = observed.pop(key, "missing_pair")
            if isinstance(result, dict) or result not in counts:
                incomplete.append({"input": key, "reason": result})
                complete = False
                continue
            counts[result] += 1
            if result in ("pass/fail", "fail/pass"):
                disagreements.append({"input": key, "direction": result})
                matches = False
        if complete:
            if matches:
                agreed += 1
            else:
                disagreed += 1
    for key in observed:
        incomplete.append({"input": key, "reason": "input_mismatch"})

    reasons = []
    if len(expected) != SEEDS:
        reasons.append("expected_200_unique_seeds")
    if incomplete:
        reasons.append("not_comparable")
    if reasons:
        status = "INCOMPLETE"
    elif agreed < MIN_AGREED:
        status = "FAIL"
        reasons.append("agreement_below_198")
    else:
        status = "PASS"
    return {"status": status, "requiredSeeds": SEEDS, "agreedSeeds": agreed,
            "disagreedSeeds": disagreed, "expectedPairs": sum(map(len, expected.values())),
            "counts": counts, "not_comparable": incomplete,
            "disagreements": disagreements, "reasons": reasons}


def network(transfers):
    outcomes = {}
    for row in transfers:
        tid = identifier(row, "transferId")
        status = identifier(row, "deliveryStatus")
        host, guest = (identifier(row, k) if row.get(k) is not None else None
                       for k in ("hostLayoutHash", "guestLayoutHash"))
        if status != "completed" or not host or not guest:
            outcome = "incomplete"
        else:
            outcome = "matched" if host == guest else "mismatch"
        outcomes.setdefault(tid, []).append(outcome)

    matched = sum(group == ["matched"] for group in outcomes.values())
    incomplete = sorted(tid for tid, group in outcomes.items()
                        if len(group) > 1 or "incomplete" in group)
    mismatches = sorted(tid for tid, group in outcomes.items() if "mismatch" in group)
    is_incomplete = len(outcomes) != TRANSFERS or bool(incomplete)
    reasons = []
    if is_incomplete:
        reasons.append("incomplete_transfers")
    if mismatches:
        reasons.append("host_guest_hash_mismatch")
    return {"status": "INCOMPLETE" if is_incomplete else
            "FAIL" if mismatches else "PASS", "required": TRANSFERS, "matched": matched,
            "mismatches": mismatches, "incomplete": incomplete, "reasons": reasons}


def recount(data):
    if not isinstance(data, dict):
        raise ValueError("expected object")
    validation = validators(rows(data, "manifest"), rows(data, "pairs"))
    delivery = network(rows(data, "transfers"))
    statuses = (validation["status"], delivery["status"])
    status = next(s for s in ("INCOMPLETE", "FAIL", "PASS") if s in statuses)
    return {"status": status, "validators": validation, "network": delivery}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            result = recount(json.load(file, object_pairs_hook=unique_object,
                                       parse_constant=invalid_number, parse_float=invalid_number))
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
