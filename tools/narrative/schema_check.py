"""Validate JSON files against a JSON Schema (needs jsonschema in a venv).

python schema_check.py <schema> <dir> [<dir>...]

Exit 0 = every file passes, 1 = at least one SCHEMA-FAIL (toolkit-fix 2026-12-09: it used to exit 0),
2 = tool error (missing args, missing dir, bad schema; unreadable JSON is a SCHEMA-FAIL, not a tool error).
"""
import glob
import json
import os
import sys

if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
    print(__doc__)
    sys.exit(0)

if len(sys.argv) < 3:
    print("SCHEMA-ERROR usage: schema_check.py <schema> <dir> [<dir>...]")
    sys.exit(2)

schema_path = sys.argv[1]
dirs = sys.argv[2:]
if not os.path.isfile(schema_path):
    print("SCHEMA-ERROR schema not found:", schema_path)
    sys.exit(2)
missing_dirs = [d for d in dirs if not os.path.isdir(d)]
if missing_dirs:
    print("SCHEMA-ERROR directory not found:", ", ".join(missing_dirs))
    sys.exit(2)

try:
    from jsonschema import Draft202012Validator
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    Draft202012Validator.check_schema(schema)
except Exception as e:  # noqa: BLE001
    print("SCHEMA-ERROR", e)
    sys.exit(2)
v = Draft202012Validator(schema)
bad = 0
for d in dirs:
    for p in sorted(glob.glob(os.path.join(glob.escape(d), "*.json"))):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            errs = sorted(
                v.iter_errors(data),
                key=lambda e: [(0, x) if isinstance(x, int) else (1, str(x)) for x in e.path],
            )
            msgs = [e.message[:90] for e in errs[:2]]
        except (ValueError, OSError) as e:
            errs, msgs = [e], ["invalid JSON: %s" % e]
        bad += bool(errs)
        print(("SCHEMA-FAIL " if errs else "SCHEMA-OK   ") + p + ("" if not errs else "  -> " + "; ".join(msgs)))
print("SCHEMA_CHECK %s (%d failing files)" % ("PASS" if not bad else "FAIL", bad))
sys.exit(1 if bad else 0)
