#!/usr/bin/env python3
"""Check ADR-014 acceptance JSON against a registry of automated checks.

Usage: python tools/design/spec_coverage.py <criterion.json or directory> ...
           --checks <checks.json> [--out <report.json>]

Pass one criterion per JSON file, as defined in content/schemas/acceptance.schema.json.
The registry is a JSON array of check IDs exported or maintained by the test suite.
An automated criterion's `check` must match an ID in the registry exactly. Human
criteria are counted separately and require human evidence as defined by the schema.
Coverage measures whether checks are registered. Run the checks to verify their results.
Exit codes: 0 covered, 1 invalid, missing or uncovered criteria, 2 tool/input error.
"""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.content.design_schema import design_errors


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def report_coverage(files, checks, schema):
    findings = []
    ids = {}
    automated = covered = human = 0

    def add(code, path, pointer, message):
        findings.append({"severity": "error", "code": code, "file": str(path),
                         "pointer": pointer, "message": message})

    if not files:
        add("no_criteria", "", "", "No acceptance JSON files found")
    for path in files:
        try:
            criterion = read_json(path)
        except (OSError, ValueError) as exc:
            add("json_parse", path, "", str(exc))
            continue
        errors = list(design_errors(schema, criterion))
        for location, message in errors:
            pointer = "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in location)
            add("schema", path, pointer, message)
        if errors:
            continue
        criterion_id = criterion["id"]
        if criterion_id in ids:
            add("duplicate_id", path, "/id", f"Criterion {criterion_id!r} already defined in {ids[criterion_id]}")
            continue
        ids[criterion_id] = path
        if criterion["kind"] == "human":
            human += 1
            continue
        automated += 1
        if criterion["check"] in checks:
            covered += 1
        else:
            add("check_missing", path, "/check", f"Check {criterion['check']!r} is not registered for {criterion_id!r}")
    return {
        "tool": "spec_coverage", "status": "fail" if findings else "pass",
        "summary": {"files": len(files), "automated": automated, "covered": covered,
                    "human": human, "errors": len(findings)},
        "findings": findings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path, help="acceptance criterion files or directories")
    parser.add_argument("--checks", required=True, type=Path, help="JSON array of registered automated check IDs")
    parser.add_argument("--out", type=Path, help="also write the JSON report to this path")
    args = parser.parse_args()
    try:
        schema = read_json(ROOT / "content/schemas/acceptance.schema.json")
        checks = read_json(args.checks)
        if not isinstance(checks, list) or not all(isinstance(check, str) and check.strip() for check in checks):
            raise ValueError(f"{args.checks}: expected a JSON array of nonblank check IDs")
        files = set()
        excluded = {path.resolve() for path in (args.checks, args.out) if path is not None}
        for path in args.paths:
            if path.is_dir():
                files.update(item.resolve() for item in path.rglob("*.json")
                             if item.is_file() and not item.name.endswith(".schema.json"))
            elif path.is_file():
                files.add(path.resolve())
            else:
                raise FileNotFoundError(path)
        report = report_coverage(sorted(files - excluded), set(checks), schema)
        output = json.dumps(report, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(output + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"tool": "spec_coverage", "error": str(exc)}))
        return 2
    print(output)
    return int(report["status"] == "fail")


if __name__ == "__main__":
    sys.exit(main())
