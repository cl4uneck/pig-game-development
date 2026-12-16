#!/usr/bin/env python3
"""Compare normalized localization projections by stable string key."""
import argparse
import json
import sys


class InputError(ValueError):
    pass


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON object key: %s" % key)
        result[key] = value
    return result


def load(path):
    try:
        with open(path, encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=object_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InputError("%s: %s" % (path, exc))


def projection(path):
    data = load(path)
    if not isinstance(data, dict) or not isinstance(data.get("fields"), list) or not data["fields"]:
        raise InputError("%s: expected object with non-empty fields list and records list" % path)
    fields = data["fields"]
    if any(not isinstance(field, str) or not field for field in fields) or len(set(fields)) != len(fields):
        raise InputError("%s: fields must be unique non-empty strings" % path)
    rows = data.get("records", data.get("entries"))
    if not isinstance(rows, list):
        raise InputError("%s: expected records list" % path)
    indexed = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or "key" not in row or not isinstance(row["key"], str):
            raise InputError("%s: record %d missing string key" % (path, i))
        key = row["key"]
        if key in indexed:
            raise InputError("%s: duplicate record key %s" % (path, key))
        indexed[key] = row
    return fields, indexed


def json_equal(left, right):
    # JSON has one number type, but booleans are not numbers.
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--fields", help="comma-separated fields (must match projection fields)")
    args = parser.parse_args(argv)
    try:
        before_fields, before = projection(args.before)
        after_fields, after = projection(args.after)
        if before_fields != after_fields:
            raise InputError("projection fields do not match")
        fields = [x.strip() for x in args.fields.split(",")] if args.fields is not None else before_fields
        if not fields or any(not f for f in fields):
            raise InputError("comparison fields must be non-empty")
        if args.fields is not None and fields != before_fields:
            raise InputError("--fields must match projection fields")
    except InputError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    missing = sorted(before.keys() - after.keys())
    added = sorted(after.keys() - before.keys())
    missing_field = object()
    changes = [(key, field) for key in sorted(before.keys() & after.keys()) for field in fields
               if not json_equal(before[key].get(field, missing_field), after[key].get(field, missing_field))]
    if not (missing or added or changes):
        print("PASS: projections match")
        return 0
    print("FAIL: projections differ")
    for key in missing:
        print("missing_in_after: %s" % key)
    for key in added:
        print("added_in_after: %s" % key)
    for key, field in changes:
        print("changed: %s.%s" % (key, field))
    return 1


if __name__ == "__main__":
    sys.exit(main())
