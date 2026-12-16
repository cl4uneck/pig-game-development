#!/usr/bin/env python3
"""Validate the M5 RC build card and rollback-incident record (stdlib only).

Usage: python3 -B tools/release/verify_m5_rc_smoke.py CARD.json [--kind build|rollback]
`-` reads the document from stdin. Always emits one ASCII-escaped JSON report;
exit PASS=0, FAIL=1, ERROR=2.

Input documents follow the section-2 examples of
pig-game-base/testing/m5-rc-smoke-rollback-checklist.md. A build card is a flat
object with build, gitTag, gitSha256 (40 hex), gameVersion, contentVersion,
netProtocolVersion, steamBuildId, depotId, rollbackTo {gitSha256, steamBuildId}
and saveCompatLimits (string; the checklist allows an empty value). A rollback
record has incident="rollback", detectedAtUtc (ISO timestamp with timezone),
failedCheck, rcSteamBuildId, rolledBackToSteamBuildId, issue and note. Kind is
auto-detected from the incident field and can be forced with --kind; a mismatch
is ERROR. Extra fields are ignored.

Every unfilled placeholder of the form <...> in any string value is a FAIL
(checklist section 2: stub fields are filled before the deploy, not during it),
as is any gitSha256 that is not exactly 40 hex characters.

PASS attests only to document well-formedness. This tool neither runs the
R1-R5 smoke checks, nor reads Git, Steamworks or save fixtures, nor proves that
the declared SHA or build IDs exist. Real verification stays with the checklist
sections 3-6.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
from datetime import datetime
import json
import re
from pathlib import Path

HEX40 = re.compile(r"[0-9a-fA-F]{40}")
PLACEHOLDER = re.compile(r"<[^<>]*>")

BUILD_FIELDS = ("build", "gitTag", "gitSha256", "gameVersion", "contentVersion",
                "netProtocolVersion", "steamBuildId", "depotId", "rollbackTo",
                "saveCompatLimits")
ROLLBACK_FIELDS = ("detectedAtUtc", "failedCheck", "rcSteamBuildId",
                   "rolledBackToSteamBuildId", "issue", "note")


def detect_kind(document):
    """Return 'build', 'rollback' or None for an unrecognized object."""
    incident = document.get("incident")
    if incident == "rollback":
        return "rollback"
    if "incident" not in document and any(f in document for f in BUILD_FIELDS):
        return "build"
    return None


def _walk_strings(value, path=None):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            child = key if path is None else f"{path}.{key}"
            yield from _walk_strings(item, child)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            child = path if path is None else f"{path}[{i}]"
            yield from _walk_strings(item, child)


def _placeholder_findings(document):
    return [{"field": path, "reason": f"unfilled placeholder {value!r}"}
            for path, value in _walk_strings(document)
            if PLACEHOLDER.search(value)]


def _sha_findings(document, field):
    value = document.get(field)
    if not isinstance(value, str) or not HEX40.fullmatch(value):
        return [{"field": field, "reason": "invalid sha256: expected 40 hex characters"}]
    return []


class _Field:
    """Collects findings for one document under validation."""

    def __init__(self, findings, prefix=""):
        self.findings = findings
        self.prefix = prefix

    def text(self, obj, field, label, allow_empty=False):
        if field not in obj:
            self.findings.append({"field": self.prefix + field,
                                  "reason": f"{label}: required field missing"})
            return
        value = obj[field]
        if not isinstance(value, str):
            self.findings.append({"field": self.prefix + field,
                                  "reason": f"{label}: expected string"})
        elif not allow_empty and not value.strip():
            self.findings.append({"field": self.prefix + field,
                                  "reason": f"{label}: required nonempty string"})

    def sha(self, obj, field, label):
        if field not in obj:
            self.findings.append({"field": self.prefix + field,
                                  "reason": f"{label}: required field missing"})
            return
        for finding in _sha_findings(obj, field):
            self.findings.append({"field": self.prefix + field,
                                  "reason": f"{label}: {finding['reason']}"})


def _validate_build_card(document, findings):
    field = _Field(findings)
    for name in BUILD_FIELDS:
        if name == "gitSha256":
            field.sha(document, name, "build card")
        elif name == "rollbackTo":
            continue  # checked separately as a nested object below
        elif name == "saveCompatLimits":
            field.text(document, name, "build card", allow_empty=True)
        else:
            field.text(document, name, "build card")
    rollback = document.get("rollbackTo")
    if "rollbackTo" not in document:
        findings.append({"field": "rollbackTo",
                         "reason": "build card: required field missing"})
    elif not isinstance(rollback, dict):
        findings.append({"field": "rollbackTo",
                         "reason": "build card.rollbackTo: expected object"})
    else:
        nested = _Field(findings, prefix="rollbackTo.")
        nested.sha(rollback, "gitSha256", "build card.rollbackTo")
        nested.text(rollback, "steamBuildId", "build card.rollbackTo")


def _validate_rollback_record(document, findings):
    field = _Field(findings)
    incident = document.get("incident")
    if not isinstance(incident, str) or incident != "rollback":
        findings.append({"field": "incident",
                         "reason": 'expected "rollback"'})
    for name in ROLLBACK_FIELDS:
        field.text(document, name, "rollback record")
    detected = document.get("detectedAtUtc")
    if isinstance(detected, str) and detected.strip():
        parsed = None
        try:
            parsed = datetime.fromisoformat(
                detected[:-1] + "+00:00" if detected.endswith("Z") else detected)
        except ValueError:
            pass
        if parsed is None or "T" not in detected or parsed.tzinfo is None:
            findings.append({"field": "detectedAtUtc",
                             "reason": "expected ISO timestamp with timezone"})


def check(document, kind=None):
    """Return (report, exit code); malformed inputs raise ValueError."""
    if not isinstance(document, dict):
        raise ValueError("document: expected JSON object")
    detected = detect_kind(document)
    if kind is None:
        kind = detected
        if kind is None:
            raise ValueError("document: unrecognized kind (build card or rollback record)")
    if kind not in ("build", "rollback"):
        raise ValueError(f"kind: unknown kind {kind!r}")
    if detected is not None and detected != kind:
        raise ValueError(f"document: detected kind {detected!r} differs from --kind {kind!r}")

    findings = []
    if kind == "build":
        _validate_build_card(document, findings)
    else:
        _validate_rollback_record(document, findings)
    findings.extend(_placeholder_findings(document))
    code = 1 if findings else 0
    return {"status": "FAIL" if code else "PASS", "kind": kind,
            "findings": findings, "scope": "document validation only"}, code


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def load_document(path):
    if path == "-":
        text = sys.stdin.read()
    else:
        text = Path(path).read_text(encoding="utf-8")
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    parser = _Parser(description=__doc__)
    parser.add_argument("document", help="path to the card JSON, or - for stdin")
    parser.add_argument("--kind", choices=("build", "rollback"), default=None,
                        help="force the document kind instead of auto-detection")
    try:
        args = parser.parse_args(argv)
        report, code = check(load_document(args.document), kind=args.kind)
    except (ValueError, OSError, UnicodeError, RecursionError) as exc:
        report, code = {"status": "ERROR", "error": str(exc)}, 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
