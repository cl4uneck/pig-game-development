"""Collectors use disposable repositories, recorded responses and local provider metadata."""
import json
import io
import os
from contextlib import redirect_stderr
from unittest.mock import patch
import sqlite3
import subprocess
from contextlib import closing

from tests.test_dev_analytics_core import AFTER, AT, BEFORE, ROOT, Sandbox, event
from tools.dev_analytics import activation, security
from tools.dev_analytics.metrics.engine import compute_snapshot
from tools.dev_analytics.metrics.cross_link import compute_cross_analytics
from tools.dev_analytics.metrics.progress import compute_progress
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
                                   *args], cwd=path, capture_output=True, text=True, check=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()

        git("init", "-b", "main")
        (path / "sample.py").write_text("x = 1\n", encoding="utf-8")
        git("add", "sample.py")
        git("commit", "-m", name)
        return path, git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=test@example.org",
                               "-c", "commit.gpgsign=false", *args], cwd=self.root,
                              capture_output=True, text=True, check=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()

    def test_session_branch_without_checkout_feeds_all_readers(self):
        from tools.dev_analytics.collectors.pipeline import run_collection
        from tools.dev_analytics.metrics.coverage_doctor import _evidence
        from tools.dev_analytics.metrics.engine import _session_versions
        self.git("init", "-b", "main")
        self.git("commit", "--allow-empty", "-m", "init")
        self.git("switch", "--orphan", "session-logs")
        write_json(self.logs / "remote.json", dict(session_id="remote", schema_version=1,
                   contributor="tester", date="2026-12-10"))
        self.git("add", "logs/sessions")
        self.git("commit", "-m", "session")
        self.git("switch", "main")
        self.assertFalse((self.logs / "remote.json").exists())
        with AnalyticsStore(self.paths) as store:
            summary = run_collection(self.paths, store, offline=True, include_github=False, include_git=False,
                                     include_quality=False, include_reports=False, include_t3=False)
            self.assertEqual(summary["collectors"]["sessions"]["count"], 1, summary["errors"])
        self.assertEqual(_session_versions(self.paths), {("tester", "remote"): 1})
        evidence, errors = _evidence(self.paths)
        self.assertFalse(errors)
        self.assertIn(("session_id", "remote"), evidence["tester", "session_logs"])

    def test_sync_requires_published_shard_and_confirms_only_published_ids(self):
        self.git("init", "-b", "main")
        first = self.queue.enqueue(event())
        for _ in range(2):
            result = json.loads(self.command("sync", "--json"))["flush"]
            self.assertEqual((result["confirmed"], result["pending"]), (0, 1))
        self.assertFalse(self.queue.receipts_path.exists())
        bundle = self.root / "export.json"
        self.command("sync", "--export-bundle", str(bundle))
        self.assertEqual(json.loads(bundle.read_text())["events"][0]["event_id"], first)
        self.git("add", "state/events/tester")
        self.git("commit", "-m", "publish")
        self.assertEqual(json.loads(self.command("sync", "--json"))["pending"], 1)
        self.git("remote", "add", "origin", str(self.root))
        self.git("fetch", "origin", "main")
        second = self.queue.enqueue(event(task_id=43))
        result = json.loads(self.command("sync", "--json"))["flush"]
        self.assertEqual((result["confirmed"], result["pending"]), (1, 1))
        self.assertEqual([e["event_id"] for e in self.queue.pending()], [second])
        self.assertEqual(list(json.loads(self.queue.receipts_path.read_text())), [first])
        self.assertCountEqual(self.delivered(), [first, second])
        self.git("add", "state/events/tester")
        self.git("commit", "-m", "publish second")
        self.git("fetch", "origin", "main")
        self.assertEqual(json.loads(self.command("sync", "--json"))["pending"], 0)

    def test_enrollment_and_private_fields_before_storage(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.command("init", "--enroll", "--contributor", "tester")
        self.command("init", "--enroll", "--contributor", "tester", "--machine", "192.0.2.1", expected=1)
        self.assertFalse(self.local.exists() or self.state.exists())
        for value in ("192.0.2.1", "[2001:db8::1]:443", "::1", "x%40example.org"):
            with self.assertRaises(ValueError):
                security.validate_safe_export({"notes": value})
            raw = event(payload={"notes": value})
            self.queue.enqueue(raw)
            with AnalyticsStore(self.paths) as store:
                store.upsert_events([raw])
                self.assertNotIn(value, str(normalize(store)))
            self.assertNotIn(value, self.queue.outbox_path.read_text())
        self.command("sync")
        self.assertNotIn("192.0.2.1", next(self.paths.team_events_dir.glob("*/*.jsonl")).read_text())

    def test_errors_are_classified_before_sqlite(self):
        root = self.root / "Reports"
        write_json(root / "check.json", dict(ok=False, error="private error"))
        (root / "compiler.log").write_text("error CS1001: private error")
        (root / "result.trx").write_text(
            '<TestRun><UnitTestResult testName="Smoke" outcome="Failed"><Output><ErrorInfo>'
            '<Message>private error 192.0.2.1</Message></ErrorInfo></Output></UnitTestResult></TestRun>')
        rows = collect_local_reports(self.root)
        with AnalyticsStore(self.paths) as store:
            self.assertEqual(store.upsert_events(rows)["inserted"], 3)
            saved = normalize(store)
        self.assertNotIn("private error", str(saved))
        self.assertNotIn("192.0.2.1", str(saved))
        error = next(e for e in saved if "tests" in e)["tests"][0]["errors"][0]
        self.assertEqual(set(error), {"category", "signature"})
        self.assertEqual(len(error["signature"]), 64)

    def test_manifest_minimum_diagnostics_and_immutable_export(self):
        dev, _ = self.repository("dev")
        base, _ = self.repository("base")
        out = self.state / "manifests"
        def export(version):
            return export_build_manifest(dev, base, build_id="demo", game_version=version, out_dir=out)
        first = export("1.0")
        with patch("tools.dev_analytics.collectors.manifest.now_utc", return_value=AT):
            self.assertEqual(export("1.0"), first)
        with self.assertRaises(ValueError):
            export("1.1")
        self.assertEqual(load_manifests(out), [first])
        minimum = {k: v for k, v in first.items() if k not in ("linked_tasks", "mechanic_ids", "linked_prs")}
        write_json(out / "demo.json", minimum)
        self.assertEqual(validate_manifest(minimum), [])
        for notes in ("192.0.2.1", "2001:db8::1", "name@example.org"):
            self.assertIn("unsafe manifest", validate_manifest(dict(minimum, notes=notes)))
        write_json(out / "bad.json", dict(minimum, created_at="bad"))
        self.assertEqual(load_manifests(out), [first])
        listing = self.command("manifest", "list")
        self.assertIn("demo", listing)
        self.assertIn("invalid created_at", listing)
        with AnalyticsStore(self.paths) as store:
            store.conn.execute("INSERT INTO manifests(build_id,payload_json) VALUES('bad','{')")
            snap = compute_snapshot(store, self.paths)
        self.assertEqual(len(snap["coverage"]["manifest_errors"]), 2)
        self.assertFalse(snap["coverage"]["report_complete"])

    def test_manifest_export_checks_all_output_names_under_same_directory(self):
        directory = self.state / "manifests"
        original, other = directory / "z.json", directory / "a.json"
        with patch("tools.dev_analytics.collectors.manifest.subprocess.run") as run:
            run.return_value.stdout = "a" * 40
            args = ("manifest", "export", "--build-id", "demo", "--game-version")
            self.command(*args, "1.0", "--out", str(original))
            before = original.read_bytes()
            self.command(*args, "1.1", "--out", str(other), expected=1)
            self.command(*args, "1.1", expected=1)
            self.command(*args, "1.0", "--out", str(original))
        self.assertEqual(list(directory.glob("*.json")), [original])
        self.assertEqual(original.read_bytes(), before)
        self.assertIn("1.0", self.command("manifest", "list"))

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

    def test_pr_uses_issue_scope_and_reaches_build_and_lifecycle(self):
        sha = "a" * 40
        body = 'Closes #42\n\n<!-- swarm:pr {"task_id":"demo","issue":42} -->'
        mock = {"issues": [dict(number=42, created_at=BEFORE, updated_at=AFTER, state="closed")],
                "pulls": [dict(number=43, body=body, updated_at=AT, merged_at=AT, merge_commit_sha=sha),
                          dict(number=44, updated_at=AT, body='<!-- swarm:pr {"issue":0} -->'),
                          dict(number=45, updated_at=AT, closingIssuesReferences={"nodes": [{"number":42}]})]}
        rows, _ = collect_github(DEV_REPO_ID, runner=mock)
        with AnalyticsStore(self.paths) as store:
            store.upsert_events(rows)
            events = normalize(store)
        prs = {int(e["pr_id"]): e for e in select(events, "pr_event")}
        key = select(events, "task_event")[0]["task_key"]
        self.assertEqual(prs[43]["task_key"], key)
        self.assertEqual(prs[45]["task_key"], key)
        self.assertIsNone(prs[44].get("task_key"))
        events.append(event("ci_workflow_run", commit_sha=sha, branch="main", conclusion="success",
                            occurred_at=AFTER, completed_at=AFTER))
        progress = compute_progress(events, effective_start=BEFORE, cutoff=AFTER)
        self.assertEqual(progress["observations"][0]["times"]["main_verification"], 1)
        result = compute_cross_analytics(events, [dict(repository_id=DEV_REPO_ID, task_key=key, run_id="r")],
                                         [dict(build_id="demo", repo_commits={DEV_REPO_ID:sha})])
        self.assertEqual(result["links"][0]["build_manifest"]["link_status"], "confirmed")

    def test_pr_without_marker_fetches_confirmed_links_from_graphql(self):
        queries = []
        def runner(args, body):
            path = args[-1].split("?")[0].removeprefix(f"repos/{DEV_REPO_ID}/")
            if path == "pulls":
                data = [dict(number=n, updated_at=AT) for n in range(43, 48)]
            elif path == "pulls/43":
                data = dict(body='<!-- swarm:pr {"issue":41} -->')
            elif path == "graphql":
                request = json.loads(body)
                queries.append(request)
                number = request["variables"]["number"]
                if number == 47:
                    return 1, "HTTP/2.0 403 Forbidden\r\n\r\n{}", ""
                repo = BASE_REPO_ID if number == 45 else DEV_REPO_ID
                nodes = [dict(number=i, repository=dict(nameWithOwner=repo))
                         for i in ([42, 49] if number == 46 else [42])]
                pr = dict(closingIssuesReferences=dict(nodes=nodes, pageInfo=dict(hasNextPage=False)))
                data = dict(data=dict(repository=dict(pullRequest=pr)))
            elif path in {f"pulls/{n}" for n in range(44, 48)}:
                data = dict(body="Closes #42")
            else:
                data = []
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(data), ""

        rows, meta = collect_github(DEV_REPO_ID, runner=runner, max_runs=0)
        self.assertEqual(meta["status"], "available")
        self.assertEqual([q["variables"]["number"] for q in queries], [44, 45, 46, 47])
        self.assertTrue(all("closingIssuesReferences" in q["query"] for q in queries))
        self.assertEqual({r["pr_id"]: r["task_key"] for r in rows},
                         {43: DEV_REPO_ID + "#41", 44: DEV_REPO_ID + "#42", 45: None, 46: None, 47: None})
        # A retry can fill the link even when GitHub has not changed the PR's updated_at.
        linked = next(row for row in rows if row["pr_id"] == 44)
        missing = dict(linked, issue_id=None, task_key=None,
                       payload=dict(linked["payload"], issue_link_checked=False))
        with AnalyticsStore(self.paths) as store:
            store.upsert_events([missing, linked, missing])
            self.assertEqual([e["task_key"] for e in normalize(store)], [DEV_REPO_ID + "#42"])

    def test_pr_link_survives_graphql_failure_until_confirmed_change(self):
        pr = dict(number=44, updated_at=AT)
        links = [42]

        def runner(args, body):
            path = args[-1].split("?")[0].removeprefix(f"repos/{DEV_REPO_ID}/")
            data = [pr] if path == "pulls" else []
            if path == "graphql":
                if links is None:
                    return 1, "HTTP/2.0 403 Forbidden\r\n\r\n{}", ""
                nodes = [dict(number=n, repository=dict(nameWithOwner=DEV_REPO_ID)) for n in links]
                refs = dict(closingIssuesReferences=dict(nodes=nodes, pageInfo=dict(hasNextPage=False)))
                data = dict(data=dict(repository=dict(pullRequest=refs)))
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(data), ""

        options = dict(cache_dir=self.local, ttl_sec=0, max_runs=0)
        with AnalyticsStore(self.paths) as store:
            def refresh():
                rows, meta = collect_github(DEV_REPO_ID, runner=runner, **options)
                self.assertEqual(meta["status"], "available")
                store.upsert_events(rows)
                row, = normalize(store)
                cached, _ = collect_github(DEV_REPO_ID, offline=True, **options)
                store.rebuild_from_sources(cached)
                rebuilt, = normalize(store)
                for field in ("task_key", "issue_id", "merged_at"):
                    self.assertEqual(rebuilt.get(field), row.get(field), field)
                return row
            self.assertEqual(refresh()["task_key"], DEV_REPO_ID + "#42")
            pr.update(updated_at=AFTER, merged_at=AFTER)
            links = None
            row = refresh()
            self.assertEqual(row["merged_at"], AFTER)
            self.assertEqual((row.get("task_key"), row.get("issue_id")), (DEV_REPO_ID + "#42", "42"))
            for links, expected in [([43], "#43"), ([42, 43], None), ([42], "#42"), ([], None)]:
                row = refresh()
                self.assertEqual(row.get("task_key"), DEV_REPO_ID + expected if expected else None)

    def test_issue_timeline_survives_late_poll_and_rebuild(self):
        created, closed, reopened, comment = (f"2026-03-0{d}T12:00:00Z" for d in range(4, 8))
        issue = dict(number=42, created_at=created, state="closed", closed_at=closed,
                     updated_at=closed, milestone=dict(title="M2"))
        timeline = [dict(id=101, event="closed", created_at=closed)]
        fixtures = {"issues": [issue], "issues/42/timeline": timeline}
        with AnalyticsStore(self.paths) as store:
            store.upsert_events(collect_github(DEV_REPO_ID, runner=fixtures)[0])
            issue.update(state="open", closed_at=None, updated_at=comment)
            timeline.extend([dict(id=102, event="reopened", created_at=reopened),
                             dict(id=103, event="commented", created_at=comment)])
            rows, _ = collect_github(DEV_REPO_ID, runner=fixtures)
            for ingest in (store.upsert_events, store.rebuild_from_sources):
                ingest(rows)
                self.assertEqual(store.upsert_events(rows)["duplicated"], 3)
                result = compute_progress(normalize(store), cutoff=comment)
                tasks = result["tasks"]
                self.assertEqual((tasks["completed"], tasks["reopened"]), (0, 1))
                for series in (tasks["backlog"], result["milestones"]["M2"]["burnup"]):
                    self.assertEqual([d["completed"] for d in series], [0, 1, 0, 0])

    def timeline_snapshot(self, store, period_to="2026-03-07", *, period_from=None,
                          activated_at="2026-03-01T00:00:00Z"):
        registry = build_default_registry()
        state = initial_activation_state(registry)
        for metric in state["metrics"].values():
            metric["activated_at"] = activated_at
        return compute_snapshot(store, self.paths, registry=registry, activation_state=state,
                                filters=dict(milestone_id="M2", period_from=period_from, period_to=period_to))

    def test_cached_closure_with_lower_bound_and_forbidden_timeline(self):
        created, closed, reopened, comment = (f"2026-03-0{d}T12:00:00Z" for d in range(4, 8))
        issue = dict(number=42, created_at=created, state="closed", closed_at=closed,
                     updated_at=closed, milestone=dict(title="M2"))
        timeline = [dict(id=101, event="closed", created_at=closed)]
        forbidden = False

        def runner(args, body):
            path = args[-1].split("?")[0].removeprefix(f"repos/{DEV_REPO_ID}/")
            if forbidden and path == "issues/42/timeline":
                return 1, "HTTP/2.0 403 Forbidden\r\n\r\n{}", ""
            data = {"issues": [issue], "issues/42/timeline": timeline}.get(path, [])
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(data), ""

        options = dict(cache_dir=self.local, max_runs=0, ttl_sec=0)
        with AnalyticsStore(self.paths) as store:
            store.upsert_events(collect_github(DEV_REPO_ID, runner=runner, **options)[0])
            issue.update(state="open", closed_at=None, updated_at=comment)
            timeline.append(dict(id=102, event="reopened", created_at=reopened))
            for forbidden in (True, False):
                rows, meta = collect_github(DEV_REPO_ID, runner=runner, **options)
                self.assertEqual(meta["status"], "partial" if forbidden else "available")
                store.upsert_events(rows)
                for offline in (False, True):
                    if offline:
                        cached, _ = collect_github(DEV_REPO_ID, offline=True, **options)
                        store.rebuild_from_sources(cached)
                    for bound in (dict(period_from="2026-03-05"), dict(activated_at="2026-03-05T00:00:00Z")):
                        with self.subTest(forbidden=forbidden, offline=offline, bound=bound):
                            snap = self.timeline_snapshot(store, "2026-03-06", **bound)
                            expected = None if forbidden else 0
                            self.assertEqual(snap["progress"]["tasks"]["completed"], expected)
                            self.assertEqual(snap["progress"]["milestones"]["M2"]["completed"], expected)
                            for key in ("tasks.completed:v1", "milestone.completed:v1"):
                                self.assertEqual(snap["activation"]["series"][key]["availability"],
                                                 "unavailable" if forbidden else "exact")

    def test_early_completion_with_forbidden_timeline_and_offline_rebuild(self):
        created, closed, comment = (f"2026-03-0{d}T12:00:00Z" for d in (4, 5, 7))
        issue = dict(number=42, created_at=created, milestone=dict(title="M2"))

        def runner(args, body):
            path = args[-1].split("?")[0].removeprefix(f"repos/{DEV_REPO_ID}/")
            if path == "issues/42/timeline" and issue["updated_at"] == comment:
                return 1, "HTTP/2.0 403 Forbidden\r\n\r\n{}", ""
            data = [issue] if path == "issues" else []
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(data), ""

        with AnalyticsStore(self.paths) as store:
            for stale in (False, True):
                for state, stamp, expected in (("closed", closed, 1), ("open", None, None),
                                               ("closed", comment, None)):
                    options = dict(cache_dir=self.local / f"{stale}-{state}-{expected}", ttl_sec=0, max_runs=0)
                    issue.update(state="open", closed_at=None, updated_at=created)
                    seed = collect_github(DEV_REPO_ID, runner=runner, **options)[0] if stale else []
                    store.rebuild_from_sources(seed)
                    issue.update(state=state, closed_at=stamp, updated_at=comment)
                    rows, meta = collect_github(DEV_REPO_ID, runner=runner, **options)
                    self.assertEqual(meta["status"], "partial")
                    self.assertEqual(rows[0]["payload"]["timeline_status"], "cached" if stale else "unavailable")
                    store.upsert_events(rows)
                    for offline in (False, True):
                        with self.subTest(stale=stale, state=state, closed_at=stamp, offline=offline):
                            if offline:
                                cached, _ = collect_github(DEV_REPO_ID, offline=True, **options)
                                store.rebuild_from_sources(cached)
                            snap = self.timeline_snapshot(store, "2026-03-05")
                            series = snap["activation"]["series"]["tasks.completed:v1"]
                            self.assertEqual(snap["progress"]["tasks"]["completed"], expected)
                            milestone = snap["progress"]["milestones"]["M2"]
                            self.assertEqual(milestone["completed"], expected)
                            self.assertEqual(milestone["remaining"], 0 if expected else None)
                            self.assertEqual(milestone["progress"], expected)
                            if expected is None:
                                self.assertIsNone(milestone["burnup"])
                                self.assertIsNone(snap["progress"]["tasks"]["backlog"])
                            self.assertEqual(series["value"], expected)
                            self.assertEqual(series["availability"], "exact" if expected else "unavailable")

    def test_timeline_forbidden_preserves_filtered_history_on_disk(self):
        created, closed, reopened, comment = (f"2026-03-0{d}T12:00:00Z" for d in range(4, 8))
        issue = dict(number=42, created_at=created, state="open", updated_at=comment,
                     milestone=dict(title="M2"))
        timeline = [dict(id=101, event="closed", created_at=closed),
                    dict(id=102, event="reopened", created_at=reopened)]

        def runner(args, body):
            path = args[-1].split("?")[0].removeprefix(f"repos/{DEV_REPO_ID}/")
            if forbidden and path == "issues/42/timeline":
                return 1, "HTTP/2.0 403 Forbidden\r\n\r\n{}", ""
            data = {"issues": [issue, dict(issue, number=43, milestone=dict(title="M3"))],
                    "issues/42/timeline": timeline, "issues/43/timeline": timeline}.get(path, [])
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(data), ""

        options = dict(cache_dir=self.local, max_runs=0, ttl_sec=0)
        with AnalyticsStore(self.paths) as store:
            for forbidden in (False, True, True, False):
                rows, meta = collect_github(DEV_REPO_ID, runner=runner, **options)
                self.assertEqual(meta["status"], "partial" if forbidden else "available")
                store.upsert_events(rows)
                cached, diagnostic = collect_github(DEV_REPO_ID, offline=True, **options)
                self.assertEqual(diagnostic["status"], "partial" if forbidden else "cached")
                for rebuild in (False, True):
                    if rebuild:
                        store.rebuild_from_sources(cached)
                    if not forbidden and not rebuild:
                        for end, expected in (("2026-03-04", [0]), ("2026-03-05", [0, 1]),
                                              ("2026-03-06", [0, 1, 0])):
                            with self.subTest(end=end, forbidden=forbidden, rebuild=rebuild):
                                early = self.timeline_snapshot(store, end)["progress"]
                                series = early["milestones"]["M2"]["burnup"]
                                self.assertEqual([d["completed"] for d in series], expected)
                                self.assertEqual(early["tasks"]["completed"], expected[-1])
                    snap = self.timeline_snapshot(store)
                    progress = snap["progress"]
                    self.assertEqual(progress["tasks"]["reopened"], 1)
                    burnup = progress["milestones"]["M2"]["burnup"]
                    self.assertEqual([d["completed"] for d in burnup], [0, 1, 0, 0])
                    if forbidden:
                        self.assertFalse(snap["summary"]["report_complete"])
                    for key in ("tasks.reopened:v1", "milestone.burnup:v1"):
                        self.assertEqual(snap["activation"]["series"][key]["availability"],
                                         "estimated" if forbidden else "exact")

    def test_missing_timeline_is_not_a_confirmed_empty_history(self):
        issue = dict(number=42, created_at=AT, state="open", updated_at=AT, milestone=dict(title="M2"))
        fixtures = {"issues": [issue], "issues/42/timeline": None}
        with AnalyticsStore(self.paths) as store:
            for timeline in (None, []):
                fixtures["issues/42/timeline"] = timeline
                rows, meta = collect_github(DEV_REPO_ID, runner=fixtures)
                store.upsert_events(rows)
                snap = self.timeline_snapshot(store)
                unavailable = timeline is None
                self.assertEqual(meta["status"], "partial" if unavailable else "available")
                self.assertEqual(snap["progress"]["tasks"]["reopened"], None if unavailable else 0)
                self.assertEqual(snap["progress"]["tasks"]["unique_tasks"], 1)
                for key in ("tasks.reopened", "tasks.backlog", "milestone.burnup", "milestone.burndown"):
                    self.assertEqual(snap["activation"]["series"][key + ":v1"]["availability"],
                                     "unavailable" if unavailable else "exact")

    def test_issue_reopening_preserves_closed_day_across_refreshes(self):
        created, closed, reopened = (f"2026-03-0{d}T12:00:00Z" for d in (4, 5, 6))
        issue = dict(number=42, created_at=created, closed_at=closed,
                     updated_at="2026-03-06T01:00:00Z", state="closed")
        timeline = [dict(id=101, event="closed", created_at=closed)]
        def collect():
            fixtures = {"issues": [issue], "issues/42/timeline": timeline}
            return collect_github(DEV_REPO_ID, runner=fixtures)[0]
        with AnalyticsStore(self.paths) as store:
            old = collect()
            store.upsert_events(old)
            def stats():
                return compute_progress(normalize(store), cutoff=reopened)["tasks"]
            self.assertEqual([d["completed"] for d in stats()["backlog"]], [0, 1, 1])
            issue.update(state="open", closed_at=None, updated_at=reopened)
            timeline.append(dict(id=102, event="reopened", created_at=reopened))
            new = collect()
            store.upsert_events(new)
            self.assertEqual(store.upsert_events(old + new)["duplicated"], 5)
            result = stats()
            self.assertEqual([d["completed"] for d in result["backlog"]], [0, 1, 0])
            self.assertEqual((result["unique_tasks"], result["completed"], result["reopened"]), (1, 0, 1))
            closed_again = "2026-03-07T12:00:00Z"
            issue.update(state="closed", closed_at=closed_again, updated_at=closed_again)
            timeline.append(dict(id=103, event="closed", created_at=closed_again))
            store.upsert_events(collect())
            result = compute_progress(normalize(store), cutoff=closed_again)["tasks"]
            self.assertEqual([d["completed"] for d in result["backlog"]], [0, 1, 0, 1])

    def test_actions_refresh_same_attempt_without_regression(self):
        run = dict(id=9, head_sha="abc", created_at=BEFORE, updated_at=AT, status="in_progress")
        job = dict(id=7, status="in_progress")
        check = dict(id=5, status="in_progress")
        mock = {"actions/runs": dict(workflow_runs=[run]), "actions/runs/9/jobs": dict(jobs=[job]),
                "commits/abc/check-runs": dict(check_runs=[check])}
        with AnalyticsStore(self.paths) as store:
            old, _ = collect_github(DEV_REPO_ID, runner=mock)
            self.assertEqual(store.upsert_events(old)["inserted"], 3)
            for item in (run, job, check):
                item.update(updated_at=AFTER, started_at=AT, completed_at=AFTER,
                            status="completed", conclusion="success")
            new, _ = collect_github(DEV_REPO_ID, runner=mock)
            self.assertEqual(store.upsert_events(new)["updated"], 3)
            self.assertEqual(store.upsert_events(old + new)["duplicated"], 6)
            rows = normalize(store)
            self.assertEqual(len(rows), 3)
            for row in rows:
                self.assertEqual((row["status"], row["conclusion"], row["completed_at"]),
                                 ("completed", "success", AFTER))
            run.update(run_attempt=2)
            self.assertEqual(store.upsert_events(collect_github(DEV_REPO_ID, runner=mock)[0])["inserted"], 1)

    def test_cross_resolution_shared_by_links_and_deltas(self):
        key = DEV_REPO_ID + "#42"
        builds = [dict(build_id=k, game_version="0.2.12", linked_tasks=[key], milestone_id="M2",
                       created_at=BEFORE, window_end=AFTER, repo_commits={DEV_REPO_ID:k*40}) for k in "ab"]
        ledger = [dict(repository_id=DEV_REPO_ID, task_key=key, run_id="r")]
        def resolve(**fields):
            rows = normalize([event(), event("playtest_signal", signal="test", win_rate=1, baseline_win_rate=0, **fields)])
            result = compute_cross_analytics(rows, ledger, builds)
            links = result["links"][0]["build_manifest"]["value"]
            return [r["playtest_signal"][0]["link_status"] for r in links], result["balance_delta"]
        for fields in [dict(game_version="0.2.12"), dict(milestone_id="M2"), dict(build_id="missing", gameVersion="b"*40)]:
            self.assertEqual(resolve(**fields), (["missing", "missing"], []))
        for fields in [dict(gameVersion="B"*40), dict(build_id="b", game_version="b"*40)]:
            links, delta = resolve(**fields)
            self.assertEqual(links, ["missing", "confirmed"])
            self.assertEqual([d["build_id"] for d in delta], ["b"])
        builds[0]["repo_commits"][DEV_REPO_ID] = "b"*40
        self.assertEqual(resolve(gameVersion="b"*40), (["missing", "missing"], []))
        builds[0]["milestone_id"] = "M3"
        links, delta = resolve(milestone_id="M2")
        self.assertEqual(links, ["missing", "inferred"])
        self.assertEqual(delta[0]["accuracy"], "estimated")

    def test_build_event_does_not_displace_file_or_lose_playtest_sha(self):
        dev, sha = self.repository("dev")
        base, _ = self.repository("base")
        directory = self.state / "manifests"
        manifest = export_build_manifest(dev, base, build_id="demo", game_version="1.0",
                                         linked_tasks=[DEV_REPO_ID + "#42"], out_dir=directory)
        ledger = [dict(repository_id=DEV_REPO_ID, task_key=DEV_REPO_ID + "#42", run_id="r")]
        with AnalyticsStore(self.paths) as store:
            store.upsert_events([event("playtest_signal", gameVersion=sha, win_rate=1, baseline_win_rate=0)])
            before = compute_cross_analytics(normalize(store), ledger, load_manifests(directory))
            store.upsert_events([event("build_manifest", build_id="demo",
                                       payload=dict(commits=manifest["repo_commits"], game_version="1.0"))])
            after = compute_cross_analytics(normalize(store), ledger, load_manifests(directory))
            standalone = compute_cross_analytics(normalize(store), [])
        self.assertEqual(after, before)
        self.assertEqual(after["links"][0]["build_manifest"]["link_status"], "confirmed")
        self.assertEqual(standalone["balance_delta"], before["balance_delta"])
        self.assertEqual([(d["accuracy"], d["delta"]) for d in before["balance_delta"]], [("exact", 1)])

    def deliver_registry(self):
        self.git("init", "-b", "main")
        self.git("commit", "--allow-empty", "-m", "base")
        self.git("checkout", "-b", "analytics")
        self.state = self.root / "logs/analytics"
        self.command("init", "--contributor", "tester", "--machine", "lab")
        (self.root / "tools").mkdir()
        (self.root / "tools/dev_analytics.py").write_text("# entry point")
        self.git("add", "logs/analytics", "tools")
        self.git("commit", "-m", "deliver")
        branch = self.git("rev-parse", "HEAD")
        self.git("checkout", "main")
        merged = "2026-12-13T01:00:00Z"
        with patch.dict(os.environ, GIT_COMMITTER_DATE=merged):
            self.git("merge", "--no-ff", "analytics", "-m", "analytics")
        return branch, merged, self.git("rev-parse", "HEAD")

    def test_activation_requires_delivery_of_the_selected_metric_version(self):
        _, first_at, first_sha = self.deliver_registry()
        self.git("checkout", "-b", "change-active")
        registry_path = self.state / "metric-registry.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        active = next(m for m in registry["metrics"] if m["metric_id"] == "tasks.active")
        active["formula"] = "changed"
        write_json(registry_path, registry)
        self.git("commit", "-am", "change only active")
        self.git("checkout", "main")
        second_at = "2026-12-13T02:00:00Z"
        with patch.dict(os.environ, GIT_COMMITTER_DATE=second_at):
            self.git("merge", "--no-ff", "change-active", "-m", "change active")
        second_sha = self.git("rev-parse", "HEAD")
        path = self.state / "activation-state.json"
        before = path.read_bytes()
        with patch.object(activation, "now_utc", return_value="2026-12-13T03:00:00Z"):
            args = ("activate", "--post-merge", "--metric-version", "1", "--metric")
            self.command(*args, "tasks.completed", "--commit", second_sha, expected=1)
            self.assertEqual(path.read_bytes(), before)
            self.command(*args, "tasks.completed", "--commit", first_sha)
            self.command(*args, "tasks.active", "--commit", second_sha)
        rows = activation.load_activation_state(self.state)["metrics"]
        self.assertEqual(rows["tasks.completed:v1"]["merged_at"], first_at)
        self.assertEqual(rows["tasks.active:v1"]["merged_at"], second_at)

    def test_activation_proves_delivery_once_then_records_first_eligible_event(self):
        branch, merged, sha = self.deliver_registry()
        path = self.state / "activation-state.json"
        before = path.read_bytes()
        def activate(commit, *args, expected=0):
            self.command("activate", "--post-merge", "--commit", commit, "--metric", "tasks.completed",
                         "--metric", "tasks.active", *args, expected=expected)
        for invalid in ("not-a-commit", branch):
            activate(invalid, expected=1)
        activate(sha, "--at", AT, expected=1)
        self.assertEqual(path.read_bytes(), before)
        activated = "2026-12-13T02:00:00Z"
        first = "2026-12-13T03:00:00Z"
        with patch.object(activation, "now_utc", return_value=activated), patch.object(
                activation, "_verify_delivery", wraps=activation._verify_delivery) as verify:
            activate(sha)
            self.assertEqual(verify.call_count, 1)
            activation.activate_source(self.state, "github_issues")
        row = activation.load_activation_state(self.state)["metrics"]["tasks.completed:v1"]
        self.assertEqual((row["merged_at"], row["activated_at"], row["first_event_at"]), (merged, activated, None))
        with AnalyticsStore(self.paths) as store:
            store.upsert_events([event(source_id="github_issues", occurred_at=t, is_synthetic=s)
                                 for t, s in [(merged, False), (activated, True), (first, False)]])
            activation.record_first_events(self.state, store)
        activate(sha)
        row = activation.load_activation_state(self.state)["metrics"]["tasks.completed:v1"]
        self.assertEqual((row["merged_at"], row["activated_at"], row["first_event_at"]), (merged, activated, first))
        self.assertEqual(activation.load_sources(self.state)["sources"]["github_issues"]["first_event_at"], first)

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
