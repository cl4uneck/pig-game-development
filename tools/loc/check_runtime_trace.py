#!/usr/bin/env python3
"""Check the runtime part of M3 localization criterion 7 (stdlib only).

Usage: python3 tools/loc/check_runtime_trace.py inventory.json trace.jsonl

Inventory (UTF-8 JSON): {"build_sha": "<full Git SHA>", "table_version": "<id>",
"screens": [{"screen": "menu.main", "state": "static"}]}.
List every required screen/state from the navigation matrix, including modals
and errors. Trace records follow docs/qa/m3-localization-runtime-trace.md.
Repeat build_sha and table_version on each normalized observation so mixed
snapshots can be detected. Files use UTF-8 without BOM. JSONL uses LF or CRLF.

Each required screen/state needs an exercised observation in both locales.
An exercised (screen, state, key, source) needs a record in both locales.
Locale-specific branches may be marked not_exercised. They do not contribute
to value coverage, and every exercised key still needs exercised evidence in
both locales somewhere in the trace. All exercised failures count, including
on additional observed screens/states. seq identifies a call per locale, so
a later call with a fresh seq can exercise the same key again.

Outputs a JSON report. Exit codes: 0 PASS, 1 coverage FAIL, 2 invalid input
or usage/I/O error.
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

LOCALES = ("en", "ru")
FAILURES = ("missing_key", "empty_value", "masked_fallback")
RESULTS = ("resolved", *FAILURES, "not_exercised")
POSITIVE_LENGTH = {"resolved", "masked_fallback"}
SCREEN_FIELDS = ("screen", "state")
OBSERVATION_FIELDS = (*SCREEN_FIELDS, "key", "source")


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON field {key!r}")
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def parse_object(text):
    obj = json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj


def text_fields(obj, names):
    values = []
    for name in names:
        value = obj.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a nonblank string")
        values.append(value)
    return tuple(values)


def read_inventory(path):
    try:
        inventory = parse_object(path.read_text(encoding="utf-8"))
        build_sha, table_version = text_fields(inventory, ("build_sha", "table_version"))
        if not re.fullmatch(r"[0-9a-f]{40}", build_sha):
            raise ValueError("build_sha must be a full lowercase Git SHA-1")
        screens = inventory.get("screens")
        if not isinstance(screens, list) or not screens:
            raise ValueError("screens must be a nonempty list of screen/state objects")
        required = set()
        for index, item in enumerate(screens):
            if not isinstance(item, dict):
                raise ValueError(f"screens[{index}] must be an object")
            screen = text_fields(item, SCREEN_FIELDS)
            if screen in required:
                raise ValueError(f"duplicate inventory screen/state {screen!r}")
            required.add(screen)
        return build_sha, table_version, required
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def read_trace(path, build_sha, table_version):
    seen_calls = set()
    with path.open("rb") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            try:
                line = raw_line[:-2] if raw_line.endswith(b"\r\n") else raw_line.removesuffix(b"\n")
                if b"\r" in line:
                    raise ValueError("line endings must be LF or CRLF")
                row = parse_object(line.decode("utf-8"))
                identity = text_fields(row, OBSERVATION_FIELDS)
                locale, result = text_fields(row, ("locale", "result"))
                if locale not in LOCALES or result not in RESULTS:
                    raise ValueError(f"invalid locale or result: {locale!r}, {result!r}")
                if row.get("build_sha") != build_sha:
                    raise ValueError("build_sha differs from inventory or is missing")
                if row.get("table_version") != table_version:
                    raise ValueError("table_version differs from inventory or is missing")
                seq, length = row.get("seq"), row.get("value_len")
                for field, value in (("seq", seq), ("value_len", length)):
                    if type(value) is not int or value < 0:
                        raise ValueError(f"{field} must be a nonnegative integer")
                if (length > 0) != (result in POSITIVE_LENGTH):
                    raise ValueError(f"value_len is inconsistent with {result!r}")
                call = (locale, seq)
                if call in seen_calls:
                    raise ValueError(f"duplicate observation for locale {locale!r} and seq {seq}")
                seen_calls.add(call)
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            yield identity, locale, result, seq
    if not seen_calls:
        raise ValueError(f"{path}: trace is empty")


def check_runtime_trace(inventory_path, trace_path):
    build_sha, table_version, required = read_inventory(inventory_path)
    visited = defaultdict(set)
    observed = defaultdict(set)
    exercised_observations = set()
    exercised_keys = defaultdict(set)
    counts = {locale: Counter() for locale in LOCALES}
    findings = {result: [] for result in FAILURES}

    for identity, locale, result, seq in read_trace(trace_path, build_sha, table_version):
        counts[locale][result] += 1
        observed[identity].add(locale)
        if result == "not_exercised":
            continue
        screen, state, key, source = identity
        visited[screen, state].add(locale)
        exercised_observations.add(identity)
        exercised_keys[key].add(locale)
        if result in findings:
            findings[result].append((screen, state, key, source, locale, seq))

    missing_screens = [
        {"screen": screen, "state": state, "locale": locale}
        for screen, state in sorted(required)
        for locale in LOCALES if locale not in visited[screen, state]
    ]
    missing_observations = [
        dict(zip((*OBSERVATION_FIELDS, "locale"), (*identity, locale)))
        for identity in sorted(exercised_observations)
        for locale in LOCALES if locale not in observed[identity]
    ]
    unexercised_key_locales = [
        {"key": key, "locale": locale}
        for key, locales in sorted(exercised_keys.items())
        for locale in LOCALES if locale not in locales
    ]
    locale_counts = {}
    for locale, counter in counts.items():
        totals = {result: counter[result] for result in RESULTS}
        totals["requested"] = sum(counter.values())
        totals["exercised"] = totals["requested"] - totals["not_exercised"]
        locale_counts[locale] = totals

    report = {
        "build_sha": build_sha,
        "table_version": table_version,
        "screen_coverage": {
            "required": len(required),
            "visited_in_both_locales": sum(len(visited[screen]) == len(LOCALES) for screen in required),
        },
        "used_keys": len(exercised_keys),
        "locales": locale_counts,
        "missing_screens": missing_screens,
        "missing_observations": missing_observations,
        "unexercised_key_locales": unexercised_key_locales,
    }
    for result, entries in findings.items():
        report[result] = [
            dict(zip((*OBSERVATION_FIELDS, "locale", "seq"), entry))
            for entry in sorted(entries)
        ]
    failed = missing_screens or missing_observations or unexercised_key_locales or any(findings.values())
    report["status"] = "FAIL" if failed else "PASS"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("inventory", type=Path, help="JSON inventory with build_sha, table_version and screens")
    parser.add_argument("trace", type=Path, help="normalized JSONL localization trace")
    args = parser.parse_args(argv)
    try:
        report = check_runtime_trace(args.inventory, args.trace)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "INVALID", "error": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
