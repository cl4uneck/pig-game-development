"""Independent stdlib recount and evaluation for Probe 2.3 (M2 herd benchmark).

Validates raw Sim.Core, frame, and stuck-interval telemetry per run and phase
(excluding warmup), computes exact nearest-rank p95/p99 and max without float
rounding errors, and emits a deterministic JSON verdict.

Exit codes:
    0: PASS (all criteria met and telemetry complete/confirmed)
    1: FAIL or UNCONFIRMED (threshold/stuck violation or incomplete telemetry)
    2: Invalid CLI arguments, unreadable file, malformed JSON, or schema error
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import sys
from typing import Any

SIM_CORE_REF_PC_THRESHOLD_MS = Fraction(2, 1)
SIM_CORE_MAC_THRESHOLD_MS = Fraction(1, 1)
FRAME_THRESHOLD_MS = Fraction(167, 10)
STUCK_THRESHOLD_S = Fraction(10, 1)
REQUIRED_ACTIVE_PIGS = 100

VALID_MACHINE_PROFILES = {
    "reference_pc": SIM_CORE_REF_PC_THRESHOLD_MS,
    "mac": SIM_CORE_MAC_THRESHOLD_MS,
}


def as_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON object keys."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_non_finite_constant(text: str) -> Any:
    """Reject NaN, Infinity, and -Infinity in JSON."""
    raise ValueError(f"non-finite JSON number {text}")


def load_json_strict(path: Path) -> Any:
    """Load JSON strictly with duplicate-key rejection and exact decimal parsing."""
    with path.open(encoding="utf-8") as handle:
        return json.load(
            handle,
            object_pairs_hook=as_object,
            parse_float=Fraction,
            parse_constant=reject_non_finite_constant,
        )


def loads_json_strict(text: str) -> Any:
    """Load JSON string strictly with duplicate-key rejection and exact decimals."""
    return json.loads(
        text,
        object_pairs_hook=as_object,
        parse_float=Fraction,
        parse_constant=reject_non_finite_constant,
    )


def require_dict(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where}: expected object")
    return value


def require_list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: expected array")
    return value


def require_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where}: expected non-empty string")
    return value


def require_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{where}: expected boolean")
    return value


def require_int(value: Any, where: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: expected integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{where}: expected integer >= {minimum}")
    return value


def to_fraction(value: Any, where: str, *, minimum: Fraction | None = None) -> Fraction:
    if isinstance(value, bool):
        raise ValueError(f"{where}: boolean is not a number")
    if isinstance(value, Fraction):
        result = value
    elif isinstance(value, int):
        result = Fraction(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{where}: non-finite number")
        result = Fraction(str(value))
    else:
        raise ValueError(f"{where}: expected number")
    if minimum is not None and result < minimum:
        raise ValueError(f"{where}: expected number >= {minimum}")
    return result


def serialize_fraction(value: Fraction) -> int | float:
    """Convert an exact Fraction to int (if integral) or float for JSON output."""
    if value.denominator == 1:
        return int(value.numerator)
    return float(value)


def nearest_rank(ordered: list[Fraction], percent: int) -> Fraction:
    """Compute exact nearest-rank percentile ceil(percent/100 * N) on sorted values."""
    if not ordered:
        raise ValueError("cannot compute percentile of empty sample list")
    rank = (percent * len(ordered) + 99) // 100
    return ordered[rank - 1]


def combine_verdicts(verdicts: list[str]) -> str:
    """Combine verdicts with precedence FAIL > UNCONFIRMED > PASS."""
    if "FAIL" in verdicts:
        return "FAIL"
    if "UNCONFIRMED" in verdicts:
        return "UNCONFIRMED"
    return "PASS"


def _parse_samples(
    raw_samples: Any,
    where: str,
) -> list[tuple[Fraction | None, Fraction, str | None]]:
    """Parse sample array into (timestamp_ms, duration_ms, phase_name) tuples."""
    items = require_list(raw_samples, where)
    parsed: list[tuple[Fraction | None, Fraction, str | None]] = []
    last_ts: Fraction | None = None

    for idx, item in enumerate(items):
        item_where = f"{where}[{idx}]"
        if isinstance(item, dict):
            ts_raw = item.get("timestamp_ms")
            ts = to_fraction(ts_raw, f"{item_where}.timestamp_ms", minimum=Fraction(0)) if ts_raw is not None else None
            if ts is not None:
                if last_ts is not None and ts < last_ts:
                    raise ValueError(f"{item_where}.timestamp_ms: timestamps must be monotonic")
                last_ts = ts
            if "duration_ms" not in item:
                raise ValueError(f"{item_where}: missing duration_ms")
            dur = to_fraction(item["duration_ms"], f"{item_where}.duration_ms", minimum=Fraction(0))
            phase = item.get("phase")
            if phase is not None:
                phase = require_str(phase, f"{item_where}.phase")
            parsed.append((ts, dur, phase))
        else:
            dur = to_fraction(item, item_where, minimum=Fraction(0))
            parsed.append((None, dur, None))
    return parsed


def _evaluate_metric_samples(
    durations: list[Fraction],
    threshold_ms: Fraction | None,
    dropped_samples: int,
    telemetry_complete: bool,
    metric_name: str,
) -> dict[str, Any]:
    """Compute exact p95/p99/max and evaluate against threshold."""
    reasons: list[str] = []
    if not telemetry_complete:
        reasons.append(f"{metric_name}: incomplete telemetry")
    if dropped_samples > 0:
        reasons.append(f"{metric_name}: dropped_samples={dropped_samples}")
    if not durations:
        reasons.append(f"{metric_name}: no measured samples")
        return {
            "count": 0,
            "dropped_samples": dropped_samples,
            "max_ms": None,
            "over_budget_count": 0,
            "over_budget_total_ms": 0,
            "p95_ms": None,
            "p99_ms": None,
            "reasons": reasons,
            "threshold_ms": serialize_fraction(threshold_ms) if threshold_ms is not None else None,
            "verdict": "UNCONFIRMED",
        }

    ordered = sorted(durations)
    p95 = nearest_rank(ordered, 95)
    p99 = nearest_rank(ordered, 99)
    max_val = ordered[-1]

    over_count = 0
    over_total = Fraction(0)
    if threshold_ms is not None:
        over = [d for d in durations if d > threshold_ms]
        over_count = len(over)
        over_total = sum(over, Fraction(0))

    if threshold_ms is None:
        reasons.append(f"{metric_name}: machine profile unconfirmed, threshold unknown")
        verdict = "UNCONFIRMED"
    elif p95 > threshold_ms:
        reasons.append(
            f"{metric_name}: p95 {serialize_fraction(p95)} ms > {serialize_fraction(threshold_ms)} ms"
        )
        verdict = "FAIL"
    elif reasons:
        verdict = "UNCONFIRMED"
    else:
        verdict = "PASS"

    return {
        "count": len(durations),
        "dropped_samples": dropped_samples,
        "max_ms": serialize_fraction(max_val),
        "over_budget_count": over_count,
        "over_budget_total_ms": serialize_fraction(over_total),
        "p95_ms": serialize_fraction(p95),
        "p99_ms": serialize_fraction(p99),
        "reasons": reasons,
        "threshold_ms": serialize_fraction(threshold_ms) if threshold_ms is not None else None,
        "verdict": verdict,
    }


def _evaluate_stuck_intervals(run: dict[str, Any], where: str) -> dict[str, Any]:
    """Evaluate stuck intervals against the > 10.0 s threshold."""
    stuck_complete = True
    if "stuck_telemetry_complete" in run:
        stuck_complete = require_bool(run["stuck_telemetry_complete"], f"{where}.stuck_telemetry_complete")

    raw_intervals = run.get("stuck_intervals")
    if raw_intervals is None:
        return {
            "checked_intervals": 0,
            "excluded_pauses": 0,
            "inactive_goal_intervals": 0,
            "max_active_duration_s": None,
            "reasons": ["stuck_intervals: missing telemetry"],
            "verdict": "UNCONFIRMED",
            "violations": [],
        }

    intervals = require_list(raw_intervals, f"{where}.stuck_intervals")
    reasons: list[str] = []
    if not stuck_complete:
        reasons.append("stuck_intervals: incomplete telemetry")

    checked = 0
    excluded_pauses = 0
    inactive_goals = 0
    ambiguous = False
    max_active: Fraction | None = None
    violations: list[dict[str, Any]] = []

    for idx, entry in enumerate(intervals):
        entry_where = f"{where}.stuck_intervals[{idx}]"
        obj = require_dict(entry, entry_where)

        excluded = False
        if "excluded_pause" in obj:
            excluded = require_bool(obj["excluded_pause"], f"{entry_where}.excluded_pause")
        if excluded:
            excluded_pauses += 1
            continue

        goal_raw = obj.get("active_reachable_goal", True)
        if goal_raw is None or goal_raw == "ambiguous":
            ambiguous = True
            reasons.append(f"{entry_where}: ambiguous goal reachability")
            continue
        active_goal = require_bool(goal_raw, f"{entry_where}.active_reachable_goal")
        if not active_goal:
            inactive_goals += 1
            continue

        if "duration_s" in obj:
            duration_s = to_fraction(obj["duration_s"], f"{entry_where}.duration_s", minimum=Fraction(0))
        elif "start_s" in obj and "end_s" in obj:
            start_s = to_fraction(obj["start_s"], f"{entry_where}.start_s", minimum=Fraction(0))
            end_s = to_fraction(obj["end_s"], f"{entry_where}.end_s", minimum=Fraction(0))
            if end_s < start_s:
                raise ValueError(f"{entry_where}: end_s < start_s")
            duration_s = end_s - start_s
        elif "duration_ms" in obj:
            duration_s = to_fraction(obj["duration_ms"], f"{entry_where}.duration_ms", minimum=Fraction(0)) / 1000
        elif "start_ms" in obj and "end_ms" in obj:
            start_ms = to_fraction(obj["start_ms"], f"{entry_where}.start_ms", minimum=Fraction(0))
            end_ms = to_fraction(obj["end_ms"], f"{entry_where}.end_ms", minimum=Fraction(0))
            if end_ms < start_ms:
                raise ValueError(f"{entry_where}: end_ms < start_ms")
            duration_s = (end_ms - start_ms) / 1000
        else:
            raise ValueError(f"{entry_where}: missing duration_s/duration_ms or start/end")

        checked += 1
        if max_active is None or duration_s > max_active:
            max_active = duration_s

        if duration_s > STUCK_THRESHOLD_S:
            violation: dict[str, Any] = {
                "duration_s": serialize_fraction(duration_s),
                "index": idx,
            }
            if "pig_id" in obj:
                violation["pig_id"] = obj["pig_id"]
            if "reason" in obj and isinstance(obj["reason"], str):
                violation["reason"] = obj["reason"]
            violations.append(violation)

    if violations:
        reasons.append(
            f"stuck_intervals: {len(violations)} active-goal interval(s) > {serialize_fraction(STUCK_THRESHOLD_S)} s"
        )
        verdict = "FAIL"
    elif ambiguous or not stuck_complete:
        verdict = "UNCONFIRMED"
    else:
        verdict = "PASS"

    return {
        "checked_intervals": checked,
        "excluded_pauses": excluded_pauses,
        "inactive_goal_intervals": inactive_goals,
        "max_active_duration_s": serialize_fraction(max_active) if max_active is not None else None,
        "reasons": reasons,
        "verdict": verdict,
        "violations": violations,
    }


def _collect_run_phases(
    run: dict[str, Any],
    where: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract measured phases and exclude warmup samples/phases."""
    warmup_end_ms = Fraction(0)
    if "warmup_end_ms" in run:
        warmup_end_ms = to_fraction(run["warmup_end_ms"], f"{where}.warmup_end_ms", minimum=Fraction(0))

    warmup_excluded = {
        "frame_samples": 0,
        "phases": [],
        "sim_core_samples": 0,
    }

    has_nested_phases = "phases" in run
    has_flat_sim = "sim_core_samples" in run
    has_flat_frame = "frame_samples" in run

    phase_specs: list[dict[str, Any]] = []
    warmup_ranges: list[tuple[Fraction, Fraction]] = []
    if has_nested_phases:
        raw_phases = require_list(run["phases"], f"{where}.phases")
        for idx, p in enumerate(raw_phases):
            p_where = f"{where}.phases[{idx}]"
            p_obj = require_dict(p, p_where)
            name = require_str(p_obj.get("name", p_obj.get("phase")), f"{p_where}.name")
            is_warmup = False
            if "is_warmup" in p_obj:
                is_warmup = require_bool(p_obj["is_warmup"], f"{p_where}.is_warmup")
            elif name.lower() == "warmup":
                is_warmup = True

            start_ms = to_fraction(p_obj["start_ms"], f"{p_where}.start_ms", minimum=Fraction(0)) if "start_ms" in p_obj else None
            end_ms = to_fraction(p_obj["end_ms"], f"{p_where}.end_ms", minimum=Fraction(0)) if "end_ms" in p_obj else None
            if start_ms is not None and end_ms is not None and end_ms <= start_ms:
                raise ValueError(f"{p_where}: end_ms must be > start_ms")

            p_complete = True
            if "telemetry_complete" in p_obj:
                p_complete = require_bool(p_obj["telemetry_complete"], f"{p_where}.telemetry_complete")

            p_dropped = require_int(p_obj.get("dropped_samples", 0), f"{p_where}.dropped_samples", minimum=0)
            sim_dropped = require_int(p_obj.get("sim_core_dropped_samples", p_dropped), f"{p_where}.sim_core_dropped_samples", minimum=0)
            frame_dropped = require_int(p_obj.get("frame_dropped_samples", p_dropped), f"{p_where}.frame_dropped_samples", minimum=0)

            sim_raw = _parse_samples(p_obj.get("sim_core_samples", []), f"{p_where}.sim_core_samples")
            frame_raw = _parse_samples(p_obj.get("frame_samples", []), f"{p_where}.frame_samples")

            if is_warmup:
                warmup_excluded["phases"].append(name)
                if start_ms is not None and end_ms is not None:
                    warmup_ranges.append((start_ms, end_ms))
                warmup_excluded["sim_core_samples"] += len(sim_raw)
                warmup_excluded["frame_samples"] += len(frame_raw)
                continue

            sim_filtered: list[Fraction] = []
            for ts, dur, _ in sim_raw:
                if ts is not None and ts < warmup_end_ms:
                    warmup_excluded["sim_core_samples"] += 1
                else:
                    sim_filtered.append(dur)

            frame_filtered: list[Fraction] = []
            for ts, dur, _ in frame_raw:
                if ts is not None and ts < warmup_end_ms:
                    warmup_excluded["frame_samples"] += 1
                else:
                    frame_filtered.append(dur)

            phase_specs.append({
                "name": name,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "telemetry_complete": p_complete,
                "sim_core_dropped": sim_dropped,
                "frame_dropped": frame_dropped,
                "sim_core_durations": sim_filtered,
                "frame_durations": frame_filtered,
            })

    if has_flat_sim or has_flat_frame:
        sim_flat = _parse_samples(run.get("sim_core_samples", []), f"{where}.sim_core_samples")
        frame_flat = _parse_samples(run.get("frame_samples", []), f"{where}.frame_samples")
        phase_map = {spec["name"]: spec for spec in phase_specs}

        def assign_samples(
            samples: list[tuple[Fraction | None, Fraction, str | None]],
            target_key: str,
            warmup_key: str,
        ) -> None:
            for ts, dur, tag in samples:
                if ts is not None and ts < warmup_end_ms:
                    warmup_excluded[warmup_key] += 1
                    continue
                if tag is not None and tag.lower() == "warmup":
                    warmup_excluded[warmup_key] += 1
                    continue

                if tag is None and ts is not None and any(s <= ts < e for s, e in warmup_ranges):
                    warmup_excluded[warmup_key] += 1
                    continue

                matched_name: str | None = tag
                if matched_name is None and ts is not None:
                    for spec in phase_specs:
                        s, e = spec["start_ms"], spec["end_ms"]
                        if s is not None and e is not None and s <= ts < e:
                            matched_name = spec["name"]
                            break
                if matched_name is None:
                    if not has_nested_phases:
                        matched_name = "steady"
                    else:
                        raise ValueError(f"{where}.{warmup_key}: sample cannot be assigned to a phase")

                if matched_name in warmup_excluded["phases"]:
                    warmup_excluded[warmup_key] += 1
                    continue

                if matched_name not in phase_map:
                    spec = {
                        "name": matched_name,
                        "start_ms": None,
                        "end_ms": None,
                        "telemetry_complete": True,
                        "sim_core_dropped": 0,
                        "frame_dropped": 0,
                        "sim_core_durations": [],
                        "frame_durations": [],
                    }
                    phase_specs.append(spec)
                    phase_map[matched_name] = spec

                phase_map[matched_name][target_key].append(dur)

        assign_samples(sim_flat, "sim_core_durations", "sim_core_samples")
        assign_samples(frame_flat, "frame_durations", "frame_samples")

    return phase_specs, warmup_excluded


def evaluate_report(report: Any) -> dict[str, Any]:
    """Validate and evaluate a Probe 2.3 herd measurement report."""
    root = require_dict(report, "root")
    if "schema_version" in root:
        schema_version = require_int(root["schema_version"], "root.schema_version")
        if schema_version != 1:
            raise ValueError(f"root.schema_version: unsupported version {schema_version}")

    machine_raw = root.get("machine")
    machine_confirmed = False
    machine_profile = "unknown"
    sim_threshold: Fraction | None = None
    preliminary_mac = False

    if isinstance(machine_raw, dict):
        profile_raw = machine_raw.get("profile")
        if isinstance(profile_raw, str) and profile_raw:
            machine_profile = profile_raw
        explicit_confirmed = machine_raw.get("confirmed")
        if explicit_confirmed is not None:
            machine_confirmed = require_bool(explicit_confirmed, "machine.confirmed")
        else:
            machine_confirmed = machine_profile in VALID_MACHINE_PROFILES

        if machine_confirmed and machine_profile in VALID_MACHINE_PROFILES:
            sim_threshold = VALID_MACHINE_PROFILES[machine_profile]
            preliminary_mac = machine_profile == "mac"
    elif machine_raw is not None:
        raise ValueError("machine: expected object")

    raw_runs = require_list(root.get("runs"), "runs")
    evaluated_runs: list[dict[str, Any]] = []
    run_verdicts: list[str] = []
    global_reasons: list[str] = []

    if not machine_confirmed or sim_threshold is None:
        global_reasons.append(f"machine profile {machine_profile!r} is unconfirmed")

    if not raw_runs:
        global_reasons.append("runs: no runs provided")

    for r_idx, r_raw in enumerate(raw_runs):
        r_where = f"runs[{r_idx}]"
        run = require_dict(r_raw, r_where)
        run_id = run.get("run_id")
        if run_id is not None:
            run_id = require_str(run_id, f"{r_where}.run_id")
        else:
            run_id = f"run-{r_idx + 1}"

        scenario = run.get("scenario")
        if scenario is not None:
            scenario = require_str(scenario, f"{r_where}.scenario")

        seed = run.get("seed")
        if seed is not None:
            seed = require_int(seed, f"{r_where}.seed")

        active_pigs = run.get("active_pigs")
        if active_pigs is not None:
            active_pigs = require_int(active_pigs, f"{r_where}.active_pigs", minimum=0)

        run_complete = True
        if "telemetry_complete" in run:
            run_complete = require_bool(run["telemetry_complete"], f"{r_where}.telemetry_complete")

        run_dropped = require_int(run.get("dropped_samples", 0), f"{r_where}.dropped_samples", minimum=0)
        run_sim_dropped = require_int(
            run.get("sim_core_dropped_samples", run_dropped),
            f"{r_where}.sim_core_dropped_samples",
            minimum=0,
        )
        run_frame_dropped = require_int(
            run.get("frame_dropped_samples", run_dropped),
            f"{r_where}.frame_dropped_samples",
            minimum=0,
        )

        phase_specs, warmup_excluded = _collect_run_phases(run, r_where)
        evaluated_phases: list[dict[str, Any]] = []
        phase_verdicts: list[str] = []
        run_reasons: list[str] = []

        if active_pigs is None:
            run_reasons.append("active_pigs: missing")
        elif active_pigs != REQUIRED_ACTIVE_PIGS:
            run_reasons.append(f"active_pigs: {active_pigs} != {REQUIRED_ACTIVE_PIGS}")

        if not run_complete:
            run_reasons.append("run: incomplete telemetry")
        if run_dropped > 0:
            run_reasons.append(f"run: dropped_samples={run_dropped}")
        if not phase_specs:
            run_reasons.append("phases: no measured phases after warmup exclusion")

        for spec in phase_specs:
            sim_eval = _evaluate_metric_samples(
                spec["sim_core_durations"],
                sim_threshold,
                spec["sim_core_dropped"] + run_sim_dropped,
                run_complete and spec["telemetry_complete"],
                "sim_core",
            )
            frame_eval = _evaluate_metric_samples(
                spec["frame_durations"],
                FRAME_THRESHOLD_MS,
                spec["frame_dropped"] + run_frame_dropped,
                run_complete and spec["telemetry_complete"],
                "frame",
            )
            p_verdict = combine_verdicts([sim_eval["verdict"], frame_eval["verdict"]])
            p_reasons = sim_eval["reasons"] + frame_eval["reasons"]
            phase_verdicts.append(p_verdict)
            evaluated_phases.append({
                "frame": frame_eval,
                "phase": spec["name"],
                "reasons": p_reasons,
                "sim_core": sim_eval,
                "verdict": p_verdict,
            })

        stuck_eval = _evaluate_stuck_intervals(run, r_where)

        run_sub_verdicts = phase_verdicts + [stuck_eval["verdict"]]
        if run_reasons:
            run_sub_verdicts.append("UNCONFIRMED")
        run_verdict = combine_verdicts(run_sub_verdicts)
        run_verdicts.append(run_verdict)

        evaluated_runs.append({
            "active_pigs": active_pigs,
            "phases": evaluated_phases,
            "reasons": run_reasons,
            "run_id": run_id,
            "scenario": scenario,
            "seed": seed,
            "stuck": stuck_eval,
            "verdict": run_verdict,
            "warmup_excluded": warmup_excluded,
        })

    overall_candidates = list(run_verdicts)
    if global_reasons:
        overall_candidates.append("UNCONFIRMED")
    overall_verdict = combine_verdicts(overall_candidates)

    return {
        "machine": {
            "confirmed": machine_confirmed,
            "preliminary_mac": preliminary_mac,
            "profile": machine_profile,
            "sim_core_threshold_ms": serialize_fraction(sim_threshold) if sim_threshold is not None else None,
        },
        "runs": evaluated_runs,
        "schema_version": 1,
        "summary": {
            "reasons": global_reasons,
            "runs_fail": sum(1 for v in run_verdicts if v == "FAIL"),
            "runs_pass": sum(1 for v in run_verdicts if v == "PASS"),
            "runs_total": len(run_verdicts),
            "runs_unconfirmed": sum(1 for v in run_verdicts if v == "UNCONFIRMED"),
        },
        "thresholds": {
            "frame_ms": serialize_fraction(FRAME_THRESHOLD_MS),
            "sim_core_ms": serialize_fraction(sim_threshold) if sim_threshold is not None else None,
            "stuck_s": serialize_fraction(STUCK_THRESHOLD_S),
        },
        "verdict": overall_verdict,
    }


def format_json(data: dict[str, Any]) -> str:
    """Serialize output deterministically."""
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Path to Probe 2.3 JSON telemetry file")
    args = parser.parse_args(argv)

    try:
        raw = load_json_strict(args.report)
        result = evaluate_report(raw)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    print(format_json(result))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
