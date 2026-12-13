import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LINT = ROOT / "tools/anim/deathclip/lint_deathclip.py"
EXAMPLES = ROOT / "tools/anim/deathclip/examples"
CONTENT = ROOT / "content/deathclips"
CAUSES = ROOT / "content/sim/death_causes.json"


def run(directory, causes):
    return subprocess.run([sys.executable, "-B", str(LINT), str(directory), "--causes-file", str(causes)],
                          cwd=ROOT, capture_output=True, encoding="utf-8", check=False)


class DeathClipLintTest(unittest.TestCase):
    def test_content_green_one_level(self):
        r = run(CONTENT, CAUSES)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_examples_still_need_both_levels(self):
        example = ROOT / "tools/anim/deathclip/death_causes.example.json"
        self.assertEqual(run(EXAMPLES, example).returncode, 0)
        with tempfile.TemporaryDirectory() as tmp:
            for f in EXAMPLES.glob("*.none.json"):
                shutil.copy(f, tmp)
            r = run(tmp, example)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("missing gore_level ['cartoon']", r.stdout)

    def test_missing_cause_is_red(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = json.loads(CAUSES.read_text(encoding="utf-8"))
            data["causes"].remove("crush")
            f = Path(tmp) / "c.json"
            f.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(run(CONTENT, f).returncode, 1)

    def test_bad_gore_levels_is_tool_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "c.json"
            f.write_text(json.dumps({"gore_levels": ["x"], "causes": ["crush"]}), encoding="utf-8")
            self.assertEqual(run(CONTENT, f).returncode, 2)


if __name__ == "__main__":
    unittest.main()
