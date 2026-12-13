#!/usr/bin/env python3
"""Unit and CLI tests for tools/save/validate_save_memory.py (stdlib only)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import validate_save_memory as vsm  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATOR_PATH = Path(__file__).resolve().parent / "validate_save_memory.py"


def _make_save_envelope(
    kind: str = "HostMetaSave",
    payload: dict | None = None,
    *,
    schema_version: int | float = 1,
) -> dict:
    if payload is None:
        payload = {
            "farmId": "farm.alpha",
            "farmMemory": {
                "lastCompletedRunOrdinal": 2,
                "observations": [
                    {"escape_tag": "tag.passage.narrow_gap", "observedRunOrdinal": 1},
                    {"escape_tag": "tag.passage.narrow_gap", "observedRunOrdinal": 2},
                ],
                "countermeasures": [
                    {
                        "id": "countermeasure.welded_gap_v1",
                        "activeFromRunOrdinal": 3,
                        "expiresBeforeRunOrdinal": 4,
                    }
                ],
                "lastApplied": [],
            },
        }
    envelope: dict = {
        "format": "pig-save",
        "kind": kind,
        "schemaVersion": schema_version,
        "contentVersion": "0.4.0",
        "gameVersion": "0.4.0-dev",
        "createdUtc": "2026-12-12T10:00:00Z",
        "payload": payload,
    }
    envelope["checksum"] = vsm.compute_envelope_checksum(envelope)
    return envelope


def _make_countermeasure() -> dict:
    return {
        "schemaVersion": 1,
        "id": "countermeasure.welded_gap_v1",
        "trigger": {
            "escape_tag": "tag.passage.narrow_gap",
        },
        "target": {
            "stageId": "stage.killtest",
            "moduleId": "module.service_wall",
            "variationId": "open_gap",
            "passageEdgeIds": ["gap_in", "gap_out"],
        },
        "effect": {
            "replacementVariationId": "welded_gap",
        },
        "durationRuns": 1,
    }


class SaveEnvelopeValidationTests(unittest.TestCase):
    def test_sim_core_checksum_vector_and_exact_payload(self) -> None:
        # Independently generated with the Sim.Core FNV-1a algorithm in C#.
        env = _make_save_envelope(payload={"note": "\u0441\u0432\u0438\u043d\u044c\u044f"}, schema_version=0)
        payload_text = '{"note": "\u0441\u0432\u0438\u043d\u044c\u044f"}'
        env["checksum"] = "cf3a356824ff02ae"
        self.assertEqual(vsm.compute_envelope_checksum(env, payload_text), env["checksum"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "save.json"
            raw = json.dumps(env, ensure_ascii=False, separators=(",", ":"))
            raw = raw.replace('{"note":"\u0441\u0432\u0438\u043d\u044c\u044f"}', payload_text)
            path.write_text(raw, encoding="utf-8")
            self.assertEqual(vsm.validate_file(path, "save")[1], [])
            path.write_text(raw.replace(payload_text, '{"note":"\u0441\u0432\u0438\u043d\u044c\u044f"}'), encoding="utf-8")
            self.assertTrue(any("checksum: mismatch" in e for e in vsm.validate_file(path, "save")[1]))
        env["checksum"] = env["checksum"].upper()
        self.assertTrue(any("checksum" in e for e in vsm.validate_save_envelope(env)))

    def test_valid_host_meta_save_with_farm_memory(self) -> None:
        env = _make_save_envelope()
        self.assertEqual(vsm.validate_save_envelope(env), [])

    def test_valid_run_save_and_guest_journal(self) -> None:
        run_save = _make_save_envelope(
            kind="RunSave",
            payload={
                "runOrdinal": 3,
                "activeCountermeasures": [
                    {
                        "id": "countermeasure.welded_gap_v1",
                        "activeFromRunOrdinal": 3,
                        "expiresBeforeRunOrdinal": 4,
                    }
                ],
                "layoutDescriptor": {"seed": 42},
            },
        )
        guest = _make_save_envelope(
            kind="GuestJournal",
            payload={"farmId": "farm.alpha", "unlockedAbilities": ["dash"]},
        )
        self.assertEqual(vsm.validate_save_envelope(run_save), [])
        self.assertEqual(vsm.validate_save_envelope(guest), [])

    def test_integer_with_point_zero_accepted_and_bool_rejected(self) -> None:
        env_float_int = _make_save_envelope(
            schema_version=1.0,
            payload={
                "farmMemory": {
                    "lastCompletedRunOrdinal": 2.0,
                    "observations": [
                        {"escape_tag": "tag.passage.narrow_gap", "observedRunOrdinal": 1.0}
                    ],
                    "countermeasures": [],
                    "lastApplied": [],
                }
            },
        )
        self.assertEqual(vsm.validate_save_envelope(env_float_int), [])

        env_bool = _make_save_envelope()
        env_bool["schemaVersion"] = True
        errors = vsm.validate_save_envelope(env_bool)
        self.assertTrue(any("schemaVersion" in e for e in errors), errors)

        env_bool_ord = _make_save_envelope(
            payload={
                "farmMemory": {
                    "lastCompletedRunOrdinal": False,
                    "observations": [],
                    "countermeasures": [],
                    "lastApplied": [],
                }
            }
        )
        errors_ord = vsm.validate_save_envelope(env_bool_ord)
        self.assertTrue(any("lastCompletedRunOrdinal" in e for e in errors_ord), errors_ord)

    def test_rejects_empty_and_mismatched_checksum(self) -> None:
        env_empty = _make_save_envelope()
        env_empty["checksum"] = ""
        self.assertTrue(any("checksum" in e for e in vsm.validate_save_envelope(env_empty)))

        env_bad = _make_save_envelope()
        env_bad["checksum"] = "0" * 16
        self.assertTrue(any("checksum" in e for e in vsm.validate_save_envelope(env_bad)))

    def test_rejects_unknown_kind(self) -> None:
        env = _make_save_envelope()
        env["kind"] = "UnknownKind"
        errors = vsm.validate_save_envelope(env)
        self.assertTrue(any("kind" in e for e in errors), errors)

    def test_rejects_empty_or_inverted_countermeasure_interval(self) -> None:
        for start, end in ((3, 3), (4, 3)):
            env = _make_save_envelope(
                payload={
                    "farmMemory": {
                        "lastCompletedRunOrdinal": 2,
                        "observations": [],
                        "countermeasures": [
                            {
                                "id": "countermeasure.welded_gap_v1",
                                "activeFromRunOrdinal": start,
                                "expiresBeforeRunOrdinal": end,
                            }
                        ],
                        "lastApplied": [],
                    }
                }
            )
            errors = vsm.validate_save_envelope(env)
            self.assertTrue(
                any("activeFromRunOrdinal must be < expiresBeforeRunOrdinal" in e for e in errors),
                errors,
            )

    def test_rejects_more_than_one_active_countermeasure(self) -> None:
        env = _make_save_envelope(
            payload={
                "farmMemory": {
                    "lastCompletedRunOrdinal": 2,
                    "observations": [],
                    "countermeasures": [
                        {
                            "id": "countermeasure.welded_gap_v1",
                            "activeFromRunOrdinal": 3,
                            "expiresBeforeRunOrdinal": 4,
                        },
                        {
                            "id": "countermeasure.vent_grate_v1",
                            "activeFromRunOrdinal": 3,
                            "expiresBeforeRunOrdinal": 4,
                        },
                    ],
                    "lastApplied": [],
                }
            }
        )
        errors = vsm.validate_save_envelope(env)
        self.assertTrue(any("at most 1" in e for e in errors), errors)

    def test_rejects_bad_escape_tag_prefix_and_duplicate_observations(self) -> None:
        env = _make_save_envelope(
            payload={
                "farmMemory": {
                    "lastCompletedRunOrdinal": 2,
                    "observations": [
                        {"escape_tag": "narrow_gap", "observedRunOrdinal": 1},
                        {"escape_tag": "tag.passage.vent", "observedRunOrdinal": 2},
                        {"escape_tag": "tag.passage.vent", "observedRunOrdinal": 2},
                    ],
                    "countermeasures": [],
                    "lastApplied": [],
                }
            }
        )
        errors = vsm.validate_save_envelope(env)
        self.assertTrue(any("escape_tag" in e for e in errors), errors)
        self.assertTrue(any("duplicate observation" in e for e in errors), errors)


class CountermeasureValidationTests(unittest.TestCase):
    def test_valid_countermeasure(self) -> None:
        cm = _make_countermeasure()
        self.assertEqual(vsm.validate_countermeasure(cm), [])

    def test_countermeasure_point_zero_integers_valid_and_bool_rejected(self) -> None:
        cm = _make_countermeasure()
        cm["schemaVersion"] = 1.0
        cm["durationRuns"] = 1.0
        self.assertEqual(vsm.validate_countermeasure(cm), [])

        cm_bool = _make_countermeasure()
        cm_bool["durationRuns"] = True
        errors = vsm.validate_countermeasure(cm_bool)
        self.assertTrue(any("durationRuns" in e for e in errors), errors)

    def test_rejects_duration_runs_not_one(self) -> None:
        for bad_duration in (0, 2, 1.5):
            cm = _make_countermeasure()
            cm["durationRuns"] = bad_duration
            errors = vsm.validate_countermeasure(cm)
            self.assertTrue(any("durationRuns" in e for e in errors), errors)

    def test_rejects_invalid_escape_tag_prefix_and_same_variation(self) -> None:
        cm = _make_countermeasure()
        cm["trigger"]["escape_tag"] = "tag.other.narrow_gap"
        cm["effect"]["replacementVariationId"] = cm["target"]["variationId"]
        errors = vsm.validate_countermeasure(cm)
        self.assertTrue(any("trigger.escape_tag" in e for e in errors), errors)
        self.assertTrue(any("replacementVariationId" in e for e in errors), errors)


class StrictJsonAndCliTests(unittest.TestCase):
    def test_strict_json_rejects_duplicate_keys_and_nonfinite_constants(self) -> None:
        with self.assertRaises(ValueError):
            vsm.parse_strict_json('{"a": 1, "a": 2}')
        for bad_const in ("NaN", "Infinity", "-Infinity"):
            with self.assertRaises(ValueError):
                vsm.parse_strict_json(f'{{"x": {bad_const}}}')

    def test_schemas_are_valid_json_objects(self) -> None:
        for name in ("save-envelope.schema.json", "countermeasure.schema.json"):
            schema_path = REPO_ROOT / "content" / "schemas" / name
            data = vsm.parse_strict_json(schema_path.read_text(encoding="utf-8"))
            self.assertEqual(
                data.get("$schema"),
                "https://json-schema.org/draft/2020-12/schema",
            )

    def test_cli_exit_codes_and_deterministic_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            valid_save = tmp_dir / "host_meta.json"
            valid_cm = tmp_dir / "welded_gap.countermeasure.json"
            invalid_save = tmp_dir / "broken_save.json"

            valid_save.write_text(
                json.dumps(_make_save_envelope(), ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            valid_cm.write_text(
                json.dumps(_make_countermeasure(), indent=2),
                encoding="utf-8",
            )
            broken = _make_save_envelope()
            broken["checksum"] = ""
            invalid_save.write_text(json.dumps(broken, indent=2), encoding="utf-8")

            # Green CLI run -> exit 0, deterministic JSON
            ok_args = [
                sys.executable,
                "-B",
                "-S",
                str(VALIDATOR_PATH),
                "--json",
                str(valid_save),
                str(valid_cm),
            ]
            run1 = subprocess.run(ok_args, capture_output=True, text=True, check=False)
            run2 = subprocess.run(ok_args, capture_output=True, text=True, check=False)
            self.assertEqual(run1.returncode, 0, run1.stderr + run1.stdout)
            self.assertEqual(run1.stdout, run2.stdout)
            parsed = json.loads(run1.stdout)
            self.assertTrue(parsed["ok"])
            self.assertEqual([r["kind"] for r in parsed["results"]], ["save", "countermeasure"])

            # Red CLI run -> exit 1
            bad_run = subprocess.run(
                [sys.executable, "-B", "-S", str(VALIDATOR_PATH), "--json", str(invalid_save)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_run.returncode, 1, bad_run.stderr + bad_run.stdout)
            bad_parsed = json.loads(bad_run.stdout)
            self.assertFalse(bad_parsed["ok"])
            self.assertTrue(bad_parsed["results"][0]["errors"])

            # Missing file -> exit 2
            missing_run = subprocess.run(
                [sys.executable, "-B", "-S", str(VALIDATOR_PATH), str(tmp_dir / "missing.json")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(missing_run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
