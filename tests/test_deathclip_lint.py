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
                          cwd=ROOT, capture_output=True, encoding="utf-8", check=False)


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

    def test_content_squash_within_impact_max_s(self):
        impact_max = json.loads((ROOT / "content/tunables/death_clip/impact_max_s.json").read_text(encoding="utf-8"))["value"]
        for p in sorted(CONTENT.glob("*.json")):
            spec = json.loads(p.read_text(encoding="utf-8"))
            for step in spec["steps"]:
                if step.get("type") == "squash":
                    end = step.get("t", 0.0) + step.get("dur", 0.0)
                    self.assertLessEqual(end, impact_max + 1e-6, f"{p.name}: squash ends at {end} > {impact_max}")

    def test_finale_squash_exceeds_impact_max_s_fails(self):
        def late_squash(s):
            for x in s["steps"]:
                if x["type"] == "squash":
                    x["t"] = 0.6
                    x["dur"] = 0.1
        self.finale_variant("squash over impact_max_s", late_squash, "impact_max_s")

    @staticmethod
    def _card_only_spec(**overrides):
        spec = {
            "schema": "deathclip.v1",
            "id": "capture.none",
            "cause": "capture",
            "gore_level": "none",
            "duration_s": 1.0,
            "skippable": True,
            "finale": "card_only",
            "camera": {"preset": "top_down", "offset_m": [0, 0, 6], "fov_deg": 40},
            "victim": {"mode": "none"},
            "steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ],
            "coop_visibility": "victim_fullscreen_others_inworld",
        }
        spec.update(overrides)
        return spec

    def _run_card_only(self, spec, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            causes = Path(tmp) / "causes.json"
            causes.write_text(json.dumps({"gore_levels": ["none"], "causes": [spec["cause"]]}), encoding="utf-8")
            clips = Path(tmp) / "clips"
            clips.mkdir()
            (clips / f"{spec['id']}.json").write_text(json.dumps(spec), encoding="utf-8")
            return run(clips, causes, *extra)

    def test_card_only_1s_green(self):
        r = self._run_card_only(self._card_only_spec(), "--require-finale")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_card_only_with_pose_victim_green(self):
        spec = self._card_only_spec(victim={"mode": "pose", "pose": "pose.capture_card"})
        r = self._run_card_only(spec, "--require-finale")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_card_only_negative_cases(self):
        cases = [
            ("wrong duration", {"duration_s": 2.0}, "duration_s"),
            ("no audio_cut", {"steps": [
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "exactly one 'audio_cut'"),
            ("audio_cut not at 0", {"steps": [
                {"t": 0.2, "type": "audio_cut"},
                {"t": 0.2, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "t = 0.0"),
            ("missing sfx", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "stamp"),
            ("wrong card dur", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 0.5, "key": "death.capture.card"},
            ]}, "card_s"),
            ("squash forbidden", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "squash", "dur": 0.1},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "not allowed"),
            ("freeze forbidden", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "freeze", "dur": 0.1},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "not allowed"),
            ("tag forbidden", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "tag", "dur": 0.5, "key": "death.capture.title"},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "not allowed"),
            ("caption forbidden", {"steps": [
                {"t": 0.0, "type": "audio_cut"},
                {"t": 0.0, "type": "caption", "dur": 0.5, "key": "death.capture.title"},
                {"t": 0.0, "type": "sfx", "id": "sfx.stamp_print_01"},
                {"t": 0.0, "type": "card", "dur": 1.0, "key": "death.capture.card"},
            ]}, "not allowed"),
        ]
        for name, overrides, expect in cases:
            with self.subTest(name=name):
                r = self._run_card_only(self._card_only_spec(**overrides), "--require-finale")
                self.assertEqual(r.returncode, 1, name + ": " + r.stdout)
                self.assertIn(expect, r.stdout, name)

    def test_1s_duration_without_card_only_rejected(self):
        spec = self._card_only_spec()
        spec.pop("finale")
        spec["victim"] = {"mode": "pose", "pose": "pose.capture"}
        r = self._run_card_only(spec)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("outside 2..4 s", r.stdout)

    def test_tag_card_rejects_victim_mode_none(self):
        self.finale_variant("victim none in tag_card", lambda s: s.update(victim={"mode": "none"}), "victim.mode")


if __name__ == "__main__":
    unittest.main()
