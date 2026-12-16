"""Calculate whether forecast Git LFS storage stays within its byte limit."""

import argparse
import json
import sys
from pathlib import Path


DEFAULT_LIMIT_BYTES = 6 * 1024**3


def require_nonnegative_int(value, where):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where} must be an integer")
    if value < 0:
        raise ValueError(f"{where} must be nonnegative")
    return value


def calculate_forecast(data, limit_bytes=DEFAULT_LIMIT_BYTES):
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")
    if "current_bytes" not in data:
        raise ValueError("current_bytes is required")
    current_bytes = require_nonnegative_int(data["current_bytes"], "current_bytes")
    limit_bytes = require_nonnegative_int(limit_bytes, "limit_bytes")
    groups = data.get("groups")
    if not isinstance(groups, list):
        raise ValueError("groups must be a list")

    group_results = []
    added_bytes = 0
    for index, group in enumerate(groups):
        where = f"groups[{index}]"
        if not isinstance(group, dict):
            raise ValueError(f"{where} must be an object")
        name = group.get("name", group.get("category"))
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{where}.name or category is required")
        if "count" not in group:
            raise ValueError(f"{where}.count is required")
        size_key = "bytes_per_object" if "bytes_per_object" in group else "size_bytes"
        if size_key not in group:
            raise ValueError(f"{where}.size_bytes or bytes_per_object is required")
        count = require_nonnegative_int(group["count"], f"{where}.count")
        size_bytes = require_nonnegative_int(group[size_key], f"{where}.{size_key}")
        group_added = count * size_bytes
        added_bytes += group_added
        group_results.append({
            "name": name,
            "count": count,
            "bytes_per_object": size_bytes,
            "added_bytes": group_added,
        })

    forecast_bytes = current_bytes + added_bytes
    return {
        "current_bytes": current_bytes,
        "groups": group_results,
        "added_bytes": added_bytes,
        "forecast_bytes": forecast_bytes,
        "limit_bytes": limit_bytes,
        "headroom_bytes": limit_bytes - forecast_bytes,
        "status": "PASS" if forecast_bytes <= limit_bytes else "FAIL",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, help="JSON file (default: stdin)")
    parser.add_argument("--json", action="store_true", help="print structured JSON output")
    parser.add_argument("--limit-bytes", type=int, default=DEFAULT_LIMIT_BYTES,
                        help="override the default 6 GiB limit")
    args = parser.parse_args(argv)

    try:
        if args.input is None:
            data = json.load(sys.stdin)
        else:
            with args.input.open(encoding="utf-8") as file:
                data = json.load(file)
        result = calculate_forecast(data, args.limit_bytes)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"{result['status']}: forecast={result['forecast_bytes']} bytes, "
              f"limit={result['limit_bytes']} bytes, headroom={result['headroom_bytes']} bytes")
        for group in result["groups"]:
            print(f"  {group['name']}: {group['count']} × {group['bytes_per_object']} "
                  f"= {group['added_bytes']} bytes")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
