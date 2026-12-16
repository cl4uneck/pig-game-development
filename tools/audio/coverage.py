#!/usr/bin/env python3
"""Check an audio bank against an explicit list of required game events."""

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import json
from pathlib import Path


DEFAULT_PROVENANCE = Path(__file__).resolve().parents[2] / "assets" / "provenance.jsonl"
LANGUAGES = ("en", "ru")
LOC_COLUMNS = {"key", *LANGUAGES}
CAPTION_LIMIT = 32


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_json_constant(value):
    raise ValueError(f"{value!r} is not a JSON value")


def parse_json(source, text):
    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_json_constant)
    except ValueError as exc:
        raise ValueError(f"{source}: {exc}") from exc


def read_json(path):
    return parse_json(path, path.read_text(encoding="utf-8-sig"))


def read_required(path):
    events = read_json(path)
    if not isinstance(events, list) or not events or not all(map(nonblank, events)):
        raise ValueError(f"{path}: expected a nonempty JSON array of event IDs")
    if len(set(events)) != len(events):
        raise ValueError(f"{path}: duplicate required event ID")
    return events


def read_event_map(path):
    bank = read_json(path)
    if not isinstance(bank, dict) or not isinstance(bank.get("event-map"), dict):
        raise ValueError(f"{path}: expected a bank object with an 'event-map' object")
    return bank["event-map"]


def read_localizations(paths):
    captions = {}
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as source:
            rows = csv.DictReader(source, strict=True)
            try:
                columns = rows.fieldnames or []
                if not LOC_COLUMNS.issubset(columns) or len(set(columns)) != len(columns):
                    raise ValueError(f"{path}: expected unique CSV columns including key,en,ru")
                for row in rows:
                    key = row["key"]
                    if None in row or not nonblank(key):
                        raise ValueError(f"{path}:{rows.line_num}: malformed localization row")
                    if key.startswith("a11y.sub."):
                        if key in captions:
                            raise ValueError(f"{path}:{rows.line_num}: duplicate caption key {key!r}")
                        captions[key] = row
            except csv.Error as exc:
                raise ValueError(f"{path}:{rows.line_num}: {exc}") from exc
    return captions


def read_provenance(path):
    records = set()
    with path.open(encoding="utf-8-sig") as source:
        for number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            location = f"{path}:{number}"
            record = parse_json(location, line)
            if not isinstance(record, dict) or not nonblank(record.get("path")):
                raise ValueError(f"{location}: expected a provenance object with a path")
            records.add(record["path"])
    return records


def caption_errors(event, entry, captions):
    sound_id = entry.get("sound_id")
    if not nonblank(sound_id):
        yield f"{event}: missing sound_id for critical sound"
        return
    key = f"a11y.sub.{sound_id}"
    if entry.get("class") == "vote_result":
        key += ".res"
    caption = entry.get("caption")
    if not isinstance(caption, dict) or caption.get("key") != key:
        yield f"{event}: expected caption.key {key}"
    row = captions.get(key, {})
    for lang in LANGUAGES:
        value = row.get(lang)
        if not nonblank(value):
            yield f"{event}: missing {lang} caption {key}"
            continue
        if len(value) > CAPTION_LIMIT:
            yield f"{event}: {lang} caption {key} exceeds {CAPTION_LIMIT} characters"
        if any(char.isdigit() for char in value):
            yield f"{event}: {lang} caption {key} contains digits"


def check_binding(event, entry, captions, provenance, clips_dir):
    if not isinstance(entry, dict):
        raise ValueError(f"{event}: expected an event binding object")
    for flag in ("gameplay_critical", "distress"):
        if flag in entry and not isinstance(entry[flag], bool):
            raise ValueError(f"{event}: {flag} must be a boolean")

    clip = entry.get("clip")
    if not nonblank(clip):
        yield f"{event}: missing clip reference"
    elif clips_dir is not None and not (clips_dir / clip).is_file():
        yield f"{event}: clip file not found: {clip}"

    record = entry.get("provenance")
    if not nonblank(record) or record not in provenance:
        yield f"{event}: missing ADR-005 provenance record"

    if entry.get("gameplay_critical"):
        yield from caption_errors(event, entry, captions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--required", type=Path, required=True, help="JSON array of required event IDs")
    parser.add_argument("--bank", type=Path, required=True, help="bank JSON containing event-map")
    parser.add_argument("--loc", type=Path, nargs="+", action="extend", required=True,
                        help="localization CSV files with key,en,ru columns")
    parser.add_argument("--clips-dir", type=Path, help="directory in which to check clip files")
    parser.add_argument("--provenance", type=Path, default=DEFAULT_PROVENANCE,
                        help="ADR-005 JSONL registry (default: repository assets/provenance.jsonl)")
    args = parser.parse_args(argv)

    try:
        required = read_required(args.required)
        bindings = read_event_map(args.bank)
        captions = read_localizations(args.loc)
        provenance = read_provenance(args.provenance)
        if args.clips_dir is not None and not args.clips_dir.is_dir():
            raise ValueError(f"{args.clips_dir}: expected a clips directory")

        missing = [event for event in required if event not in bindings]
        errors = [f"{event}: missing event binding" for event in missing]
        for event in required:
            if event in bindings:
                errors.extend(check_binding(event, bindings[event], captions, provenance, args.clips_dir))
    except (OSError, ValueError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2

    covered = len(required) - len(missing)
    print(f"events_required={len(required)}")
    print(f"events_missing={len(missing)}")
    print(f"coverage_percent={100 * covered / len(required):.12g}%")
    for error in errors:
        print(f"ERROR: {error}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
