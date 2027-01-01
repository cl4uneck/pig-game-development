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


def run(directory, causes, *extra):
    return subprocess.run([sys.executable, "-B", str(LINT), str(directory), "--causes-file", str(causes), *extra],
                          cwd=ROOT, capture_output=True, encoding="utf-8", check=False, timeout=60)


class DeathClipLintTest(unittest.TestCase):
    def test_content_green_one_level(self):
        r = run(CONTENT, CAUSES, "--require-finale")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def finale_variant(self, name, mutate, expect):
        with tempfile.TemporaryDirectory() as tmp:
            for f in CONTENT.glob("*.json"):
                shutil.copy(f, tmp)
            p = Path(tmp) / "fight.none.json"
            spec = json.loads(p.read_text(encoding="utf-8"))
            mutate(spec)
            p.write_text(json.dumps(spec), encoding="utf-8")
            r = run(tmp, CAUSES, "--require-finale")
            self.assertEqual(r.returncode, 1, name + r.stdout)
            self.assertIn(expect, r.stdout, name)

    def test_finale_negative_cases(self):
        def drop(t):
            return lambda s: s.update(steps=[x for x in s["steps"] if x["type"] != t])
        self.finale_variant("no audio_cut", drop("audio_cut"), "exactly one 'audio_cut'")
        self.finale_variant("no tag", drop("tag"), "exactly one 'tag'")
        self.finale_variant("no card", drop("card"), "exactly one 'card'")
        self.finale_variant("no finale key", lambda s: s.pop("finale"), "contract required")

        def twice(s):
            for x in s["steps"]:
                if x["type"] == "card":
                    x["type"] = "caption"
        self.finale_variant("caption twice", twice, "not 'caption'")

        def short(s):
            for x in s["steps"]:
                if x["type"] == "card":
                    x["dur"] = 0.5
        self.finale_variant("card dur", short, "card_s")

        def late(s):
            for x in s["steps"]:
                if x["type"] == "audio_cut":
                    x["t"] = 0.9
        self.finale_variant("audio_cut off the cut", late, "exactly at the cut")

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
