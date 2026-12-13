import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "compare_projection.py")


class CompareProjectionTests(unittest.TestCase):
    def run_cli(self, before, after, fields=None):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name, value in (("before.json", before), ("after.json", after)):
                path = os.path.join(directory, name)
                with open(path, "w", encoding="utf-8") as stream:
                    stream.write(value if isinstance(value, str) else json.dumps(value))
                paths.append(path)
            command = [sys.executable, "-B", SCRIPT, *paths]
            if fields:
                command += ["--fields", fields]
            return subprocess.run(command, capture_output=True, text=True)

    def test_order_is_ignored(self):
        a = {"fields": ["en", "ru_few"], "records": [{"key": "a", "en": "A", "ru_few": "x"}, {"key": "b", "en": "B", "ru_few": "y"}]}
        b = {"records": [{"ru_few": "y", "en": "B", "key": "b"}, {"ru_few": "x", "key": "a", "en": "A"}], "fields": ["en", "ru_few"]}
        self.assertEqual(self.run_cli(a, b).returncode, 0)

    def test_changed_and_missing_added(self):
        a = {"fields": ["ru_few", "en"], "records": [{"key": "ui.hud.pigs_left", "ru_few": "few", "en": "{input:interact}"}, {"key": "removed", "ru_few": "", "en": ""}]}
        b = {"fields": ["ru_few", "en"], "records": [{"key": "ui.hud.pigs_left", "ru_few": "", "en": "{input:use}"}, {"key": "new", "ru_few": "", "en": ""}]}
        result = self.run_cli(a, b)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ui.hud.pigs_left.ru_few", result.stdout)
        self.assertIn("ui.hud.pigs_left.en", result.stdout)
        self.assertIn("missing_in_after: removed", result.stdout)
        self.assertIn("added_in_after: new", result.stdout)

    def test_duplicate_record_and_object_keys_are_errors(self):
        dup = {"fields": ["en"], "records": [{"key": "a", "en": "1"}, {"key": "a", "en": "2"}]}
        valid = {"fields": ["en"], "records": [{"key": "a", "en": "1"}]}
        self.assertEqual(self.run_cli(dup, valid).returncode, 2)
        self.assertEqual(self.run_cli('{"fields":["en"],"records":[{"key":"a","en":"1","en":"2"}]}', valid).returncode, 2)

    def test_invalid_shapes_and_mismatched_fields(self):
        valid = {"fields": ["en"], "records": [{"key": "a", "en": "1"}]}
        for bad in ({"fields": [], "records": []}, {"fields": ["en"], "records": [{}]}, {"fields": ["ru"], "records": []}, "not json"):
            self.assertEqual(self.run_cli(bad, valid).returncode, 2)
        self.assertEqual(self.run_cli(valid, valid, "ru").returncode, 2)

    def test_json_types_and_missing_fields(self):
        for left, right in ((False, 0), (True, 1), ([{"nested": False}], [{"nested": 0}])):
            before = {"fields": ["value"], "records": [{"key": "a", "value": left}]}
            after = {"fields": ["value"], "records": [{"key": "a", "value": right}]}
            result = self.run_cli(before, after)
            self.assertEqual(result.returncode, 1)
            self.assertIn("changed: a.value", result.stdout)
        missing = {"fields": ["value"], "records": [{"key": "a"}]}
        null = {"fields": ["value"], "records": [{"key": "a", "value": None}]}
        self.assertEqual(self.run_cli(missing, null).returncode, 1)

    def test_utf8_bom_is_accepted(self):
        data = '{"fields":["en"],"records":[{"key":"a","en":"A"}]}'
        self.assertEqual(self.run_cli("\ufeff" + data, data).returncode, 0)


if __name__ == "__main__":
    unittest.main()
