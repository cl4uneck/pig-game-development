import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "content/tunables/examples"


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class TunableSchemasTest(unittest.TestCase):
    def test_examples(self):
        schemas = {}
        for name in ("tunables", "acceptance"):
            schema = load(ROOT / "content/schemas" / (name + ".schema.json"))
            Draft202012Validator.check_schema(schema)
            schemas[name] = Draft202012Validator(schema)
        for filename, schema in (("tunable.json", "tunables"), ("acceptance.json", "acceptance")):
            with self.subTest(filename=filename):
                self.assertEqual([], list(schemas[schema].iter_errors(load(EXAMPLES / "valid" / filename))))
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
                errors = list(schemas[schema].iter_errors(load(EXAMPLES / "invalid" / filename)))
                self.assertEqual([keyword], [error.validator for error in errors])


if __name__ == "__main__":
    unittest.main()
