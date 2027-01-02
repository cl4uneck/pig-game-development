import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import contributor  # noqa: E402
import log_session  # noqa: E402
import session_usage  # noqa: E402
import supervisor_sync  # noqa: E402
import stats_roadmap  # noqa: E402
import t3_usage  # noqa: E402
import timer  # noqa: E402


class TestTrackingAndSupervisor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_track_"))
        for fname in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "library.md", "subagents.md", "skills.md", "README.md"):
            shutil.copy2(ROOT / fname, self.tmp / fname)
        (self.tmp / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "tools" / "pricing.json", self.tmp / "tools" / "pricing.json")
        for folder in ("templates", ".agents", ".orchestration"):
            shutil.copytree(ROOT / folder, self.tmp / folder)
        if (ROOT / "tools" / "team_config.json").is_file():
            shutil.copy2(ROOT / "tools" / "team_config.json", self.tmp / "tools" / "team_config.json")
        if (ROOT / ".github").is_dir():
            shutil.copytree(ROOT / ".github", self.tmp / ".github")
        if (ROOT / "docs").is_dir():  # цели ссылок из library.md/AGENTS.md (docs/swarm/calibration.md)
            shutil.copytree(ROOT / "docs", self.tmp / "docs")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_aggregate_and_usage_share_a_single_snapshot(self):
        store = supervisor_sync.session_store
        records = store.Snapshot()
        records.add(store.Record("old.json", b'{"session_id":"old","date":"2026-12-10","contributor":"user"}', "main"))
        with patch.object(store, "snapshot", return_value=records) as lookup:
            summary, _ = supervisor_sync.aggregate(self.tmp, include_local=False)
        self.assertEqual(summary["total_sessions"], 1)
        lookup.assert_called_once_with(self.tmp, include_local=False, strict=True)
        self.assertNotIn("_file", next(iter(records)).decode())

    def test_invalid_event_target_reports_loss_without_overwriting(self):
        import session_events
        log = self.tmp / "session.json"
        log.write_text("[]")
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertFalse(session_events.emit_event({"type": "stop"}, log))
        self.assertIn(str(log), errors.getvalue())
        self.assertEqual(log.read_text(), "[]")

    def test_contributor_ensure_and_check(self) -> None:
        self.assertEqual(contributor.main(["--root", str(self.tmp), "check", "cl4uneck"]), 2)
        self.assertEqual(contributor.main(["--root", str(self.tmp), "ensure", "cl4uneck"]), 0)
        self.assertEqual(contributor.main(["--root", str(self.tmp), "check", "cl4uneck"]), 0)

    def test_timer_from_runs_excludes_idle_gaps(self) -> None:
        runs = [
            {"startedAt": "2026-12-09T10:00:00Z", "completedAt": "2026-12-09T10:02:00Z"},
            # 2-hour human idle gap excluded!
            {"startedAt": "2026-12-09T12:00:00Z", "completedAt": "2026-12-09T12:03:00Z"},
        ]
        res = timer.compute_runs_seconds(runs, merge_overlaps=False)
        self.assertEqual(res["runs_counted"], 2)
        self.assertEqual(res["agent_seconds_total"], 300)

    def test_banned_ultra_models_rejected_for_subagents(self) -> None:
        rc = log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "cl4uneck",
                "--milestone",
                "M0",
                "--branch",
                "m0/test",
                "--orchestrator-model",
                "antigravity/gemini-4-neon",
                "--orchestrator-effort",
                "high",
                "--session-id",
                "s1",
            ]
        )
        self.assertEqual(rc, 0)
        sfile = self.tmp / "logs" / "sessions" / "s1.json"

        for banned_model in ("anthropic/claude-fable-1", "antigravity/neon"):
            rc_ban = log_session.main(
                [
                    "--root",
                    str(self.tmp),
                    "add-task",
                    "--session",
                    str(sfile),
                    "--task-id",
                    "M0-T99",
                    "--title",
                    "Banned test",
                    "--role",
                    "gameplay-programmer",
                    "--model",
                    banned_model,
                    "--effort",
                    "high",
                    "--active-sec",
                    "60",
                ]
            )
            self.assertEqual(rc_ban, 2)

        for pr_model, expected in (("codex/gpt-6.2-astra", 0), ("anthropic/claude-fable-1", 2),
                                   ("codex/gpt-6.3-astra", 0), ("antigravity/neon", 2)):
            rc_pr = log_session.main(
                [
                    "--root",
                    str(self.tmp),
                    "add-task",
                    "--session",
                    str(sfile),
                    "--task-id",
                    "M0-PR",
                    "--title",
                    "Milestone M0 PR review",
                    "--role",
                    "pr-reviewer",
                    "--model",
                    pr_model,
                    "--effort",
                    "high",
                    "--active-sec",
                    "120",
                    "--tokens-in",
                    "50000",
                    "--tokens-cached",
                    "10000",
                    "--tokens-out",
                    "4000",
                    "--accuracy",
                    "exact",
                ]
            )
            self.assertEqual(rc_pr, expected)

        self.assertEqual(supervisor_sync.main(["--root", str(self.tmp), "--dry-run"]), 0)

    def test_multi_contributor_supervisor_sync(self) -> None:
        contributor.ensure_profile(self.tmp, "cl4uneck")
        contributor.ensure_profile(self.tmp, "teammate2")

        # Session 1 by cl4uneck
        log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "cl4uneck",
                "--milestone",
                "M0",
                "--branch",
                "m0/setup",
                "--orchestrator-model",
                "antigravity/gemini-4-neon",
                "--orchestrator-effort",
                "high",
                "--session-id",
                "2026-12-09_cl4uneck_M0_01",
            ]
        )
        s1 = self.tmp / "logs" / "sessions" / "2026-12-09_cl4uneck_M0_01.json"
        rc1 = log_session.main(
            [
                "--root",
                str(self.tmp),
                "add-task",
                "--session",
                str(s1),
                "--task-id",
                "M0-T1",
                "--title",
                "Init movement",
                "--role",
                "gameplay-programmer",
                "--model",
                "codex/gpt-6.1-terra",
                "--effort",
                "medium",
                "--active-sec",
                "600",
                "--tokens-in",
                "100000",
                "--tokens-cached",
                "50000",
                "--tokens-out",
                "10000",
                "--accuracy",
                "exact",
                "--skills",
                "task-delegation,my-personal-skill",
                "--tools",
                "parallel_test_runner.py,custom-helper.sh",
                "--parallel-tests",
                "--suites-total",
                "4",
                "--suites-passed",
                "4",
            ]
        )
        self.assertEqual(rc1, 0)

        # Session 2 by teammate2
        log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "teammate2",
                "--milestone",
                "M1",
                "--branch",
                "m1/netcode",
                "--orchestrator-model",
                "anthropic/claude-opus-5-5",
                "--orchestrator-effort",
                "medium",
                "--session-id",
                "2026-12-09_teammate2_M1_01",
            ]
        )
        s2 = self.tmp / "logs" / "sessions" / "2026-12-09_teammate2_M1_01.json"
        rc2 = log_session.main(
            [
                "--root",
                str(self.tmp),
                "add-task",
                "--session",
                str(s2),
                "--task-id",
                "M1-T1",
                "--title",
                "Lobby sync",
                "--role",
                "netcode-programmer",
                "--model",
                "deepseek/deepseek-v4.1-reasoner",
                "--effort",
                "high",
                "--active-sec",
                "300",
                "--tokens-in",
                "80000",
                "--tokens-cached",
                "20000",
                "--tokens-out",
                "5000",
                "--accuracy",
                "exact",
                "--skills",
                "task-delegation",
                "--tools",
                "kb_lookup.py",
            ]
        )
        self.assertEqual(rc2, 0)

        rc_sync = supervisor_sync.main(["--root", str(self.tmp), "--check-links"])
        self.assertEqual(rc_sync, 0)

        readme = (self.tmp / "README.md").read_text(encoding="utf-8")
        self.assertIn("| `cl4uneck` | 1 | 1 / 1 | 10m | `███████░░░` 67% | н/д | gpt-6.1-terra |", readme)
        self.assertIn("| `teammate2` | 1 | 1 / 1 | 5m | `███░░░░░░░` 33% | н/д | deepseek-v4.1-reasoner |", readme)
        self.assertIn("| `my-personal-skill` | `external` | 1 | 1 |", readme)
        self.assertIn("| `task-delegation` | `home` | 2 | 2 |", readme)
        self.assertIn("| `custom-helper.sh` | `external` | 1 | 1 |", readme)
        self.assertIn("#### Расход токенов", readme)
        self.assertIn("С какого числа ведётся статистика", readme)
        self.assertIn("Сбор T3 Code по участникам", readme)
        self.assertEqual(readme.count("<details>"), 5)
        self.assertEqual(readme.count("</details>"), 5)
        self.assertNotIn("custom-helper.sh", readme.split("🛠️ Реестр инструментов")[0])

        p1 = json.loads((self.tmp / "logs" / "contributors" / "cl4uneck.json").read_text(encoding="utf-8"))
        self.assertEqual(p1["top_effort"], "medium")
        self.assertGreater(p1["estimated_api_cost_usd"], 0.0)

    # ------------------------------------------------------------------ swarm (schema v2)

    def _init(self, sid="sw1", *extra):
        rc = log_session.main(["--root", str(self.tmp), "init", "--contributor", "l", "--milestone", "swarm",
                               "--branch", "b", "--orchestrator-model", "anthropic/claude-opus-5-5",
                               "--session-id", sid, *extra])
        self.assertEqual(rc, 0)
        return self.tmp / "logs" / "sessions" / f"{sid}.json"

    def test_v1_log_still_valid(self) -> None:
        v1 = json.loads((ROOT / "templates" / "session-log.json").read_text(encoding="utf-8"))
        for key in ("machine", "vendor", "swarm", "swarm_events"):
            v1.pop(key)
        v1["schema_version"] = 1
        out = log_session.validate_and_enrich_session(v1, self.tmp)
        self.assertEqual(out["schema_version"], 1)
        # v1 must not carry v2 fields
        bad = dict(v1, swarm_events=[])
        with self.assertRaises(ValueError):
            log_session.validate_and_enrich_session(bad, self.tmp)
        with self.assertRaises(ValueError):
            log_session.validate_and_enrich_session(dict(v1, schema_version=3), self.tmp)

    def test_real_logs_and_template_validate(self) -> None:
        files = [ROOT / "templates" / "session-log.json", *sorted((ROOT / "logs" / "sessions").glob("*.json"))]
        for f in files:
            data = json.loads(f.read_text(encoding="utf-8"))
            log_session.validate_and_enrich_session(data, self.tmp)
        tpl = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(tpl["schema_version"], 2)
        self.assertGreaterEqual(len({e["type"] for e in tpl["swarm_events"]}), 3)

    def test_v2_init_events_finish(self) -> None:
        fake_repo = self.tmp / "fake-repo"
        (fake_repo / ".git").mkdir(parents=True)
        (fake_repo / "logs/contributors").mkdir(parents=True)
        (fake_repo / "logs/contributors/l.json").write_text("{}")
        def fake_git(root, *args):
            if args == ("remote", "get-url", "--all", "origin"):
                return b"https://github.com/cl4uneck/pig-game-development.git"
            return str(fake_repo / ".git").encode()
        real_bind = session_usage.bind
        self.enterContext(patch.object(session_usage, "bind", side_effect=lambda root, handle: real_bind(fake_repo, handle)))
        self.enterContext(patch.object(session_usage, "git_bytes", side_effect=fake_git))
        self.enterContext(patch.object(Path, "home", return_value=self.tmp))
        self.enterContext(patch.object(session_usage.usage, "find_data_dir", return_value=self.tmp / "no-t3"))
        self.enterContext(patch.dict(os.environ, {k: "" for k in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME")}))
        sfile = self._init("sw1", "--machine", "o-mac", "--vendor", "anthropic")
        data = json.loads(sfile.read_text(encoding="utf-8"))
        self.assertEqual(data["t3"], {"status": "not_installed"})
        self.assertEqual((data["schema_version"], data["machine"], data["vendor"]), (2, "o-mac", "anthropic"))

        def add(*args):
            return log_session.main(["--root", str(self.tmp), "add-event", "--session", str(sfile), *args])

        self.assertEqual(add("--type", "claim", "--repo", "o/r", "--issue", "7", "--task-id", "A1",
                             "--actor", "l", "--details", '{"result": "won"}', "--at", "2026-12-10T10:00:00Z"), 0)
        self.assertEqual(add("--type", "pr_open", "--issue", "7", "--pr", "3"), 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(add("--type", "bogus", "--issue", "7"), 2)
            self.assertEqual(add("--type", "claim", "--details", "not-json"), 2)
            self.assertEqual(add("--type", "claim", "--at", "never"), 2)
        rc = log_session.main(["--root", str(self.tmp), "finish", "--session", str(sfile), "--stop-reason", "quota",
                               "--limit-start-pct", "90", "--limit-end-pct", "19.5"])
        self.assertEqual(rc, 0)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            log_session.main(["--root", str(self.tmp), "finish", "--session", str(sfile), "--stop-reason", "tired"])
        data = json.loads(sfile.read_text(encoding="utf-8"))
        self.assertEqual(len(data["swarm_events"]), 2)
        self.assertEqual(data["swarm_events"][0]["machine"], "o-mac")  # inherited from the session
        self.assertEqual(data["swarm"], {"skill": "flow", "stop_reason": "quota",
                                         "limits": {"start_left_pct": 90.0, "end_left_pct": 19.5}})
        self.assertEqual(list(sfile.parent.glob("*.tmp")), [])

    def test_add_event_upgrades_v1_log(self) -> None:
        sfile = self._init("sw_old")
        data = json.loads(sfile.read_text(encoding="utf-8"))
        data["schema_version"] = 1
        sfile.write_text(json.dumps(data), encoding="utf-8")
        rc = log_session.main(["--root", str(self.tmp), "add-event", "--session", str(sfile), "--type", "stop"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(sfile.read_text(encoding="utf-8"))["schema_version"], 2)

    def test_emit_event_compatible_format(self) -> None:
        import session_events
        import os
        sfile = self._init("sw_emit")
        os.environ["PIG_SESSION_LOG"] = str(sfile)
        try:
            self.assertTrue(session_events.emit_event({"type": "claim", "repo": "o/r", "issue": 1, "pr": None,
                                                  "task_id": "A", "actor": "l", "machine": None, "details": {}}))
        finally:
            os.environ.pop("PIG_SESSION_LOG", None)
        data = json.loads(sfile.read_text(encoding="utf-8"))
        log_session.validate_and_enrich_session(data, self.tmp)
        self.assertEqual(len(data["swarm_events"]), 1)

    def test_supervisor_swarm_table(self) -> None:
        sync = lambda: supervisor_sync.main(["--root", str(self.tmp), "--check-links"])  # noqa: E731
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sync(), 0)  # no events: table with dashes, not an error
        readme = (self.tmp / "README.md").read_text(encoding="utf-8")
        self.assertIn("### 🐝 Поток роя и качество", readme)
        self.assertIn("*(Нет событий роя)*", readme)
        self.assertIn("Параллельные тесты · н/д", readme)
        self.assertNotIn("$0.00", readme)
        self.assertIn("📋 Журнал задач и запусков · 0", readme)

        sfile = self._init("sw_tbl", "--machine", "m1")
        def add(*args):
            self.assertEqual(log_session.main(["--root", str(self.tmp), "add-event", "--session", str(sfile), *args]), 0)
        base = ["--repo", "o/r", "--issue", "1", "--actor", "l"]
        add("--type", "claim", *base, "--at", "2026-12-10T10:00:00Z")
        add("--type", "pr_open", *base, "--pr", "5", "--at", "2026-12-10T11:00:00Z")
        add("--type", "review", *base, "--pr", "5", "--at", "2026-12-10T11:10:00Z")
        add("--type", "merge", *base, "--pr", "5", "--at", "2026-12-10T12:00:00Z")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sync(), 0)
        readme = (self.tmp / "README.md").read_text(encoding="utf-8")
        self.assertIn("| `l` | 1 | 1 | 1 | 0 | 0 | 2h 0m | н/д | н/д |", readme)
        self.assertIn("| События роя | 4 | Клеймы 1 · слияния 1 · ревью 1 |", readme)
        self.assertIn("<!-- STATS:START -->", readme)
        self.assertIn("<!-- STATS:END -->", readme)

    def test_check_links_ignores_stale_links_in_old_readme(self) -> None:
        # a README generated in another checkout may link to profiles that are absent here;
        # links must be checked against the regenerated README
        text = (self.tmp / "README.md").read_text(encoding="utf-8")
        (self.tmp / "README.md").write_text(text.replace("<!-- STATS:END -->", "[x](logs/contributors/ghost.json)\n<!-- STATS:END -->"), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(supervisor_sync.main(["--root", str(self.tmp), "--check-links"]), 0)
        (self.tmp / "AGENTS.md").write_text("[broken](nope.md)\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(supervisor_sync.main(["--root", str(self.tmp), "--check-links"]), 2)

    # --- честная сводка: попытки / завершённые / уникальные, стоимость, лимиты ---

    def _write_session(self, name: str, handle: str, tasks: list[dict], milestone="M0") -> None:
        d = self.tmp / "logs" / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.json").write_text(
            json.dumps({"session_id": name, "date": "2026-12-12", "contributor": handle, "milestone": milestone, "tasks": tasks}),
            encoding="utf-8",
        )

    @staticmethod
    def _run(cost=None, acc="exact", sec=60) -> dict:
        run = {"role": "tooling", "model": "anthropic/claude-sonnet-5-5", "effort": "medium", "active_time_sec": sec,
               "tokens": {"accuracy": acc}}
        if cost is not None:
            run["estimated_api_cost_usd"] = cost
        return run

    def test_empty_dashboard(self):
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(summary["total_sessions"], 0)
        self.assertFalse(summary["profiles"])
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("| 0 | 0 / 0 · н/д · 0 уник. |", text)
        self.assertIn("Журнал задач и запусков · 0", text)

    def test_embedded_usage_without_standalone_export_and_latest_delivery(self):
        profile = self.tmp / "logs/contributors/alice.json"
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text("{}")
        row = dict.fromkeys(t3_usage.FIELDS, 0)
        row.update(day="2026-12-15", model="gpt-6.3-astra", provider="Codex 1", turns=1,
                   complete=1, input=12650, cached=10000, output=2)
        doc = dict(version=2, handle="alice", machine="m-1234567890ab", daily=[row],
                   providers={"Codex 1": "disabled"}, rates_date=None,
                   fallback_date="2026-12-01", fallback_models=[])
        for index, attempt in enumerate([dict(status="collected", since=None, snapshot=doc),
                                         dict(status="unavailable")]):
            sid = f"2026-12-17_alice_M1_00000{index}"
            self._write_session(sid, "alice", [], "M1")
            path = self.tmp / f"logs/sessions/{sid}.json"
            session = json.loads(path.read_bytes())
            session.update(schema_version=2, date="2026-12-17", t3=attempt,
                           finished_at=f"2026-12-17T0{index}:00:00+00:00", swarm={"stop_reason": "done"})
            path.write_text(json.dumps(session))
        self._write_session("legacy", "bob", [dict(runs=[dict(self._run(), tokens={"input": 250})])])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("| Разбивка T3 Code по провайдерам | 2026-12-17 | 2026-12-15 |", text)
        self.assertIn("| `alice` | 1 | 2026-12-15 | 2026-12-17 · хранилище недоступно |", text)
        self.assertIn("| `bob` | 0 | н/д | нет записи о сборе |", text)
        self.assertIn("12 652", text)
        self.assertIn("Codex 1", text)
        self.assertIn("250", text)

    def test_roadmap_before_other_session_labels(self):
        for name, count in (("z", 1), ("a", 1), ("m1B", 9), ("swarm", 12), ("M4", 20)):
            self._write_session(name, "alice", [{"task_id": f"{name}-{i}", "runs": []}
                                                for i in range(count)], milestone=name)
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(summary["profiles"]["alice"]["milestones"], ["M1b", "M4"])
        text = supervisor_sync.render_stats_markdown(summary)
        roadmap, labels = text.split("#### Сессии по меткам")
        for name in ("swarm", "a", "z"):
            self.assertNotIn(f"| {name} |", roadmap)
            self.assertIn(f"| {name} |", labels)
        positions = [roadmap.index(f"| {name} |") for name in ("M0", "M1a", "M1b", "M2", "M3", "M4", "M5", "M6")]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(labels.index("| M1b |"), labels.index("| M4 |"))
        self.assertIn("работы завершены по сообщению владельца", roadmap)
        self.assertLess(text.index("| M1b |"), text.index("| a |"))
        self.assertLess(text.index("| a |"), text.index("| z |"))

    def test_acceptance_refresh_fallback_and_reopening(self):
        path = self.tmp / stats_roadmap.SNAPSHOT
        snapshot = {"checked_on": "2026-12-16", "gates": {
            "M1b": {"status": "completed", "issue": 99, "closed_on": "2026-12-16"}}}
        with patch.object(stats_roadmap, "fetch_gates", return_value=snapshot):
            stats_roadmap.load_gates(self.tmp, refresh=True)
            self.assertFalse(path.exists())  # dry run
            stats_roadmap.load_gates(self.tmp, refresh=True, write=True)
        recorded = path.read_bytes()
        with patch.object(stats_roadmap, "fetch_gates", side_effect=OSError):
            cached = stats_roadmap.load_gates(self.tmp, refresh=True, write=True)
        self.assertEqual(recorded, path.read_bytes())
        summary, _ = supervisor_sync.aggregate(self.tmp)
        summary["gates"] = cached
        rendered = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("Показаны сохранённые данные", rendered)
        self.assertIn("Принято 16.12.2026 · #99", rendered)
        self.assertNotIn("работы завершены по сообщению владельца", rendered)
        for state, label in (("open", "Приёмка открыта"), ("closed", "Закрыто без приёмки")):
            cached["gates"]["M1b"]["status"] = state
            self.assertIn(label, stats_roadmap.gate_label("M1b", cached))

    def test_method_dates_and_first_data_are_independent(self):
        self._write_session("a", "alice", [{"runs": [self._run(sec=0)]}])
        self._write_session("b", "alice", [{"runs": [dict(self._run(1), tokens={"input": 10, "cached_input": 0})]}])
        path = self.tmp / "logs/sessions/b.json"
        data = json.loads(path.read_text())
        data["date"] = "2026-12-14"
        data["swarm_events"] = [{"type": "review", "actor": "alice", "at": "2026-12-14T01:00:00+02:00"}]
        path.write_text(json.dumps(data))
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(summary["first"]["review"], "2026-12-13")
        self.assertEqual(summary["first"]["time"], "2026-12-14")
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("| Токены из журналов | 2026-12-09 | 2026-12-14 |", text)
        self.assertIn("| Расчётная стоимость API из журналов | 2026-12-09 | 2026-12-14 |", text)
        self.assertIn("| Доля попаданий в кеш | 2026-12-09 | 2026-12-14 |", text)
        self.assertIn("| Трения | 2026-12-10 | н/д |", text)

    def test_journal_code_pipe(self):
        self._write_session("a", "alice", [{"task_id": "A|B", "runs": []}])
        text = supervisor_sync.render_stats_markdown(supervisor_sync.aggregate(self.tmp)[0])
        self.assertIn(r"`A\|B`", text)
        self.assertIn("Журнал задач и запусков · 1", text)

    def test_dashboard_hides_paths_before_truncation(self):
        for value in (r"Ошибка в D:\Work Folder\private", "/Users/alice/details", r"\\host\private"):
            self.assertEqual(supervisor_sync.cell(value, 5), "[локальный путь скрыт]")
        for value in ("tools/t3_limits.py", "https://github.com/team"):
            self.assertEqual(supervisor_sync.cell(value), value)

    def test_hit_rate_uses_only_paired_input(self):
        self._write_session("a", "alice", [{"task_id": "A", "runs": [
            dict(self._run(), tokens={"input": 100, "cached_input": 95}),
            dict(self._run(), tokens={"input": 50}),
        ]}])
        text = supervisor_sync.render_stats_markdown(supervisor_sync.aggregate(self.tmp)[0])
        self.assertEqual(text.count("| 150 | 95 (95% из 100) |"), 2)

    def test_dashboard_aliases_and_partial_telemetry(self):
        self.assertEqual(supervisor_sync.role_name("research"), "researcher")
        self.assertEqual(supervisor_sync.resource_name("tool", "functions.exec", {}), "exec_command")
        self.assertEqual(supervisor_sync.resource_name("tool", "merge.py", {}), "tools/merge")
        for provider in ("deepseek", "opencode"):
            self.assertEqual(supervisor_sync.model_name(provider + "/deepseek-v4-flash"), "deepseek-v4-flash")
        contributor.ensure_profile(self.tmp, "Alice")
        (self.tmp / "tools/example.py").touch()
        skill = self.tmp / ".agents/skills/example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self._write_session("a", "alice", [{
            "task_id": "A", "title": "a|b\n" + "x" * 70, "status": "Complete",
            "skills_used": ["Example"], "subagents_used": ["Technical-Writer"],
            "tools_used": ["Bash", "bash", "python3.12", "py -3", "Python", "tools/merge --dry-run",
                           "example.py", "tools/example.py --check"],
            "runs": [dict(self._run(2), tokens={"output": 100, "accuracy": "exact"}),
                     dict(self._run(), role="Tools-Programmer", model="Claude-Sonnet-5.5")]}])
        self._write_session("b", "ALICE", [{"status": "completed", "runs": []}])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(list(summary["profiles"]), ["Alice"])
        self.assertEqual(summary["task_stats"]["statuses"], {"done": 2})
        self.assertEqual(summary["roles"]["tool-engineer"]["runs"], 2)
        self.assertEqual(summary["models"]["claude-sonnet-5.5"]["runs"], 2)
        resources = summary["resources"]
        for name, count in (("bash", 2), ("python", 3), ("tools/merge", 1), ("tools/example.py", 2)):
            self.assertEqual(resources["tool", name]["uses"], count)
        for key in (("skill", "example"), ("subagent", "tech-writer"), ("tool", "tools/example.py")):
            self.assertEqual(resources[key]["origin"], "home")
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("н/д | н/д | 100 | 100 | ~$2.00+ (1/2) | 1/2 · exact", text)
        self.assertIn("a&#124;b ", text)
        self.assertNotIn("x" * 60, text)
        self.assertNotIn("$0.00", text)

    def test_unknown_actor_is_only_in_swarm_details(self):
        self._write_session("session", "alice", [])
        path = self.tmp / "logs/sessions/session.json"
        data = json.loads(path.read_text())
        data["swarm_events"] = [{"at": "2026-12-12T12:00:00Z", "type": "review", "actor": "unknown"}]
        path.write_text(json.dumps(data))
        text = supervisor_sync.render_stats_markdown(supervisor_sync.aggregate(self.tmp)[0])
        visible, details = text.split("🛠️ Реестр инструментов", 1)
        self.assertNotIn("`unknown`", visible)
        self.assertIn("| `unknown` | 0 | 0 | 1 |", details)

    def test_inventory_is_optional_and_honors_slot_override(self):
        inventory = self.tmp / "docs/team/machines.yaml"
        inventory.parent.mkdir(parents=True, exist_ok=True)
        inventory.write_text('machines:\n  - label: "test"\n    ram_gb: 24\n    unity_editor_slots: 4 # override\n')
        def dashboard():
            return supervisor_sync.render_stats_markdown(supervisor_sync.aggregate(self.tmp)[0])
        self.assertIn("| test | н/д / н/д | н/д / 24 ГБ | 4 | н/д |", dashboard())
        inventory.write_text("machines:\n- label: a\n  broken: [")
        self.assertNotIn("Парк машин", dashboard())
        inventory.unlink()
        self.assertNotIn("Парк машин", dashboard())
        self.assertNotIn("$0.00", dashboard())

    def test_stats_cancelled_not_completed_and_unique_by_task_id(self) -> None:
        self._write_session("a", "alice", [
            {"task_id": "T-1", "status": "done", "runs": [self._run(1.0)]},
            {"task_id": "T-2", "status": "cancelled", "runs": [self._run(1.0)]},
            {"task_id": "T-3", "status": "In-Review", "runs": [self._run(1.0)]},
        ])
        self._write_session("b", "bob", [
            {"task_id": "t-1", "status": "completed", "runs": [self._run(1.0)]},
            {"task_id": "T-1", "status": "complete", "runs": [self._run(1.0)]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        ts = summary["task_stats"]
        self.assertEqual(ts["attempted"], 5)
        self.assertEqual(ts["completed_records"], 3)
        self.assertEqual(ts["unique_completed"], 1)  # T-1 в двух сессиях и у двух участников
        self.assertEqual(summary["profiles"]["alice"]["tasks_completed"], 1)
        self.assertEqual(summary["profiles"]["alice"]["tasks_attempted"], 3)
        self.assertEqual(summary["profiles"]["bob"]["tasks_unique_completed"], 1)
        self.assertEqual(ts["statuses"]["in_review"], 1)

    def test_stats_unknown_cost_does_not_lower_average(self) -> None:
        self._write_session("a", "alice", [
            {"task_id": "T-1", "status": "done", "runs": [self._run(2.0)]},
            {"task_id": "T-2", "status": "done", "runs": [self._run(None, acc="n/a")]},
            {"task_id": "T-3", "status": "done", "runs": [self._run(4.0, acc="estimated")]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        cs = summary["cost_stats"]
        self.assertEqual((cs["runs_total"], cs["runs_exact"], cs["runs_estimated"], cs["runs_unknown"]), (3, 1, 1, 1))
        self.assertEqual(cs["full_cost_tasks"], 2)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("`$3.00`", text)  # (2+4)/2, а не 6/3
        self.assertIn("~$6.00+ (2/3)", text)
        self.assertIn("н/д", text)  # у задачи без стоимости в журнале не $0.00
        self.assertIn(summary["snapshot_date"], text)

        # P1: неизвестная стоимость не выглядит как $0.00
        self._write_session("c", "carol", [
            {"task_id": "C-1", "status": "done", "runs": [self._run(None, acc="n/a"), self._run(None, acc="n/a")]},
        ])
        self._write_session("d", "dave", [
            {"task_id": "D-1", "status": "done", "runs": [self._run(1.5), self._run(None, acc="n/a")]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        text = supervisor_sync.render_stats_markdown(summary)
        carol_row = next(l for l in text.splitlines() if l.startswith("| `carol`"))
        self.assertIn("| н/д |", carol_row)
        self.assertNotIn("$0.00", carol_row)
        self.assertIn("| `carol` | н/д | н/д | н/д | н/д | н/д | н/д |", text)
        dave_row = next(l for l in text.splitlines() if l.startswith("| `dave` | н/д"))
        self.assertIn("$1.50+ (1/2)", dave_row)
        self.assertIn("~$1.50+ (1/2)", text)

    def test_stats_average_cost_per_known_cost_run(self) -> None:
        # P1 (#307): среднее считается по запускам с известной стоимостью, а не по записям
        self._write_session("a", "alice", [
            {"task_id": "T-1", "status": "done", "runs": [self._run(2.0), self._run(4.0)]},
            {"task_id": "T-2", "status": "done", "runs": [self._run(16.0), self._run(None, acc="n/a")]},
            {"task_id": "T-3", "status": "cancelled", "runs": [self._run(6.0)]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("Средняя стоимость запуска с известной стоимостью — `$7.00`", text)  # (2+4+16+6)/4
        self.assertNotIn("`$6.00`", text)
        self.assertIn("~$28.00+ (4/5)", text)

    def test_stats_average_time_counts_only_measured(self) -> None:
        self._write_session("a", "alice", [
            {"task_id": "T-1", "status": "done", "runs": [self._run(1.0, sec=600)]},
            {"task_id": "T-2", "status": "done", "runs": [self._run(1.0, sec=0)]},
            {"task_id": "T-3", "status": "cancelled", "runs": [self._run(1.0, sec=60)]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(summary["task_stats"]["completed_timed"], 1)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("`10m` (измерено 1/2)", text)
        self.assertIn("завершённым `task_id`", text)
        self.assertIn("отдельным ID считаются отдельно", text)

    def test_stats_journal_shows_status(self) -> None:
        self._write_session("a", "alice", [
            {"task_id": "T-1", "status": "cancelled", "runs": [self._run(1.0)]},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("| Статус |", text)
        self.assertIn("| ❌ `cancelled` |", text)

    def test_stats_limits_text_follows_config(self) -> None:
        both_null = supervisor_sync.limits_text({"milestones_global": None, "tasks_per_contributor": None})
        self.assertIn("без предела (снят)", both_null)
        self.assertIn("calibration.md", both_null)
        self.assertIn("субагенты на сессию: нет данных", both_null)  # ключа нет -> не «без предела»
        capped = supervisor_sync.limits_text({"milestones_global": 2, "tasks_per_contributor": 4, "subagents_per_session": 6})
        self.assertIn("до 2 майлстоунов", capped)
        self.assertIn("до 4 тасков", capped)
        self.assertIn("до 6 субагентов на сессию", capped)
        self.assertNotIn("сняты", capped)
        (self.tmp / "tools" / "team_config.json").write_text(
            json.dumps({"limits": {"milestones_global": 5, "tasks_per_contributor": None, "subagents_per_session": 6}}), encoding="utf-8")
        summary, _ = supervisor_sync.aggregate(self.tmp)
        text = supervisor_sync.render_stats_markdown(summary)
        self.assertIn("до 5 майлстоунов", text)
        self.assertIn("до 6 субагентов на сессию", text)
        self.assertNotIn("до 3 майлстоунов, до 3 тасков", text)

    def test_parallel_tests_null_suites_total_does_not_crash(self) -> None:
        self._write_session("s1", "alice", [
            {"task_id": "T-1", "status": "done", "parallel_tests": {"suites_total": None, "suites_passed": None, "used": False}, "runs": []},
            {"task_id": "T-2", "status": "done", "parallel_tests": {"suites_total": None, "suites_passed": None, "used": True}, "runs": []},
        ])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(summary["parallel_stats"]["tasks_with_tests"], 1)
        self.assertEqual(summary["parallel_stats"]["parallel_runs"], 1)
        self.assertEqual(summary["parallel_stats"]["suites_total"], 0)
        self.assertEqual(summary["parallel_stats"]["suites_passed"], 0)

    def test_dash_date_does_not_overwrite_iso_last_used(self) -> None:
        d = self.tmp / "logs" / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        for name, date in (("a_iso", "2026-12-31"), ("b_dash", "—"), ("c_old", "2026-12-01")):
            (d / f"{name}.json").write_text(
                json.dumps({
                    "session_id": name,
                    "date": date,
                    "contributor": "alice",
                    "milestone": "M0",
                    "tasks": [{"task_id": f"T-{name}", "status": "done", "skills_used": ["demo-skill"], "runs": []}],
                }),
                encoding="utf-8",
            )
        summary, _ = supervisor_sync.aggregate(self.tmp)
        rec = summary["resources"][("skill", "demo-skill")]
        self.assertEqual(rec["last_used"], "2026-12-31")

    def test_write_updates_swapped_markers_raises_without_modifying_files(self) -> None:
        readme = self.tmp / "README.md"
        original_readme = "head\n<!-- STATS:END -->\nmid\n<!-- STATS:START -->\ntail\n"
        readme.write_text(original_readme, encoding="utf-8")
        pfile = self.tmp / "logs" / "contributors" / "alice.json"
        pfile.parent.mkdir(parents=True, exist_ok=True)
        original_profile = '{"old": true}\n'
        pfile.write_text(original_profile, encoding="utf-8")
        summary, _ = supervisor_sync.aggregate(self.tmp)
        summary["profiles"]["alice"] = {"old": False}
        with self.assertRaises(ValueError):
            supervisor_sync.write_updates(self.tmp, summary)
        self.assertEqual(readme.read_text(encoding="utf-8"), original_readme)
        self.assertEqual(pfile.read_text(encoding="utf-8"), original_profile)

    def test_write_updates_uses_atomic_replace(self) -> None:
        from unittest.mock import patch

        self._write_session("s1", "alice", [{"task_id": "T-1", "status": "done", "runs": []}])
        summary, _ = supervisor_sync.aggregate(self.tmp)
        replaced: list[Path] = []
        real_replace = supervisor_sync.os.replace

        def spy_replace(src, dst):
            replaced.append(Path(dst).resolve())
            return real_replace(src, dst)

        with patch.object(supervisor_sync.os, "replace", side_effect=spy_replace):
            supervisor_sync.write_updates(self.tmp, summary)
        self.assertIn((self.tmp / "logs" / "contributors" / "alice.json").resolve(), replaced)
        self.assertIn((self.tmp / "README.md").resolve(), replaced)

    def test_write_updates_preserves_file_mode(self) -> None:
        self._write_session("s1", "alice", [{"task_id": "T-1", "status": "done", "runs": []}])
        readme = self.tmp / "README.md"
        os.chmod(readme, 0o644)
        before_mode = readme.stat().st_mode & 0o777
        summary, _ = supervisor_sync.aggregate(self.tmp)
        supervisor_sync.write_updates(self.tmp, summary)
        self.assertEqual(oct(readme.stat().st_mode & 0o777), oct(before_mode))


if __name__ == "__main__":
    unittest.main()
