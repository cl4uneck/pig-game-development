"""Tests for the exact integer Git LFS forecast calculator."""

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from tools.recount import lfs_forecast


LIMIT = 6 * 1024**3


class ForecastTests(unittest.TestCase):
    def test_exact_boundary_and_neighbors(self):
        cases = ((LIMIT - 1, "PASS", 1, 0),
                 (LIMIT, "PASS", 0, 0),
                 (LIMIT + 1, "FAIL", -1, 1))
        for forecast, status, headroom, code in cases:
            with self.subTest(forecast=forecast):
                result = lfs_forecast.calculate_forecast(
                    {"current_bytes": forecast, "groups": []})
                self.assertEqual((result["status"], result["forecast_bytes"],
                                  result["headroom_bytes"]),
                                 (status, forecast, headroom))
                with patch("sys.stdin", io.StringIO(json.dumps(
                        {"current_bytes": forecast, "groups": []}))), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(lfs_forecast.main(["--json"]), code)

    def test_groups_and_size_aliases(self):
        result = lfs_forecast.calculate_forecast({
            "current_bytes": 2,
            "groups": [
                {"name": "sprites", "count": 3, "bytes_per_object": 5},
                {"category": "audio", "count": 2, "size_bytes": 7},
            ],
        })
        self.assertEqual(result["added_bytes"], 29)
        self.assertEqual([g["name"] for g in result["groups"]], ["sprites", "audio"])

    def test_invalid_inputs(self):
        invalid = [
            {"current_bytes": 0, "groups": [{"name": "x", "count": -1, "size_bytes": 2}]},
            {"current_bytes": 0, "groups": [{"name": "x", "count": 1, "size_bytes": -2}]},
            {"groups": []},
            {"current_bytes": 0, "groups": [{"name": "x", "size_bytes": 1}]},
            {"current_bytes": 0, "groups": [{"count": 1, "size_bytes": 1}]},
            {"current_bytes": True, "groups": []},
            {"current_bytes": 1.5, "groups": []},
            {"current_bytes": 0, "groups": [{"name": "x", "count": 1.0, "size_bytes": 2}]},
            {"current_bytes": 0, "groups": "not a list"},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                lfs_forecast.calculate_forecast(data)

    def test_cli_invalid_json_returns_two(self):
        stderr = io.StringIO()
        with patch("sys.stdin", io.StringIO("{")), contextlib.redirect_stderr(stderr):
            code = lfs_forecast.main(["--json"])
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", stderr.getvalue())

    def test_cli_serializes_structured_result(self):
        stdout = io.StringIO()
        payload = json.dumps({"current_bytes": LIMIT, "groups": []})
        with patch("sys.stdin", io.StringIO(payload)), contextlib.redirect_stdout(stdout):
            code = lfs_forecast.main(["--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())["headroom_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
