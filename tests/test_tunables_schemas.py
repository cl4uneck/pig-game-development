import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "content/tunables/examples"


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def errors(schema, value):
    """Validate the schema keywords used by these fixtures with stdlib only."""
    supported = {"$schema", "$id", "title", "type", "additionalProperties", "required",
                 "properties", "pattern", "enum", "const", "items", "uniqueItems",
                 "allOf", "if", "then"}
    unknown = set(schema) - supported
    if unknown:
        raise ValueError(f"Unsupported schema keywords: {sorted(unknown)}")
    types = {"object": lambda v: isinstance(v, dict),
             "array": lambda v: isinstance(v, list),
             "string": lambda v: isinstance(v, str),
             "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)}
    result = []
    if "type" in schema and not types[schema["type"]](value):
        return ["type"]
    if "enum" in schema and value not in schema["enum"]:
        result.append("enum")
    if "const" in schema and value != schema["const"]:
        result.append("const")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        result.append("pattern")
    if isinstance(value, dict):
        result.extend("required" for key in schema.get("required", []) if key not in value)
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            result.extend("additionalProperties" for key in value if key not in properties)
        for key, subschema in properties.items():
            if key in value:
                result.extend(errors(subschema, value[key]))
    if isinstance(value, list):
        if schema.get("uniqueItems") and any(item in value[:i] for i, item in enumerate(value)):
            result.append("uniqueItems")
        if "items" in schema:
            for item in value:
                result.extend(errors(schema["items"], item))
    for subschema in schema.get("allOf", []):
        result.extend(errors(subschema, value))
    if "if" in schema and not errors(schema["if"], value) and "then" in schema:
        result.extend(errors(schema["then"], value))
    return result


class TunableSchemasTest(unittest.TestCase):
    def test_examples(self):
        schemas = {}
        for name in ("tunables", "acceptance"):
            schemas[name] = load(ROOT / "content/schemas" / (name + ".schema.json"))
        for filename, schema in (("tunable.json", "tunables"), ("acceptance.json", "acceptance")):
            with self.subTest(filename=filename):
                self.assertEqual([], errors(schemas[schema], load(EXAMPLES / "valid" / filename)))
        failures = {
            "missing_source.json": ("tunables", "required"),
            "invalid_key.json": ("tunables", "pattern"),
            "empty_unit.json": ("tunables", "pattern"),
            "nonnumeric_value.json": ("tunables", "type"),
            "automated_without_check.json": ("acceptance", "required"),
        }
        self.assertEqual(set(failures), {p.name for p in (EXAMPLES / "invalid").glob("*.json")})
        for filename, (schema, keyword) in failures.items():
            with self.subTest(filename=filename):
                self.assertEqual([keyword], errors(schemas[schema], load(EXAMPLES / "invalid" / filename)))


if __name__ == "__main__":
    unittest.main()
