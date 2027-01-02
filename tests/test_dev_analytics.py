"""Unit tests for tools/dev_analytics.py (ADR-018 and development-analytics-contract)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import dev_analytics


def valid_manifest(**overrides):
    data = {
        "schema_version": 1,
        "build_id": "2026-12-13-m2-001",
        "project_id": "180-days",
        "game_version": "0.2.12-dev",
        "release_id": None,
        "repo_commits": {
            "cl4uneck/pig-game-development": "a210dfa000000000000000000000000000000000",
            "cl4uneck/pig-game-base": "a9bc2a0000000000000000000000000000000000",
        },
        "content_version": "2026-12-13.1",
        "milestone_id": "M2",
        "created_at": "2026-12-13T18:42:00Z",
        "source": "ci",
        "linked_prs": [],
        "linked_tasks": [],
        "mechanic_ids": ["Р6", "Р11"],
        "notes": "пороги ЗР-17 ждут замеров M2",
    }
    data.update(overrides)
    return data


class ManifestValidationTests(unittest.TestCase):
    def test_valid_manifest_passes(self):
        res = dev_analytics.validate_manifest(valid_manifest())
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["errors"], [])

    def test_valid_manifest_with_release_and_sha_game_version(self):
        manifest = valid_manifest(
            release_id="v0.2.12",
            game_version="a210dfa000000000000000000000000000000000",
        )
        res = dev_analytics.validate_manifest(manifest)
        self.assertTrue(res["valid"], res["errors"])

    def test_missing_required_fields_fail(self):
        required = (
            "schema_version",
            "build_id",
            "project_id",
            "game_version",
            "repo_commits",
            "created_at",
            "source",
        )
        for field in required:
            with self.subTest(field=field):
                manifest = valid_manifest()
                del manifest[field]
                res = dev_analytics.validate_manifest(manifest)
                self.assertFalse(res["valid"])
                self.assertTrue(any(field in err for err in res["errors"]), res["errors"])

    def test_repo_commits_requires_both_repos_with_40_hex_sha(self):
        missing_base = valid_manifest(
            repo_commits={
                "cl4uneck/pig-game-development": "a210dfa000000000000000000000000000000000",
            }
        )
        res = dev_analytics.validate_manifest(missing_base)
        self.assertFalse(res["valid"])

        short_sha = valid_manifest(
            repo_commits={
                "cl4uneck/pig-game-development": "a210dfa",
                "cl4uneck/pig-game-base": "a9bc2a0000000000000000000000000000000000",
            }
        )
        res = dev_analytics.validate_manifest(short_sha)
        self.assertFalse(res["valid"])

        bad_hex = valid_manifest(
            repo_commits={
                "cl4uneck/pig-game-development": "z" * 40,
                "cl4uneck/pig-game-base": "a9bc2a0000000000000000000000000000000000",
            }
        )
        res = dev_analytics.validate_manifest(bad_hex)
        self.assertFalse(res["valid"])

    def test_schema_version_and_created_at_validation(self):
        for bad_ver in (True, False, "1", 0, -1, None):
            with self.subTest(schema_version=bad_ver):
                res = dev_analytics.validate_manifest(valid_manifest(schema_version=bad_ver))
                self.assertFalse(res["valid"])

        for bad_ts in ("2026-12-13T18:42:00", "2026-12-13T18:42:00+02:00", "not-a-date", ""):
            with self.subTest(created_at=bad_ts):
                res = dev_analytics.validate_manifest(valid_manifest(created_at=bad_ts))
                self.assertFalse(res["valid"])

    def test_rejects_pii_secrets_and_local_paths_without_echoing(self):
        bad_cases = [
            ("unix_path", {"notes": "built at /Users/alice/work/pig-game"}),
            ("tmp_path", {"notes": "artifact /tmp/build-123/out.json"}),
            ("home_path", {"notes": "/home/bob/project"}),
            ("win_path", {"notes": r"C:\Users\alice\pig-game"}),
            ("tilde_path", {"notes": "~/work/pig-game"}),
            ("encoded_path", {"notes": "%2FUsers%2Falice%2Fsecret"}),
            ("nested_json_path", {"notes": '{"path": "/Users/alice/pig"}'}),
            ("email", {"notes": "contact dev@example.com"}),
            ("ipv4", {"notes": "host 192.168.1.42"}),
            ("ipv6", {"notes": "addr 2001:db8::1"}),
            ("url", {"notes": "https://private.example.com/build?sig=abc"}),
            ("github_token", {"notes": "ghp_" + "abcdefghijklmnopqrstuvwxyz1234567890"}),
            ("inline_secret", {"notes": "aws_secret_access_key=supersecretvalue123"}),
            ("pem_key", {"notes": "-----BEGIN " + "PRIVATE KEY-----"}),
            ("secret_key_field", {"api_key": "supersecretvalue123"}),
            ("profile_key_field", {"displayName": "AlicePlayer"}),
            ("hostname_key_field", {"hostName": "alice-macbook"}),
        ]
        for label, patch in bad_cases:
            with self.subTest(case=label):
                manifest = valid_manifest(**patch)
                res = dev_analytics.validate_manifest(manifest)
                self.assertFalse(res["valid"], f"{label} should fail")
                joined = "\n".join(res["errors"])
                for secret_val in patch.values():
                    if isinstance(secret_val, str) and len(secret_val) > 6:
                        self.assertNotIn(secret_val, joined, f"{label} leaked raw sensitive value")

    def test_validate_manifest_file_rejects_duplicate_keys_and_nan(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dup.json"
            p.write_text(
                '{"schema_version": 1, "schema_version": 2, "build_id": "b1", '
                '"project_id": "180-days", "game_version": "0.1.0", '
                '"repo_commits": {"cl4uneck/pig-game-development": "' + "a" * 40 + '", '
                '"cl4uneck/pig-game-base": "' + "b" * 40 + '"}, '
                '"created_at": "2026-12-13T18:42:00Z", "source": "ci"}',
                encoding="utf-8",
            )
            res = dev_analytics.validate_manifest_file(p)
            self.assertFalse(res["valid"])

            nan_path = Path(td) / "nan.json"
            nan_path.write_text('{"schema_version": NaN}', encoding="utf-8")
            res_nan = dev_analytics.validate_manifest_file(nan_path)
            self.assertFalse(res_nan["valid"])


class LinkClassificationTests(unittest.TestCase):
    def test_confirmed_by_build_id(self):
        m = valid_manifest()
        run = {"run_id": "r1", "build_id": "2026-12-13-m2-001", "created_at": "2026-12-13T19:00:00Z"}
        res = dev_analytics.classify_link(run, m)
        self.assertEqual(res["link_class"], "confirmed")
        self.assertEqual(res["confidence"], "exact")
        self.assertEqual(res["build_id"], "2026-12-13-m2-001")

    def test_confirmed_by_game_version_sha(self):
        m = valid_manifest()
        run = {
            "run_id": "r2",
            "game_version": "A210DFA000000000000000000000000000000000",
            "created_at": "2026-12-13T19:00:00Z",
        }
        res = dev_analytics.classify_link(run, m)
        self.assertEqual(res["link_class"], "confirmed")
        self.assertEqual(res["confidence"], "exact")

    def test_inferred_without_game_version_inside_window_never_confirmed(self):
        m = valid_manifest(
            build_window={"start": "2026-12-13T18:00:00Z", "end": "2026-12-13T20:00:00Z"}
        )
        run = {
            "run_id": "r3",
            "milestone_id": "M2",
            "created_at": "2026-12-13T19:15:00Z",
        }
        res = dev_analytics.classify_link(run, m)
        self.assertEqual(res["link_class"], "inferred")
        self.assertEqual(res["confidence"], "estimated")
        self.assertNotEqual(res["link_class"], "confirmed")
        self.assertNotEqual(res["confidence"], "exact")

    def test_inferred_with_window_hours(self):
        m = valid_manifest()
        run = {"run_id": "r4", "milestone_id": "M2", "tUtc": "2026-12-13T19:00:00Z"}
        res = dev_analytics.classify_link(run, m, window_hours=2.0)
        self.assertEqual(res["link_class"], "inferred")
        self.assertEqual(res["confidence"], "estimated")

    def test_missing_when_no_identifier_and_no_window(self):
        m = valid_manifest()
        run = {"run_id": "r5", "milestone_id": "M2", "created_at": "2026-12-13T19:00:00Z"}
        res = dev_analytics.classify_link(run, m)
        self.assertEqual(res["link_class"], "missing")
        self.assertEqual(res["confidence"], "unavailable")
        self.assertIsNone(res["build_id"])

    def test_missing_when_outside_window_or_wrong_milestone_or_non_sha_game_version(self):
        m = valid_manifest(
            build_window={"start": "2026-12-13T18:00:00Z", "end": "2026-12-13T20:00:00Z"}
        )
        outside = {"run_id": "r6", "milestone_id": "M2", "created_at": "2026-12-13T21:00:00Z"}
        wrong_ms = {"run_id": "r7", "milestone_id": "M3", "created_at": "2026-12-13T19:00:00Z"}
        non_sha_gv = {
            "run_id": "r8",
            "game_version": "0.2.12-dev",
            "milestone_id": "M2",
            "created_at": "2026-12-13T19:00:00Z",
        }
        conflicting_sha = {
            "run_id": "r9",
            "build_id": "2026-12-13-m2-001",
            "game_version": "f" * 40,
            "created_at": "2026-12-13T19:00:00Z",
        }
        for run in (outside, wrong_ms, non_sha_gv, conflicting_sha):
            with self.subTest(run_id=run["run_id"]):
                res = dev_analytics.classify_link(run, m)
                self.assertEqual(res["link_class"], "missing")
                self.assertEqual(res["confidence"], "unavailable")

    def test_classify_links_against_multiple_manifests_prefers_confirmed(self):
        m1 = valid_manifest(
            build_id="2026-12-13-m2-001",
            build_window={"start": "2026-12-13T18:00:00Z", "end": "2026-12-13T20:00:00Z"},
        )
        m2 = valid_manifest(
            build_id="2026-12-13-m2-002",
            repo_commits={
                "cl4uneck/pig-game-development": "b" * 40,
                "cl4uneck/pig-game-base": "c" * 40,
            },
            created_at="2026-12-13T19:30:00Z",
            build_window={"start": "2026-12-13T19:00:00Z", "end": "2026-12-13T21:00:00Z"},
        )
        run = {
            "run_id": "r10",
            "game_version": "b" * 40,
            "milestone_id": "M2",
            "created_at": "2026-12-13T19:15:00Z",
        }
        res = dev_analytics.classify_link_against_manifests(run, [m1, m2])
        self.assertEqual(res["link_class"], "confirmed")
        self.assertEqual(res["build_id"], "2026-12-13-m2-002")


class CostAggregationTests(unittest.TestCase):
    def test_direct_shared_unattributed_and_deduplication(self):
        records = [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-1",
                "run_id": "run-1",
                "mechanic_ids": ["Р6"],
                "milestone_id": "M4",
                "cost": 0.1,
                "build_id": "b1",
            },
            # Exact duplicate of (repository_id, task_id, run_id) from another build
            {
                "repository_id": "pig-game-development",
                "task_id": "T-1",
                "run_id": "run-1",
                "mechanic_ids": ["Р6"],
                "milestone_id": "M4",
                "cost": 0.1,
                "build_id": "b2",
            },
            # Same task_id + run_id in pig-game-base is a distinct unique record
            {
                "repository_id": "pig-game-base",
                "task_id": "T-1",
                "run_id": "run-1",
                "mechanic_ids": ["Р6"],
                "milestone_id": "M4",
                "cost": 0.2,
            },
            # Multi-mechanic -> shared_multi_mechanic_cost only
            {
                "repository_id": "pig-game-development",
                "task_id": "T-2",
                "run_id": "run-2",
                "mechanic_ids": ["Р6", "Р11"],
                "milestone_id": "M4",
                "cost": 0.7,
            },
            # Unattributed -> unattributed_mechanic_cost and milestone level
            {
                "repository_id": "pig-game-development",
                "task_id": "T-3",
                "run_id": "run-3",
                "mechanic_ids": [],
                "milestone_id": "M4",
                "cost": 1.0,
            },
        ]
        summary = dev_analytics.aggregate_costs(records)
        self.assertTrue(summary["invariant_ok"])
        self.assertEqual(summary["unique_records"], 4)
        self.assertEqual(summary["duplicate_records_skipped"], 1)
        self.assertEqual(summary["direct_mechanic_costs"]["Р6"]["cost"], 0.3)
        self.assertNotIn("Р11", summary["direct_mechanic_costs"])
        self.assertEqual(summary["shared_multi_mechanic_cost"], 0.7)
        self.assertEqual(summary["unattributed_mechanic_cost"], 1.0)
        self.assertEqual(summary["total_unique_cost"], 2.0)
        self.assertEqual(summary["unattributed_by_milestone"]["M4"]["cost"], 1.0)
        self.assertEqual(summary["unattributed_by_milestone"]["M4"]["link_class"], "missing")

    def test_unavailable_cost_never_becomes_zero(self):
        records = [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-10",
                "run_id": "run-10",
                "mechanic_ids": ["Р5"],
                "milestone_id": "M4",
                "cost": None,
            }
        ]
        summary = dev_analytics.aggregate_costs(records)
        self.assertIsNone(summary["total_unique_cost"])
        self.assertEqual(summary["confidence"], "unavailable")
        self.assertIsNone(summary["direct_mechanic_costs"]["Р5"]["cost"])
        self.assertEqual(summary["direct_mechanic_costs"]["Р5"]["confidence"], "unavailable")

        mixed = records + [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-11",
                "run_id": "run-11",
                "mechanic_ids": ["Р6"],
                "milestone_id": "M4",
                "cost": 3.5,
            }
        ]
        mixed_summary = dev_analytics.aggregate_costs(mixed)
        self.assertTrue(mixed_summary["invariant_ok"])
        self.assertEqual(mixed_summary["total_unique_cost"], 3.5)
        self.assertEqual(mixed_summary["unavailable_records"], 1)
        self.assertIsNone(mixed_summary["direct_mechanic_costs"]["Р5"]["cost"])
        self.assertEqual(mixed_summary["direct_mechanic_costs"]["Р6"]["cost"], 3.5)
        self.assertEqual(mixed_summary["confidence"], "estimated")

    def test_synthetic_excluded_by_default_and_game_telemetry_cost_rejected(self):
        records = [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-1",
                "run_id": "run-synth",
                "mechanic_ids": ["Р1"],
                "cost": 99.0,
                "synthetic": True,
            },
            {
                "repository_id": "pig-game-development",
                "task_id": "T-2",
                "run_id": "run-real",
                "mechanic_ids": ["Р1"],
                "cost": 2.5,
            },
        ]
        summary = dev_analytics.aggregate_costs(records)
        self.assertEqual(summary["excluded_synthetic_count"], 1)
        self.assertEqual(summary["total_unique_cost"], 2.5)

        bad_game_rec = [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-3",
                "run_id": "run-game",
                "source_system": "game_telemetry",
                "cost": 1.0,
            }
        ]
        with self.assertRaises(ValueError):
            dev_analytics.aggregate_costs(bad_game_rec)

    def test_conflicting_duplicate_and_invalid_cost_rejected(self):
        conflicting = [
            {"repository_id": "pig-game-development", "task_id": "T-1", "run_id": "r1", "cost": 1.0},
            {"repository_id": "pig-game-development", "task_id": "T-1", "run_id": "r1", "cost": 2.0},
        ]
        with self.assertRaises(ValueError):
            dev_analytics.aggregate_costs(conflicting)

        with self.assertRaises(ValueError):
            dev_analytics.aggregate_costs([
                {"repository_id": "pig-game-development", "task_id": "T-1", "run_id": "r1", "cost": -1.0}
            ])

        with self.assertRaises(ValueError):
            dev_analytics.aggregate_costs([
                {"repository_id": "pig-game-development", "task_id": "T-1", "run_id": "r1", "cost": True}
            ])

    def test_inferred_link_downgrades_cost_confidence_to_estimated(self):
        m = valid_manifest(
            build_window={"start": "2026-12-13T18:00:00Z", "end": "2026-12-13T20:00:00Z"}
        )
        records = [
            {
                "repository_id": "pig-game-development",
                "task_id": "T-20",
                "run_id": "r20",
                "mechanic_ids": ["Р6"],
                "milestone_id": "M2",
                "created_at": "2026-12-13T19:00:00Z",
                "cost": 4.0,
            }
        ]
        summary = dev_analytics.aggregate_costs(records, manifests=[m])
        self.assertEqual(summary["link_summary"]["inferred"], 1)
        self.assertEqual(summary["link_summary"]["confirmed"], 0)
        self.assertEqual(summary["direct_mechanic_costs"]["Р6"]["confidence"], "estimated")
        self.assertEqual(summary["confidence"], "estimated")


class CliTests(unittest.TestCase):
    def _run_cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "dev_analytics.py"), *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )

    def test_help_and_subcommands(self):
        help_res = self._run_cli("--help")
        self.assertEqual(help_res.returncode, 0, help_res.stderr)

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            good_manifest = td_path / "m.json"
            good_manifest.write_text(json.dumps(valid_manifest()), encoding="utf-8")

            bad_manifest = td_path / "bad.json"
            bad_manifest.write_text(json.dumps(valid_manifest(notes="/Users/alice/secret")), encoding="utf-8")

            ok = self._run_cli("validate-manifest", str(good_manifest), "--json")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue(json.loads(ok.stdout)["valid"])

            bad = self._run_cli("validate-manifest", str(bad_manifest), "--json")
            self.assertEqual(bad.returncode, 1)
            self.assertFalse(json.loads(bad.stdout)["valid"])
            self.assertNotIn("/Users/alice/secret", bad.stdout + bad.stderr)

            runs_jsonl = td_path / "runs.jsonl"
            runs_jsonl.write_text(
                "\n".join([
                    json.dumps({
                        "repository_id": "pig-game-development",
                        "task_id": "T-1",
                        "run_id": "r1",
                        "mechanic_ids": ["Р6"],
                        "build_id": "2026-12-13-m2-001",
                        "cost": 1.25,
                    }),
                    json.dumps({
                        "repository_id": "pig-game-development",
                        "task_id": "T-2",
                        "run_id": "r2",
                        "mechanic_ids": ["Р6", "Р11"],
                        "milestone_id": "M2",
                        "created_at": "2026-12-13T19:00:00Z",
                        "cost": 2.75,
                    }),
                ]) + "\n",
                encoding="utf-8",
            )

            cls_res = self._run_cli(
                "classify-links",
                "--manifest", str(good_manifest),
                "--runs", str(runs_jsonl),
                "--window-hours", "2",
                "--json",
            )
            self.assertEqual(cls_res.returncode, 0, cls_res.stderr)
            cls_payload = json.loads(cls_res.stdout)
            self.assertEqual(cls_payload["counts"]["confirmed"], 1)
            self.assertEqual(cls_payload["counts"]["inferred"], 1)

            agg_res = self._run_cli(
                "aggregate-costs",
                "--input", str(runs_jsonl),
                "--manifest", str(good_manifest),
                "--window-hours", "2",
                "--json",
            )
            self.assertEqual(agg_res.returncode, 0, agg_res.stderr)
            agg_payload = json.loads(agg_res.stdout)
            self.assertTrue(agg_payload["invariant_ok"])
            self.assertEqual(agg_payload["total_unique_cost"], 4.0)
            self.assertEqual(agg_payload["direct_mechanic_costs"]["Р6"]["cost"], 1.25)
            self.assertEqual(agg_payload["shared_multi_mechanic_cost"], 2.75)


if __name__ == "__main__":
    unittest.main()
