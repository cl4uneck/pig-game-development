"""Unit tests for Gate 2.13 defect-escape gate (tools/checks/defect_escape_gate.py)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools.checks.defect_escape_gate import (  # noqa: E402
    DEFAULT_THRESHOLD,
    EXIT_ERROR,
    EXIT_INSUFFICIENT_DATA,
    EXIT_PASS,
    EXIT_REVIEW_REQUIRED,
    evaluate_defect_escape,
)

SCRIPT = REPO_ROOT / "tools" / "checks" / "defect_escape_gate.py"


def _issue(
    number: int,
    labels: list[str],
    *,
    state: str = "CLOSED",
    title: str | None = None,
    created_at: str = "2026-12-10T10:00:00Z",
    closed_at: str | None = "2026-12-12T10:00:00Z",
) -> dict:
    return {
        "number": number,
        "title": title or f"Issue #{number}",
        "state": state,
        "labels": [{"name": name} for name in labels],
        "createdAt": created_at,
        "closedAt": closed_at if state == "CLOSED" else None,
    }


def _run_cli(*args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    return proc.returncode, proc.stdout, proc.stderr


class DefectEscapeGateTests(unittest.TestCase):
    def test_red_planted_defect_triggers_review(self):
        # 2 escaped / 4 closed M2 tasks = 0.50 > 0.25 -> RED / review_required
        issues = [
            _issue(1, ["M2", "type:task"]),
            _issue(2, ["M2", "type:task"]),
            _issue(3, ["M2", "type:task", "found-after-green"]),
            _issue(4, ["M2", "type:task", "bug"], state="OPEN", title="Escaped bug"),
        ]
        # Wait: issue 4 is OPEN so denominator (closed_tasks) = 3, numerator = 2 -> 2/3 = 0.6667
        report = evaluate_defect_escape(issues, milestone="M2", threshold=DEFAULT_THRESHOLD)
        self.assertEqual(report["numerator"], 2)
        self.assertEqual(report["denominator"], 3)
        self.assertAlmostEqual(report["escaped_rate"], 0.666667, places=5)
        self.assertEqual(report["status"], "review_required")
        self.assertTrue(report["review_triggered"])
        self.assertEqual(report["exit_code"], EXIT_REVIEW_REQUIRED)
        self.assertEqual(report["escaped_issues"], [3, 4])

    def test_green_within_threshold_passes(self):
        # 1 escaped / 5 closed M2 tasks = 0.20 <= 0.25 -> GREEN / pass
        issues = [
            _issue(1, ["M2", "type:task"]),
            _issue(2, ["M2", "type:task"]),
            _issue(3, ["M2", "type:task"]),
            _issue(4, ["M2", "type:task"]),
            _issue(5, ["M2", "type:task", "found-after-green"]),
        ]
        report = evaluate_defect_escape(issues, milestone="M2", threshold=DEFAULT_THRESHOLD)
        self.assertEqual(report["numerator"], 1)
        self.assertEqual(report["denominator"], 5)
        self.assertEqual(report["escaped_rate"], 0.2)
        self.assertEqual(report["status"], "pass")
        self.assertFalse(report["review_triggered"])
        self.assertEqual(report["exit_code"], EXIT_PASS)

    def test_exact_threshold_boundary_passes(self):
        # ADR-001 says "Больше 25%" (strictly greater). 1/4 = 0.25 -> pass.
        issues = [
            _issue(1, ["M2", "type:task"]),
            _issue(2, ["M2", "type:task"]),
            _issue(3, ["M2", "type:task"]),
            _issue(4, ["M2", "type:task", "bug"]),
        ]
        report = evaluate_defect_escape(issues, milestone="M2", threshold=0.25)
        self.assertEqual(report["escaped_rate"], 0.25)
        self.assertEqual(report["status"], "pass")
        self.assertFalse(report["review_triggered"])
        self.assertEqual(report["exit_code"], EXIT_PASS)

    def test_archived_godot_threshold_sensitivity(self):
        # 2/9 = 0.2222 -> passes active 0.25, fails archived 0.20 draft threshold
        issues = [_issue(i, ["M2", "type:task"]) for i in range(1, 8)] + [
            _issue(8, ["M2", "type:task", "found-after-green"]),
            _issue(9, ["M2", "type:task", "type:playtest-feedback"]),
        ]
        r25 = evaluate_defect_escape(issues, threshold=0.25)
        r20 = evaluate_defect_escape(issues, threshold=0.20)
        self.assertEqual(r25["status"], "pass")
        self.assertEqual(r25["exit_code"], EXIT_PASS)
        self.assertEqual(r20["status"], "review_required")
        self.assertEqual(r20["exit_code"], EXIT_REVIEW_REQUIRED)

    def test_zero_denominator_returns_insufficient_data(self):
        issues = [
            _issue(1, ["M2", "type:task"], state="OPEN"),
            _issue(2, ["M3", "type:task"], state="CLOSED"),
        ]
        report = evaluate_defect_escape(issues, milestone="M2")
        self.assertEqual(report["denominator"], 0)
        self.assertIsNone(report["escaped_rate"])
        self.assertEqual(report["status"], "insufficient_data")
        self.assertFalse(report["review_triggered"])
        self.assertEqual(report["exit_code"], EXIT_INSUFFICIENT_DATA)

    def test_classification_human_vs_bot_and_non_escaped(self):
        issues = [
            _issue(1, ["M2", "type:task", "found-after-green"]),
            _issue(2, ["M2", "type:task", "bug"]),
            _issue(3, ["M2", "type:task", "type:bug"]),
            _issue(4, ["M2", "type:task", "type:playtest-feedback"]),
            _issue(5, ["M2", "type:task", "fix-main"], title="main-red: abc123"),
            _issue(6, ["M2", "type:task", "fix-main"], title="FIX-MANUAL: broken check"),
            _issue(7, ["M2", "type:task", "partial-delivery"]),
            _issue(8, ["M2", "type:task"]),
        ]
        report = evaluate_defect_escape(issues, milestone="M2", threshold=0.8)
        self.assertEqual(report["numerator"], 6)
        self.assertEqual(report["escaped_by_class"]["found_after_green"], [1])
        self.assertEqual(report["escaped_by_class"]["human_or_audit_bug"], [2, 3, 4])
        self.assertEqual(report["escaped_by_class"]["bot_main_red_or_audit"], [5])
        self.assertEqual(report["escaped_by_class"]["manual_fix_main"], [6])
        self.assertEqual(report["sensitivity"]["milestone_partial_delivery_issues"], [7])

    def test_sensitivity_tracks_unlabeled_fix_main_and_bugs_separately(self):
        issues = [
            _issue(1, ["M2", "type:task"], created_at="2026-12-10T00:00:00Z", closed_at="2026-12-15T00:00:00Z"),
            _issue(2, ["M2", "type:task"], created_at="2026-12-11T00:00:00Z", closed_at="2026-12-16T00:00:00Z"),
            # Unlabeled fix-main inside M2 window
            _issue(10, ["fix-main"], title="main-red: deadbeef", created_at="2026-12-13T00:00:00Z"),
            _issue(11, ["fix-main"], title="main-audit: bad push", created_at="2026-12-13T12:00:00Z"),
            _issue(12, ["fix-main"], title="[FIX] manual main fix", created_at="2026-12-14T00:00:00Z"),
            # Unlabeled fix-main outside M2 window -> excluded from in-window sensitivity
            _issue(13, ["fix-main"], title="main-red: old", created_at="2026-12-01T00:00:00Z"),
            # Unlabeled post-M2 bug
            _issue(20, ["bug"], title="[BUG] post-M2 audit", created_at="2026-12-29T00:00:00Z"),
        ]
        report = evaluate_defect_escape(issues, milestone="M2")
        self.assertEqual(report["numerator"], 0)
        self.assertEqual(report["denominator"], 2)
        self.assertEqual(report["status"], "pass")
        fm = report["sensitivity"]["unlabeled_fix_main_in_window"]
        self.assertEqual(fm["total"], 3)
        self.assertEqual(fm["main_red_issues"], [10])
        self.assertEqual(fm["main_audit_issues"], [11])
        self.assertEqual(fm["manual_issues"], [12])
        self.assertEqual(report["sensitivity"]["unlabeled_bug_issues"]["in_window_count"], 0)
        self.assertEqual(report["sensitivity"]["unlabeled_bug_issues"]["all_repo_count"], 1)
        self.assertEqual(report["sensitivity"]["rates_if_included"]["manual_fix_main_in_window"], 0.5)

    def test_label_catalog_warns_when_canonical_label_missing(self):
        issues = [_issue(1, ["M2", "type:task"])]
        r_missing = evaluate_defect_escape(issues, repo_label_catalog={"bug", "fix-main", "M2"})
        self.assertTrue(r_missing["label_counts"]["label_coverage_warning"])
        self.assertIn("found-after-green", r_missing["label_counts"]["catalog_missing_escaped"])

        r_full = evaluate_defect_escape(
            issues,
            repo_label_catalog={"found-after-green", "bug", "type:bug", "type:playtest-feedback", "fix-main"},
        )
        self.assertFalse(r_full["label_counts"]["label_coverage_warning"])
        self.assertEqual(r_full["label_counts"]["catalog_missing_escaped"], [])

    def test_denominator_modes(self):
        issues = [
            _issue(1, ["M2", "type:task"], state="CLOSED"),
            _issue(2, ["M2", "type:decision"], state="CLOSED"),
            _issue(3, ["M2", "type:task"], state="OPEN"),
        ]
        self.assertEqual(evaluate_defect_escape(issues, denominator_mode="closed_tasks")["denominator"], 1)
        self.assertEqual(evaluate_defect_escape(issues, denominator_mode="closed")["denominator"], 2)
        self.assertEqual(evaluate_defect_escape(issues, denominator_mode="all")["denominator"], 3)

    def test_cli_red_green_and_path_sanitization(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            red_file = tmp / "red.json"
            green_file = tmp / "green.json"
            labels_file = tmp / "labels.json"
            out_file = tmp / "report.json"

            red_issues = [
                _issue(1, ["M2", "type:task"]),
                _issue(2, ["M2", "type:task"]),
                _issue(3, ["M2", "type:task", "found-after-green"]),
            ]
            green_issues = [
                _issue(1, ["M2", "type:task"]),
                _issue(2, ["M2", "type:task"]),
                _issue(3, ["M2", "type:task"]),
                _issue(4, ["M2", "type:task"]),
                _issue(5, ["M2", "type:task", "found-after-green"]),
            ]
            red_file.write_text(json.dumps(red_issues), encoding="utf-8")
            green_file.write_text(json.dumps(green_issues), encoding="utf-8")
            labels_file.write_text(json.dumps([{"name": "bug"}, {"name": "fix-main"}]), encoding="utf-8")

            rc_red, out_red, err_red = _run_cli(
                "--issues-json", str(red_file),
                "--labels-json", str(labels_file),
                "--json",
            )
            self.assertEqual(rc_red, EXIT_REVIEW_REQUIRED, err_red)
            data_red = json.loads(out_red)
            self.assertEqual(data_red["status"], "review_required")
            self.assertTrue(data_red["review_triggered"])
            self.assertEqual(data_red["source"]["ref"], "red.json")
            self.assertNotIn("/Users/", out_red)

            rc_green, _, err_green = _run_cli(
                "--issues-json", str(green_file),
                "--out", str(out_file),
            )
            self.assertEqual(rc_green, EXIT_PASS, err_green)
            data_green = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(data_green["status"], "pass")
            self.assertFalse(data_green["review_triggered"])
            self.assertNotIn("/Users/", out_file.read_text(encoding="utf-8"))

    def test_cli_invalid_inputs_exit_1(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text("{not-json", encoding="utf-8")
            rc, _, err = _run_cli("--issues-json", str(bad))
            self.assertEqual(rc, EXIT_ERROR)
            self.assertIn("defect_escape_gate:", err)

            ok = Path(td) / "ok.json"
            ok.write_text("[]", encoding="utf-8")
            rc2, _, _ = _run_cli("--issues-json", str(ok), "--threshold", "1.5")
            self.assertEqual(rc2, EXIT_ERROR)


if __name__ == "__main__":
    unittest.main()
