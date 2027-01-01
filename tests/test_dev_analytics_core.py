"""Hermetic analytics tests. Only the historical compatibility probe reads real logs."""
import sys
sys.dont_write_bytecode = True

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]

from tools.dev_analytics import cli, security
# Pipeline collectors import standalone scripts from tools.
with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
    from tools.dev_analytics.collectors.pipeline import github_collector
from tools.dev_analytics.collectors.sessions import collect_session_logs
from tools.dev_analytics.collectors.t3_collector import collect_t3_telemetry
from tools.dev_analytics.constants import DEV_REPO_ID, format_utc, make_event_id
from tools.dev_analytics.metrics import normalize
from tools.dev_analytics.metrics.engine import compute_snapshot
from tools.dev_analytics.metrics.incidents import compute_incidents
from tools.dev_analytics.metrics.progress import compute_progress
from tools.dev_analytics.storage import AnalyticsPaths, AnalyticsStore, OutboxQueue, write_json

AT = "2026-03-05T00:00:00Z"
AFTER = "2026-03-05T00:00:01Z"
BEFORE = "2026-03-04T23:59:59Z"


def event(kind="task_event", **fields):
    return dict(dict(event_type=kind, contributor="tester", source_id="session_logs",
                     repository_id=DEV_REPO_ID, occurred_at=AT, task_id=42), **fields)


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.local = self.root / "local"
        self.paths = AnalyticsPaths(self.root, self.root / "base", self.state, self.local)
        self.queue = OutboxQueue(self.local)
        self.logs = self.root / "logs/sessions"
        self.enterContext(patch.dict(os.environ, DEV_ANALYTICS_LOCAL_DIR=str(self.local),
                                     DEV_ANALYTICS_DISABLE_HOOKS="0"))

    def command(self, *args, expected=0):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            code = cli.main([*args, "--state-dir", str(self.state), "--local-dir", str(self.local)])
        self.assertEqual(code, expected, (args, stream.getvalue()[:500]))
        return stream.getvalue()

    def delivered(self):
        return [json.loads(line)["event_id"] for f in self.paths.team_events_dir.glob("*/*.jsonl")
                for line in f.read_text("utf-8").splitlines()]


class CoreTests(Sandbox):
    def test_validate_payload_and_json_collector_errors(self):
        self.command("init", "--contributor", "tester", "--machine", "lab")
        path = self.state / "events/tester/test.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        for status in ("done", "", [], None):
            path.write_text(json.dumps(event(event_id="one", schema_version=1, received_at=AT,
                                             payload=dict(status=status))), encoding="utf-8")
            result = json.loads(self.command("validate", "--json", expected=0 if status else 1))
            self.assertEqual(result["ok"], bool(status))
        errors = [dict(collector="github", error="ValueError")]
        with patch.object(cli, "_run_collect", return_value=dict(errors=errors)):
            self.assertEqual(json.loads(self.command("metrics", "--json", "--collect"))["collector_errors"], errors)

    def test_live_session_and_shard_have_one_identity(self):
        from tools.dev_analytics.metrics.agents_costs import compute_agents_costs
        with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]), redirect_stdout(io.StringIO()):
            import log_session
            import session_events
            sid = "2026-03-05_tester_M1_case"
            path = self.logs / (sid + ".json")
            write_json(path, dict(schema_version=2, date=AT[:10], contributor="tester",
                                  milestone="M1", session_id=sid, tasks=[]))
            with patch.object(log_session, "estimate_cost_usd", return_value=1.25):
                self.assertEqual(log_session.main(["add-task", "--session", str(path), "--task-id", "42",
                    "--title", "test", "--role", "orchestrator", "--model", "test", "--effort", "high",
                    "--tokens-in", "12", "--tokens-out", "5"]), 0)
            self.assertEqual(log_session.main(["add-event", "--session", str(path), "--type", "claim"]), 0)
            self.assertTrue(session_events.emit_event(dict(type="friction", details=dict(
                kind="tool", where="test", what="delay")), path))
            with patch("session_usage.bind", return_value=("not_installed", None)):
                self.assertEqual(log_session.main(["finish", "--session", str(path), "--stop-reason", "done"]), 0)
            self.assertEqual(json.loads(path.read_bytes())["t3"], {"status": "not_installed"})
            log_session.validate_log("logs/sessions/" + path.name, path.read_bytes())
        live = self.queue.pending()
        self.assertEqual(len(live), 5)
        self.queue.flush_to_team_store(self.paths.team_events_dir)
        primary, _ = collect_session_logs(self.logs)
        both, errors = collect_session_logs(self.logs, include_team_events_dir=self.paths.team_events_dir)
        self.assertFalse(errors)
        self.assertEqual(len(primary), len(both))
        self.assertEqual({r["unique_key"] for r in live}, {r["unique_key"] for r in primary[1:]})
        with AnalyticsStore(self.paths) as store:
            self.assertEqual(store.upsert_events(primary)["inserted"], 6)
            self.assertEqual(store.upsert_events(live)["duplicated"], 5)
            self.assertEqual(store.upsert_events(both)["duplicated"], 6)
            agents, costs = compute_agents_costs(normalize(store))
        self.assertEqual((agents["runs"], costs["total"], costs["api_equivalent"]), (1, 17, 1.25))

    def test_github_sources_and_main_branch(self):
        run = dict(id=8, head_sha="abc", created_at=AT, updated_at=AFTER, name="checks",
                   head_branch="main", event="push", html_url="https://github.com/org/repo/actions/runs/8",
                   status="completed", conclusion="failure")
        mock = {"issues": [dict(number=7, created_at=BEFORE, closed_at=AT, updated_at=AFTER)],
                "pulls": [], "actions/runs": dict(workflow_runs=[run]),
                "actions/runs/8/jobs": dict(jobs=[dict(id=1, completed_at=AFTER)]),
                "commits/abc/check-runs": dict(check_runs=[dict(id=2, completed_at=AFTER)])}
        rows, _ = github_collector.collect_github(DEV_REPO_ID, runner=mock)
        *ci, issue = normalize(rows)
        self.assertEqual((issue["source_id"], issue["created_at"], issue["closed_at"]),
                         ("github_issues", BEFORE, AT))
        self.assertEqual(len(ci), 3)
        for row in ci:
            self.assertEqual((row["source_id"], row["branch"], row["trigger"], row["workflow_name"],
                              row["run_url"], row["completed_at"]),
                             ("github_actions", "main", "push", "checks", run["html_url"], AFTER))
        self.assertTrue(compute_incidents(ci)["red_main"])

    def test_report_timestamps_and_boolean_status(self):
        from tools.dev_analytics.collectors.reports_collector import collect_local_reports
        root = self.root / "Reports"
        write_json(root / "check.json", dict(finished_utc=AFTER, ok=True))
        write_json(root / "runs/a/check.json", dict(ok=False))
        (root / "test.log").write_text("error CS1234", encoding="utf-8")
        for path in (root / "runs/a/check.json", root / "test.log"):
            os.utime(path, (0, 946684800))
        rows = collect_local_reports(self.root)
        self.assertEqual(rows, collect_local_reports(self.root))
        self.assertEqual({r["payload"]["status"]: r["occurred_at"] for r in rows},
                         dict(passed=AFTER, failed="2000-01-01T00:00:00Z", completed="2000-01-01T00:00:00Z"))

    def test_stop_reason_closes_session(self):
        write_json(self.logs / "closed.json", dict(date=AT[:10], swarm=dict(stop_reason="done"),
                   swarm_events=[dict(at=AFTER), dict(at=AT)]))
        write_json(self.logs / "empty.json", dict(date=AT[:10], swarm=dict(stop_reason="done")))
        rows, errors = collect_session_logs(self.logs)
        self.assertFalse(errors)
        self.assertEqual({r["session_id"]: (r["occurred_at"], r["payload"]["status"]) for r in rows
                          if r["event_type"] == "session_finish"},
                         dict(closed=(AFTER, "done"), empty=("2026-03-05T23:59:59Z", "done")))

    def test_missing_categories_and_observed_zero(self):
        from tools.dev_analytics.reports import _kpis
        from tools.dev_analytics.metrics.git_pr_team import compute_team, compute_git_pr
        self.assertTrue(all(k["value"] is None for k in _kpis([])))
        pending = dict(status="awaiting_activation")
        kpis = _kpis([dict(kind=k) for k in ("agent_run", "pr", "incident")],
                     dict(agents=pending, git_pr=dict(pr=pending), ci_incidents=pending))
        self.assertTrue(all(k["value"] is None for k in kpis))
        self.assertIsNone(compute_incidents([])["errors"])
        self.assertIsNone(compute_incidents([])["compile_errors"])
        self.assertEqual(compute_incidents([event("ci_job", conclusion="success")])["errors"], 0)
        for key in ("launch_failures", "merge_conflicts"):
            self.assertIsNone(compute_team([])[key])
            self.assertEqual(compute_team([event("swarm_event", action="claim")])[key], 0)
        comments = [dict(comment_id=1)] * 2
        _, pr = compute_git_pr([event("pr_event", repository_id=r, pr_id=1, comments=comments)
                                for r in ("a", "b")])
        self.assertEqual(pr["comments"]["count"], 2)


    def test_v1_v2_midnight_and_rebuild(self):
        write_json(self.logs / "legacy.json", dict(schema_version=1, date="2026-03-05",
                   tasks=[dict(task_id=1, tools_used=["check"])]))
        write_json(self.logs / "new.json", dict(schema_version=2, date="2026-03-05",
                   session_id="modern", started_at="2026-03-05T01:59:59+02:00",
                   tasks=[dict(task_id=42, runs=[dict(at="2026-03-05T23:00:00-05:00")])]))
        rows, errors = collect_session_logs(self.logs)
        self.assertFalse(errors)
        self.assertEqual({r["session_id"] for r in rows}, {"legacy", "modern"})
        by_kind = {r["event_type"]: r for r in rows}
        self.assertEqual(by_kind["tool_usage"]["occurred_at"], AT)
        self.assertEqual(by_kind["session_start"]["occurred_at"], BEFORE)
        self.assertEqual(by_kind["agent_run"]["occurred_at"], "2026-03-06T04:00:00Z")
        for kind in ("session_start", "agent_run"):
            self.assertTrue(by_kind[kind]["payload"]["crosses_midnight_utc"])
        with AnalyticsStore(self.paths) as store:
            self.assertEqual(store.upsert_events(rows)["inserted"], 6)
            ids = {e["event_id"] for e in normalize(store)}
            fresh, _ = collect_session_logs(self.logs)
            self.assertEqual(store.upsert_events(fresh)["duplicated"], 6)
            store.upsert_events([event(task_id=99)])
            self.assertEqual(store.rebuild_from_sources(fresh)["inserted"], 6)
            self.assertEqual({e["event_id"] for e in normalize(store)}, ids)

    def test_local_session_ids_are_case_insensitive(self):
        for sid in ("a", "A"):
            write_json(self.logs / ("first.json" if sid == "a" else "second.json"),
                       dict(session_id=sid, date="2026-12-11"))
        rows, diagnostics = collect_session_logs(root=self.root)
        self.assertEqual(len(rows), 1)
        self.assertIn("conflict", diagnostics[0]["error"])

    def test_real_sessions_read_only(self):
        logs = ROOT / "logs/sessions"
        original = {f: f.read_bytes() for f in logs.glob("*.json")}
        rows, diagnostics = collect_session_logs(logs)
        self.assertTrue(rows, diagnostics[:2])
        starts = {r["session_id"] for r in rows if r["event_type"] == "session_start"}
        versions = set()
        for path, content in original.items():
            self.assertEqual(path.read_bytes(), content)
            data = json.loads(content.decode("utf-8-sig"))
            if data.get("date"):
                self.assertIn(data.get("session_id") or path.stem, starts)
                versions.add(data.get("schema_version", 1))
                if (data.get("swarm") or {}).get("stop_reason"):
                    self.assertTrue(any(r["event_type"] == "session_finish" and
                                        r["session_id"] == (data.get("session_id") or path.stem) for r in rows))
        self.assertTrue({1, 2} <= versions, versions)

    def test_identity_is_stable_across_utc_offsets(self):
        ids = {make_event_id("session_logs", "task_event", DEV_REPO_ID, "42", format_utc(t))
               for t in [AT, "2026-03-05T02:00:00+02:00", "2026-03-04T19:00:00-05:00"]}
        self.assertEqual(len(ids), 1)
        self.assertEqual(self.queue.enqueue(event(received_at=AT)), self.queue.enqueue(event(received_at=AFTER)))

    def test_corrupt_records_do_not_hide_valid_neighbors(self):
        write_json(self.logs / "missing.json", {})
        (self.logs / "bad.json").write_text("{", encoding="utf-8")
        team = self.paths.team_events_dir / "tester"
        team.mkdir(parents=True)
        (team / "a.jsonl").write_text("broken\n" + json.dumps(event()) + "\n[]", encoding="utf-8")
        rows, errors = collect_session_logs(self.logs, include_team_events_dir=team.parent)
        self.assertEqual(rows, [event()])
        self.assertCountEqual([e["error"] for e in errors],
                              ["invalid_event"] * 2 + ["invalid_or_unreadable_session"] * 2)
        with AnalyticsStore(self.paths) as store:
            self.assertEqual(store.upsert_events([{}, event(occurred_at="bad"), *rows]),
                             dict(inserted=1, rejected=2, duplicated=0))

    def test_offline_and_missing_caches(self):
        outage = Mock(side_effect=OSError("offline"))
        for kwargs in [dict(offline=True), dict(runner=outage)]:
            rows, meta = github_collector.collect_github(DEV_REPO_ID, cache_dir=self.local, **kwargs)
            self.assertEqual((rows, meta["status"]), ([], "unavailable"))
        self.assertTrue(outage.called)
        rows, meta = collect_t3_telemetry(t3_data_dirs=[self.local], limits_runner=Mock(side_effect=TimeoutError))
        self.assertEqual((rows, meta["status"]), ([], "unavailable"))

    def test_production_filter(self):
        rows = [event("session_start", occurred_at="2026-12-10T00:00:00Z", session_id=str(i), session_schema_version=1, **flags)
                for i, flags in enumerate([{}, dict(is_synthetic=True), dict(environment="test")])]
        snapshot = compute_snapshot(rows, self.paths)
        self.assertEqual({e["session_id"] for e in snapshot["records"]}, {"0"})
        for row in rows[1:]:
            self.queue.enqueue(row)
        with self.assertRaises(ValueError):
            self.queue.flush_to_team_store(self.paths.team_events_dir)
        self.assertFalse(self.delivered())

    def test_fail_closed_and_redaction(self):
        values = ["ghp_" + "a"*36, "sk-" + "b"*40, "AKIA" + "C"*16,
                  "-----BEGIN " + "PRIVATE KEY-----\nabc\n-----END " + "PRIVATE KEY-----",
                  "Cookie: sessionid=abc", "password=hunter", r"C:\Users\Example\file",
                  "/home/Example/file", "/Users/Example/file"]
        for raw in [dict(note=v) for v in values] + [{k: "private words"} for k in
                                                    ("prompt", "transcript", "raw_prompt", "password", "cookies")]:
            with self.subTest(key=list(raw)):
                nested = {"payload": [raw], "safe": 7}
                with self.assertRaises(ValueError):
                    security.validate_safe_export(nested)
                clean = security.redact_value(nested)
                security.validate_safe_export(clean)
                self.assertEqual(clean["safe"], 7)
                self.assertNotIn(next(iter(raw.values())), str(clean))

    def test_processes_share_outbox_and_team_store(self):
        # Two writers per worktree, two independent queues, one common delivery directory.
        script = """
import sys
from pathlib import Path
from tools.dev_analytics.storage import OutboxQueue, file_lock
root, worker = Path(sys.argv[1]), int(sys.argv[2])
queue = OutboxQueue(root / str(worker % 2))
for i in range(4):
    with file_lock(root / 'counter'):
        path = root / 'counter' / 'count'
        path.write_text(str(int(path.read_text() if path.exists() else '0') + 1))
    queue.enqueue(dict(event_type='task_event', source_id='cli_hook', contributor='tester',
                       occurred_at='2026-03-05T00:00:00Z', task_id=worker*4+i+1))
queue.flush_to_team_store(root / 'state/events')
"""
        workers = []
        try:
            for i in range(4):
                proc = subprocess.Popen(
                    [sys.executable, "-B", "-c", script, str(self.root), str(i)], cwd=ROOT,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
                workers.append(proc)
            for child in workers:
                _, err = child.communicate(timeout=7)
                self.assertEqual(child.returncode, 0, err)
        finally:
            for child in workers:
                if child.poll() is None:
                    child.kill()
                    try:
                        child.communicate(timeout=5)
                    except (subprocess.TimeoutExpired, ValueError):
                        child.wait(timeout=5)
                else:
                    child.wait(timeout=5)
                if child.stderr is not None and not child.stderr.closed:
                    child.stderr.close()
        self.assertEqual((self.root / "counter/count").read_text(), "16")
        self.assertEqual(len(self.delivered()), 16)
        self.assertEqual(len(set(self.delivered())), 16)

    def test_runs_checks_attempts_errors_and_incidents(self):
        workflow = event("ci_workflow_run", run_id="w", branch="main", conclusion="failure")
        check = dict(workflow, event_type="check_run", check_id="c", check_name="build",
                     errors=["missing assembly", "network timeout"])
        passed = dict(check, occurred_at=AFTER, branch="feature", pr_id=5, conclusion="success", run_id="pr")
        rows = [workflow, workflow, dict(workflow, run_attempt=2), check, check,
                dict(check, run_attempt=2, errors=["missing assembly"]), passed]
        ci = compute_incidents(rows)
        self.assertEqual((ci["workflows"], ci["reruns"], ci["checks"]), (2, 1, 3))
        self.assertEqual((ci["errors"], len(ci["incidents"]), ci["repeats"]), (3, 2, 1))
        self.assertFalse(any(i["resolved_on_main"] for i in ci["incidents"]))
        ci = compute_incidents(rows + [dict(passed, branch="main", pr_id=None, run_id="fixed")])
        self.assertTrue(all(i["resolved_on_main"] for i in ci["incidents"]))

    def test_one_task_multiple_attempts(self):
        rows = normalize([event(), event("agent_run", run_id="a", attempt=1),
                          event("agent_run", run_id="b", attempt=2)])
        stats = compute_progress(rows)["tasks"]
        self.assertEqual([stats[k] for k in ("unique_tasks", "agent_runs", "attempts", "retries")], [1, 2, 2, 1])

    def test_file_lock_seeks_to_zero_on_windows(self):
        import types
        from tools.dev_analytics import storage
        positions = []
        lock_file = self.root / "lockdir" / ".analytics.lock"
        lock_file.parent.mkdir(parents=True)
        lock_file.write_bytes(b"existing-content")

        fake_msvcrt = types.SimpleNamespace(
            LK_LOCK=1,
            LK_NBLCK=2,
            LK_UNLCK=0,
            locking=lambda fd, mode, size: positions.append((mode, os.lseek(fd, 0, os.SEEK_CUR), size)),
        )
        fake_os = types.SimpleNamespace(name="nt")
        with patch.object(storage, "os", fake_os), patch.dict(sys.modules, {"msvcrt": fake_msvcrt}):
            with storage.file_lock(lock_file.parent):
                pass
        self.assertEqual(positions, [(1, 0, 1), (0, 0, 1)])

    def test_validate_handles_unicode_line_separators(self):
        self.command("init", "--contributor", "tester", "--machine", "lab")
        path = self.state / "events/tester/unicode_sep.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        row = event(event_id="u1", schema_version=1, received_at=AT,
                    payload=dict(status="done", note="a\u2028b\u2029c"))
        path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        result = json.loads(self.command("validate", "--json", expected=0))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["events"], 1)

    def test_normalize_missing_event_type_raises_value_error(self):
        from tools.dev_analytics import storage
        with self.assertRaises(ValueError):
            storage._normalize({})
        with self.assertRaises(ValueError):
            storage._normalize({"event_type": "no_such_event"})
