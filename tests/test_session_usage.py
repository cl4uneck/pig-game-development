"""Team sessions share project-only cumulative T3 counters, never local settings."""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import log_session
import session_usage as sessions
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
            if args == ("remote", "get-url", "origin"):
                return b"https://github.com/cl4uneck/pig-game-development.git"
            self.assertEqual(args, ("rev-parse", "--path-format=absolute", "--git-common-dir"))
            return str(self.repo / ".git").encode()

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
