import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import parallel_test_runner as ptr  # noqa: E402


class TestParallelRunner(unittest.TestCase):
    def test_runs_in_parallel_without_fail_fast(self) -> None:
        suites = [
            {
                "name": "suite_a_pass",
                "command": [sys.executable, "-c", "import time; time.sleep(0.25); print('A ok')"],
            },
            {
                "name": "suite_b_fail",
                "command": [sys.executable, "-c", "import sys; print('B minor error'); sys.exit(1)"],
            },
            {
                "name": "suite_c_pass",
                "command": [sys.executable, "-c", "import time; time.sleep(0.25); print('C ok')"],
            },
        ]
        report = ptr.run_suites_parallel(suites, workers=3, timeout_sec=10)
        self.assertTrue(report["parallel"])
        self.assertTrue(report["fail_fast_disabled"])
        self.assertEqual(report["suites_total"], 3)
        # suite_b_fail must NOT cancel suite_a_pass or suite_c_pass
        self.assertEqual(report["suites_passed"], 2)
        self.assertEqual(report["suites_failed"], 1)
        self.assertEqual(report["failed_suites"], ["suite_b_fail"])


if __name__ == "__main__":
    unittest.main()
