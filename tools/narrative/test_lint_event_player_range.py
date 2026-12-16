"""Offline CLI contract tests for narrative event player ranges."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOL = Path(__file__).with_name("lint_event.py")
SCHEMA = TOOL.parents[2] / "content/schemas/event.schema.json"


class PlayerRangeTests(unittest.TestCase):
    def run_lint(self, players):
        event = {
            "id": "stage1.range_test", "stage": "stage1", "kind": "scripted",
            "trigger": {"type": "stage_enter"}, "conditions": [], "weight": 1,
            "players": players, "effects": [{"type": "show_caption", "textKey": "events.range.caption"}],
            "cutsceneId": None, "textKeys": ["events.range.caption"],
            "lore": {"seed": None, "evidence": ["D"]},
            "humorSource": "The whole herd waits for one pig to move.",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / "events"
            events.mkdir()
            (events / "stage1.range_test.event.json").write_text(json.dumps(event), encoding="utf-8")
            report_path = root / "report.json"
            result = subprocess.run(
                [sys.executable, str(TOOL), str(events), "--schema", str(SCHEMA),
                 "--report", str(report_path)], capture_output=True, text=True)
            self.assertEqual(result.stderr, "")
            self.assertTrue(report_path.is_file(), result.stdout)
            return result, json.loads(report_path.read_text(encoding="utf-8"))

    def test_inverted_range_reports_player_range(self):
        for minimum, maximum in [(4, 1), (3, 2), (4.0, 1.0)]:
            with self.subTest(minimum=minimum, maximum=maximum):
                result, report = self.run_lint({"min": minimum, "max": maximum})
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(report["result"], "FAIL")
                self.assertEqual(report["summary"]["codes"], {"player_range": 1})
                self.assertEqual(len(report["problems"]), 1)
                problem = report["problems"][0]
                self.assertEqual(problem["code"], "player_range")
                self.assertEqual(problem["pointer"], "/players")
                self.assertEqual(problem["file"], "stage1.range_test.event.json")
                self.assertIn("/players [player_range]", result.stdout)

    def test_equal_and_ascending_ranges_pass(self):
        for minimum, maximum in [(1, 4), (2, 3), (1, 1), (2, 2), (3, 3), (4, 4)]:
            with self.subTest(minimum=minimum, maximum=maximum):
                result, report = self.run_lint({"min": minimum, "max": maximum})
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(report["result"], "PASS")
                self.assertEqual(report["problems"], [])

    def test_invalid_bounds_remain_schema_errors(self):
        for bound in ["3", None, True, False, [], {}, 2.5, 0, 5]:
            for name in ["min", "max"]:
                with self.subTest(bound=bound, name=name):
                    result, report = self.run_lint({"min": 1, "max": 4, name: bound})
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("schema", report["summary"]["codes"])
                    self.assertTrue(any(p["pointer"] == "/players/" + name
                                        and p["code"] == "schema" for p in report["problems"]))

    def test_invalid_or_incomplete_players_do_not_crash(self):
        for players in [None, [], "1-4", 2, {}, {"min": 1}, {"max": 4}]:
            with self.subTest(players=players):
                result, report = self.run_lint(players)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(set(report["summary"]["codes"]), {"schema"})


if __name__ == "__main__":
    unittest.main()
