"""Regression tests for Issue #1550: 32-64 char structured IDs and B12 generation_compared."""
import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.privacy import pii_scan
from tools.telemetry import export_session_log as exporter
from tools.telemetry import validate_session_log as validator

SCHEMA = validator.load_schema(validator.DEFAULT_SCHEMA)
LABELS = {"fixture-network-pig", "fixture-steam-pig"}


def make_id(length, lower=False):
    """Build a deterministic alphanumeric+hyphen ID with both letters and digits."""
    prefix = "s0-" if lower else "id0-"
    base = prefix + ("a1b2c3d4" * 10)
    return base[:length]


def make_network_events(session_id, attempt_id):
    return [
        {
            "event": "connect_attempt",
            "testSessionId": session_id,
            "testerSlot": "tester-01",
            "gameVersion": "1.2.3",
            "tUtc": "2026-12-12T10:00:00.000Z",
            "joinMode": "direct",
            "joinMethod": "code",
            "attemptId": attempt_id,
            "tPressUtc": "2026-12-12T10:00:00.000Z",
        },
        {
            "event": "connect_result",
            "testSessionId": session_id,
            "testerSlot": "tester-01",
            "gameVersion": "1.2.3",
            "tUtc": "2026-12-12T10:00:01.000Z",
            "joinMode": "direct",
            "joinMethod": "code",
            "attemptId": attempt_id,
            "outcome": "ok",
            "reason": "connected",
            "connectMs": 1000,
        },
    ]


def make_generation_compared(**overrides):
    event = {
        "event": "generation_compared",
        "testSessionId": "qa-01",
        "testerSlot": "host",
        "gameVersion": "1.2.3",
        "tUtc": "2026-12-12T10:05:00.000Z",
        "seed": 42,
        "breed": "tamworth",
        "generation": 2,
        "unlock": "burrow_v1",
        "trait_source": "inherited",
        "ability": "dig_fast",
        "weight_before": 45.5,
        "weight_after": 44.0,
        "stamina_before": 100.0,
        "stamina_after": 92.5,
        "countermeasure": "welded_gap",
        "route": "service_corridor",
        "time": 114.25,
        "noise": 20.0,
    }
    event.update(overrides)
    return event


class BoundaryIdLengthTests(unittest.TestCase):
    def test_session_and_attempt_ids_round_trip_at_31_32_64(self):
        for length in (31, 32, 64):
            with self.subTest(length=length):
                sid = make_id(length, lower=True)
                aid = make_id(length, lower=False)
                events = make_network_events(sid, aid)
                lines = [json.dumps(e, separators=(",", ":")) for e in events]
                parsed, errors = validator.validate_lines(lines, SCHEMA)
                self.assertEqual(errors, [])
                self.assertEqual(len(parsed), 2)
                counts = exporter.verify_export(lines, SCHEMA, LABELS, "fixture-export.jsonl")
                self.assertEqual(counts["token"], 0)
                self.assertEqual(counts["network_name"], 0)

    def test_identifier_fields_round_trip_at_31_32_64(self):
        for length in (31, 32, 64):
            with self.subTest(length=length):
                ident = make_id(length, lower=False)
                event = make_generation_compared(
                    testSessionId=make_id(length, lower=True),
                    breed=ident,
                    unlock=ident,
                    trait_source=ident,
                    ability=ident,
                    countermeasure=ident,
                    route=ident,
                )
                line = json.dumps(event, separators=(",", ":"))
                _, errors = validator.validate_lines([line], SCHEMA)
                self.assertEqual(errors, [])
                counts = exporter.verify_export([line], SCHEMA, LABELS, "fixture-export.jsonl")
                self.assertEqual(counts["token"], 0)

    def test_countermeasure_and_fork_identifier_fields_at_32_and_64(self):
        for length in (32, 64):
            with self.subTest(length=length):
                ident = make_id(length, lower=False)
                cm = {
                    "event": "countermeasure_applied",
                    "testSessionId": make_id(length, lower=True),
                    "testerSlot": "host",
                    "gameVersion": "1.2.3",
                    "tUtc": "2026-12-12T10:00:00.000Z",
                    "runSeed": 7,
                    "contentVersion": ident,
                    "stageId": ident,
                    "slots": [{"slotId": ident, "variationId": ident}],
                    "conditions": [{"id": ident, "params": {"slotId": ident}}],
                }
                line = json.dumps(cm, separators=(",", ":"))
                _, errors = validator.validate_lines([line], SCHEMA)
                self.assertEqual(errors, [])
                counts = exporter.verify_export([line], SCHEMA, LABELS, "fixture-export.jsonl")
                self.assertEqual(counts["token"], 0)

    def test_free_text_long_token_still_caught_by_pii_scan(self):
        token = make_id(32, lower=False)
        for key in ("note", "message", "customField"):
            with self.subTest(key=key):
                rep = pii_scan.scan_lines([json.dumps({key: token})], LABELS)
                self.assertFalse(rep["clean"])
                self.assertEqual(rep["counts"]["token"], 1)

    def test_secret_prefixes_inside_id_fields_still_caught(self):
        secret = "ghp_0123456789abcdef0123456789"
        for key in ("attemptId", "breed", "route"):
            with self.subTest(key=key):
                rep = pii_scan.scan_lines([json.dumps({key: secret})], LABELS)
                self.assertFalse(rep["clean"])
                self.assertEqual(rep["counts"]["token"], 1)

    def test_known_label_inside_id_fields_still_caught(self):
        rep = pii_scan.scan_lines(
            [json.dumps({"attemptId": "fixture-network-pig-12345678901234"})],
            LABELS,
        )
        self.assertFalse(rep["clean"])
        self.assertEqual(rep["counts"]["network_name"], 1)

    def test_overlong_and_wrong_case_ids_not_exempted(self):
        overlong = make_id(65, lower=True)
        _, errors = validator.validate_lines(
            [json.dumps(make_network_events(overlong, "a-1")[0])],
            SCHEMA,
        )
        self.assertTrue(errors)
        rep = pii_scan.scan_lines([json.dumps({"testSessionId": overlong})], LABELS)
        self.assertEqual(rep["counts"]["token"], 1)

        upper_sid = "S0-" + ("A1B2C3D4" * 4)[:29]
        rep = pii_scan.scan_lines([json.dumps({"testSessionId": upper_sid})], LABELS)
        self.assertEqual(rep["counts"]["token"], 1)


class GenerationComparedTests(unittest.TestCase):
    REQUIRED_B12_FIELDS = (
        "seed",
        "breed",
        "generation",
        "unlock",
        "trait_source",
        "ability",
        "weight_before",
        "weight_after",
        "stamina_before",
        "stamina_after",
        "countermeasure",
        "route",
        "time",
        "noise",
    )

    def test_full_b12_record_round_trips_validator_and_export(self):
        event = make_generation_compared()
        line = json.dumps(event, separators=(",", ":"))
        parsed, errors = validator.validate_lines([line], SCHEMA)
        self.assertEqual(errors, [])
        self.assertEqual(parsed, [event])
        counts = exporter.verify_export([line], SCHEMA, LABELS, "fixture-export.jsonl")
        self.assertEqual(sum(counts.values()), 0)

    def test_missing_each_required_b12_field_fails(self):
        for field in self.REQUIRED_B12_FIELDS:
            with self.subTest(field=field):
                event = make_generation_compared()
                del event[field]
                _, errors = validator.validate_lines([json.dumps(event)], SCHEMA)
                self.assertTrue(any(e["code"] == "missing_field" and e["pointer"] == f"/{field}" for e in errors))

    def test_extra_field_and_invalid_values_fail(self):
        _, errors = validator.validate_lines([json.dumps(make_generation_compared(extra=1))], SCHEMA)
        self.assertTrue(any(e["code"] == "unknown_field" for e in errors))

        for bad in (
            {"seed": -1},
            {"generation": 0},
            {"weight_before": -0.1},
            {"weight_after": -0.1},
            {"stamina_before": -1},
            {"stamina_after": -1},
            {"time": -0.5},
            {"noise": -1},
            {"breed": "bad breed!"},
        ):
            with self.subTest(bad=bad):
                _, errors = validator.validate_lines([json.dumps(make_generation_compared(**bad))], SCHEMA)
                self.assertTrue(errors)

    def test_csharp_journal_emits_generation_compared_with_matching_keys(self):
        cs_path = ROOT / "game" / "Assets" / "Telemetry" / "SessionJournal.Gameplay.cs"
        source = cs_path.read_text(encoding="utf-8")
        self.assertIn("RecordGenerationCompared(", source)
        self.assertIn('Write("generation_compared", timestamp,', source)
        block = source.split('Write("generation_compared", timestamp,', 1)[1].split(");", 1)[0]
        emitted_keys = set(re.findall(r'\\"([a-zA-Z0-9_]+)\\":', block))
        self.assertEqual(emitted_keys, set(self.REQUIRED_B12_FIELDS))


if __name__ == "__main__":
    unittest.main()
