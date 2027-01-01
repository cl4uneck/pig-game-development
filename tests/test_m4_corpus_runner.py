"""Tests for Sim.Runner --mode corpus (M4-SIM-CORPUS-RUNNER, issue #1296)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
if str(TOOLS / "recount") not in sys.path:
    sys.path.insert(0, str(TOOLS / "recount"))

import balance_corpus  # noqa: E402
import check_shard_coverage  # noqa: E402

RUNNER_CSPROJ = REPO / "sim" / "Sim.Runner" / "Sim.Runner.csproj"
RUNNER_DLL = REPO / "sim" / ".artifacts" / "bin" / "Sim.Runner" / "release" / "Sim.Runner.dll"


def _dotnet_host() -> str:
    return os.environ.get("DOTNET_HOST_PATH") or "dotnet"


def _build_runner() -> None:
    proc = subprocess.run(
        [_dotnet_host(), "build", str(RUNNER_CSPROJ), "-c", "Release", "--nologo", "-v", "q"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
        encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"dotnet build failed:\n{proc.stdout}\n{proc.stderr}")
    if not RUNNER_DLL.is_file():
        raise RuntimeError(f"Sim.Runner.dll not found at {RUNNER_DLL}")


def _run_runner(*args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_dotnet_host(), str(RUNNER_DLL), *args],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


class CorpusRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _build_runner()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="m4-corpus-test-")
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name).resolve()

    def _write_manifest(self, *, seeds: int = 20, include_assignments: bool = True, **kwargs) -> Path:
        manifest = balance_corpus.plan_manifest(total_seeds=seeds, include_assignments=include_assignments, **kwargs)
        suffix = "full" if include_assignments else "noassign"
        path = self.tmp / f"manifest-{seeds}-{suffix}.json"
        path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return path

    def test_help_lists_corpus_mode_and_options(self) -> None:
        proc = _run_runner("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("corpus", proc.stdout)
        self.assertIn("--manifest", proc.stdout)
        self.assertIn("--jsonl", proc.stdout)

    def test_sharded_corpus_20_seeds_coverage_and_analyze(self) -> None:
        manifest_path = self._write_manifest(seeds=20)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        s1_jsonl = self.tmp / "shard1.jsonl"
        s1_report = self.tmp / "shard1.json"
        s2_jsonl = self.tmp / "shard2.jsonl"
        s2_report = self.tmp / "shard2.json"

        r1 = _run_runner(
            "--mode", "corpus",
            "--manifest", str(manifest_path),
            "--seeds", "0..9",
            "--jobs", "2",
            "--jsonl", str(s1_jsonl),
            "--report", str(s1_report),
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)

        r2 = _run_runner(
            "--mode", "corpus",
            "--manifest", str(manifest_path),
            "--seeds", "10..19",
            "--jobs", "2",
            "--jsonl", str(s2_jsonl),
            "--report", str(s2_report),
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)

        cov_proc = subprocess.run(
            [
                sys.executable, "-B", str(TOOLS / "recount" / "check_shard_coverage.py"),
                "--seeds", "0..19", "--repeat", "1",
                str(s1_report), str(s2_report),
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(cov_proc.returncode, 0, cov_proc.stderr)
        cov = json.loads(cov_proc.stdout)
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["expected_runs"], 20)
        self.assertEqual(cov["observed_runs"], 20)
        self.assertEqual(cov["missing"], [])
        self.assertEqual(cov["excess"], [])

        # Verify report v1 timing invariants for every shard run.
        for rep_path in (s1_report, s2_report):
            rep = json.loads(rep_path.read_text(encoding="utf-8"))
            self.assertEqual(rep["schema_version"], 1)
            self.assertEqual(rep["run"]["mode"], "game")
            for run in rep["run"]["runs"]:
                self.assertEqual(len(run["tick_clock_ticks"]), run["ticks"])
                self.assertGreaterEqual(run["elapsed_clock_ticks"], sum(run["tick_clock_ticks"]))

        combined_jsonl = self.tmp / "combined-20.jsonl"
        combined_jsonl.write_text(
            s1_jsonl.read_text(encoding="utf-8") + s2_jsonl.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        records = [json.loads(line) for line in combined_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(records), 20)
        self.assertEqual([rec["runSeed"] for rec in records], list(range(20)))

        # Verify per-breed scores and split/same composition differences from Sim.Core.
        by_seed = {rec["runSeed"]: rec for rec in records}
        for rec in records:
            self.assertEqual(rec["outcome"], "escape")
            self.assertGreaterEqual(rec["validRouteCount"], 2)
            self.assertIn(rec["firstRouteId"], rec["availableRoutes"])
            self.assertEqual(rec["winningRouteId"], rec["firstRouteId"])
            self.assertFalse(rec["invalidLayout"])
            self.assertFalse(rec["stuck"])
            self.assertGreater(rec["escapeTimeSeconds"], 0.0)
            if rec["breedId"] == "breed.mangalica" and rec["traitSet"] == ["neutral"]:
                self.assertEqual(rec["score"], 168)
            elif rec["traitSet"] == ["neutral"]:
                self.assertEqual(rec["score"], 140)

        # Split roles vs same roles in multi-player assignments.
        self.assertTrue(by_seed[16]["allSlotsEscaped"])
        self.assertEqual(by_seed[16]["escapersCount"], 3)
        self.assertFalse(by_seed[17]["allSlotsEscaped"])
        self.assertEqual(by_seed[17]["escapersCount"], 1)

        # Verify balance_corpus.py --analyze parses the JSONL without format errors.
        an_proc = subprocess.run(
            [
                sys.executable, "-B", str(TOOLS / "balance_corpus.py"),
                "--analyze", str(combined_jsonl),
                "--manifest", str(manifest_path),
                "--bootstrap-samples", "20",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(an_proc.returncode, 0, an_proc.stderr)
        analysis = json.loads(an_proc.stdout)
        self.assertEqual(analysis["plannedAttempts"], 20)
        self.assertEqual(analysis["reportedAttempts"], 20)
        self.assertEqual(analysis["missingAttempts"], 0)
        self.assertEqual(analysis["technicalFailures"], 0)
        self.assertFalse(analysis["alertsSummary"]["hasCorrectnessBlockers"])
        self.assertEqual(analysis["manifestHash"], manifest["manifestHash"])

        breeds_map = {row["breedId"]: row for row in analysis["balance"]["breeds"]}
        self.assertEqual(set(breeds_map), {"breed.large_white", "breed.mangalica", "breed.pot_bellied"})
        self.assertAlmostEqual(breeds_map["breed.mangalica"]["score"]["mean"], 168.0)
        self.assertAlmostEqual(breeds_map["breed.large_white"]["score"]["mean"], 140.0)
        self.assertGreater(breeds_map["breed.large_white"]["escapeTimeSeconds"]["mean"],
                           breeds_map["breed.pot_bellied"]["escapeTimeSeconds"]["mean"])

    def test_byte_for_byte_determinism_across_repeats_and_jobs(self) -> None:
        manifest_path = self._write_manifest(seeds=20)
        out_j1_a = self.tmp / "run-j1-a.jsonl"
        out_j1_b = self.tmp / "run-j1-b.jsonl"
        out_j4 = self.tmp / "run-j4.jsonl"
        out_all = self.tmp / "run-all.jsonl"

        for out, extra in (
            (out_j1_a, ("--seeds", "0..19", "--jobs", "1")),
            (out_j1_b, ("--seeds", "0..19", "--jobs", "1")),
            (out_j4, ("--seeds", "0..19", "--jobs", "4")),
            (out_all, ("--jobs", "3")),  # omitted --seeds runs all manifest seeds
        ):
            proc = _run_runner("--mode", "corpus", "--manifest", str(manifest_path), *extra, "--jsonl", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)

        baseline = out_j1_a.read_bytes()
        baseline_sha = hashlib.sha256(baseline).hexdigest()
        for other in (out_j1_b, out_j4, out_all):
            data = other.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), baseline_sha)
            self.assertEqual(data, baseline)

    def test_explicit_forage_policy_records_game_limit_and_analyzes(self) -> None:
        manifest_path = self._write_manifest(seeds=6)
        out_jsonl = self.tmp / "forage.jsonl"
        proc = _run_runner(
            "--mode", "corpus",
            "--manifest", str(manifest_path),
            "--policy", "forage",
            "--minutes", "1",
            "--jobs", "2",
            "--jsonl", str(out_jsonl),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        records = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(records), 6)
        for rec in records:
            self.assertEqual(rec["outcome"], "game_limit")
            self.assertIsNone(rec["escapeTimeSeconds"])
            self.assertIsNone(rec["winningRouteId"])
            self.assertIsNone(rec["firstRouteId"])
            self.assertEqual(rec["runnerPolicy"], "forage")
            expected_score = 76 if rec["breedId"] == "breed.mangalica" else 63
            self.assertEqual(rec["score"], expected_score)

        an_proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "balance_corpus.py"), "--analyze", str(out_jsonl), "--manifest", str(manifest_path), "--bootstrap-samples", "0"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(an_proc.returncode, 0, an_proc.stderr)
        report = json.loads(an_proc.stdout)
        self.assertEqual(report["totalAttempts"], 6)
        self.assertEqual(report["missingAttempts"], 0)
        self.assertFalse(report["alertsSummary"]["hasCorrectnessBlockers"])

    def test_negative_cli_and_manifest_validation(self) -> None:
        manifest_path = self._write_manifest(seeds=4)
        out_jsonl = self.tmp / "neg.jsonl"

        invalid_cli_cases = [
            ("--mode", "corpus", "--jsonl", str(out_jsonl)),  # missing --manifest
            ("--mode", "corpus", "--manifest", str(manifest_path)),  # missing --jsonl and --report
            ("--mode", "corpus", "--manifest", "relative.json", "--jsonl", str(out_jsonl)),  # relative manifest
            ("--mode", "corpus", "--manifest", str(manifest_path), "--jsonl", "relative.jsonl"),  # relative jsonl
            ("--mode", "rewind", "--manifest", str(manifest_path), "--summary", str(self.tmp / "s.json")),  # wrong mode
            ("--mode", "corpus", "--manifest", str(manifest_path), "--jsonl", str(out_jsonl), "--repeat", "2"),
            ("--mode", "corpus", "--manifest", str(manifest_path), "--jsonl", str(out_jsonl), "--players", "2"),
            ("--mode", "corpus", "--manifest", str(manifest_path), "--jsonl", str(out_jsonl), "--summary", str(self.tmp / "s.json")),
            ("--mode", "corpus", "--manifest", str(manifest_path), "--jsonl", str(out_jsonl), "--seeds", "99"),  # seed not in manifest
        ]
        for args in invalid_cli_cases:
            with self.subTest(args=args):
                proc = _run_runner(*args)
                self.assertEqual(proc.returncode, 2, (args, proc.stdout, proc.stderr))

        # Missing manifest file -> IO error (exit code 1).
        missing = self.tmp / "does-not-exist.json"
        proc_missing = _run_runner("--mode", "corpus", "--manifest", str(missing), "--jsonl", str(out_jsonl))
        self.assertEqual(proc_missing.returncode, 1, proc_missing.stderr)

        # Manifest without assignments -> exit code 2.
        no_assign_path = self._write_manifest(seeds=4, include_assignments=False)
        proc_no_assign = _run_runner("--mode", "corpus", "--manifest", str(no_assign_path), "--jsonl", str(out_jsonl))
        self.assertEqual(proc_no_assign.returncode, 2, proc_no_assign.stderr)

        # Malformed JSON manifest -> exit code 2.
        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{not-json", encoding="utf-8")
        proc_bad_json = _run_runner("--mode", "corpus", "--manifest", str(bad_json), "--jsonl", str(out_jsonl))
        self.assertEqual(proc_bad_json.returncode, 2, proc_bad_json.stderr)

        # Invalid assignment payloads (unsupported policy, unknown breed, duplicate seed, role mismatch).
        base_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        bad_payloads = []
        m_policy = json.loads(json.dumps(base_manifest))
        m_policy["assignments"][0]["botPolicy"] = "teleport"
        bad_payloads.append(("bad_policy", m_policy))

        m_breed = json.loads(json.dumps(base_manifest))
        m_breed["assignments"][0]["breedId"] = "breed.unknown"
        bad_payloads.append(("bad_breed", m_breed))

        m_dup = json.loads(json.dumps(base_manifest))
        m_dup["assignments"][1]["runSeed"] = m_dup["assignments"][0]["runSeed"]
        m_dup["assignments"][1]["runSeedString"] = m_dup["assignments"][0]["runSeedString"]
        bad_payloads.append(("dup_seed", m_dup))

        m_roles = json.loads(json.dumps(base_manifest))
        m_roles["assignments"][0]["players"] = 2
        m_roles["assignments"][0]["controllerRoles"] = ["primary"]
        bad_payloads.append(("role_mismatch", m_roles))

        for label, payload in bad_payloads:
            with self.subTest(payload=label):
                p = self.tmp / f"{label}.json"
                p.write_text(json.dumps(payload), encoding="utf-8")
                proc = _run_runner("--mode", "corpus", "--manifest", str(p), "--jsonl", str(out_jsonl))
                self.assertEqual(proc.returncode, 2, (label, proc.stdout, proc.stderr))

    def test_missing_shard_detected_by_coverage_and_analyze(self) -> None:
        manifest_path = self._write_manifest(seeds=10)
        s1_report = self.tmp / "only-first-half.json"
        s1_jsonl = self.tmp / "only-first-half.jsonl"
        proc = _run_runner(
            "--mode", "corpus",
            "--manifest", str(manifest_path),
            "--seeds", "0..4",
            "--jsonl", str(s1_jsonl),
            "--report", str(s1_report),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        cov_proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "recount" / "check_shard_coverage.py"), "--seeds", "0..9", "--repeat", "1", str(s1_report)],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(cov_proc.returncode, 1)
        cov = json.loads(cov_proc.stdout)
        self.assertFalse(cov["ok"])
        self.assertEqual(cov["missing_runs"], 5)

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        records = [json.loads(line) for line in s1_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        analysis = balance_corpus.analyze_corpus(records, manifest=manifest, bootstrap_samples=0)
        self.assertEqual(analysis["missingAttempts"], 5)
        self.assertTrue(analysis["alertsSummary"]["hasCorrectnessBlockers"])


if __name__ == "__main__":
    unittest.main()
