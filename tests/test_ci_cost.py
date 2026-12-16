"""tools/ci_cost.py: monthly CI cost estimate on GitHub-hosted runners (issue #88, criterion 4)."""
from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout

from tools.ci_cost import BUDGET_USD, estimate, main, report

PUBLIC_OK = {"minutes_per_month": 60.0, "free_minutes": None, "overage_minutes": 0, "cost_usd": 0.0}


class CiCostTests(unittest.TestCase):
    def test_public_is_zero(self):
        self.assertEqual(estimate(2.0, 30, "public"), PUBLIC_OK)
        self.assertLess(estimate(2.0, 30, "public")["cost_usd"], BUDGET_USD)

    def test_public_zero_even_heavy(self):
        # Many PRs on a public repo still stay free: no billable hosted minutes.
        self.assertEqual(estimate(5.0, 200, "public")["cost_usd"], 0.0)

    def test_private_within_free_minutes(self):
        # 2 min x 30 PRs = 60 min < 2000 free minutes on the free plan.
        result = estimate(2.0, 30, "private", plan="free", os_kind="linux")
        self.assertEqual(result, {"minutes_per_month": 60.0, "free_minutes": 2000,
                                  "overage_minutes": 0, "cost_usd": 0.0})
        self.assertLess(result["cost_usd"], BUDGET_USD)

    def test_private_overage_billed(self):
        # Hours of CI on a private repo: only the overage above free minutes is billed.
        result = estimate(500.0, 30, "private", plan="free", os_kind="linux")
        self.assertEqual(result["overage_minutes"], 13000.0)
        self.assertEqual(result["cost_usd"], 78.0)
        self.assertGreaterEqual(result["cost_usd"], BUDGET_USD)

    def test_private_windows_rate_higher(self):
        result = estimate(2000.0, 2, "private", plan="free", os_kind="windows")
        self.assertEqual(result["overage_minutes"], 2800.0)
        self.assertEqual(result["cost_usd"], 28.0)

    def test_report_public(self):
        text = report(PUBLIC_OK, 2.0, 30, "public", "free")
        self.assertIn("cost: $0.00/month", text)
        self.assertIn("PASS", text)

    def test_report_private_shows_plan(self):
        text = report(estimate(2.0, 30, "private"), 2.0, 30, "private", "free")
        self.assertIn("visibility=private, plan=free", text)
        self.assertIn("equivalent free minutes/month for this runner (GitHub free): 2000", text)

    def test_main_public_exit_zero(self):
        out, code = io.StringIO(), None
        with redirect_stdout(out):
            code = main(["--minutes-per-run", "2", "--prs-per-month", "30", "--visibility", "public"])
        self.assertEqual(code, 0)

    def test_main_private_exit_zero(self):
        out, code = io.StringIO(), None
        with redirect_stdout(out):
            code = main(["--minutes-per-run", "2", "--prs-per-month", "30", "--visibility", "private"])
        self.assertEqual(code, 0)

    def test_budget_uses_unrounded_cost(self):
        result = estimate(2165.5, 1, "private")
        self.assertLess(result["cost_usd"], BUDGET_USD)

    def test_nonfinite_minutes_rejected(self):
        for value in ("nan", "inf"):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                main(["--minutes-per-run", value])

    def test_main_bad_args(self):
        with self.assertRaises(SystemExit):
            main(["--minutes-per-run", "0"])


if __name__ == "__main__":
    unittest.main()