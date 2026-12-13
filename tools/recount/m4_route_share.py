"""Recount M4 route-usage share against the >= 5% threshold using exact integer math."""

import sys

sys.dont_write_bytecode = True

import argparse
from fractions import Fraction
import json
from pathlib import Path

THRESHOLD_PERCENT = 5


class InconclusiveDataError(ValueError):
    """Raised when route-share input data is missing, malformed, or inconsistent."""


def _as_unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InconclusiveDataError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _require_strict_int(value, field_name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise InconclusiveDataError(f"{field_name} must be an integer, got {type(value).__name__}")
    return value


def _require_non_empty_str(value, field_name):
    if not isinstance(value, str) or not value.strip():
        raise InconclusiveDataError(f"{field_name} must be a non-empty string")
    return value


def _format_exact_percent(numerator, denominator):
    hundred_pct = numerator * 100
    if hundred_pct % denominator == 0:
        return f"{hundred_pct // denominator}.00%"
    ten_thousand_pct = numerator * 10000
    if ten_thousand_pct % denominator == 0:
        whole, frac = divmod(ten_thousand_pct // denominator, 100)
        return f"{whole}.{frac:02d}%"
    return f"{Fraction(hundred_pct, denominator)}%"


def _parse_expected_routes(raw_expected):
    if not isinstance(raw_expected, list) or not raw_expected:
        raise InconclusiveDataError("expected_routes must be a non-empty list of route IDs")
    seen = set()
    ordered = []
    for index, item in enumerate(raw_expected):
        route_id = _require_non_empty_str(item, f"expected_routes[{index}]")
        if route_id in seen:
            raise InconclusiveDataError(f"duplicate route ID in expected_routes: {route_id!r}")
        seen.add(route_id)
        ordered.append(route_id)
    return ordered


def recount_route_shares(data, expected_routes=None, expected_total_runs=None):
    """Validate summary data and evaluate each route with exact integer arithmetic."""
    if not isinstance(data, dict):
        raise InconclusiveDataError("input root must be a JSON object")

    if "total_runs" not in data:
        raise InconclusiveDataError("missing total_runs")
    total_runs = _require_strict_int(data["total_runs"], "total_runs")
    if total_runs <= 0:
        raise InconclusiveDataError(f"total_runs must be positive, got {total_runs}")

    if expected_total_runs is not None:
        exp_total = _require_strict_int(expected_total_runs, "expected_total_runs")
        if exp_total <= 0:
            raise InconclusiveDataError(f"expected_total_runs must be positive, got {exp_total}")
        if total_runs != exp_total:
            raise InconclusiveDataError(
                f"total_runs ({total_runs}) does not match expected_total_runs ({exp_total})"
            )

    if expected_routes is not None and "expected_routes" in data:
        cli_expected = _parse_expected_routes(list(expected_routes))
        file_expected = _parse_expected_routes(data["expected_routes"])
        if set(cli_expected) != set(file_expected):
            raise InconclusiveDataError(
                "CLI expected_routes does not match expected_routes in input JSON"
            )
        ordered_expected = cli_expected
    elif expected_routes is not None:
        ordered_expected = _parse_expected_routes(list(expected_routes))
    elif "expected_routes" in data:
        ordered_expected = _parse_expected_routes(data["expected_routes"])
    else:
        raise InconclusiveDataError("missing expected_routes in input JSON and CLI")

    if "routes" not in data or not isinstance(data["routes"], list):
        raise InconclusiveDataError("routes must be a list")

    expected_set = set(ordered_expected)
    rows_by_id = {}

    for index, row in enumerate(data["routes"]):
        if not isinstance(row, dict):
            raise InconclusiveDataError(f"routes[{index}] must be an object")
        if "route_id" not in row:
            raise InconclusiveDataError(f"routes[{index}] missing route_id")
        route_id = _require_non_empty_str(row["route_id"], f"routes[{index}].route_id")

        if route_id not in expected_set:
            raise InconclusiveDataError(f"unknown route_id {route_id!r}")
        if route_id in rows_by_id:
            raise InconclusiveDataError(f"duplicate route_id {route_id!r}")

        if "uses" not in row:
            raise InconclusiveDataError(f"routes[{index}] ({route_id!r}) missing uses")
        uses = _require_strict_int(row["uses"], f"routes[{index}].uses")
        if uses < 0:
            raise InconclusiveDataError(
                f"routes[{index}] ({route_id!r}) uses must be non-negative, got {uses}"
            )
        if uses > total_runs:
            raise InconclusiveDataError(
                f"routes[{index}] ({route_id!r}) uses ({uses}) exceeds total_runs ({total_runs})"
            )

        if "total_runs" in row:
            row_total = _require_strict_int(row["total_runs"], f"routes[{index}].total_runs")
            if row_total != total_runs:
                raise InconclusiveDataError(
                    f"routes[{index}] ({route_id!r}) total_runs ({row_total}) != {total_runs}"
                )

        rows_by_id[route_id] = uses

    missing_routes = [route_id for route_id in ordered_expected if route_id not in rows_by_id]
    if missing_routes:
        raise InconclusiveDataError(
            f"missing expected route(s): {', '.join(missing_routes)}"
        )

    rhs = total_runs * THRESHOLD_PERCENT
    route_results = []
    failed_routes = []

    for route_id in ordered_expected:
        uses = rows_by_id[route_id]
        lhs = uses * 100
        passed = lhs >= rhs
        route_status = "PASS" if passed else "FAIL"
        if not passed:
            failed_routes.append(route_id)
        route_results.append({
            "route_id": route_id,
            "numerator": uses,
            "denominator": total_runs,
            "lhs": lhs,
            "rhs": rhs,
            "share_percent": _format_exact_percent(uses, total_runs),
            "status": route_status,
        })

    overall_status = "PASS" if not failed_routes else "FAIL"
    exit_code = 0 if overall_status == "PASS" else 1
    return {
        "status": overall_status,
        "exit_code": exit_code,
        "threshold_percent": THRESHOLD_PERCENT,
        "total_runs": total_runs,
        "expected_routes": ordered_expected,
        "routes": route_results,
        "failed_routes": failed_routes,
        "errors": [],
    }


def _inconclusive_result(message):
    return {
        "status": "INCONCLUSIVE",
        "exit_code": 2,
        "threshold_percent": THRESHOLD_PERCENT,
        "total_runs": None,
        "expected_routes": [],
        "routes": [],
        "failed_routes": [],
        "errors": [message],
    }


def load_json_strict(path):
    """Load JSON rejecting duplicate keys and non-standard constants."""
    def reject_constant(token):
        raise InconclusiveDataError(f"invalid JSON constant {token!r}")

    with Path(path).open(encoding="utf-8-sig") as handle:
        return json.load(
            handle,
            object_pairs_hook=_as_unique_object,
            parse_constant=reject_constant,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Path to route-usage summary JSON file")
    parser.add_argument(
        "--expected-routes",
        nargs="+",
        default=None,
        help="Expected route IDs (overrides or supplies expected_routes)",
    )
    parser.add_argument(
        "--expected-total-runs",
        type=int,
        default=None,
        help="Optional expected total_runs denominator to enforce",
    )
    args = parser.parse_args(argv)

    try:
        data = load_json_strict(args.summary)
        result = recount_route_shares(
            data,
            expected_routes=args.expected_routes,
            expected_total_runs=args.expected_total_runs,
        )
    except (OSError, json.JSONDecodeError, InconclusiveDataError, RecursionError) as error:
        result = _inconclusive_result(str(error))

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
