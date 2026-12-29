"""Team sessions share project-only cumulative T3 counters, never local settings."""
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import log_session
import session_usage as sessions
import stage_relay as stage
import t3_usage as usage


def snapshot(turns=1, machine="m-1234567890ab"):
    row = dict.fromkeys(usage.FIELDS, 0)
    row.update(day=datetime.now(timezone.utc).date().isoformat(), model="gpt-6.3-astra",
               provider="Codex 1", turns=turns, complete=turns, input=turns * 100)
    return dict(version=2, handle="actor", machine=machine, daily=[row],
                providers={"Codex 1": "disabled"}, rates_date=None, fallback_date="2026-12-01",
                fallback_models=[])


def item(doc):
    return {"status": "collected", "since": None, "snapshot": doc}


class SessionUsageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.repo = self.home / "workspace" / "pig-game-development"
        self.data = self.home / "userdata"
        self.data.mkdir()
        (self.data / "statev2.sqlite").touch()
        for directory in (".git", "logs/contributors", "logs/sessions", "logs/usage"):
            (self.repo / directory).mkdir(parents=True)
        for handle in ("actor", "other"):
            (self.repo / f"logs/contributors/{handle}.json").write_text("{}")

        def git(root, *args):
            if args == ("remote", "get-url", "--all", "origin"):
                return b"https://github.com/cl4uneck/pig-game-development.git"
            self.assertEqual(args, ("rev-parse", "--path-format=absolute", "--git-common-dir"))
            return str(self.repo / ".git").encode()

        self.find_data_dir = usage.find_data_dir
        for mock in (patch.object(sessions, "git_bytes", side_effect=git),
                     patch.object(Path, "home", return_value=self.home),
                     patch.object(usage, "find_data_dir", return_value=self.data)):
            mock.start()
            self.addCleanup(mock.stop)

    def session(self, suffix, doc):
        sid = f"2026-12-17_actor_M1_{suffix}"
        path = self.repo / f"logs/sessions/{sid}.json"
        log = dict(session_id=sid, schema_version=2, date="2026-12-17", milestone="M1",
                   contributor="actor", swarm={"stop_reason": "done"},
                   finished_at=datetime.now(timezone.utc).isoformat(), t3=item(doc))
        path.write_text(json.dumps(log))
        return path

    def test_default_userdata_without_environment_or_binding(self):
        default = self.home / ".t3" / "userdata"
        default.mkdir(parents=True)
        (default / "statev2.sqlite").touch()
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True), \
                patch.object(usage, "find_data_dir", self.find_data_dir):
            self.assertEqual(usage.find_data_dir(), default)
            status, source = sessions.bind(self.repo, "actor")
            self.assertEqual(status, "ready")
            self.assertEqual(source[0], default)
            with patch.object(usage, "collect", return_value=snapshot()):
                self.assertEqual(sessions.record(self.repo, {"contributor": "actor"}, finish=True), "collected")

    def test_exact_mirror_origin_allowlist(self):
        good = "pig-git@pig-vps:/srv/pig-mirror/repos/pig-game-development.git"
        for host in ("pig-vps", "51.170.177.224"):
            for prefix in (f"pig-git@{host}:", f"ssh://pig-git@{host}"):
                for suffix in ("", ".git"):
                    url = f"{prefix}/srv/pig-mirror/repos/pig-game-development{suffix}"
                    with patch.object(sessions, "git_bytes", return_value=(url + "\n").encode()):
                        self.assertTrue(sessions.trusted_origin(self.repo))
        for url in (good + ".evil", good.replace("pig-vps", "pig-vps.invalid"), good + "\n" + good,
                    good.replace("pig-git", "other"), good.replace("development", "base"),
                    good.replace("/srv", "/tmp/../srv"), good.replace(":/", ":22/"), good + " "):
            with self.subTest(url=url), patch.object(sessions, "git_bytes", return_value=(url + "\n").encode()):
                self.assertEqual(sessions.bind(self.repo, "actor"), ("unavailable", None))

    def test_mirror_origin_session_through_stage_dry_run(self):
        branch = "task/42-fix"
        url = "ssh://pig-git@pig-vps/srv/pig-mirror/repos/pig-game-development.git"
        receipt = self.home / "lease.json"
        receipt.write_text(json.dumps(dict(id="synthetic", fence=1)))
        env = dict(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", FLOW_LEASE_FILE=str(receipt),
                   GIT_AUTHOR_NAME="actor", GIT_AUTHOR_EMAIL="actor@example.org",
                   GIT_COMMITTER_NAME="actor", GIT_COMMITTER_EMAIL="actor@example.org")
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(patch.object(sessions, "git_bytes", log_session.git_bytes))
        self.enterContext(patch.object(usage, "collect", return_value=snapshot()))
        self.enterContext(patch.object(stage.gate, "load_humans", return_value={"actor"}))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

        def git(*args):
            return subprocess.run(["git", *args], cwd=self.repo, capture_output=True,
                                  check=True, text=True).stdout.strip()

        git("init", "-q", "-b", branch)
        git("remote", "add", "origin", url)
        git("add", "logs/contributors")
        git("commit", "-qm", "Base")
        base = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", base)
        git("commit", "-qm", "Fix", "--allow-empty")
        task = dict(id="synthetic", fence=1, number=42, owner="actor", status="working", branch=branch,
                    baseSha=base, expiresAt=4102444800000, handoffRequired=False)
        self.enterContext(patch.object(stage.relay.guard, "coordinate",
                                       return_value=dict(actor="actor", active=True, tasks=[task])))
        sid = datetime.now(timezone.utc).strftime("%Y-%m-%d_actor_M1_abcdef")
        log = self.home / f"logs/sessions/{sid}.json"
        log.parent.mkdir(parents=True)
        root = ["--root", str(self.repo)]
        self.assertEqual(log_session.main(root + ["init", "--contributor", "actor", "--milestone", "M1",
                          "--orchestrator-model", "example", "--branch", branch, "--session-id", sid,
                          "--out", str(log)]), 0)
        self.assertEqual(log_session.main(root + ["finish", "--session", str(log), "--stop-reason", "done"]), 0)
        self.assertEqual(log_session.main(root + ["publish", "--session", str(log), "--check"]), 0)
        with self.assertRaisesRegex(ValueError, "canonical development remote"):
            log_session.publish(self.repo, log)
        body = self.home / "PR_BODY.md"
        body.write_text(f"Refs #42\nRelay-Author: actor\nSession-ID: {sid}\n")
        with patch.object(stage, "upload") as upload:
            stage.main(["--repo-root", str(self.repo), "--repo", "dev", "--remote", "pig-vps",
                        "--session", str(log), "--title", "Fix", "--pr-body", str(body), "--dry-run"])
        upload.assert_not_called()

    def test_dangling_binding_is_rejected_without_link_retry(self):
        path = sessions.binding_path(self.repo.parent)
        path.parent.mkdir(parents=True)
        target = self.home / "missing"
        try:
            path.symlink_to(target)
        except OSError:
            # Windows can require developer mode for symlinks.
            is_symlink = Path.is_symlink
            self.enterContext(patch.object(Path, "is_symlink", lambda p: p == path or is_symlink(p)))
        with patch.object(os, "link") as link:
            self.assertEqual(sessions.bind(self.repo, "actor"), ("unavailable", None))
            link.assert_not_called()
        self.assertFalse(target.exists())

    def test_concurrent_binding_does_not_recurse(self):
        with patch.object(os, "link", side_effect=FileExistsError) as link:
            self.assertEqual(sessions.bind(self.repo, "actor"), ("unavailable", None))
        self.assertEqual(link.call_count, 1)

    def test_session_cli_automatic_enrollment_and_cutoff(self):
        path = self.repo / "logs/sessions/s.json"
        for command in (["init", "--contributor", "actor", "--milestone", "M1", "--branch", "task",
                         "--orchestrator-model", "example", "--out", str(path)],
                        ["finish", "--session", str(path), "--stop-reason", "done"]):
            with patch.object(usage, "collect", return_value=snapshot()) as collect, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(log_session.main(["--root", str(self.repo), *command]), 0)
            data = json.loads(path.read_bytes())
            if command[0] == "init":
                self.assertEqual(data["t3"], {"status": "ready"})
                collect.assert_not_called()
            else:
                since = data["t3"]["since"]
                sessions.utc(since)
                collect.assert_called_once_with(self.data, self.repo.parent, "actor", since=since)
                self.assertEqual(data["t3"]["snapshot"], snapshot())
                self.assertNotIn("userdata", json.dumps(data))
                self.assertEqual(sessions.bind(self.repo, "actor")[1][2], since)
        self.assertEqual(sessions.bind(self.repo, "other")[0], "different_owner")
        self.assertIsNone(sessions.bind(self.repo, "actor", history=True)[1][2])
        self.assertIsNone(sessions.bind(self.repo, "actor")[1][2])

    def test_nonblocking_without_t3_and_legacy_finish(self):
        log = {"contributor": "actor"}
        with patch.object(usage, "find_data_dir", return_value=self.home / "none"), patch.dict(
                "os.environ", {k: "" for k in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME")}):
            self.assertEqual(sessions.record(self.repo, log), "not_installed")
        with patch.object(usage, "collect", side_effect=sqlite3.Error("private info")):
            self.assertEqual(sessions.record(self.repo, log, finish=True), "error")
            self.assertNotIn("private info", json.dumps(log))
        with patch.object(usage, "collect", return_value=snapshot()):
            self.assertEqual(sessions.record(self.repo, log, finish=True), "collected")
            with patch.object(sessions, "MAX_SNAPSHOT", 30):
                self.assertEqual(sessions.record(self.repo, log, finish=True), "oversize")
                self.assertEqual(log["t3"], {"status": "oversize"})

    def test_clean_absence_and_previously_detected_database_disappears(self):
        missing = self.home / "absent"
        log = {"contributor": "actor"}
        with patch.object(usage, "find_data_dir", return_value=missing), patch.dict(
                "os.environ", {k: "" for k in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME")}):
            self.assertEqual(sessions.record(self.repo, log, finish=True), "not_installed")
        self.assertEqual(sessions.record(self.repo, log), "ready")
        self.data.joinpath("statev2.sqlite").unlink()
        self.assertEqual(sessions.record(self.repo, log, finish=True), "unavailable")
        workspace = self.repo.parent
        sessions.binding_path(workspace).unlink()
        with patch.object(usage, "find_data_dir", return_value=missing):
            self.assertEqual(sessions.record(self.repo, log, finish=True), "unavailable")
        self.data.joinpath("statev2.sqlite").touch()
        with patch.object(usage, "collect", return_value=snapshot()):
            self.assertEqual(sessions.record(self.repo, log, finish=True), "collected")

    def test_failed_finish_keeps_session_and_retry(self):
        path = self.repo / "logs/sessions/retry.json"
        base = ["--root", str(self.repo)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(log_session.main(base + ["init", "--contributor", "actor", "--milestone", "M1",
                "--branch", "task", "--orchestrator-model", "example", "--out", str(path)]), 0)
            with patch.object(usage, "collect", side_effect=sqlite3.Error("private")):
                self.assertEqual(log_session.main(base + ["finish", "--session", str(path),
                                                        "--stop-reason", "done"]), 2)
            self.assertEqual(json.loads(path.read_bytes())["t3"], {"status": "error"})
            with patch.object(usage, "collect", return_value=snapshot()):
                self.assertEqual(log_session.main(base + ["finish", "--session", str(path),
                                                        "--stop-reason", "done"]), 0)
            self.assertEqual(json.loads(path.read_bytes())["t3"]["status"], "collected")

    def test_finish_explains_each_failure_and_keeps_log(self):
        path = self.session("retry", snapshot())
        args = ["--root", str(self.repo), "finish", "--session", str(path), "--stop-reason", "quota"]
        for status, step in (("unavailable", "session_usage.py enroll --contributor <handle> --data-dir <path>"),
                             ("different_owner", "own OS account"), ("error", "database access")):
            err = io.StringIO()
            with self.subTest(status=status), contextlib.redirect_stderr(err), \
                    patch.object(sessions, "bind", return_value=(status, None)):
                self.assertEqual(log_session.main(args), 2)
                message = json.loads(err.getvalue())["error"]
                self.assertIn(status, message)
                self.assertIn(step, message)
                self.assertIn("finish --session <LOG> --stop-reason quota", message)
                self.assertNotIn(str(self.home), message)
                self.assertEqual(json.loads(path.read_bytes())["t3"], {"status": status})

    def test_oversize_compact_retry_keeps_counters_and_passes_local_check(self):
        doc = snapshot()
        row = doc["daily"][0]
        doc["daily"] = [dict(row, model=f"gpt-model-{i}") for i in range(1000)]
        doc["daily"][0]["opencode_log"] = 1
        self.assertGreater(len(json.dumps(item(doc)).encode()), sessions.MAX_SNAPSHOT)
        path = self.session("large", snapshot())
        log = json.loads(path.read_bytes())
        log["started_at"] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(log))
        finish = ["--root", str(self.repo), "finish", "--session", str(path), "--stop-reason", "done"]
        check = ["--root", str(self.repo), "publish", "--session", str(path), "--check"]
        err = io.StringIO()
        with patch.object(usage, "collect", return_value=doc), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()), patch.object(log_session, "git_bytes", side_effect=AssertionError):
            self.assertEqual(log_session.main(finish), 2)
            self.assertIn("oversize", err.getvalue())
            self.assertIn("--compact", err.getvalue())
            self.assertEqual(log_session.main(check), 2)
            self.assertEqual(log_session.main(finish + ["--compact"]), 0)
            self.assertEqual(log_session.main(check), 0)
        self.assertEqual(sessions.reports(self.repo)[("actor", doc["machine"])], doc)
        data = json.loads(path.read_bytes())
        self.assertEqual(data["session_id"], log["session_id"])
        self.assertEqual(data["t3"]["since"], sessions.bind(self.repo, "actor")[1][2])
        data["t3"]["snapshot"]["daily"][0]["unexpected"] = 1
        with self.assertRaises(ValueError):
            sessions.validate_snapshot(data)

    def test_log_limit_can_be_recovered_without_a_t3_installation(self):
        data = {"contributor": "actor", "tasks": [{"summary": "ok"}] * 15000}
        with patch.object(sessions, "bind", return_value=("not_installed", None)):
            self.assertEqual(sessions.record(self.repo, data, finish=True), "oversize")
            self.assertEqual(sessions.record(self.repo, data, finish=True, compact=True), "not_installed")
        self.assertEqual(len(data["tasks"]), 15000)

    def test_compact_long_history_preserves_dashboard_rows_and_measured_totals(self):
        from supervisor_sync import t3_delivery
        doc = snapshot()
        row = doc["daily"][0]
        start = datetime(2010, 1, 1, tzinfo=timezone.utc)
        doc["daily"] = [dict(row, day=(start + timedelta(days=i)).date().isoformat()) for i in range(3500)]
        doc["daily"][0].update(complete=0, input=0)
        doc["daily"][1].update(turns=2, partial=1, cached=10, output=20, priced=1,
                               micro_usd=123, opencode_log=1)
        latest = datetime.fromisoformat(doc["daily"][-1]["day"]).date()
        cutoff = (latest - timedelta(days=30)).isoformat()
        recent_days = [r["day"] for r in doc["daily"] if r["day"] >= cutoff]
        older_months = {r["day"][:7] for r in doc["daily"] if r["day"] < cutoff}
        default_limit = sessions.MAX_SNAPSHOT
        for limit, count in ((default_limit, len(older_months) + 1 + len(recent_days)), (1000, 2)):
            data = {"contributor": "actor"}
            with self.subTest(limit=limit), patch.object(sessions, "MAX_SNAPSHOT", limit), \
                    patch.object(sessions, "bind", return_value=("ready", (self.data, self.repo.parent, None))), \
                    patch.object(usage, "collect", return_value=doc):
                self.assertEqual(sessions.record(self.repo, data, finish=True, compact=True), "collected")
                result = sessions.validate_snapshot(data)
                rows = data["t3"]["snapshot"]["daily"]
                self.assertEqual(len(rows), count)
                for r in rows:
                    self.assertEqual(usage.iso_day(r["day"]), r["day"])
                    if "through" in r:
                        self.assertGreaterEqual(usage.iso_day(r["through"]), r["day"])
                    self.assertEqual((r["provider"], r["model"]), (row["provider"], row["model"]))
                    self.assertGreater(r["turns"], 0)
                    if limit == default_limit and "through" in r:
                        self.assertEqual(r["day"][:7], r["through"][:7])
                if limit == default_limit:
                    self.assertEqual([r["day"] for r in rows if r["day"] >= cutoff], recent_days)
                for field in usage.FIELDS:
                    self.assertEqual(sum(r[field] for r in rows), sum(r[field] for r in doc["daily"]))
                self.assertEqual(usage.summarize(result), usage.summarize(doc))
                snapshots = {("actor", doc["machine"]): result}
                rendered = usage.render_usage(self.repo, [], lambda _: [], snapshots)
                self.assertIn("2010-01-02", "\n".join(rendered))
                self.assertEqual(t3_delivery([], ["actor"], snapshots)[0][2], doc["daily"][-1]["day"])
                rows[0]["through"] = "2000-01-01"
                with self.assertRaises(ValueError):
                    sessions.validate_snapshot(data)

    def test_strict_admission_does_not_change_historical_reader(self):
        from session_log_validator import validate_log, validate_publication
        sid = "2026-12-17_actor_M1_test"
        path = f"logs/sessions/{sid}.json"
        log = dict(schema_version=2, session_id=sid, date="2026-12-17", contributor="actor", milestone="M1",
                   swarm={"stop_reason": "done"}, started_at="2026-12-17T00:00:00+00:00",
                   finished_at="2026-12-17T01:00:00+00:00")
        raw = json.dumps(log).encode()
        validate_log(path, raw)
        with self.assertRaises(ValueError):
            validate_publication(path, raw)
        for t3 in ({"status": "ready"}, {"status": "error"}, {"status": "oversize"},
                   {"status": "collected"}, dict(item(snapshot()), since="")):
            with self.subTest(t3=t3), self.assertRaises(ValueError):
                validate_publication(path, json.dumps(dict(log, t3=t3)).encode())
        for t3 in ({"status": "not_installed"}, item(snapshot())):
            self.assertEqual(validate_publication(path, json.dumps(dict(log, t3=t3)).encode())["t3"], t3)

    def test_project_database_to_team_report(self):
        # Simulate three independent local homes. Only the session log directory is shared.
        for number, actor in enumerate(("actor", "actor", "other")):
            home = self.home / f"host-{number}"
            folder = home / "userdata"
            folder.mkdir(parents=True)
            (folder / "environment-id").write_text(f"private-id-{number}")
            (folder / "settings.json").write_text(json.dumps({
                "providerInstances": {"codex": {"driver": "codex", "enabled": False}}}))
            with closing(sqlite3.connect(folder / "statev2.sqlite")) as db, \
                    patch.object(Path, "home", return_value=home), \
                    patch.object(usage, "find_data_dir", return_value=folder), \
                    patch.dict("os.environ", {"CODEX_HOME": str(home), "DEV_ANALYTICS_DISABLE_HOOKS": "1"}), \
                    contextlib.redirect_stdout(io.StringIO()):
                db.executescript("""
                    CREATE TABLE projection_projects(project_id,workspace_root);
                    CREATE TABLE orchestration_v2_projection_threads(thread_id,project_id);
                    CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id,driver,payload_json);
                    CREATE TABLE orchestration_v2_projection_provider_turns(
                      provider_turn_id,thread_id,provider_thread_id,run_attempt_id,status,started_at,payload_json);
                    CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id,run_id);
                    CREATE TABLE orchestration_v2_projection_runs(run_id,payload_json);
                    INSERT INTO orchestration_v2_projection_threads VALUES (1,1);
                    INSERT INTO orchestration_v2_projection_provider_threads VALUES (1,'codex','{}');
                """)
                db.execute("INSERT INTO projection_projects VALUES (1,?)", (str(self.repo.parent),))

                def turn(idx, stamp):
                    payload = dict(prompt="private-prompt", turnTokenUsage=dict(
                        usageScope="main_agent", usageStatus="complete", models=["gpt-6.3-astra"],
                        inputTokens=100, cachedInputTokens=60, outputTokens=10))
                    db.execute("INSERT INTO orchestration_v2_projection_provider_turns "
                               "VALUES (?,1,1,1,'completed',?,?)", (idx, stamp, json.dumps(payload)))
                    db.commit()

                turn(0, "2024-01-01T00:00:00Z")
                if number == 0:  # Only one machine has explicit consent for history.
                    sessions.bind(self.repo, actor, history=True)
                for idx in (1, 2):
                    day = datetime.now(timezone.utc).date().isoformat()
                    sid = f"{day}_{actor}_M1_run{number}{idx}"
                    path = self.repo / "logs/sessions" / (sid + ".json")
                    base = ["--root", str(self.repo)]
                    self.assertEqual(log_session.main(base + [
                        "init", "--contributor", actor, "--milestone", "M1", "--session-id", sid,
                        "--branch", "task", "--orchestrator-model", "example", "--out", str(path)]), 0)
                    turn(idx, datetime.now(timezone.utc).isoformat())
                    self.assertEqual(log_session.main(base + [
                        "finish", "--session", str(path), "--stop-reason", "done"]), 0)
                    raw = path.read_text()
                    self.assertNotIn("private-", raw)
                    self.assertNotIn("userdata", raw)
                    self.assertEqual(json.loads(raw)["t3"]["status"], "collected")
        results = usage.reports(self.repo)
        self.assertEqual(len(results["actor"][1]), 2)
        self.assertEqual(len(results["other"][1]), 1)
        self.assertEqual(results["actor"][0]["input"], 500)
        self.assertEqual(results["other"][0]["input"], 200)
        self.assertEqual(results["actor"][0]["cached"], 300)
        self.assertIn("выключен", "\n".join(usage.render_usage(self.repo, [], lambda _: [])))

    def test_reports_use_the_supplied_immutable_snapshot(self):
        path = self.session("published", snapshot(5))
        legacy = path.with_name("legacy.json")
        legacy.write_bytes(path.read_bytes())
        path.unlink()
        records = sessions.session_store.snapshot_directory(legacy.parent)
        legacy.unlink()
        self.assertEqual(list(sessions.reports(self.repo, records).values()), [snapshot(5)])

    def test_cumulative_snapshots_per_machine_and_legacy_fallback(self):
        path = self.repo / "logs/usage/actor.json"
        a, b = "m-1234567890ab", "m-111111111111"
        self.session("a", snapshot(5))
        self.session("b", snapshot(3))
        self.session("c", snapshot(2, b))
        path.write_text(json.dumps(snapshot(4)))
        (path.parent / f"actor.{b}.json").write_text(json.dumps(snapshot(8, b)))
        self.assertEqual(sessions.reports(self.repo), {("actor", a): snapshot(5), ("actor", b): snapshot(8, b)})
        legacy = snapshot(9)
        legacy["version"] = 1
        del legacy["machine"], legacy["providers"], legacy["daily"][0]["provider"]
        path.write_text(json.dumps(legacy))
        self.assertEqual(len(sessions.reports(self.repo)), 2)
        path.rename(path.parent / "other.json")
        with self.assertRaises(ValueError):
            sessions.reports(self.repo)

    def test_reject_tampering_before_any_publication(self):
        doc = snapshot()
        for bad in (dict(item(doc), text="private"), item(dict(doc, prompt="private")),
                    item(dict(doc, handle="other")), item(dict(doc, machine="C:/Users/private")),
                    item(dict(doc, daily=[dict(doc["daily"][0], tool="private")])),
                    dict(item(doc), since="2999-01-01T00:00:00+00:00")):
            with self.subTest(fields=list(bad)):
                path = self.session("bad", doc)
                log = json.loads(path.read_bytes())
                log["t3"] = bad
                path.write_text(json.dumps(log))
                with patch.object(log_session, "git_bytes", side_effect=AssertionError), self.assertRaises(ValueError):
                    log_session.publish(self.repo, path)
                with self.assertRaises(ValueError):
                    sessions.reports(self.repo)


if __name__ == "__main__":
    unittest.main()
