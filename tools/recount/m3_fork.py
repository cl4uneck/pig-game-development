"""Recount B8 for the clean fork.m3.feed_yard fixture using normalized JSON.

Run: python3 tools/recount/m3_fork.py MANIFEST.json REPORT.json

Both files have fixtureId "fork.m3.feed_yard". Supply the manifest's contexts
array from the fixture plan independently of the report. Each context has a
unique contextId, integer seed, layoutId, profileId, farmMemoryId, contentVersion
and gameVersion. The layout and memory IDs identify the exact fixture state.
The players array holds 1–4 {playerId, breedId, sizeId} objects with unique
player IDs. The manifest lists the supported rosters to exercise. Each breed
and size pair present in it needs coverage at all four group sizes.

The report's runs array repeats those same context fields in each run, plus:
  branchId: "service" or "yard"
  routeIds: array of route IDs actually traversed
  distanceMeters, guardExposureSeconds: finite, nonnegative numbers
  outcome: "pass", "fail", "timeout" or "error"
  errors: array of recorded errors, empty for a passing run
  playerEvidence: array of {playerId, branchInput, exitTick} objects
Each branchInput records the accepted gameplay input for that participant as
{branchId, source: "gameplay", tick}. exitTick records their arrival at the
fixture exit. Use null for an unobserved input or exit. Ticks are nonnegative
integers from the same run clock, with the exit at or after the input.

Output is JSON. Exit 0 means PASS, 1 means evidence fails B8, and 2 means the
input cannot be read or its structure is invalid.
"""

import argparse
import json
import math
from pathlib import Path
import sys


FIXTURE_ID = "fork.m3.feed_yard"
BRANCHES = {"service": ("route.service", 30), "yard": ("route.yard", 18)}
OUTCOMES = ("pass", "fail", "timeout", "error")
PLAYER_COUNTS = {1, 2, 3, 4}
CONTEXT_IDS = ("layoutId", "profileId", "farmMemoryId", "contentVersion", "gameVersion")


def object_value(value, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where}: expected object")
    return value


def array(value, where, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{where}: expected {'nonempty ' if nonempty else ''}array")
    return value


def identifier(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: expected a nonempty string")
    return value


def tick(value, where):
    if type(value) is not int or value < 0:
        raise ValueError(f"{where}: expected a nonnegative integer")
    return value


def measurement(value, where):
    if (type(value) not in (int, float) or value < 0
            or (type(value) is float and not math.isfinite(value))):
        raise ValueError(f"{where}: expected a finite nonnegative number")
    return value


def context(row, where):
    context_id = identifier(row.get("contextId"), f"{where}.contextId")
    seed = row.get("seed")
    if type(seed) is not int:
        raise ValueError(f"{where}.seed: expected an integer")
    fields = {key: identifier(row.get(key), f"{where}.{key}") for key in CONTEXT_IDS}
    players = {}
    roster = array(row.get("players"), f"{where}.players")
    if len(roster) not in PLAYER_COUNTS:
        raise ValueError(f"{where}.players: expected 1–4 players")
    for index, value in enumerate(roster):
        player_where = f"{where}.players[{index}]"
        player = object_value(value, player_where)
        player_id = identifier(player.get("playerId"), f"{player_where}.playerId")
        breed = identifier(player.get("breedId"), f"{player_where}.breedId")
        size = identifier(player.get("sizeId"), f"{player_where}.sizeId")
        if player_id in players:
            raise ValueError(f"{player_where}: duplicate playerId {player_id!r}")
        players[player_id] = (breed, size)
    return context_id, {"seed": seed, **fields, "players": players}


def expected_contexts(manifest, reasons):
    object_value(manifest, "manifest")
    if manifest.get("fixtureId") != FIXTURE_ID:
        raise ValueError(f"manifest.fixtureId: expected {FIXTURE_ID}")
    contexts = {}
    counts = {}
    for index, value in enumerate(array(manifest.get("contexts"), "manifest.contexts", nonempty=True)):
        where = f"manifest.contexts[{index}]"
        context_id, fields = context(object_value(value, where), where)
        if context_id in contexts:
            raise ValueError(f"{where}: duplicate contextId {context_id!r}")
        contexts[context_id] = fields
        players = fields["players"]
        for breed_size in players.values():
            counts.setdefault(breed_size, set()).add(len(players))
    for (breed, size), covered in counts.items():
        missing = PLAYER_COUNTS - covered
        if missing:
            reasons.append(f"manifest: {breed}/{size} missing player counts {sorted(missing)}")
    return contexts


def check_player_evidence(run, players, branch, where, reasons):
    seen = set()
    for index, value in enumerate(array(run.get("playerEvidence"), f"{where}.playerEvidence")):
        evidence_where = f"{where}.playerEvidence[{index}]"
        evidence = object_value(value, evidence_where)
        player_id = identifier(evidence.get("playerId"), f"{evidence_where}.playerId")
        if "branchInput" not in evidence or "exitTick" not in evidence:
            raise ValueError(f"{evidence_where}: branchInput and exitTick are required")
        accepted_input = evidence["branchInput"]
        input_tick = None
        if accepted_input is not None:
            input_where = f"{evidence_where}.branchInput"
            entry = object_value(accepted_input, input_where)
            source = identifier(entry.get("source"), f"{input_where}.source")
            selected = identifier(entry.get("branchId"), f"{input_where}.branchId")
            accepted_tick = tick(entry.get("tick"), f"{input_where}.tick")
            if source == "gameplay" and selected == branch:
                input_tick = accepted_tick
        exit_tick = evidence["exitTick"]
        if exit_tick is not None:
            tick(exit_tick, f"{evidence_where}.exitTick")

        if player_id in seen:
            reasons.append(f"{where}: duplicate player evidence for {player_id}")
        seen.add(player_id)
        if player_id not in players:
            reasons.append(f"{where}: unexpected player evidence for {player_id}")
        if input_tick is None:
            reasons.append(f"{where}: {player_id}: gameplay input did not select {branch}")
        if exit_tick is None or (input_tick is not None and exit_tick < input_tick):
            reasons.append(f"{where}: {player_id}: exit not recorded at or after branch input")

    for player_id in sorted(players.keys() - seen):
        reasons.append(f"{where}: {player_id}: missing player evidence")


def recount(manifest, report):
    reasons = []
    expected = expected_contexts(manifest, reasons)
    object_value(report, "report")
    fixture_id = identifier(report.get("fixtureId"), "report.fixtureId")
    if fixture_id != FIXTURE_ID:
        reasons.append(f"report.fixtureId: expected {FIXTURE_ID}, got {fixture_id!r}")

    seen = {context_id: set() for context_id in expected}
    measurements = []
    for index, value in enumerate(array(report.get("runs"), "report.runs", nonempty=True)):
        where = f"report.runs[{index}]"
        run = object_value(value, where)
        context_id, fields = context(run, where)
        branch = identifier(run.get("branchId"), f"{where}.branchId")
        routes = array(run.get("routeIds"), f"{where}.routeIds")
        for route in routes:
            identifier(route, f"{where}.routeIds")
        distance = measurement(run.get("distanceMeters"), f"{where}.distanceMeters")
        exposure = measurement(run.get("guardExposureSeconds"), f"{where}.guardExposureSeconds")
        outcome = run.get("outcome")
        if outcome not in OUTCOMES:
            raise ValueError(f"{where}.outcome: expected one of {', '.join(OUTCOMES)}")
        errors = array(run.get("errors"), f"{where}.errors")

        label = f"{where} ({context_id}, {branch})"
        planned = expected.get(context_id)
        if planned is None:
            reasons.append(f"{label}: unexpected context")
        else:
            for field, planned_value in planned.items():
                if fields[field] != planned_value:
                    reasons.append(f"{label}: context mismatch in {field}")
            branches_seen = seen[context_id]
            if branch in branches_seen:
                reasons.append(f"{label}: duplicate branch {branch}")
            branches_seen.add(branch)

        if branch not in BRANCHES:
            reasons.append(f"{label}: unexpected branch")
        else:
            route, length = BRANCHES[branch]
            if routes != [route]:
                reasons.append(f"{label}: routeIds must be [{route!r}] for {branch}")
            # Both exact lengths also enforce the signed 12 m difference.
            if distance != length:
                reasons.append(f"{label}: distanceMeters {distance} != {length} (service 30 m, yard 18 m)")
        if outcome != "pass":
            reasons.append(f"{label}: outcome {outcome!r}")
        if errors:
            reasons.append(f"{label}: errors array is not empty")
        players = (planned if planned is not None else fields)["players"]
        check_player_evidence(run, players, branch, label, reasons)
        measurements.append({
            "contextId": context_id, "branchId": branch,
            "distanceMeters": distance, "guardExposureSeconds": exposure,
        })

    for context_id, branches_seen in seen.items():
        for branch in sorted(BRANCHES.keys() - branches_seen):
            reasons.append(f"{context_id}: missing branch {branch}")
    return {
        "status": "FAIL" if reasons else "PASS",
        "contexts": len(expected),
        "measurements": measurements,
        "reasons": reasons,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        reject_constant(value)
    return number


def load_json(path):
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file, object_pairs_hook=unique_object,
                             parse_constant=reject_constant, parse_float=finite_float)
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(f"{path}: {error}") from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args(argv)
    try:
        result = recount(load_json(args.manifest), load_json(args.report))
    except (ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
