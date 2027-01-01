"""CLI regressions for the game content tree (requires tools/requirements.txt)."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
LINT = ROOT / "tools/content/lint_content.py"


class GameContentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.content = Path(tmp.name) / "content"

    def lint(self, expected, *args):
        result = subprocess.run(
            [sys.executable, "-B", LINT, *args], cwd=self.content.parent,
            capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout[:900])
        return json.loads(result.stdout)

    def test_game_content_strict(self):
        report = self.lint(0, ROOT / "content", "--strict")
        self.assertEqual(report["findings"], [])
        summary = report["summary"]
        self.assertEqual(sum(summary["by_kind"].values()), summary["files"])
        self.assertGreaterEqual(summary["by_kind"]["deathclip"], 3)
        self.assertGreaterEqual(summary["by_kind"]["acceptance"], 1)
        self.assertGreaterEqual(summary["loc_keys"], 20)
        self.assertGreaterEqual(summary["refs"], 6)

    def write(self, name, data):
        path = self.content / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_special_formats_do_not_bypass_validation(self):
        names = ["deathclips/fight.none.json", "design/acceptance/accessibility.json",
                 "loc/actions.json", "loc/electric_fence.cutscene.json",
                 "sim/death_causes.json", "sim/vote.events.json"]
        for name in names:
            self.write(name, {})
        self.write("sim/unknown.json", {})
        self.write("loc/bad.json", {}).write_text("{", encoding="utf-8")
        report = self.lint(1, self.content)
        codes = {Path(f["file"]).relative_to(self.content).as_posix(): f["code"]
                 for f in report["findings"]}
        self.assertEqual(codes, {**dict.fromkeys(names, "schema"),
                                 "sim/unknown.json": "no_schema", "loc/bad.json": "json_parse"})

    def test_dangling_references_and_overrides(self):
        name = "narrative/stage1/stage1.ending_gate_escape.event.json"
        event = json.loads((ROOT / "content" / name).read_text(encoding="utf-8"))
        event["cutsceneId"] = "cutscene.stage1.unknown"
        event["textKeys"].append("events.missing.title")
        path = self.write(name, event)
        shutil.copytree(ROOT / "content/loc", self.content / "loc")
        self.assertEqual(self.lint(1, path)["summary"]["codes"], {"ref_missing": 1, "loc_missing": 1})

        csv = self.content.parent / "custom.csv"
        csv.write_text("key\n" + "\n".join(event["textKeys"]) + "\n", encoding="utf-8")
        ids = self.write("ids.json", {"cutscene": [event["cutsceneId"]]})
        self.lint(0, path, "--loc", csv, "--known-ids", ids, "--strict")
        self.lint(2, path, "--loc", "missing.csv")
        self.lint(2, path, "--known-ids", "missing.json")

    def test_clip_caption_and_clip_id_are_checked(self):
        shutil.copytree(ROOT / "content/loc", self.content / "loc")
        name = "deathclips/electric_fence.none.json"
        clip = json.loads((ROOT / "content" / name).read_text(encoding="utf-8"))
        clip["steps"][-1]["key"] = "death.missing.card"
        clip["id"] = "other.none"
        self.write(name, clip)
        codes = self.lint(1, self.content)["summary"]["codes"]
        self.assertEqual(codes, {"ref_missing": 1, "loc_missing": 1})

    def test_empty_external_catalog_is_authoritative(self):
        ids = self.write("ids.json", {"cutscene": []})
        event = ROOT / "content/narrative/stage1/stage1.ending_gate_escape.event.json"
        report = self.lint(1, event, "--known-ids", ids)
        self.assertEqual(report["summary"]["codes"], {"ref_missing": 1})

    def test_unrelated_fixtures_keep_unchecked_diagnostics(self):
        source = ROOT / "content/narrative/stage1/stage1.ending_gate_escape.event.json"
        fixture = shutil.copy(source, self.content.parent)
        codes = self.lint(1, fixture, "--strict")["summary"]["codes"]
        self.assertEqual(set(codes), {"ref_unchecked", "loc_unchecked"})


if __name__ == "__main__":
    unittest.main()
