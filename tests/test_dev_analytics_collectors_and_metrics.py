"""Collectors use disposable repositories, recorded responses and local provider metadata."""
import json
import sqlite3
import subprocess
from contextlib import closing

from tests.test_dev_analytics_core import AFTER, AT, BEFORE, ROOT, Sandbox, event
from tools.dev_analytics.activation import initial_activation_state, initial_sources
from tools.dev_analytics.collectors.git_collector import collect_git_history, collect_worktrees
from tools.dev_analytics.collectors.github_collector import collect_github
from tools.dev_analytics.collectors.manifest import export_build_manifest, load_manifests, validate_manifest
from tools.dev_analytics.collectors.quality_collector import collect_code_quality, make_quality_event
from tools.dev_analytics.collectors.reports_collector import collect_local_reports
from tools.dev_analytics.collectors.t3_collector import collect_t3_telemetry
from tools.dev_analytics.constants import BASE_REPO_ID, DEV_REPO_ID
from tools.dev_analytics.metrics import duration, merge_intervals, normalize, select
from tools.dev_analytics.metrics.agents_costs import compute_agents_costs
from tools.dev_analytics.metrics.coverage_doctor import detect_anomalies, run_doctor
from tools.dev_analytics.metrics.git_pr_team import compute_git_pr
from tools.dev_analytics.metrics.quality_skills import compute_quality
from tools.dev_analytics.registry import build_default_registry
from tools.dev_analytics.storage import AnalyticsStore, write_json


class CollectorTests(Sandbox):
    def repository(self, name):
        path = self.root / name
        path.mkdir()

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=test@example.org",
                                   "-c", "commit.gpgsign=false", "-c", "core.hooksPath=disabled",
                                   *args], cwd=path, capture_output=True, text=True, check=True).stdout.strip()

        git("init", "-b", "main")
        (path / "sample.py").write_text("x = 1\n", encoding="utf-8")
        git("add", "sample.py")
        git("commit", "-m", name)
        return path, git("rev-parse", "HEAD")

    def test_git_history_worktrees_and_build_manifest(self):
        dev, sha = self.repository("dev")
        base, other = self.repository("base")
        rows = collect_git_history(dev, DEV_REPO_ID)
        self.assertEqual([r["commit_sha"] for r in rows], [sha])
        self.assertEqual(rows[0]["payload"]["files"][0]["path"], "sample.py")
        self.assertEqual(len(collect_worktrees(dev, DEV_REPO_ID)), 1)
        git, _ = compute_git_pr(normalize(rows))
        self.assertEqual((git["commits"], git["files"]), (1, 1))
        out = self.state / "manifests"
        manifest = export_build_manifest(dev, base, build_id="demo", game_version="1.0",
                                         mechanic_ids=["Р6", "Р11"], release_id="preview", out_dir=out)
        self.assertEqual(manifest["repo_commits"], {DEV_REPO_ID: sha, BASE_REPO_ID: other})
        self.assertEqual(validate_manifest(manifest), [])
        self.assertEqual(load_manifests(out), [manifest])
        for change in [dict(build_id="../bad"), dict(repo_commits={}), dict(mechanic_ids=["Р99"])]:
            self.assertTrue(validate_manifest(dict(manifest, **change)))

    def test_github_reviews_runs_and_offline_cache(self):
        mock = {"issues": [dict(number=42, updated_at=AT, labels=[dict(name="Р6")])],
                "pulls": [dict(number=7, created_at=BEFORE, updated_at=AFTER)],
                "pulls/7": {}, "pulls/7/files": [dict(filename="tools/demo.py")],
                "pulls/7/reviews": [dict(state="APPROVED", submitted_at=AT)],
                "actions/runs": dict(workflow_runs=[dict(id=9, head_sha="abc", created_at=AT)]),
                "actions/runs/9/jobs": dict(jobs=[dict(id=12)]),
                "commits/abc/check-runs": dict(check_runs=[dict(id=14, name="lint", conclusion="success")])}
        rows, meta = collect_github(DEV_REPO_ID, runner=mock, cache_dir=self.local)
        self.assertEqual(meta["status"], "available")
        payload = {e["event_type"]: e["payload"] for e in rows}
        self.assertEqual(set(payload), {"task_event", "pr_event", "ci_workflow_run", "ci_job", "check_run"})
        self.assertEqual(payload["pr_event"]["approvals"], 1)
        self.assertEqual(payload["pr_event"]["review_duration_seconds"], 1)
        self.assertEqual(payload["check_run"]["check_id"], 14)
        self.assertEqual(collect_github(DEV_REPO_ID, offline=True, cache_dir=self.local),
                         (rows, dict(status="cached", offline=True)))

    def test_report_alias_and_trx_duplicate_search_path(self):
        reports = self.root / "Reports"
        for path in [reports / "check.json", reports / "runs/a/check.json"]:
            write_json(path, dict(run_id="a", status="success", finished_at=AT))
        (reports / "result.trx").write_text(
            '<TestRun xmlns="urn:test"><UnitTestResult testName="Smoke" outcome="Passed" '
            'duration="00:00:01.250"/><Counters passed="1"/></TestRun>', encoding="utf-8")
        rows = collect_local_reports(self.root, extra_report_dirs=[reports])
        self.assertEqual(len(rows), 2)
        trx, = [r["payload"] for r in rows if "tests" in r["payload"]]
        self.assertEqual(trx["tests"][0]["duration_ms"], 1250)
        self.assertEqual(trx["counts"]["passed"], "1")

    def test_t3_metadata_only_and_limits(self):
        with closing(sqlite3.connect(self.root / "statev2.sqlite")) as db:
            db.execute("CREATE TABLE orchestration_v2_projection_runs (run_id, thread_id, ordinal, "
                       "provider, status, requested_at, completed_at, provider_instance_id, prompt)")
            db.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?,?,?,?,?,?,?)",
                       ("r", "t", 1, "mock", "completed", AT, AFTER, "local", "private text"))
            db.commit()
        write_json(self.root / "usage-summary-cache-v1.json", dict(model="demo", totalTokens=12))
        limits = dict(decision="continue", providers=[dict(provider="mock", windows={"5h": 42, "weekly": 65})])
        rows, meta = collect_t3_telemetry(t3_data_dirs=[self.root], limits_runner=lambda: limits)
        self.assertEqual(meta["decision"], "continue")
        self.assertNotIn("private text", str(rows))
        self.assertTrue(all(r["visibility_scope"] == "local_machine" for r in rows))
        self.assertEqual(select(rows, "agent_run")[0]["run_id"], "r")
        quotas = select(normalize(rows), "quota_snapshot")
        self.assertIn(42, [q.get("remaining") for q in quotas])
        self.assertIn(12, [q.get("totalTokens") for q in quotas])

    def test_quality_boundaries_and_meta(self):
        sim = self.root / "sim"
        sim.mkdir()
        (sim / "Core.cs").write_text("using UnityEngine;\n// TODO remove\nclass Core {}", encoding="utf-8")
        assets = self.root / "game/Assets"
        assets.mkdir(parents=True)
        for name in ["missing.txt", "orphan.txt.meta", "ok.txt", "ok.txt.meta"]:
            (assets / name).touch()
        quality = collect_code_quality(self.root)
        self.assertEqual(quality["missing_meta"], ["game/Assets/missing.txt"])
        self.assertEqual(quality["orphan_meta"], ["game/Assets/orphan.txt.meta"])
        self.assertEqual(quality["boundaries"][0]["rule"], "sim_references_unity")
        result = compute_quality(normalize([make_quality_event(quality, "abc", occurred_at=AT)]))
        self.assertEqual(result["markers"]["TODO"], 1)

    def test_real_checkout_offline_dry_run(self):
        path = ROOT / "logs/analytics/activation-state.json"
        original = path.read_bytes()
        try:
            result = json.loads(self.command("collect", "--offline", "--no-git", "--no-t3",
                                             "--no-quality", "--no-reports", "--json"))
            sessions = result["collectors"]["sessions"]
            self.assertGreater(sessions["inserted"], 0)
            self.assertEqual(sessions["rejected"], 0)
            self.assertTrue(self.paths.db_path.is_file())
        finally:
            self.assertEqual(path.read_bytes(), original)


class MetricTests(Sandbox):
    def test_merge_overlapping_and_disjoint_intervals(self):
        intervals = [(AT, AFTER), (BEFORE, AT), (BEFORE, AFTER), (AFTER, AT),
                     ("2026-03-06T00:00:00Z", "2026-03-06T00:00:03Z")]
        self.assertEqual(len(merge_intervals(intervals)), 2)
        self.assertEqual(duration(intervals), 5)

    def test_cached_input_and_recorded_price(self):
        rates = self.root / "pricing.json"
        write_json(rates, dict(pricing_version="new", models=dict(demo=dict(input=2, cached_input=1, output=4))))
        rows = normalize([event("agent_run", run_id="r", model="demo", pricing_version="old",
                                estimated_api_cost_usd=0.1, tokens=dict(input=100, cached_input=40, output=10))])
        agents, costs = compute_agents_costs(rows, rates)
        self.assertEqual(agents["ledger"][0]["non_cached_input"], 60)
        self.assertEqual((costs["total"], costs["api_equivalent"], costs["pricing_versions"]), (110, 0.1, ["old"]))
        simulated, costs = compute_agents_costs(rows, rates, reprice_simulation=True)
        self.assertEqual(costs["api_equivalent"], 200 / 1_000_000)
        self.assertEqual(simulated["ledger"][0]["recorded_pricing_version"], "old")
        self.assertEqual(costs["pricing_versions"], ["new"])

    def test_anomaly_warmup_and_threshold(self):
        ledger = [dict(total=v, api_equivalent=None, occurred_at=AT) for v in [10, 11, 10, 11, 10, 11, 10, 100]]
        coverage = dict(gaps=[], pending_events=0)
        warm = detect_anomalies([], coverage, {}, {}, ledger[:-1])
        self.assertTrue(warm["series"]["token_spike"]["warmup_notice"])
        self.assertFalse(warm["alerts"])
        ready = detect_anomalies([], coverage, {}, {}, ledger, config={"z_score": 3})
        alert, = ready["alerts"]
        self.assertEqual((alert["kind"], alert["threshold"], alert["value"]), ("token_spike", 3, 100))

    def test_doctor_identifies_pending_events(self):
        registry = build_default_registry()
        with AnalyticsStore(self.paths) as store:
            args = self.paths, store, self.queue, registry, initial_activation_state(registry), initial_sources()
            self.assertTrue(run_doctor(*args)["ok"])
            self.queue.enqueue(event())
            result = run_doctor(*args)
        self.assertFalse(result["ok"])
        self.assertTrue(result["remediation"])
        self.assertEqual(result["coverage"]["pending_events"], 1)

