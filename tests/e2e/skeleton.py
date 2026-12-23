"""Negative controls for the C6 pair check. Run with python3.12 tests/e2e/skeleton.py."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

check_pair = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools/e2e/skeleton"))["check_pair"]


class SkeletonPair(unittest.TestCase):
    def setUp(self):
        self.host = {
            "network": {"lobby_key": "a" * 64, "bound_port": 7890},
            "run": {"mode": "game", "pig_count": 2, "contentVersion": "b" * 64,
                    "gameVersion": "1", "seeds": [63], "runs": [{
                        "route": ["C6", "host", "42"], "outcome": "completed", "errors": [],
                        "ticks": 15, "state_hashes": [{"tick": 15, "hash": "0123456789abcdef"}]}]},
        }
        self.client = deepcopy(self.host)
        self.run = self.client["run"]["runs"][0]
        self.run["route"][1] = "client"

    def test_pair(self):
        check_pair(self.host, self.client)

    def test_duplicate_host(self):
        with self.assertRaises(ValueError):
            check_pair(self.host, self.host)

    def test_different_session(self):
        self.client["network"]["lobby_key"] = "c" * 64
        with self.assertRaises(ValueError):
            check_pair(self.host, self.client)

    def test_different_world_tick(self):
        self.run["route"][2] = "43"
        with self.assertRaises(ValueError):
            check_pair(self.host, self.client)

    def test_different_state(self):
        self.run["state_hashes"][0]["hash"] = "f" * 16
        with self.assertRaises(ValueError):
            check_pair(self.host, self.client)

    def test_empty_checkpoints(self):
        for report in (self.host, self.client):
            report["run"]["runs"][0]["state_hashes"] = []
        with self.assertRaises(ValueError):
            check_pair(self.host, self.client)


if __name__ == "__main__":
    unittest.main()
