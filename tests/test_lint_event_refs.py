"""Regression tests for lint_event.py known-ID reference checks and draft exclusion."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.narrative import lint_event  # noqa: E402

NARRATIVE = ROOT / "content/narrative"
STRINGS = ROOT / "content/loc"


def _make_event(
    event_id="stage1.ref_test",
    trigger=None,
    effects=None,
):
    return {
        "id": event_id,
        "stage": "stage1",
        "kind": "fork",
        "trigger": trigger if trigger is not None else {"type": "system_state", "when": "feed_yard_choice_gathered"},
        "conditions": [],
        "weight": 1.0,
        "players": {"min": 1, "max": 4},
        "effects": effects if effects is not None else [{"type": "fork_choice", "target": "fork.m3.feed_yard"}],
        "cutsceneId": None,
        "textKeys": ["fork.feed_yard.caption"],
        "lore": {"seed": None, "evidence": ["D"]},
        "humorSource": "A gate built for trucks meets four piglets voting with their feet.",
    }


class _Result:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class LintEventRefsTests(unittest.TestCase):
    def run_lint(self, target_dir, *extra_args):
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "report.json"
            stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = lint_event.main(
                    [str(target_dir), "--no-schema", "--report", str(report_path), *extra_args]
                )
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
            return _Result(rc, stdout_buf.getvalue(), stderr_buf.getvalue()), report

    def test_repo_active_narrative_passes_and_excludes_drafts(self):
        result, report = self.run_lint(NARRATIVE, "--strings", str(STRINGS))
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(report["files"], 4)
        self.assertEqual(report["problems"], [])

    def test_repo_include_drafts_flags_dangling_m4_refs(self):
        result, report = self.run_lint(NARRATIVE, "--strings", str(STRINGS), "--include-drafts")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertEqual(report["result"], "FAIL")
        self.assertEqual(report["files"], 6)
        self.assertEqual(report["summary"]["codes"], {"unknown_ref": 4})
        msgs = [p["error"] for p in report["problems"]]
        for expected in (
            "fork.stage1.loading_bay",
            "fork.stage1.veteran_sow",
            "loading_bay_alarm_raised",
            "snout_greets_veteran_sow",
        ):
            self.assertTrue(any(expected in m for m in msgs), f"missing {expected} in {msgs}")

    def test_dangling_fork_and_trigger_fail_by_default_and_pass_with_known_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events_dir = root / "events"
            events_dir.mkdir()
            ev = _make_event(
                trigger={"type": "system_state", "when": "missing_trigger_state"},
                effects=[{"type": "fork_choice", "target": "fork.stage1.missing"}],
            )
            (events_dir / "stage1.ref_test.event.json").write_text(json.dumps(ev), encoding="utf-8")

            # Red: default built-in registry rejects both unknown refs.
            result, report = self.run_lint(events_dir)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertEqual(report["summary"]["codes"], {"unknown_ref": 2})
            pointers = {p["pointer"] for p in report["problems"]}
            self.assertEqual(pointers, {"/trigger/when", "/effects/0/target"})

            # Green: supplying --known-ids registers both IDs.
            known_path = root / "known_ids.json"
            known_path.write_text(
                json.dumps({"trigger": ["missing_trigger_state"], "fork": ["fork.stage1.missing"]}),
                encoding="utf-8",
            )
            result_ok, report_ok = self.run_lint(events_dir, "--known-ids", str(known_path))
            self.assertEqual(result_ok.returncode, 0, result_ok.stderr + result_ok.stdout)
            self.assertEqual(report_ok["result"], "PASS")
            self.assertEqual(report_ok["problems"], [])

    def test_empty_known_ids_list_is_authoritative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events_dir = root / "events"
            events_dir.mkdir()
            ev = _make_event()
            (events_dir / "stage1.ref_test.event.json").write_text(json.dumps(ev), encoding="utf-8")
            known_path = root / "known_ids.json"
            known_path.write_text(json.dumps({"fork": []}), encoding="utf-8")

            result, report = self.run_lint(events_dir, "--known-ids", str(known_path))
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertEqual(report["summary"]["codes"], {"unknown_ref": 1})
            self.assertEqual(report["problems"][0]["pointer"], "/effects/0/target")

    def test_time_of_day_trigger_is_not_flagged_as_unknown_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events_dir = root / "events"
            events_dir.mkdir()
            ev = _make_event(
                trigger={"type": "time_of_day", "when": "feeding"},
                effects=[{"type": "show_caption", "textKey": "fork.feed_yard.caption"}],
            )
            (events_dir / "stage1.ref_test.event.json").write_text(json.dumps(ev), encoding="utf-8")
            known_path = root / "known_ids.json"
            known_path.write_text(json.dumps({"trigger": [], "fork": []}), encoding="utf-8")

            result, report = self.run_lint(events_dir, "--known-ids", str(known_path))
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(report["problems"], [])

    def test_invalid_or_missing_known_ids_returns_tool_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events_dir = root / "events"
            events_dir.mkdir()
            bad_known = root / "bad.json"
            bad_known.write_text(json.dumps({"fork": "not-a-list"}), encoding="utf-8")

            res_bad, _ = self.run_lint(events_dir, "--known-ids", str(bad_known))
            self.assertEqual(res_bad.returncode, 2)
            self.assertEqual(
                res_bad.stderr.strip(),
                "tool error: --known-ids must map kinds to arrays of string ids",
            )

            missing_path = root / "missing.json"
            res_missing, _ = self.run_lint(events_dir, "--known-ids", str(missing_path))
            self.assertEqual(res_missing.returncode, 2)
            self.assertIn("tool error:", res_missing.stderr)
            self.assertIn("No such file or directory", res_missing.stderr)
            self.assertIn("missing.json", res_missing.stderr)


if __name__ == "__main__":
    unittest.main()
