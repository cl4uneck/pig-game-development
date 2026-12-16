"""Unit tests for tools/recount/m4_route_share.py."""

import sys

sys.dont_write_bytecode = True

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

try:
    from tools.recount.m4_route_share import InconclusiveDataError, main, recount_route_shares
except ImportError:
    from m4_route_share import InconclusiveDataError, main, recount_route_shares


def make_summary(routes, total_runs=5000, expected_routes=("A", "B", "C", "D")):
    return {
        "total_runs": total_runs,
        "expected_routes": list(expected_routes),
        "routes": [{"route_id": route_id, "uses": uses} for route_id, uses in routes],
    }


class M4RouteShareTests(unittest.TestCase):
    def test_exact_boundary_250_of_5000_passes(self):
        summary = make_summary([("A", 250), ("B", 251), ("C", 1000), ("D", 3499)])
        result = recount_route_shares(summary)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["failed_routes"], [])
        by_id = {row["route_id"]: row for row in result["routes"]}
        self.assertEqual(by_id["A"]["numerator"], 250)
        self.assertEqual(by_id["A"]["denominator"], 5000)
        self.assertEqual(by_id["A"]["lhs"], 25000)
        self.assertEqual(by_id["A"]["rhs"], 25000)
        self.assertEqual(by_id["A"]["share_percent"], "5.00%")
        self.assertEqual(by_id["A"]["status"], "PASS")
        self.assertEqual(by_id["B"]["share_percent"], "5.02%")
        self.assertEqual(by_id["B"]["status"], "PASS")

    def test_249_of_5000_fails_without_rounding(self):
        summary = make_summary([("A", 250), ("B", 249), ("C", 500), ("D", 4001)])
        result = recount_route_shares(summary)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["failed_routes"], ["B"])
        by_id = {row["route_id"]: row for row in result["routes"]}
        self.assertEqual(by_id["B"]["lhs"], 24900)
        self.assertEqual(by_id["B"]["rhs"], 25000)
        self.assertEqual(by_id["B"]["share_percent"], "4.98%")
        self.assertEqual(by_id["B"]["status"], "FAIL")

    def test_explicit_zero_of_5000_fails(self):
        summary = make_summary([("A", 250), ("B", 249), ("C", 0), ("D", 4501)])
        result = recount_route_shares(summary)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["failed_routes"], ["B", "C"])
        by_id = {row["route_id"]: row for row in result["routes"]}
        self.assertEqual(by_id["A"]["status"], "PASS")
        self.assertEqual(by_id["B"]["status"], "FAIL")
        self.assertEqual(by_id["C"]["numerator"], 0)
        self.assertEqual(by_id["C"]["share_percent"], "0.00%")
        self.assertEqual(by_id["C"]["status"], "FAIL")
        self.assertEqual(by_id["D"]["share_percent"], "90.02%")
        self.assertEqual(by_id["D"]["status"], "PASS")

    def test_missing_route_c_is_inconclusive(self):
        summary = make_summary([("A", 250), ("B", 249), ("D", 4501)])
        with self.assertRaisesRegex(InconclusiveDataError, "missing expected route.*C"):
            recount_route_shares(summary)

    def test_duplicate_route_row_is_inconclusive(self):
        summary = make_summary([("A", 250), ("B", 249), ("C", 0), ("C", 10), ("D", 4491)])
        with self.assertRaisesRegex(InconclusiveDataError, "duplicate route_id 'C'"):
            recount_route_shares(summary)

    def test_unknown_route_id_is_inconclusive(self):
        summary = make_summary([("A", 250), ("B", 249), ("C", 0), ("D", 4000), ("E", 501)])
        with self.assertRaisesRegex(InconclusiveDataError, "unknown route_id 'E'"):
            recount_route_shares(summary)

    def test_invalid_or_zero_denominator_is_inconclusive(self):
        for bad_total in (0, -5000, False, True, "5000", 5000.0, None):
            with self.subTest(total_runs=bad_total):
                summary = make_summary(
                    [("A", 0), ("B", 0), ("C", 0), ("D", 0)],
                    total_runs=bad_total,
                )
                with self.assertRaises(InconclusiveDataError):
                    recount_route_shares(summary)

        summary = make_summary([("A", 250), ("B", 250), ("C", 250), ("D", 4250)], total_runs=5000)
        with self.assertRaisesRegex(InconclusiveDataError, "expected_total_runs"):
            recount_route_shares(summary, expected_total_runs=4000)

    def test_rejects_negative_bool_and_overflow_uses(self):
        for bad_uses in (-1, True, False, 5001, 250.0, "250"):
            with self.subTest(uses=bad_uses):
                summary = make_summary([("A", bad_uses), ("B", 250), ("C", 250), ("D", 4250)])
                with self.assertRaises(InconclusiveDataError):
                    recount_route_shares(summary)

    def test_exact_integer_math_for_non_round_denominator(self):
        # 1/20 = 5.00% (PASS), 1/21 = 4.7619...% (FAIL: 1*100=100 < 21*5=105)
        summary_pass = make_summary([("A", 1), ("B", 19)], total_runs=20, expected_routes=("A", "B"))
        self.assertEqual(recount_route_shares(summary_pass)["status"], "PASS")

        summary_fail = make_summary([("A", 1), ("B", 20)], total_runs=21, expected_routes=("A", "B"))
        result = recount_route_shares(summary_fail)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["routes"][0]["share_percent"], "100/21%")

    def test_cli_exit_codes_and_json_output(self):
        cases = [
            (
                "pass",
                make_summary([("A", 250), ("B", 251), ("C", 1000), ("D", 3499)]),
                0,
                "PASS",
            ),
            (
                "fail",
                make_summary([("A", 250), ("B", 249), ("C", 0), ("D", 4501)]),
                1,
                "FAIL",
            ),
            (
                "inconclusive_missing_c",
                make_summary([("A", 250), ("B", 249), ("D", 4501)]),
                2,
                "INCONCLUSIVE",
            ),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            for name, payload, expected_code, expected_status in cases:
                with self.subTest(case=name):
                    path = Path(tmpdir) / f"{name}.json"
                    path.write_text(json.dumps(payload), encoding="utf-8")

                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        code = main([str(path)])
                    self.assertEqual(code, expected_code)
                    parsed = json.loads(buf.getvalue())
                    self.assertEqual(parsed["status"], expected_status)
                    self.assertEqual(parsed["exit_code"], expected_code)

            dup_path = Path(tmpdir) / "dup_keys.json"
            dup_path.write_text(
                '{"total_runs": 5000, "total_runs": 5000, "expected_routes": ["A"], "routes": [{"route_id": "A", "uses": 250}]}',
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main([str(dup_path)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(buf.getvalue())["status"], "INCONCLUSIVE")

            missing_path = Path(tmpdir) / "does_not_exist.json"
            proc = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).with_name("m4_route_share.py")), str(missing_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["status"], "INCONCLUSIVE")


if __name__ == "__main__":
    unittest.main()
