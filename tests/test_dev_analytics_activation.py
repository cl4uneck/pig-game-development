"""Acceptance scenarios from §19, numbered to match the specification."""
import sys
sys.dont_write_bytecode = True

import subprocess
from pathlib import Path
from unittest.mock import patch

from tests.test_dev_analytics_core import AFTER, AT, BEFORE, ROOT, Sandbox, event
from tools.dev_analytics import activation as act, hooks
from tools.dev_analytics.collectors.manifest import load_playtest_fixtures, validate_manifest
from tools.dev_analytics.collectors.sessions import collect_session_logs
from tools.dev_analytics.constants import BASE_REPO_ID
from tools.dev_analytics.metrics import normalize, select
from tools.dev_analytics.metrics.agents_costs import compute_agents_costs
from tools.dev_analytics.metrics.coverage_doctor import compute_coverage
from tools.dev_analytics.metrics.cross_link import activation_info, compute_cross_analytics
from tools.dev_analytics.metrics.engine import compute_snapshot
from tools.dev_analytics.metrics.progress import compute_progress
from tools.dev_analytics.registry import build_default_registry, register_new_version
from tools.dev_analytics.storage import AnalyticsStore, OutboxQueue, write_json

METRIC = "tasks.completed"
FIXTURE = ROOT / "tests/fixtures/dev_analytics/playtest_cross_fixture.json"


class ActivationTests(Sandbox):
    def eligible(self, at):
        act.activate_metric(self.state, METRIC, activated_at=AT)
        return act.is_event_eligible(event(occurred_at=at), dict(metric_id=METRIC),
                                     act.load_activation_state(self.state), {})

    def test_single_source_activation_and_scope(self):
        metric = dict(metric_id=METRIC, activated_at=BEFORE, required_sources=["github_issues"])
        row = event(source_id="github_issues")
        sources = {"sources": {"github_issues": dict(activated_at=None)}}
        self.assertEqual(act.effective_metric_start(metric, {}, sources), (None, ["github_issues"]))
        self.assertEqual(act.is_event_eligible(row, metric, {}, sources), (False, "source_not_activated"))
        sources["sources"]["github_issues"].update(activated_at=AFTER)
        self.assertEqual(act.effective_metric_start(metric, {}, sources), act.parse_utc(AFTER))
        self.assertFalse(act.is_event_eligible(row, metric, {}, sources)[0])
        self.assertTrue(act.is_event_eligible(dict(row, occurred_at=AFTER), metric, {}, sources)[0])
        sources["sources"]["github_issues"]["machine"] = "a"
        self.assertFalse(act.is_event_eligible(dict(row, occurred_at=AFTER, machine="b"), metric, {}, sources)[0])
        self.assertTrue(act.is_event_eligible(dict(row, occurred_at=AFTER, machine="a"), metric, {}, sources)[0])

    def test_01_before(self):
        self.assertEqual(self.eligible(BEFORE), (False, "pre_activation"))

    def test_02_exact(self):
        self.assertEqual(self.eligible(AT), (True, "eligible"))

    def test_03_after(self):
        self.assertEqual(self.eligible(AFTER), (True, "eligible"))

    def test_04_activation_is_immutable(self):
        self.eligible(AT)
        path = self.state / "activation-state.json"
        before = path.read_bytes()
        result = act.activate_metric(self.state, METRIC, activated_at=AFTER)
        self.assertEqual(result, dict(changed=False, activated_at=AT))
        self.assertEqual(path.read_bytes(), before)

    def test_05_version_windows(self):
        registry = build_default_registry()
        register_new_version(registry, METRIC, 2, {}, AT)
        for version, stamp in [(1, BEFORE), (2, AT)]:
            act.activate_metric(self.state, METRIC, metric_version=version, activated_at=stamp)
        rows = [event(task_id=i, status="completed", occurred_at=t, source_id="github")
                for i, t in enumerate([BEFORE, AT, AFTER], 1)]
        snap = compute_snapshot(rows, self.paths, registry=registry)
        series = snap["activation"]["series"]
        self.assertEqual([series[act.metric_key(METRIC, v)]["value"] for v in (1, 2)], [1, 2])

    def test_06_historical_versions_unchanged(self):
        for version in [1, 2]:
            write_json(self.logs / f"{version}.json", dict(schema_version=version, date="2026-12-10",
                       tasks=[dict(task_id=i+1) for i in range(version)]))
        original = {p: p.read_bytes() for p in self.logs.glob("*.json")}
        rows, errors = collect_session_logs(root=self.root)
        self.assertEqual((rows, errors), collect_session_logs(self.logs))
        self.assertFalse(errors)
        history = compute_snapshot(rows, self.paths)["activation"]["historical"]
        self.assertEqual([history[v]["tasks"] for v in ("v1", "v2")], [1, 2])
        self.assertEqual({p: p.read_bytes() for p in self.logs.glob("*.json")}, original)

    def test_07_straddling_task(self):
        rows = normalize([event(created_at=BEFORE, started_at=BEFORE, closed_at=AFTER,
                                occurred_at=AFTER, status="closed")])
        data = compute_progress(rows, effective_start=AT, cutoff=AFTER)
        observation, = data["observations"]
        self.assertEqual(observation["observation"], "incomplete_pre_activation")
        self.assertIsNone(observation["times"]["cycle_time"])
        self.assertEqual(data["time"]["cycle_time"]["sample_size"], 0)

    def test_08_missing_is_not_zero(self):
        _, costs = compute_agents_costs(normalize([event("agent_run", run_id="r")]))
        for key in ["total", "api_equivalent", "actual_cost"]:
            self.assertIsNone(costs[key])
            self.assertEqual(costs["completeness"][key], "unavailable")

    def test_09_production_refuses_test_activation(self):
        # Use the production directory layout inside a disposable checkout.
        (self.root / ".git").mkdir()
        production = self.root / "logs/analytics"
        path = production / "activation-state.json"
        write_json(path, act.initial_activation_state(build_default_registry()))
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Test activation"):
            act.activate_metric(production, METRIC, activated_at=AT, is_test=True, post_merge=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertIsNone(act.load_activation_state(production)["rule_effective_at"])

    def test_10_late_delivery(self):
        act.activate_source(self.state, "session_logs", activated_at=AT)
        for at, expected in [(AT, True), (BEFORE, False)]:
            row = dict(event_at=at, received_at=AFTER, source_id="session_logs")
            ok, _ = act.is_event_eligible(row, dict(metric_id=METRIC, activated_at=BEFORE),
                                          {}, act.load_sources(self.state))
            self.assertEqual(ok, expected)

    def test_11_repository_scoped_identity(self):
        with AnalyticsStore(self.paths) as store:
            store.upsert_events([event(), event(repository_id=BASE_REPO_ID)])
            rows = normalize(store)
        self.assertEqual(len({r["task_key"] for r in rows}), 2)
        self.assertEqual(compute_progress(rows)["tasks"]["unique_tasks"], 2)

    def cross_fixture(self):
        rows = normalize(load_playtest_fixtures(FIXTURE))
        self.assertTrue(all(r["is_synthetic"] and r["environment"] == "fixture" for r in rows))
        for manifest in select(rows, "build_manifest"):
            self.assertEqual(validate_manifest(manifest), [])
        agents, _ = compute_agents_costs(rows)
        return compute_cross_analytics(rows, agents["ledger"] * 2)

    def test_12_unique_cost_across_builds_and_mechanics(self):
        result = self.cross_fixture()
        self.assertEqual(result["mechanic_cost"], {"Р6": 0.25})
        self.assertEqual(result["shared_multi_mechanic_cost"], 0.5)
        self.assertEqual(result["unattributed_mechanic_cost"], 0.75)
        self.assertEqual(result["unique_total"], 1.5)
        self.assertEqual(sum(result[k] for k in ("direct", "shared_multi_mechanic_cost",
                                                "unattributed_mechanic_cost")), result["unique_total"])
        links = {r["run"]["value"]: r for r in result["links"]}
        first = links["r1"]
        self.assertEqual([first[k]["value"] for k in ("contributor", "model", "pr", "commit")],
                         ["tester", "demo", ["11"], ["1"*40]])
        builds = first["build_manifest"]["value"]
        self.assertEqual([b["build"]["value"] for b in builds], ["build-1", "build-2"])
        self.assertEqual(builds[1]["playtest_signal"][0]["value"], "latency")
        self.assertEqual(links["r2"]["build_manifest"]["value"][0]["playtest_signal"][0]["value"], "balance")

    def test_13_cross_activation(self):
        dev, game = "dev_analytics", "game_playtest_telemetry"
        metric = dict(metric_id="cross.mechanic_cost", cross_system=True, required_sources=[dev, game],
                      activated_at="2026-03-03T00:00:00Z")
        sources = {dev: dict(activated_at="2026-03-01T00:00:00Z")}
        pending = activation_info(metric, {}, sources)
        self.assertEqual((pending["status"], pending["missing_sources"]), ("awaiting_activation", [game]))
        sources[game] = dict(activated_at=AT)
        self.assertEqual(activation_info(metric, {}, sources)["effective_metric_start"], AT)
        for stamp, expected in [(BEFORE, False), (AT, True)]:
            row = event("playtest_signal", source_id=game, occurred_at=stamp)
            self.assertEqual(act.is_event_eligible(row, metric, {}, sources)[0], expected)

    def test_14_missing_manifest_preserves_cost(self):
        result = self.cross_fixture()
        self.assertTrue(result["manifest_gap"])
        missing, = [link for link in result["links"] if link["build_manifest"]["link_status"] == "missing"]
        self.assertEqual((missing["run"]["value"], missing["cost"]["value"]), ("r3", 0.75))

    def test_15_enrollment_and_automatic_session(self):
        self.command("init", "--enroll", "--contributor", "tester", "--machine", "laptop")
        sources = act.load_sources(self.state)["sources"].values()
        enrolled, = [s for s in sources if s["contributor"] == "tester"]
        self.assertTrue(enrolled["activated_at"])
        pointer = hooks.ensure_active_session(self.root, contributor="tester")
        self.assertTrue(Path(pointer["session_path"]).is_file())
        self.assertEqual(hooks.ensure_active_session(self.root), pointer)
        hooks.save_active_session_pointer(self.root, **dict(pointer, parent_run_id="parent"))
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools/log_session.py"), "--root", str(self.root),
             "add-task", "--task-id", "42", "--title", "Smoke", "--role", "qa-tester",
             "--model", "demo", "--effort", "medium"], cwd=self.root, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        child, = select(self.queue.pending(), "agent_run")
        self.assertEqual((child["session_id"], child["parent_run_id"]), (pointer["session_id"], "parent"))

    def test_16_outage_restart_and_lost_ack(self):
        ids = [self.queue.enqueue(event(task_id=n)) for n in [1, 2]]
        team = self.paths.team_events_dir
        with patch("tools.dev_analytics.storage._deliver", side_effect=ConnectionError):
            with self.assertRaises(ConnectionError):
                self.queue.flush_to_team_store(team)
        lost = OutboxQueue(self.local).flush_to_team_store(team, simulate_ack_loss=True)
        self.assertEqual((lost["pending"], lost["inserted"]), (2, 2))
        result = OutboxQueue(self.local).flush_to_team_store(team)
        self.assertEqual((result["pending"], result["duplicated"]), (2, 2))
        self.assertCountEqual(self.delivered(), ids)

    def test_17_coverage_and_partial_statistics(self):
        write_json(self.logs / "missing.json", dict(contributor="tester", date="2026-03-05"))
        rows = [event("session_start", session_id="open")]
        with AnalyticsStore(self.paths) as store:
            store.upsert_events([event(occurred_at="invalid")])
            coverage = compute_coverage(self.paths, rows, {}, store=store)
        gap, = coverage["gaps"]
        self.assertEqual(gap["gap_classification"], "confirmed_gap")
        self.assertTrue({"source_not_connected", "open_sessions", "rejected_events", "missing_records"}
                        <= set(gap["reasons"]))
        self.assertEqual((gap["unclosed_sessions"], gap["rejected_events"], gap["missing_records"]), (1, 1, 1))
        agents, costs = compute_agents_costs(normalize([event("agent_run", run_id="r", tokens={"input": 8})]))
        self.assertEqual((agents["runs"], costs["input"], costs["completeness"]["reasoning"]),
                         (1, 8, "unavailable"))

    def test_18_bundle_and_repeated_sync(self):
        ids = [self.queue.enqueue(event(task_id=n)) for n in [1, 2]]
        bundle = str(self.root / "transfer.json")
        self.command("sync", "--export-bundle", bundle)
        for _ in range(2):
            self.command("sync", "--import-bundle", bundle)
            self.command("sync")
        self.assertCountEqual(self.delivered(), ids)
        self.assertEqual(len(self.queue.pending()), 2)
