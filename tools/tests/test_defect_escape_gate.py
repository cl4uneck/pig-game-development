"""Regression tests for the M2 defect-escape gate."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.checks import defect_escape_gate as gate  # noqa: E402

BEFORE = "- [x] Нет: баг нашли до слияния."
AFTER = "- [X] Да: гейт был зелёный → поставьте метку `escaped-defect` (метрика 2.13)."


def issue(number, *labels, milestone="M2", body="", state="CLOSED"):
    return {"number": number, "state": state, "body": body,
            "labels": [{"name": name} for name in (milestone, *labels)]}


class DefectEscapeGateTests(unittest.TestCase):
    def test_closed_tasks_do_not_prove_zero_escapes(self):
        tasks = [issue(i, "type:task") for i in range(1, 165)]
        report = gate.evaluate_defect_escape(tasks, threshold=0.25)
        self.assertEqual(report["status"], "insufficient_data")
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(report["denominator"], 0)
        self.assertIsNone(report["escaped_rate"])

    def test_only_confirmed_defects_across_open_and_closed_issues(self):
        tasks = [issue(i, "type:task") for i in range(1, 165)]
        defects = [issue(165, "escaped-defect", state="OPEN"),
                   issue(166, "found-after-green", "bug", "escaped-defect", body=AFTER),
                   issue(167, "bug", body=BEFORE), issue(168, "bug", body=BEFORE)]
        report = gate.evaluate_defect_escape(tasks + defects, threshold=0.49)
        self.assertEqual(report["escaped_issues"], [165, 166])
        self.assertEqual(report["denominator_issues"], [165, 166, 167, 168])
        self.assertEqual(report["escaped_rate"], 0.5)
        self.assertEqual(report["status"], "review_required")
        self.assertTrue(report["review_triggered"])
        self.assertEqual(report["exit_code"], 2)

    def test_fixture_one_of_four_and_strict_boundary(self):
        defects = [issue(i, "bug", body=BEFORE) for i in range(1, 4)]
        defects.append(issue(4, "found-after-green"))
        report = gate.evaluate_defect_escape(defects, threshold=0.25)
        self.assertEqual(report["escaped_rate_percent"], 25)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["exit_code"], 0)

    def test_no_implicit_adr_threshold(self):
        report = gate.evaluate_defect_escape([issue(1, "bug", body=BEFORE)])
        self.assertEqual(report["escaped_rate"], 0)
        self.assertIsNone(report["threshold"])
        self.assertIsNone(report["review_triggered"])
        self.assertIn("threshold_unset", report["reasons"])
        self.assertEqual(report["exit_code"], 3)

    def test_ambiguous_or_conflicting_bug_blocks_verdict(self):
        for candidate in [issue(2, "bug"), issue(2, "bug", body=AFTER),
                          issue(2, "bug", body=BEFORE + "\n" + AFTER),
                          issue(2, "escaped-defect", body=BEFORE),
                          issue(2, "bug", body=BEFORE.replace("[x]", "[ ]"))]:
            with self.subTest(candidate=candidate):
                report = gate.evaluate_defect_escape(
                    [issue(1, "bug", body=BEFORE), candidate], threshold=1)
                self.assertEqual(report["status"], "insufficient_data")
                self.assertEqual(report["unclassified_issues"], [2])
                self.assertIsNone(report["escaped_rate"])

    def test_diagnostics_do_not_count_as_defects(self):
        cases = [issue(1, "bug", body=BEFORE), issue(2, "type:playtest-feedback"),
                 issue(3, "fix-main"), issue(4, "escaped-defect", milestone="M3"),
                 issue(5, "duplicate", "bug", "escaped-defect"), issue(6, "invalid", "bug")]
        report = gate.evaluate_defect_escape(cases, threshold=0)
        self.assertEqual(report["diagnostic_issues"], [2, 3])
        self.assertEqual(report["denominator_issues"], [1])
        self.assertEqual(report["escaped_issues"], [])
        self.assertEqual(report["exit_code"], 0)

    def test_missing_escape_labels_block_false_green(self):
        catalog = {"M2", "bug", "fix-main", "type:playtest-feedback"}
        defects = [issue(1, "bug", body=BEFORE)]
        report = gate.evaluate_defect_escape(defects, threshold=1, repo_label_catalog=catalog)
        self.assertEqual(report["exit_code"], 3)
        self.assertIn("missing_escape_labels", report["reasons"])
        for label in ("escaped-defect", "found-after-green"):
            with self.subTest(label=label):
                report = gate.evaluate_defect_escape(
                    defects, threshold=1, repo_label_catalog=catalog | {label})
                self.assertEqual(report["exit_code"], 0)

    def test_incomplete_or_duplicate_records_cannot_hide_defects(self):
        bug = issue(1, "bug", body=BEFORE)
        for records in ([bug, bug], [bug, {"number": 2}], [dict(bug, labels=[{}])]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                gate.evaluate_defect_escape(records, threshold=1)

    def test_live_limit_checks_one_extra_record(self):
        catalog = ["bug", "escaped-defect", "M2"]
        issues = [issue(1, "bug", body=BEFORE), issue(2, "escaped-defect")]
        for count, expected in [(1, 0), (2, 3)]:
            with self.subTest(count=count), patch.object(
                gate, "_run_gh_json", side_effect=[issues[:count], catalog]
            ) as gh, contextlib.redirect_stdout(io.StringIO()) as out:
                rc = gate.main(["--limit", "1", "--threshold", "0.5"])
                args = gh.call_args_list[0].args[0]
                self.assertEqual(args[args.index("--limit") + 1], "2")
                self.assertEqual(rc, expected)
                report = json.loads(out.getvalue())
                self.assertEqual(report["source"]["truncated"], count > 1)
                if count > 1:
                    self.assertIsNone(report["escaped_rate"])

    def test_offline_truncation_survives_export(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issues.json"
            payload = {"issues": [issue(1, "bug", body=BEFORE)], "truncated": True}
            path.write_text(json.dumps(payload), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = gate.main(["--issues-json", str(path), "--threshold", "1"])
            self.assertEqual(rc, 3)
            self.assertIsNone(json.loads(out.getvalue())["escaped_rate"])

    def test_cli_offline_output_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issues.json"
            path.write_text(json.dumps([issue(1, "escaped-defect")]), encoding="utf-8")
            cmd = [sys.executable, "-B", str(ROOT / "tools/checks/defect_escape_gate.py"),
                   "--issues-json", str(path)]
            for args, code in [([], 3), (["--threshold", "0.9"], 2),
                               (["--threshold", "1"], 0), (["--threshold", "1.5"], 1),
                               (["--limit", "0"], 1), (["--threshold", "oops"], 1)]:
                with self.subTest(args=args):
                    proc = subprocess.run(cmd + args, capture_output=True, text=True, timeout=30)
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    if code == 1:
                        self.assertIn("defect_escape_gate:", proc.stderr)
                    else:
                        self.assertEqual(json.loads(proc.stdout)["source"]["ref"], "issues.json")
                        self.assertNotIn(td, proc.stdout)


if __name__ == "__main__":
    unittest.main()
