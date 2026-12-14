#!/usr/bin/env python3
"""Clean and verify a local M3 session log before publishing an ASCII JSONL file.

Use INPUT --out EXPORT --labels LABELS to redact a UTF-8 internal log, or
INPUT --check --labels LABELS to verify an existing export without redaction.
LABELS is the local list of known player, device and session labels, one per line.

Exit codes: 0 success, 1 blocked data or filename, 2 usage or local I/O error.
Stdout reports only classes and counts. A successful export replaces the target
atomically. Review the cleaned file and its name locally before sharing it.
"""

import argparse
from collections import Counter
from decimal import Decimal, DecimalException
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.privacy import pii_scan
from tools.telemetry import validate_session_log as validator


STRING = {"type": "string"}


def closed_object(properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


DIAGNOSTICS = closed_object({
    "displayName": STRING,
    "steamPersona": STRING,
    "hostName": STRING,
    "ipv4": STRING,
    "ipv6": STRING,
    "userPath": STRING,
    "signedUrl": STRING,
    "inviteCode": STRING,
    "exception": closed_object({
        "message": STRING,
        "inner": closed_object({"message": STRING}),
    }),
})
INTERNAL_FIELDS = {
    "diagnostics": DIAGNOSTICS,
    "sessionId": STRING,
    "codeHash": {"type": "string", "pattern": r"^[0-9a-f]{8}\Z"},
}
REMOVED_CLASSES = {
    "displayName": "network_name",
    "steamPersona": "network_name",
    "hostName": "network_name",
    "userPath": "user_path",
    "signedUrl": "signed_url",
    "inviteCode": "invite_code",
    "message": "exception_text",
    "sessionId": "session_id",
    "codeHash": "code_hash",
}
PRIVATE_LABEL_KEYS = {
    "displayName", "steamPersona", "hostName", "inviteCode", "sessionId", "codeHash",
}
INPUT_CLASSES = sorted(set(REMOVED_CLASSES.values()) | {"ipv4", "ipv6"})
SAFE_FILENAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\.jsonl")
DNS_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}\b", re.I)

# Exempt only a complete numeric release version, with optional prerelease/build
# identifiers. Other PII classes and known private labels still run normally.
RELEASE_VERSION = re.compile(
    r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9-]+(?:\.[a-z0-9-]+)*)?"
    r"(?:\+[a-z0-9-]+(?:\.[a-z0-9-]+)*)?", re.I,
)


class ExportError(Exception):
    def __init__(self, report, status=1):
        self.report = {report: 1} if isinstance(report, str) else dict(report)
        self.status = status


class ExportParser(argparse.ArgumentParser):
    def error(self, message):
        raise ExportError("usage_error", 2)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def reject_constant(_text):
    raise ValueError("invalid JSON number")


def exact_float(text):
    """Match the schema validator's float handling without rounding a metric."""
    value = float(text)
    if not math.isfinite(value) or Decimal(text) != Decimal(str(value)):
        raise ValueError("unrepresentable JSON number")
    return value


def parse_events(lines):
    events = []
    for line in lines:
        if not line:
            continue
        try:
            events.append(json.loads(
                line, object_pairs_hook=unique_object, parse_constant=reject_constant,
                parse_float=exact_float,
            ))
        except (ValueError, RecursionError, DecimalException):
            raise ExportError("parse_error") from None
    if not events:
        raise ExportError("parse_error")
    return events


def reject_schema_errors(errors):
    if errors:
        raise ExportError(Counter(code for _, code, _ in errors))


def count_removed(key, value, counts, labels):
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            count_removed(child_key, child_value, counts, labels)
        return

    classes = pii_scan.classify_text(value) & {"ipv4", "ipv6"}
    if key in REMOVED_CLASSES:
        classes.add(REMOVED_CLASSES[key])
    counts.update(classes)
    if key in PRIVATE_LABEL_KEYS:
        normalized = pii_scan.normalize(value)
        if normalized:
            labels.add(normalized)


def clean_events(lines, schema):
    counts = Counter(dict.fromkeys(INPUT_CLASSES, 0))
    labels = set()
    projected = []
    for event in parse_events(lines):
        clean = validator.project_raw(event)
        errors = []
        validator.check(schema, clean, (), schema, errors)
        reject_schema_errors(errors)
        for key in validator.DROP_KEYS:
            if key in event:
                value = event[key]
                validator.check(INTERNAL_FIELDS[key], value, (key,), INTERNAL_FIELDS[key], errors)
                reject_schema_errors(errors)
                count_removed(key, value, counts, labels)
        projected.append(clean)
    return projected, counts, labels


def verify_export(lines, schema, labels, filename):
    # Reparse the serialized candidate with the same strict JSON rules as input.
    events = parse_events(lines)
    errors = []
    for event in events:
        validator.check(schema, event, (), schema, errors)
    # Reject row errors before testing attempt links to rows that may be invalid.
    reject_schema_errors(errors)
    _, errors = validator.validate_lines(lines, schema)
    if errors:
        raise ExportError(Counter(error["code"] for error in errors))
    # A JSON Schema pattern ending in $ can match just before a final newline.
    if any(value.endswith("\n") for obj in events for value in obj.values() if isinstance(value, str)):
        raise ExportError("invalid_value")

    try:
        counts = pii_scan.scan_lines(lines, labels, filename)["counts"]
    except pii_scan.ScanError:
        raise ExportError("scan_error") from None
    # gameVersion permits dotted names. Exempt release syntax only from DNS
    # detection; the scanner above still checks IPs, secrets and private labels.
    counts["network_name"] += sum(
        bool(DNS_NAME.search(obj["gameVersion"]))
        and not RELEASE_VERSION.fullmatch(obj["gameVersion"])
        for obj in events
    )
    findings = {key: count for key, count in counts.items() if count}
    if findings:
        raise ExportError(findings)
    if not SAFE_FILENAME.fullmatch(filename):
        raise ExportError("invalid_filename")

    return counts | dict.fromkeys(set(INPUT_CLASSES) - counts.keys(), 0)


def serialize(events):
    return "".join(json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
                   for obj in events)


def publish(path, text):
    temporary = None
    try:
        # The staging file is on the same filesystem and contains only verified ASCII.
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text.encode("ascii"))
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(args):
    try:
        labels = set(pii_scan.load_labels(args.labels))
    except pii_scan.ScanError:
        raise ExportError("labels_error", 2) from None
    try:
        schema = validator.load_schema(validator.DEFAULT_SCHEMA)
    except (OSError, ValueError):
        raise ExportError("schema_error", 2) from None
    try:
        source = args.input.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ExportError("parse_error") from None

    lines = validator.split_records(source)
    if args.check:
        return verify_export(lines, schema, labels, args.input.name)

    if args.out.resolve() in (args.input.resolve(), args.labels.resolve()):
        raise ExportError("io_error", 2)
    events, removed, private_labels = clean_events(lines, schema)
    text = serialize(events)
    counts = verify_export(validator.split_records(text), schema, labels | private_labels, args.out.name)
    publish(args.out, text)
    return {"input": removed, "output": counts}


def main(argv=None):
    parser = ExportParser(prog="export_session_log.py", description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path)
    parser.add_argument("--labels", type=Path, required=True, help="local UTF-8 list of known private labels")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="destination such as fixture-export.jsonl")
    action.add_argument("--check", action="store_true", help="verify an existing JSONL export")
    status = 0
    try:
        report = run(parser.parse_args(argv))
    except ExportError as exc:
        report, status = exc.report, exc.status
    except (OSError, RuntimeError):
        report, status = {"io_error": 1}, 2
    except ValueError:
        report, status = {"schema_error": 1}, 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
