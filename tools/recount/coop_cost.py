"""Independent exact recount of R20 coop overhead shares (tasks and code)."""

import sys

sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import json
import math
from pathlib import Path

THRESHOLD = Fraction(1, 2)


class InputError(ValueError):
    """Raised when input JSON or metric values are invalid (exit code 2)."""


def _as_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(text):
    raise InputError(f"non-finite JSON constant {text!r}")


def _parse_non_empty_str(value, field):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{field} must be a non-empty string")
    return value.strip()


def _parse_exact_number(value, field):
    if isinstance(value, bool):
        raise InputError(f"{field} must be a number, got bool")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise InputError(f"{field} must be finite")
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InputError(f"{field} must be finite")
        return Fraction(value)
    raise InputError(f"{field} must be a number, got {type(value).__name__}")


def _format_number(value):
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _format_percent(ratio):
    # High-precision decimal percentage for display only; never used for comparison.
    pct = (Decimal(ratio.numerator) * Decimal(100)) / Decimal(ratio.denominator)
    return f"{pct.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)}%"


def evaluate_share(name, raw_section, default_window=None):
    if not isinstance(raw_section, dict):
        raise InputError(f"{name} must be a JSON object")

    units = _parse_non_empty_str(raw_section.get("units"), f"{name}.units")
    raw_window = raw_section.get("window", default_window)
    window = _parse_non_empty_str(raw_window, f"{name}.window")

    if "coop" not in raw_section:
        raise InputError(f"{name}.coop is required")
    if "total" not in raw_section:
        raise InputError(f"{name}.total is required")

    raw_coop = raw_section["coop"]
    raw_total = raw_section["total"]
    coop = _parse_exact_number(raw_coop, f"{name}.coop")
    total = _parse_exact_number(raw_total, f"{name}.total")

    if total <= 0:
        raise InputError(f"{name}.total must be > 0 (got {_format_number(raw_total)})")
    if coop < 0:
        raise InputError(f"{name}.coop must be >= 0 (got {_format_number(raw_coop)})")
    if coop > total:
        raise InputError(
            f"{name}.coop ({_format_number(raw_coop)}) must not exceed "
            f"{name}.total ({_format_number(raw_total)})"
        )

    ratio = coop / total
    exceeded = ratio > THRESHOLD
    at_boundary = ratio == THRESHOLD

    return {
        "name": name,
        "window": window,
        "units": units,
        "coop": coop,
        "total": total,
        "ratio": ratio,
        "percent_str": _format_percent(ratio),
        "exceeded": exceeded,
        "at_boundary": at_boundary,
        "verdict": "FAIL" if exceeded else "PASS",
    }


def evaluate_report(data):
    if not isinstance(data, dict):
        raise InputError("root JSON value must be an object")

    default_window = data.get("window")
    if default_window is not None:
        default_window = _parse_non_empty_str(default_window, "window")

    if "tasks" not in data:
        raise InputError("missing 'tasks' section")
    if "code" not in data:
        raise InputError("missing 'code' section")

    tasks = evaluate_share("tasks", data["tasks"], default_window=default_window)
    code = evaluate_share("code", data["code"], default_window=default_window)
    triggered = tasks["exceeded"] or code["exceeded"]

    return {
        "window": default_window,
        "tasks": tasks,
        "code": code,
        "triggered": triggered,
        "verdict": "FAIL" if triggered else "PASS",
        "exit_code": 1 if triggered else 0,
    }


def load_json(source):
    try:
        if source == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(source).read_text(encoding="utf-8")
        return json.loads(
            raw,
            object_pairs_hook=_as_object,
            parse_float=Decimal,
            parse_constant=_reject_constant,
        )
    except InputError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(str(exc)) from exc


def _format_share_line(share):
    relation = ">" if share["exceeded"] else ("==" if share["at_boundary"] else "<")
    boundary_note = " (exact 50% boundary)" if share["at_boundary"] else ""
    return (
        f"{share['name']}: {share['coop']}/{share['total']} "
        f"(exact={share['ratio']}, {share['percent_str']}) "
        f"[{share['units']}; window={share['window']}] "
        f"{relation} 1/2 -> {share['verdict']}{boundary_note}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Path to JSON input file (or '-' for stdin)")
    args = parser.parse_args(argv)

    try:
        data = load_json(args.input)
        result = evaluate_report(data)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(_format_share_line(result["tasks"]))
    print(_format_share_line(result["code"]))
    if result["triggered"]:
        print("R20 VERDICT: FAIL (coop overhead > 50% threshold triggered)")
    else:
        print("R20 VERDICT: PASS (coop overhead <= 50%)")
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
