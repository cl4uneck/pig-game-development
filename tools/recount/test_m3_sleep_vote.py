"""Synthetic B13 scenarios and CLI validation."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount.m3_sleep_vote import recount


def report(players, votes, sleep_s=None, *, end_s=600, npc=False):
    participants = {actor: "player" for actor in "abcd"[:players]}
    if npc:
        participants["npc"] = "npc"
    return {
        "participants": participants,
        "end_s": end_s,
        "events": [
            {"time_s": time_s, "actor": actor, "vote": vote}
            for time_s, actor, vote in votes
        ],
        "observed_sleep": None if sleep_s is None else {
            "time_s": sleep_s,
            "fatigue": {
                actor: {"before": before, "after": after}
                for actor, (before, after) in zip(
                    participants, [(87.25, 27.25), (35, 0), (60, 0), (100, 40), (0, 0)]
                )
            },
        },
    }


class SleepVoteTests(unittest.TestCase):
    def assert_pass(self, data, sleep_s=None):
        expected = None if sleep_s is None else str(sleep_s)
        self.assertEqual(recount(data), {
            "status": "PASS", "expected_sleep_s": expected, "reasons": [],
        })

    def assert_fail(self, data, reason):
        result = recount(data)
        self.assertEqual(result["status"], "FAIL", result)
        self.assertIn(reason, "\n".join(result["reasons"]))

    def test_solo_boundaries_and_refusal(self):
        self.assert_pass(report(1, [(509, "a", "yes")]))
        for opened in (510, 511):
            with self.subTest(opened=opened):
                self.assert_pass(report(1, [(opened, "a", "yes")], opened), opened)
        self.assert_pass(report(1, [(510, "a", "no")], end_s=10_000))

    def test_two_player_boundaries(self):
        pre_cleaning = [(509, "a", "yes"), (509, "b", "yes")]
        both_yes = [(510, "a", "yes"), (510, "b", "yes")]
        self.assert_pass(report(2, pre_cleaning))
        self.assert_pass(report(2, both_yes, 513), 513)
        self.assert_pass(report(2, [(511, "a", "yes")], 544), 544)
        self.assert_pass(report(2, [(510, "a", "yes")], 543, end_s=543), 543)
        self.assert_pass(report(2, [(510, "a", "yes")], end_s=542.999))
        self.assert_pass(report(2, [(510, "a", "yes"), (511, "b", "no")]))
        self.assert_pass(report(2, [(510, "b", "no"), (511, "a", "yes")]))

    def test_four_votes(self):
        for votes, sleep_s in (("yynn", None), ("yyyn", 520), ("yyyy", 513)):
            with self.subTest(votes=votes):
                self.assert_pass(report(4, [
                    (510, actor, "yes" if vote == "y" else "no")
                    for actor, vote in zip("abcd", votes)
                ], sleep_s), sleep_s)
        self.assert_pass(report(4, [(510, "a", "yes"), (510, "b", "yes")], 543), 543)

    def test_npc_is_ignored_in_vote_and_recovers_with_participants(self):
        self.assert_pass(report(2, [(510, "npc", "yes")], npc=True))
        self.assert_pass(report(1, [(510, "npc", "yes")], npc=True))
        self.assert_pass(report(4, [(510, "a", "yes"), (510, "b", "yes"),
                                    (510, "c", "yes"), (510, "d", "no"),
                                    (510, "npc", "no")], 520, npc=True), 520)

    def test_expired_silence_no_and_countdown_restart(self):
        votes = [(510, "a", "yes"), (542, "b", "no")]
        self.assert_pass(report(2, votes))
        self.assert_pass(report(2, votes + [(544, "b", "yes")], 547), 547)
        self.assert_pass(report(2, votes + [(544, "b", "withdraw")], 547), 547)
        self.assert_pass(report(2, [(510, "a", "yes"), (543, "b", "no")], 543), 543)

    def test_withdrawal_cancels_both_countdown_modes(self):
        self.assert_pass(report(2, [(510, "a", "yes"), (541, "a", "withdraw")]))
        self.assert_pass(report(2, [(510, "a", "yes"), (510, "b", "yes"),
                                    (512, "b", "withdraw")], 543), 543)
        votes = [(510, "a", "yes"), (510, "b", "yes"), (510, "c", "yes"),
                 (510, "d", "no"), (519, "c", "withdraw")]
        self.assert_pass(report(4, votes, end_s=549))
        # At 540 s the withdrawn ballot is excluded. Two of three votes start a new timer.
        self.assert_pass(report(4, votes, 550), 550)
        self.assert_pass(report(4, votes + [(519, "c", "yes")], 529), 529)

    def test_countdown_mode_change_and_unchanged_majority(self):
        votes = [(510, "a", "yes"), (510, "b", "yes"), (510, "c", "yes")]
        self.assert_pass(report(4, votes + [(516, "d", "yes")], 519), 519)
        self.assert_pass(report(4, votes + [(516, "d", "no")], 520), 520)
        all_yes = votes + [(510, "d", "yes")]
        self.assert_pass(report(4, all_yes + [(512, "d", "no")], 522), 522)

    def test_missing_and_incorrect_observations(self):
        self.assert_fail(report(1, [(509, "a", "yes")], 509), "unexpected sleep")
        self.assert_fail(report(2, [(510, "a", "yes")], 542), "expected sleep at 543")
        self.assert_fail(report(2, [(510, "a", "yes")], 544), "expected sleep at 543")
        self.assert_fail(report(2, [(510, "a", "yes")]), "missing sleep")
        data = report(2, [(510, "a", "yes")], 543)
        del data["observed_sleep"]["fatigue"]["b"]
        self.assert_fail(data, "missing participants: b")
        data["observed_sleep"]["fatigue"]["b"] = {"before": 35, "after": 1}
        self.assert_fail(data, "b: expected fatigue after sleep 0")
        data["observed_sleep"]["fatigue"]["a"]["after"] = 87.25
        self.assert_fail(data, "a: expected fatigue after sleep 109/4")

    def test_bad_structure(self):
        for data in (
            {}, [], report(0, [(510, "a", "yes")]), report(3, [(510, "a", "yes")]),
            report(1, []), report(2, [(510, "c", "yes")]), report(1, [(510, "a", "maybe")]),
            report(1, [(511, "a", "no"), (510, "a", "yes")]), report(1, [(601, "a", "no")]),
            report(1, [(510, "a", "yes")], 601),
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                recount(data)

    def test_bad_numeric_fields(self):
        for value in (True, "510", None, float("nan"), float("inf"), -float("inf"), -1):
            for field in ("end_s", "event_time", "observed_time", "before", "after"):
                data = report(1, [(510, "a", "yes")], 510)
                observed = data["observed_sleep"]
                if field == "end_s":
                    data["end_s"] = value
                elif field == "event_time":
                    data["events"][0]["time_s"] = value
                elif field == "observed_time":
                    observed["time_s"] = value
                else:
                    observed["fatigue"]["a"][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    recount(data)

    def test_cli_exit_codes_and_precise_time_boundary(self):
        script = Path(__file__).with_name("m3_sleep_vote.py")
        good = json.dumps(report(1, [(510, "a", "yes")], 510))
        for content, code, status, reason in (
            (good, 0, "PASS", None),
            (good.replace('"time_s": 510', '"time_s": 509.99999999999999', 1),
             1, "FAIL", "unexpected sleep"),
            ('{"participants":{"a":"player","a":"npc"}}', 2, "ERROR", "duplicate JSON key"),
            ("", 2, "ERROR", "Expecting value"),
            ("{", 2, "ERROR", "Expecting property"),
            (good.replace("600", "NaN"), 2, "ERROR", "invalid number"),
            (good.replace("600", "Infinity"), 2, "ERROR", "invalid number"),
            (good.replace("600", "1e999"), 2, "ERROR", "end_s"),
        ):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.json"
                path.write_text(content, encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, "-B", str(script), str(path)], capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                output = json.loads(result.stdout)
                self.assertEqual(output["status"], status)
                if reason is not None:
                    self.assertIn(reason, "\n".join(output["reasons"]))


if __name__ == "__main__":
    unittest.main()
