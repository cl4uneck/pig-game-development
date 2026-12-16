"""Independent stdlib recount for M3 criterion 3 (headless run speed)."""

from __future__ import annotations

import argparse
from collections import Counter
from fractions import Fraction
import json
import math
from pathlib import Path
import sys
from typing import Any


DEFAULT_SEED_SPEC = "0..199"
DEFAULT_MIN_SPEEDUP = Fraction(5, 1)
REQUIRED_RECORD_FIELDS = ("seed", "load_s", "gen_s", "sim_s", "simulated_s")


class InputValidationError(ValueError):
    """Raised when input JSON or record schema is invalid or incomplete."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InputValidationError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_non_finite_constant(token: str) -> Any:
    raise InputValidationError(f"non-finite JSON constant {token!r}")


def _parse_json_float_exact(token: str) -> Fraction:
    return Fraction(token)


def parse_json_text(text: str) -> Any:
    """Parse JSON with duplicate-key rejection, finite checks, and exact numbers."""
    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_float=_parse_json_float_exact,
            parse_constant=_reject_non_finite_constant,
        )
    except InputValidationError:
        raise
    except (json.JSONDecodeError, ValueError, ArithmeticError, RecursionError) as exc:
        raise InputValidationError(f"invalid JSON: {exc}") from exc


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InputValidationError(f"{field} must be an integer, got {type(value).__name__}")
    return value


def _require_number(value: Any, field: str) -> Fraction:
    if isinstance(value, bool):
        raise InputValidationError(f"{field} must be a number, got bool")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InputValidationError(f"{field} must be finite, got {value!r}")
        return Fraction(str(value))
    raise InputValidationError(f"{field} must be a number, got {type(value).__name__}")


def parse_seed_spec(spec: str) -> list[int]:
    """Parse a seed specification like '0..199' or '0,1,2' into unique ordered ints."""
    raw = spec.strip()
    if not raw:
        raise InputValidationError("seed specification must not be empty")

    seeds: list[int] = []
    seen: set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            raise InputValidationError(f"empty token in seed specification {spec!r}")
        if ".." in token:
            bounds = token.split("..")
            if len(bounds) != 2:
                raise InputValidationError(f"invalid seed range {token!r}")
            try:
                start = int(bounds[0].strip())
                end = int(bounds[1].strip())
            except ValueError as exc:
                raise InputValidationError(f"invalid integer in seed range {token!r}") from exc
            if end < start:
                raise InputValidationError(f"descending seed range {token!r}")
            for seed in range(start, end + 1):
                if seed not in seen:
                    seen.add(seed)
                    seeds.append(seed)
        else:
            try:
                seed = int(token)
            except ValueError as exc:
                raise InputValidationError(f"invalid seed integer {token!r}") from exc
            if seed not in seen:
                seen.add(seed)
                seeds.append(seed)
    return seeds


def _extract_records(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if "records" in payload and "runs" in payload:
            raise InputValidationError("input object must not contain both 'records' and 'runs'")
        if "records" in payload:
            records = payload["records"]
        elif "runs" in payload:
            records = payload["runs"]
        else:
            raise InputValidationError("input object must contain 'records' (or 'runs')")
        if not isinstance(records, list):
            raise InputValidationError("records must be a JSON array")
        return records
    raise InputValidationError("top-level JSON value must be an array or object")


def _normalize_record(raw: Any, index: int) -> dict[str, Any]:
    where = f"records[{index}]"
    if not isinstance(raw, dict):
        raise InputValidationError(f"{where} must be a JSON object")

    for field in REQUIRED_RECORD_FIELDS:
        if field not in raw:
            raise InputValidationError(f"{where} missing required field {field!r}")

    seed = _require_int(raw["seed"], f"{where}.seed")
    load_s = _require_number(raw["load_s"], f"{where}.load_s")
    gen_s = _require_number(raw["gen_s"], f"{where}.gen_s")
    sim_s = _require_number(raw["sim_s"], f"{where}.sim_s")
    simulated_s = _require_number(raw["simulated_s"], f"{where}.simulated_s")

    for name, val in (("load_s", load_s), ("gen_s", gen_s), ("sim_s", sim_s)):
        if val < 0:
            raise InputValidationError(f"{where}.{name} must be non-negative")
    if simulated_s <= 0:
        raise InputValidationError(f"{where}.simulated_s must be positive")

    wall_s = load_s + gen_s + sim_s
    if wall_s <= 0:
        raise InputValidationError(f"{where} total wall_s must be positive")

    if "wall_s" in raw:
        reported_wall = _require_number(raw["wall_s"], f"{where}.wall_s")
        if reported_wall != wall_s:
            raise InputValidationError(
                f"{where}.wall_s ({reported_wall}) does not equal load_s + gen_s + sim_s ({wall_s})"
            )

    return {
        "seed": seed,
        "load_s": load_s,
        "gen_s": gen_s,
        "sim_s": sim_s,
        "wall_s": wall_s,
        "simulated_s": simulated_s,
        "speedup": simulated_s / wall_s,
    }


def _fraction_str(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


def evaluate_headless_speed(
    payload: Any,
    *,
    expected_seeds: list[int] | None = None,
    min_speedup: Fraction = DEFAULT_MIN_SPEEDUP,
    max_wall_s: Fraction | None = None,
) -> dict[str, Any]:
    """Validate normalized records and evaluate M3 criterion 3 without rounding."""
    if min_speedup <= 0:
        raise InputValidationError("min_speedup must be positive")
    if max_wall_s is not None and max_wall_s <= 0:
        raise InputValidationError("max_wall_s must be positive")

    expected = expected_seeds if expected_seeds is not None else parse_seed_spec(DEFAULT_SEED_SPEC)
    if not expected:
        raise InputValidationError("expected_seeds must not be empty")
    expected_set = set(expected)

    raw_records = _extract_records(payload)
    if not raw_records:
        raise InputValidationError("records list must not be empty")

    normalized = [_normalize_record(item, idx) for idx, item in enumerate(raw_records)]

    seed_counts = Counter(rec["seed"] for rec in normalized)
    missing_seeds = sorted(seed for seed in expected_set if seed_counts[seed] == 0)
    duplicate_seeds = {
        str(seed): count for seed, count in sorted(seed_counts.items()) if count > 1
    }
    unexpected_seeds = sorted(seed for seed in seed_counts if seed not in expected_set)

    total_load = sum((rec["load_s"] for rec in normalized), Fraction(0, 1))
    total_gen = sum((rec["gen_s"] for rec in normalized), Fraction(0, 1))
    total_sim = sum((rec["sim_s"] for rec in normalized), Fraction(0, 1))
    total_wall = total_load + total_gen + total_sim
    total_simulated = sum((rec["simulated_s"] for rec in normalized), Fraction(0, 1))
    total_speedup = total_simulated / total_wall

    failing_seeds: list[dict[str, Any]] = []
    for rec in sorted(normalized, key=lambda r: r["seed"]):
        if rec["speedup"] < min_speedup:
            failing_seeds.append(
                {
                    "seed": rec["seed"],
                    "wall_s": float(rec["wall_s"]),
                    "simulated_s": float(rec["simulated_s"]),
                    "speedup": float(rec["speedup"]),
                    "speedup_exact": _fraction_str(rec["speedup"]),
                }
            )

    failure_reasons: list[str] = []
    if missing_seeds:
        failure_reasons.append(f"missing_seeds:{len(missing_seeds)}")
    if duplicate_seeds:
        failure_reasons.append(f"duplicate_seeds:{len(duplicate_seeds)}")
    if unexpected_seeds:
        failure_reasons.append(f"unexpected_seeds:{len(unexpected_seeds)}")
    if total_speedup < min_speedup:
        failure_reasons.append("aggregate_speedup_below_threshold")
    if max_wall_s is not None and total_wall > max_wall_s:
        failure_reasons.append("total_wall_s_above_max")
    if failing_seeds:
        failure_reasons.append(f"per_seed_speedup_below_threshold:{len(failing_seeds)}")

    passed = not failure_reasons
    return {
        "status": "PASS" if passed else "FAIL",
        "passed": passed,
        "min_speedup": float(min_speedup),
        "min_speedup_exact": _fraction_str(min_speedup),
        "max_wall_s": float(max_wall_s) if max_wall_s is not None else None,
        "expected_seed_count": len(expected_set),
        "observed_record_count": len(normalized),
        "unique_seed_count": len(seed_counts),
        "totals": {
            "load_s": float(total_load),
            "gen_s": float(total_gen),
            "sim_s": float(total_sim),
            "wall_s": float(total_wall),
            "simulated_s": float(total_simulated),
            "speedup": float(total_speedup),
            "speedup_exact": _fraction_str(total_speedup),
        },
        "seed_coverage": {
            "missing_seeds": missing_seeds,
            "duplicate_seeds": duplicate_seeds,
            "unexpected_seeds": unexpected_seeds,
        },
        "failing_seeds": failing_seeds,
        "failure_reasons": failure_reasons,
    }


def _parse_fraction_arg(text: str) -> Fraction:
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise argparse.ArgumentTypeError(f"invalid numeric value {text!r}") from exc
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_path", help="Path to normalized JSON input, or '-' for stdin")
    parser.add_argument(
        "--seeds",
        default=DEFAULT_SEED_SPEC,
        help="Expected seed list/range (default: 0..199)",
    )
    parser.add_argument(
        "--min-speedup",
        type=_parse_fraction_arg,
        default=DEFAULT_MIN_SPEEDUP,
        help="Minimum required speedup factor simulated_s / wall_s (default: 5)",
    )
    parser.add_argument(
        "--max-wall-s",
        type=_parse_fraction_arg,
        default=None,
        help="Optional maximum allowed total wall-clock seconds",
    )
    args = parser.parse_args(argv)

    try:
        expected_seeds = parse_seed_spec(args.seeds)
        if args.input_path == "-":
            raw_text = sys.stdin.read()
        else:
            raw_text = Path(args.input_path).read_text(encoding="utf-8")
        payload = parse_json_text(raw_text)
        report = evaluate_headless_speed(
            payload,
            expected_seeds=expected_seeds,
            min_speedup=args.min_speedup,
            max_wall_s=args.max_wall_s,
        )
    except (OSError, InputValidationError) as exc:
        error_payload = {"status": "ERROR", "passed": False, "error": str(exc)}
        print(json.dumps(error_payload, indent=2, sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
