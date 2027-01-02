"""Тесты валидатора карточки свидетельств межрегиональных SDR-сессий M5.

Протокол: pig-game-base/testing/m5-sdr-session-evidence.md, задача #1214
(M5-TOOLS-SDR-EVIDENCE-CHECK). Тесты написаны по протоколу до реализации
(Red-then-Green).
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import verify_m5_sdr_evidence as vse  # noqa: E402

TOOL = REPO / "tools" / "verify_m5_sdr_evidence.py"


def base_card():
    """Валидная синтетическая карточка по разделу 5 протокола."""
    return {
        "schemaVersion": 1,
        "synthetic": True,
        "documentStatus": "NOT_RUN",
        "planVersion": "example-only",
        "operator": "operator-A",
        "participants": [
            {"slot": "H", "role": "host", "region": "Europe", "os": "macOS/example"},
            {"slot": "G1", "role": "guest", "region": "North America", "os": "Windows/example"},
        ],
        "observations": [
            {
                "testSessionId": "example-sdr-01",
                "attemptId": "G1-a1",
                "join": {
                    "pressedUtc": "2026-12-13T10:00:00.000Z",
                    "resultUtc": "2026-12-13T10:00:04.000Z",
                    "outcome": "ok",
                    "reason": None,
                },
                "playStartedUtc": "2026-12-13T10:00:05.000Z",
                "endedUtc": "2026-12-13T10:12:05.000Z",
                "durationSeconds": 720,
                "endReason": "planned-host-exit",
                "edge": {
                    "slots": ["H", "G1"],
                    "selectedTransport": "sdr",
                    "relayPop": "SYN",
                    "evidence": ["artifact:route-H", "artifact:route-G1"],
                },
                "verdict": "CONFIRMED_SDR",
                "discrepancies": [],
            }
        ],
    }


def violations(card):
    return vse.verify_card(card)


class ValidCardTests(unittest.TestCase):
    def test_base_card_has_no_violations(self):
        self.assertEqual(violations(base_card()), [])

    def test_failed_join_keeps_null_play_fields(self):
        card = base_card()
        obs = card["observations"][0]
        obs.update(
            testSessionId="example-failed-03",
            playStartedUtc=None,
            endedUtc=None,
            durationSeconds=None,
            endReason="not-entered",
            verdict="FAILED_JOIN",
        )
        obs["join"] = {
            "pressedUtc": "2026-12-13T12:00:00.000Z",
            "resultUtc": "2026-12-13T12:00:08.000Z",
            "outcome": "fail",
            "reason": "synthetic-access-denied",
        }
        self.assertEqual(violations(card), [])

    def test_unconfirmed_without_sdr_is_not_rejected(self):
        card = base_card()
        obs = card["observations"][0]
        obs["testSessionId"] = "example-unknown-02"
        obs["edge"]["selectedTransport"] = "unknown"
        obs["edge"]["relayPop"] = None
        obs["edge"]["evidence"] = []
        obs["verdict"] = "UNCONFIRMED"
        self.assertEqual(violations(card), [])


class SchemaAndIdentityTests(unittest.TestCase):
    def test_missing_card_is_rejected(self):
        self.assertTrue(violations([]))
        self.assertTrue(violations("nope"))
        self.assertTrue(violations(None))

    def test_missing_or_wrong_schema_version(self):
        card = base_card()
        del card["schemaVersion"]
        self.assertTrue(any("schemaVersion" in e for e in violations(card)))
        card = base_card()
        card["schemaVersion"] = 99
        self.assertTrue(any("schemaVersion" in e for e in violations(card)))
        card = base_card()
        card["schemaVersion"] = "1"
        self.assertTrue(any("schemaVersion" in e for e in violations(card)))

    def test_missing_test_session_id(self):
        card = base_card()
        del card["observations"][0]["testSessionId"]
        self.assertTrue(any("testSessionId" in e for e in violations(card)))

    def test_empty_or_non_string_test_session_id(self):
        for bad in ("", 42, None):
            card = base_card()
            card["observations"][0]["testSessionId"] = bad
            self.assertTrue(any("testSessionId" in e for e in violations(card)))

    def test_duplicate_test_session_ids(self):
        card = base_card()
        second = copy.deepcopy(card["observations"][0])
        second["attemptId"] = "G1-a2"
        card["observations"].append(second)
        self.assertTrue(any("testSessionId" in e for e in violations(card)))

    def test_missing_participants_and_observations(self):
        card = base_card()
        card["participants"] = []
        self.assertTrue(any("participants" in e for e in violations(card)))
        card = base_card()
        card["observations"] = []
        self.assertTrue(any("observations" in e for e in violations(card)))

    def test_participant_fields(self):
        card = base_card()
        del card["participants"][0]["slot"]
        self.assertTrue(any("participants[0]" in e for e in violations(card)))
        card = base_card()
        card["participants"][1]["role"] = "spectator"
        self.assertTrue(any("participants[1]" in e for e in violations(card)))

    def test_host_must_be_present(self):
        card = base_card()
        card["participants"] = [
            {"slot": "G1", "role": "guest", "region": "Europe", "os": "macOS/example"},
            {"slot": "G2", "role": "guest", "region": "Asia", "os": "Windows/example"},
        ]
        self.assertTrue(any("host" in e.lower() for e in violations(card)))

    def test_synthetic_must_be_boolean(self):
        for bad in ("yes", 1, None):
            card = base_card()
            card["synthetic"] = bad
            self.assertTrue(any("synthetic" in e for e in violations(card)))


class RegionTests(unittest.TestCase):
    def test_same_region_host_and_guest_rejected(self):
        card = base_card()
        card["participants"][1]["region"] = "Europe"
        found = violations(card)
        self.assertTrue(any("region" in e for e in found))

    def test_missing_region_rejected(self):
        card = base_card()
        del card["participants"][1]["region"]
        self.assertTrue(any("region" in e for e in violations(card)))
        card = base_card()
        card["participants"][1]["region"] = ""
        self.assertTrue(any("region" in e for e in violations(card)))

    def test_unknown_edge_slot_rejected(self):
        card = base_card()
        card["observations"][0]["edge"]["slots"] = ["H", "G9"]
        self.assertTrue(any("slot" in e for e in violations(card)))

    def test_edge_without_host_slot_rejected(self):
        card = base_card()
        card["participants"].append(
            {"slot": "G2", "role": "guest", "region": "Asia", "os": "Linux/example"}
        )
        card["observations"][0]["edge"]["slots"] = ["G1", "G2"]
        self.assertTrue(any("host" in e.lower() for e in violations(card)))


class TransportTests(unittest.TestCase):
    def test_confirmed_sdr_with_direct_rejected(self):
        card = base_card()
        card["observations"][0]["edge"]["selectedTransport"] = "direct"
        found = violations(card)
        self.assertTrue(any("selectedTransport" in e for e in found))

    def test_confirmed_sdr_with_unknown_rejected(self):
        card = base_card()
        card["observations"][0]["edge"]["selectedTransport"] = "unknown"
        found = violations(card)
        self.assertTrue(any("selectedTransport" in e for e in found))

    def test_confirmed_sdr_requires_evidence(self):
        card = base_card()
        card["observations"][0]["edge"]["evidence"] = []
        self.assertTrue(any("evidence" in e for e in violations(card)))

    def test_confirmed_sdr_requires_relay_pop(self):
        card = base_card()
        card["observations"][0]["edge"]["relayPop"] = None
        self.assertTrue(any("relayPop" in e for e in violations(card)))

    def test_unknown_transport_value_rejected(self):
        card = base_card()
        card["observations"][0]["edge"]["selectedTransport"] = "lan"
        found = violations(card)
        self.assertTrue(any("selectedTransport" in e for e in found))

    def test_unknown_verdict_value_rejected(self):
        card = base_card()
        card["observations"][0]["verdict"] = "MAGIC"
        self.assertTrue(any("verdict" in e for e in violations(card)))

    def test_join_outcome_is_restricted(self):
        card = base_card()
        card["observations"][0]["join"]["outcome"] = "maybe"
        self.assertTrue(any("outcome" in e for e in violations(card)))


class UtcTests(unittest.TestCase):
    def test_timestamp_without_milliseconds_rejected(self):
        for field in ("playStartedUtc", "endedUtc"):
            card = base_card()
            card["observations"][0][field] = "2026-12-13T10:00:05Z"
            found = violations(card)
            self.assertTrue(any(field in e for e in found), field)

    def test_join_timestamps_without_milliseconds_rejected(self):
        card = base_card()
        card["observations"][0]["join"]["pressedUtc"] = "2026-12-13T10:00:00Z"
        self.assertTrue(any("pressedUtc" in e for e in violations(card)))

    def test_impossible_calendar_values_rejected(self):
        card = base_card()
        card["observations"][0]["playStartedUtc"] = "2026-13-40T10:00:05.000Z"
        self.assertTrue(any("playStartedUtc" in e for e in violations(card)))

    def test_missing_join_timestamps_rejected(self):
        card = base_card()
        card["observations"][0]["join"]["pressedUtc"] = None
        self.assertTrue(any("pressedUtc" in e for e in violations(card)))

    def test_play_interval_must_be_ordered(self):
        card = base_card()
        card["observations"][0]["playStartedUtc"] = "2026-12-13T10:12:05.000Z"
        card["observations"][0]["endedUtc"] = "2026-12-13T10:00:05.000Z"
        self.assertTrue(any("endedUtc" in e or "playStartedUtc" in e for e in violations(card)))

    def test_join_must_precede_play_start(self):
        card = base_card()
        card["observations"][0]["join"]["resultUtc"] = "2026-12-13T10:00:06.000Z"
        self.assertTrue(any("playStartedUtc" in e for e in violations(card)))

    def test_disconnect_timestamps_validated(self):
        card = base_card()
        card["observations"][0]["disconnects"] = [
            {"slot": "H", "tUtc": "2026-12-13T10:12:05Z", "reason": "planned-host-exit"}
        ]
        self.assertTrue(any("tUtc" in e for e in violations(card)))


class PrivacyTests(unittest.TestCase):
    def leaks(self, card):
        return [e for e in violations(card) if "privacy" in e.lower() or "secret" in e.lower()]

    def test_ipv4_rejected(self):
        card = base_card()
        card["observations"][0]["discrepancies"] = [
            {"id": "D1", "expected": "x", "observed": "connect from 192.168.1.15", "nextStep": "y"}
        ]
        found = self.leaks(card)
        self.assertTrue(found)

    def test_steamid64_rejected(self):
        card = base_card()
        card["operator"] = "76561198000000001"
        found = self.leaks(card)
        self.assertTrue(found)

    def test_token_field_rejected(self):
        for key in ("token", "accessToken", "joinCode", "activationKey", "password", "apiKey"):
            card = base_card()
            card[key] = "synthetic-value"
            found = self.leaks(card)
            self.assertTrue(found, key)

    def test_activation_key_pattern_rejected(self):
        card = base_card()
        card["notes"] = "key ABCDE-FGHJK-LMNPQ distributed"
        found = self.leaks(card)
        self.assertTrue(found)

    def test_url_with_credentials_rejected(self):
        card = base_card()
        card["notes"] = "https://example.test/lobby?token=deadbeef"
        found = self.leaks(card)
        self.assertTrue(found)

    def test_clean_card_has_no_false_positives(self):
        card = base_card()
        card["commonBuild"] = {
            "sha": "0123456789abcdef0123456789abcdef01234567",
            "buildId": "synthetic-build-5",
            "appId": 1234567,
            "playtestAppId": 1234568,
            "steamMode": "keys",
            "transport": "SteamNetworkingSockets/example",
        }
        self.assertEqual(self.leaks(card), [])


class CliTests(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(TOOL), *args],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
            encoding="utf-8", errors="replace",
        )

    def test_valid_card_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(base_card()), encoding="utf-8")
            proc = self.run_tool(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK", proc.stdout)

    def test_invalid_card_exits_one_with_reason(self):
        card = base_card()
        card["participants"][1]["region"] = "Europe"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(card), encoding="utf-8")
            proc = self.run_tool(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("region", proc.stdout)

    def test_invalid_json_exits_two(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text("{not json", encoding="utf-8")
            proc = self.run_tool(str(path))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_missing_file_exits_two(self):
        proc = self.run_tool("/nonexistent/card-1214.json")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_no_arguments_exits_two(self):
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_quiet_suppresses_listing(self):
        card = base_card()
        card["participants"][1]["region"] = "Europe"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(card), encoding="utf-8")
            loud = self.run_tool(str(path))
            quiet = self.run_tool(str(path), "--quiet")
        self.assertEqual(loud.returncode, quiet.returncode)
        self.assertGreater(len(loud.stdout.strip()), 0)
        self.assertEqual(quiet.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
