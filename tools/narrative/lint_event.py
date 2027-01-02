#!/usr/bin/env python3
"""Lint events content/narrative/**/*.event.json against the one event schema (needs the tools venv: jsonschema).

  <tools venv python> tools/narrative/lint_event.py content/narrative [--schema content/schemas/event.schema.json]
                      [--strings content/loc] [--known-ids known_ids.json] [--include-drafts] [--report out.json]

Schema: content/schemas/event.schema.json (event v2 = ADR-003 §3 fields + narrative fields; merged 2026-12-09,
wf3 fix-tools-b). Without --schema the tool looks for it next to the game repo layout
(<repo>/content/schemas/) and then in the toolkit layout (toolkit/tools/content/schemas/).
The schema carries every rule it can express: id = <stage>.<name> with the right stage, cutscene length per
format, third_person_cut skippable, random events need weight > 0 and cooldownRuns >= 1, lore evidence S/E/D
only (never U), S/E need sourceIds, seed from the 11 environmental_event_seeds or null, textKeys are keys,
humorSource not blank.
This tool adds what a schema cannot: every textKeys/textKey exists in the string tables (--strings),
ids are unique, the file name is <id>.event.json, players.min <= players.max, and trigger.when /
effects[type=fork_choice].target resolve against known runtime IDs (built-in registry or --known-ids).
Draft events under drafts/ subdirectories are skipped unless --include-drafts is given.
Codes in the report: json_parse, schema, loc_missing, duplicate_id, file_name, player_range, unknown_ref.
Exit 0 = green (also: no event files, reported as 0 events), 1 = rule broken, 2 = tool error (no schema, no jsonschema).
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_CANDIDATES = [
    os.path.join(HERE, "..", "..", "content", "schemas", "event.schema.json"),          # game repo: tools/narrative/
    os.path.join(HERE, "..", "..", "tools", "content", "schemas", "event.schema.json"),  # toolkit: skills/narrative-event/
]
DEFAULT_KNOWN_IDS = {
    "fork": frozenset({"fork.m3.feed_yard"}),
    "trigger": frozenset({
        "run_start",
        # Temporary Stage 1 baseline until wired in sim/Sim.Core/ or game/Assets/.
        "feed_yard_choice_gathered",
        "forest_breakout_reached",
        "gate_escape_reached",
    }),
}


def load_known_ids(path):
    with open(path, encoding="utf-8") as fh:
        catalog = json.load(fh)
    if not isinstance(catalog, dict) or not all(
        isinstance(k, str) and isinstance(ids, list) and all(isinstance(item, str) for item in ids)
        for k, ids in catalog.items()
    ):
        raise ValueError("--known-ids must map kinds to arrays of string ids")
    out = dict(DEFAULT_KNOWN_IDS)
    for canonical, alias in (("fork", "forks"), ("trigger", "triggers")):
        if canonical in catalog or alias in catalog:
            merged = set()
            if canonical in catalog:
                merged.update(catalog[canonical])
            if alias in catalog:
                merged.update(catalog[alias])
            out[canonical] = frozenset(merged)
    return out


def load_keys(d):
    keys = set()
    files = [d] if os.path.isfile(d) else [os.path.join(d, fn) for fn in sorted(os.listdir(d))
                                             if fn.endswith(".csv") and fn != "glossary.csv"]
    for fn in files:
        with open(fn, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or "key" not in reader.fieldnames:
                raise ValueError(f"{fn}: missing 'key' column")
            for r in reader:
                keys.add((r.get("key") or "").strip())
    return keys


def text_keys(ev):
    raw_keys = ev.get("textKeys")
    out = list(raw_keys) if isinstance(raw_keys, list) else []
    effects = ev.get("effects")
    if isinstance(effects, list):
        for ef in effects:
            if isinstance(ef, dict) and isinstance(ef.get("textKey"), str):
                out.append(ef["textKey"])
    return [k for k in out if isinstance(k, str)]


def discover_event_files(root_dir, include_drafts=False):
    files = []
    for root, dirs, fns in os.walk(root_dir):
        if not include_drafts and "drafts" in dirs:
            dirs.remove("drafts")
        files += [os.path.join(root, f) for f in fns if f.endswith(".json")]
    files.sort()
    return files


def check_known_refs(ev, known_ids):
    issues = []
    trigger = ev.get("trigger")
    if isinstance(trigger, dict):
        when = trigger.get("when")
        if isinstance(when, str) and trigger.get("type") != "time_of_day":
            if when not in known_ids["trigger"]:
                issues.append(("/trigger/when", f"unknown trigger '{when}' (not in known ids)"))
    effects = ev.get("effects")
    if isinstance(effects, list):
        for idx, ef in enumerate(effects):
            if isinstance(ef, dict) and ef.get("type") == "fork_choice":
                target = ef.get("target")
                if isinstance(target, str) and target not in known_ids["fork"]:
                    issues.append((f"/effects/{idx}/target", f"unknown fork target '{target}' (not in known ids)"))
    return issues


def _is_json_int(val, validator=None):
    if validator is not None:
        return validator.TYPE_CHECKER.is_type(val, "integer")
    return isinstance(val, int) and not isinstance(val, bool)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", help="content/narrative (searched recursively for *.event.json)")
    ap.add_argument("--schema", help="event.schema.json (default: content/schemas/event.schema.json of this layout)")
    ap.add_argument("--no-schema", action="store_true", help="skip JSON Schema validation (no jsonschema dependency)")
    ap.add_argument("--strings", help="content/loc dir (or one CSV): every text key must exist there")
    ap.add_argument("--known-ids", help="JSON {kind: [ids]} for known trigger/fork ids (overrides built-in registry per kind)")
    ap.add_argument("--include-drafts", action="store_true", help="also lint events under drafts/ subdirectories")
    ap.add_argument("--report", help="write the JSON report here")
    a = ap.parse_args(argv)
    Draft202012Validator = None
    schema_path = None
    if not a.no_schema:
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            print("tool error: jsonschema not installed; run with the tools venv (tools/requirements.txt)", file=sys.stderr)
            return 2
        schema_path = a.schema or next((os.path.normpath(p) for p in SCHEMA_CANDIDATES if os.path.isfile(p)), None)
        if not schema_path or not os.path.isfile(schema_path):
            print("tool error: event schema not found (give --schema content/schemas/event.schema.json)", file=sys.stderr)
            return 2
    if not os.path.isdir(a.dir):
        print(f"tool error: directory not found: {a.dir}", file=sys.stderr)
        return 2
    try:
        schema = None
        if not a.no_schema:
            with open(schema_path, encoding="utf-8") as fh:
                schema = json.load(fh)
            Draft202012Validator.check_schema(schema)
        keys = load_keys(a.strings) if a.strings else None
        known_ids = load_known_ids(a.known_ids) if a.known_ids else DEFAULT_KNOWN_IDS
        files = discover_event_files(a.dir, include_drafts=a.include_drafts)
    except Exception as exc:  # noqa: BLE001 - any setup failure is a tool error
        print(f"tool error: {exc}", file=sys.stderr)
        return 2
    if not files:  # no events yet (e.g. a loc-only change): nothing to check is a pass, said out loud
        print(f"note: no *.json under {a.dir}; 0 events checked")
    v = Draft202012Validator(schema) if not a.no_schema else None
    problems, ids = [], {}

    def add(code, rel, ptr, msg):
        problems.append({"code": code, "file": rel, "pointer": ptr, "error": msg})

    for p in files:
        rel = os.path.relpath(p, a.dir)
        try:
            with open(p, encoding="utf-8") as fh:
                ev = json.load(fh)
        except (ValueError, OSError) as exc:
            add("json_parse", rel, "", f"bad JSON: {exc}")
            continue
        if v is not None:
            for e in sorted(v.iter_errors(ev), key=lambda e: [(0, x) if isinstance(x, int) else (1, str(x)) for x in e.absolute_path]):
                add("schema", rel, "/" + "/".join(str(x) for x in e.absolute_path), e.message[:160])
        if not isinstance(ev, dict):
            continue
        players = ev.get("players")
        if isinstance(players, dict):
            minimum, maximum = players.get("min"), players.get("max")
            # Match JSON Schema integer semantics; malformed bounds stay schema errors.
            if _is_json_int(minimum, v) and _is_json_int(maximum, v) and minimum > maximum:
                add("player_range", rel, "/players", "players.min must be <= players.max")
        eid = ev.get("id")
        if isinstance(eid, str):
            if os.path.basename(p) != eid + ".event.json":
                add("file_name", rel, "/id", f"file must be named {eid}.event.json (both gates find events by this name)")
            if eid in ids:
                add("duplicate_id", rel, "/id", f"duplicate id (first in {ids[eid]})")
            ids.setdefault(eid, rel)
        for ptr, msg in check_known_refs(ev, known_ids):
            add("unknown_ref", rel, ptr, msg)
        if keys is not None:
            for k in text_keys(ev):
                if k not in keys:
                    add("loc_missing", rel, "", f"text key '{k}' is missing in the string tables")
    codes = Counter(x["code"] for x in problems)
    report = {"tool": "lint_event", "schema": schema_path, "files": len(files), "summary": {"codes": dict(codes)},
              "problems": problems, "result": "PASS" if not problems else "FAIL"}
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    for x in problems:
        print(f"FAIL {x['file']} {x['pointer']} [{x['code']}] {x['error']}")
    print(f"{report['result']}: {len(files)} events, {len(problems)} problems, codes {dict(codes)}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
