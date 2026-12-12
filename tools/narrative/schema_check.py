"""Validate JSON files against a JSON Schema (needs jsonschema in a venv).

python schema_check.py <schema> <dir> [<dir>...]

Exit 0 = every file passes, 1 = at least one SCHEMA-FAIL (toolkit-fix 2026-12-09: it used to exit 0),
2 = tool error (bad schema, unreadable JSON is a SCHEMA-FAIL, not a tool error).
"""
import glob
import json
import sys

if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
    print(__doc__)
    sys.exit(0)

try:
    from jsonschema import Draft202012Validator
    schema = json.load(open(sys.argv[1], encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
except Exception as e:  # noqa: BLE001
    print("SCHEMA-ERROR", e)
    sys.exit(2)
v = Draft202012Validator(schema)
bad = 0
for d in sys.argv[2:]:
    for p in sorted(glob.glob(d + "/*.json")):
        try:
            errs = sorted(v.iter_errors(json.load(open(p, encoding="utf-8"))), key=lambda e: list(e.path))
            msgs = [e.message[:90] for e in errs[:2]]
        except ValueError as e:
            errs, msgs = [e], ["invalid JSON: %s" % e]
        bad += bool(errs)
        print(("SCHEMA-FAIL " if errs else "SCHEMA-OK   ") + p + ("" if not errs else "  -> " + "; ".join(msgs)))
print("SCHEMA_CHECK %s (%d failing files)" % ("PASS" if not bad else "FAIL", bad))
sys.exit(1 if bad else 0)
