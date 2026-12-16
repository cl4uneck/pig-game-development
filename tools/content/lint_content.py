#!/usr/bin/env python3
"""lint_content.py - JSON Schema and cross-reference gate for content/*.json.

  python tools/content/lint_content.py content/ [--schemas content/schemas] [--known-ids content/known_ids.json]
        [--loc content/loc] [--out report.json] [--strict]

Default --schemas: <repo>/content/schemas (game repo layout, ADR-007), else tools/content/schemas next to this
file (toolkit layout). Events (content/events/ and content/narrative/) share content/schemas/event.schema.json.
Schema choice per file: the "$schema" field if it names a file in --schemas, else the file name <id>.<kind>.json
-> <kind>.schema.json (trait, event, module, ...). A file with no schema is an error (no silent skips).
Under content/tunables, plain JSON files can be tunables or acceptance criteria. Example fixtures are
visited only when their directory or files are passed explicitly. Both ADR-014 kinds run on stdlib Python.
Other kinds need the tools venv (jsonschema).
Schemas are JSON Schema 2020-12 with two extra keywords read by this tool:
  "x-ref": "<kind>"   the string must be the id of a <kind> defined in a linted file or in --known-ids
  "x-loc": true       the string is a localization key; with --loc it must exist in a CSV key column
Kind-specific checks: module passages and cells, unique tunable keys, min <= value <= max,
and acceptance tunable references (including keys supplied in --known-ids under "tunables").

Errors (exit 1): json_parse, no_schema, schema (with JSON pointer), duplicate_id, duplicate_key,
ref_missing, loc_missing, semantic
Warnings: ref_unchecked (no definitions of that kind were given), loc_unchecked (no --loc)
Exit codes: 0 no errors, 1 errors (or warnings with --strict), 2 usage error (bad schema dir, missing jsonschema).
"""
import sys

sys.dont_write_bytecode = True

import argparse
import csv
import json
import os
from collections import Counter
from pathlib import Path

if __package__:
    from .design_schema import design_errors, is_number
else:
    from design_schema import design_errors, is_number

VERSION = "0.2.0"
DESIGN_KINDS = {"tunables", "acceptance"}
try:
    from jsonschema import Draft202012Validator, validators
except ImportError:
    Draft202012Validator = None


def make_validator_cls(refs, locs):
    def x_ref(validator, kind, instance, schema):
        if isinstance(instance, str):
            refs.append((kind, instance))
        return iter(())

    def x_loc(validator, flag, instance, schema):
        if flag and isinstance(instance, str):
            locs.append(instance)
        return iter(())

    return validators.extend(Draft202012Validator, {"x-ref": x_ref, "x-loc": x_loc})


def pointer(path):
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in path)


def collect_files(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                if Path(root).resolve().name == "tunables" and "examples" in dirs:
                    dirs.remove("examples")
                out += [os.path.join(root, n) for n in sorted(names) if n.endswith(".json") and not n.endswith(".schema.json")]
        elif os.path.isfile(p):
            out.append(p)
        else:
            raise FileNotFoundError(p)
    return sorted(out)


def kind_of(path, data, schemas):
    sch = data.get("$schema") if isinstance(data, dict) else None
    if isinstance(sch, str):
        base = os.path.basename(sch)
        if base in schemas:
            return base[: -len(".schema.json")]
    parts = os.path.basename(path).split(".")
    if len(parts) >= 3 and parts[-2] + ".schema.json" in schemas:
        return parts[-2]
    if "tunables" in Path(path).resolve().parts[:-1]:
        criterion_fields = {"kind", "scenario", "expected", "evidence", "check", "tunables"}
        criterion = parts[0] == "acceptance" or (isinstance(data, dict) and "key" not in data
                                                and bool(data.keys() & criterion_fields))
        kind = "acceptance" if criterion else "tunables"
        if kind + ".schema.json" in schemas:
            return kind
    return None


def load_loc_keys(loc):
    keys = set()
    files = [loc] if os.path.isfile(loc) else [os.path.join(loc, n) for n in sorted(os.listdir(loc)) if n.endswith(".csv")]
    for f in files:
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if row.get("key"):
                    keys.add(row["key"].strip())
    return keys


def _is_int(x):
    return Draft202012Validator.TYPE_CHECKER.is_type(x, "integer")


def semantic(kind, data):
    errs = []
    if kind == "tunables" and isinstance(data, dict):
        low, value, high = (data.get(key) for key in ("min", "value", "max"))
        if all(is_number(number) for number in (low, value, high)):
            if low > high:
                errs.append(("/min", "min must be at most max"))
            elif not low <= value <= high:
                errs.append(("/value", "value must be between min and max (inclusive)"))
    if kind == "module" and isinstance(data, dict):
        fp = data.get("footprint")
        has_fp = isinstance(fp, dict) and _is_int(fp.get("w")) and _is_int(fp.get("d"))
        w, d = (int(fp["w"]), int(fp["d"])) if has_fp else (0, 0)
        raw_sockets = data.get("sockets")
        sockets = {
            s.get("id")
            for s in (raw_sockets if isinstance(raw_sockets, list) else [])
            if isinstance(s, dict) and isinstance(s.get("id"), str)
        }
        raw_passages = data.get("passages")
        if isinstance(raw_passages, list):
            for i, p in enumerate(raw_passages):
                if not isinstance(p, dict):
                    continue
                for end in ("from", "to"):
                    val = p.get(end)
                    if isinstance(val, str) and val not in sockets:
                        errs.append(("/passages/%d/%s" % (i, end), "passage %s %r is not a socket of this module" % (end, val)))
        if has_fp:
            for coll in ("keypoints", "kit"):
                raw_coll = data.get(coll)
                if not isinstance(raw_coll, list):
                    continue
                for i, k in enumerate(raw_coll):
                    c = k.get("cell") if isinstance(k, dict) else None
                    if (isinstance(c, list) and len(c) == 2 and _is_int(c[0]) and _is_int(c[1])
                            and not (0 <= c[0] < w and 0 <= c[1] < d)):
                        errs.append(("/%s/%d/cell" % (coll, i), "cell %s outside footprint %dx%d" % (c, w, d)))
    return errs


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="content files or directories")
    game_schemas = os.path.normpath(os.path.join(here, "..", "..", "content", "schemas"))
    ap.add_argument("--schemas", default=game_schemas if os.path.isdir(game_schemas) else os.path.join(here, "schemas"),
                    help="dir with <kind>.schema.json (default: content/schemas of the game repo, else ./schemas)")
    ap.add_argument("--known-ids", help="JSON {kind: [ids]} for ids defined outside the linted files (tags, cutscenes, props)")
    ap.add_argument("--loc", help="CSV file or dir; x-loc keys must exist there")
    ap.add_argument("--out", help="write the JSON report here as well")
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()

    if not os.path.isdir(a.schemas):
        print(json.dumps({"tool": "lint_content", "error": "schema dir not found: %s" % a.schemas}))
        return 2
    schemas = {}
    for n in os.listdir(a.schemas):
        if n.endswith(".schema.json"):
            with open(os.path.join(a.schemas, n), encoding="utf-8") as f:
                schemas[n] = json.load(f)
            if Draft202012Validator is not None:
                Draft202012Validator.check_schema(schemas[n])
    try:
        files = collect_files(a.paths)
    except FileNotFoundError as e:
        print(json.dumps({"tool": "lint_content", "error": "not found: %s" % e}))
        return 2
    known = {}
    if a.known_ids and os.path.isfile(a.known_ids):
        with open(a.known_ids, encoding="utf-8") as f:
            known = {k: set(v) for k, v in json.load(f).items()}
    loc_keys = load_loc_keys(a.loc) if a.loc and os.path.exists(a.loc) else None

    findings, ids, defined, all_refs, all_locs, per_kind = [], {}, {}, [], [], Counter()
    tunable_keys, tunable_refs = {}, []

    def add(sev, code, file, ptr, msg):
        findings.append({"severity": sev, "code": code, "file": file, "pointer": ptr, "message": msg})

    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (ValueError, OSError) as e:
            add("error", "json_parse", path, "", str(e))
            continue
        kind = kind_of(path, data, schemas)
        if not kind:
            add("error", "no_schema", path, "", "no schema: name the file <id>.<kind>.json or set $schema")
            continue
        per_kind[kind] += 1
        schema = schemas[kind + ".schema.json"]
        if kind in DESIGN_KINDS:
            try:
                errors = list(design_errors(schema, data))
            except (ValueError, KeyError) as e:
                print(json.dumps({"tool": "lint_content", "error": str(e)}))
                return 2
            for ptr, msg in errors:
                add("error", "schema", path, pointer(ptr), msg)
            for ptr, msg in semantic(kind, data):
                add("error", "semantic", path, ptr, msg)
            if errors:
                continue
            if kind == "tunables":
                key = data["key"]
                if key in tunable_keys:
                    add("error", "duplicate_key", path, "/key", f"key {key!r} already defined in {tunable_keys[key]}")
                else:
                    tunable_keys[key] = path
                continue
            tunable_refs.extend((key, path, i) for i, key in enumerate(data.get("tunables", [])))
        else:
            if Draft202012Validator is None:
                print(json.dumps({"tool": "lint_content", "error": "jsonschema not installed: use the tools venv (tools/requirements.txt)"}))
                return 2
            refs, locs = [], []
            v = make_validator_cls(refs, locs)(schema)
            errs = sorted(
                v.iter_errors(data),
                key=lambda e: [(0, x) if isinstance(x, int) else (1, str(x)) for x in e.absolute_path],
            )
            for e in errs:
                add("error", "schema", path, pointer(e.absolute_path), e.message)
            for ptr, msg in semantic(kind, data):
                add("error", "semantic", path, ptr, msg)
            all_refs += [(k, r, path) for k, r in refs]
            all_locs += [(k, path) for k in locs]
        did = data.get("id") if isinstance(data, dict) else None
        if isinstance(did, str):
            if did in ids:
                add("error", "duplicate_id", path, "/id", "id %r already defined in %s" % (did, ids[did]))
            else:
                ids[did] = path
            defined.setdefault(kind, set()).add(did)

    for key, path, i in tunable_refs:
        if key not in tunable_keys and key not in known.get("tunables", ()):
            add("error", "ref_missing", path, f"/tunables/{i}", f"tunable {key!r} is not defined")
    for kind, ref, path in all_refs:
        pool = defined.get(kind, set()) | known.get(kind, set())
        if not pool:
            add("warning", "ref_unchecked", path, "", "no %s definitions given; %r not checked (use --known-ids)" % (kind, ref))
        elif ref not in pool:
            add("error", "ref_missing", path, "", "%s %r is not defined" % (kind, ref))
    for key, path in all_locs:
        if loc_keys is None:
            add("warning", "loc_unchecked", path, "", "loc key %r not checked (no --loc)" % key)
        elif key not in loc_keys:
            add("error", "loc_missing", path, "", "loc key %r is not in the CSVs" % key)

    errors = [x for x in findings if x["severity"] == "error"]
    warnings = [x for x in findings if x["severity"] == "warning"]
    status = "fail" if errors or (a.strict and warnings) else "pass"
    rep = {"tool": "lint_content", "version": VERSION, "status": status,
           "summary": {"files": len(files), "by_kind": dict(per_kind), "ids": len(ids), "refs": len(all_refs) + len(tunable_refs),
                       "loc_keys": len(all_locs), "errors": len(errors), "warnings": len(warnings),
                       "codes": dict(Counter(x["code"] for x in findings))},
           "findings": findings}
    js = json.dumps(rep, ensure_ascii=False, indent=2)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(js + "\n")
    print(js)
    return 1 if status == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
