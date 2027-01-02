import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "content/tunables/examples"
LINT = "tools/content/lint_content.py"
COVERAGE = "tools/design/spec_coverage.py"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(directory, name, data):
    path = directory / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TunableSchemasTest(unittest.TestCase):
    def run_tool(self, code, tool, *args):
        # -S disables site-packages even on a machine with the tools venv.
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-S", "-B", tool, *map(str, args)],
            cwd=ROOT, capture_output=True, encoding="utf-8", check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_examples(self):
        green = self.run_tool(0, LINT, EXAMPLES / "valid", "--strict")
        self.assertEqual(green["summary"]["by_kind"], {"acceptance": 1, "tunables": 1})
        red = self.run_tool(1, LINT, EXAMPLES / "invalid")
        expected = {
            "missing_source.json": ("/", "source"),
            "invalid_key.json": ("/key", "does not match"),
            "empty_unit.json": ("/unit", "does not match"),
            "nonnumeric_value.json": ("/value", "number"),
            "automated_without_check.json": ("/", "check"),
        }
        self.assertEqual(red["summary"]["codes"], {"schema": len(expected)})
        for finding in red["findings"]:
            filename = Path(finding["file"]).name
            with self.subTest(filename=filename):
                pointer, message = expected.pop(filename)
                self.assertEqual(finding["pointer"], pointer)
                self.assertIn(message, finding["message"])
        self.assertEqual(expected, {})

    def test_tunable_range_keys_and_links(self):
        tunable = load(EXAMPLES / "valid/tunable.json")
        criterion = load(EXAMPLES / "valid/acceptance.json")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            check = write(directory, "wait.acceptance.json", criterion)
            first = write(directory, "a.tunables.json", dict(tunable, value=tunable["min"]))
            self.run_tool(0, LINT, first, check)
            write(directory, first.name, dict(tunable, value=tunable["max"]))
            self.run_tool(0, LINT, first, check)
            write(directory, "b.tunables.json", tunable)
            red = self.run_tool(1, LINT, directory)
            self.assertEqual(red["summary"]["codes"], {"duplicate_key": 1})

            write(directory, first.name, dict(tunable, value=tunable["max"] + 1))
            red = self.run_tool(1, LINT, first, check)
            self.assertEqual(red["findings"][0]["pointer"], "/value")
            write(directory, first.name, dict(tunable, min=tunable["max"] + 1))
            red = self.run_tool(1, LINT, first)
            self.assertEqual(red["findings"][0]["pointer"], "/min")
            red = self.run_tool(1, LINT, check)
            self.assertEqual(red["summary"]["codes"], {"ref_missing": 1})
            self.assertEqual(red["findings"][0]["pointer"], "/tunables/0")

            known = write(directory, "known_ids.json", {"tunables": [tunable["key"]]})
            self.run_tool(0, LINT, check, "--known-ids", known, "--strict")

    def test_coverage(self):
        automated = load(EXAMPLES / "valid/acceptance.json")
        human = dict(automated, id="example.wait_understood", kind="human")
        del human["check"]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            criteria = directory / "criteria"
            criteria.mkdir()
            write(criteria, "automated.json", automated)
            write(criteria, "human.json", human)
            checks = write(criteria, "checks.json", [])
            red = self.run_tool(1, COVERAGE, criteria, "--checks", checks)
            self.assertEqual(red["summary"], {"files": 2, "automated": 1, "covered": 0, "human": 1, "errors": 1})
            self.assertEqual(red["findings"][0]["code"], "check_missing")

            write(criteria, checks.name, [automated["check"]])
            out = criteria / "report.json"
            green = self.run_tool(0, COVERAGE, criteria, "--checks", checks, "--out", out)
            self.assertEqual(green, load(out))
            self.assertEqual(green, self.run_tool(0, COVERAGE, criteria, "--checks", checks, "--out", out))
            self.assertEqual(green["summary"], {"files": 2, "automated": 1, "covered": 1, "human": 1, "errors": 0})
            out.unlink()

            write(criteria, "invalid.json", dict(automated, check=" "))
            red = self.run_tool(1, COVERAGE, criteria, "--checks", checks)
            self.assertTrue(all(finding["code"] == "schema" for finding in red["findings"]))
            write(criteria, "duplicate.json", automated)
            red = self.run_tool(1, COVERAGE, criteria, "--checks", checks)
            self.assertIn("duplicate_id", {finding["code"] for finding in red["findings"]})

            write(criteria, checks.name, {"not": "a list"})
            self.assertIn("error", self.run_tool(2, COVERAGE, criteria, "--checks", checks))


if __name__ == "__main__":
    unittest.main()
