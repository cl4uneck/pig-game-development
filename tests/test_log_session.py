import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import log_session  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()


class TestCompactLog(unittest.TestCase):
    def test_compact_write_preserves_daily_objects(self):
        data = {"t3": {"snapshot": {"daily": [{"day": "2026-01-01", "through": "2026-01-31", "turns": 3}]}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            log_session.atomic_write_json(path, data, compact=True)
            self.assertEqual(path.read_bytes(), (json.dumps(data, separators=(",", ":")) + "\n").encode())


class TestSyncUsage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.args = ["--root", str(self.home), "sync-usage", "--contributor", "actor",
                     "--vendor", "openai", "--machine", "c-win"]
        self.doc = dict(version=2, handle="actor", machine="m-1234567890ab", providers={},
                        rates_date=None, fallback_date="2026-12-01", fallback_models=[], daily=[], daily_time=[],
                        diagnostics=dict(matched_projects=0, total_projects=1, matched_by=[],
                                         excluded_before_since_turns=0, clamped_outlier_turns=0))
        self.enterContext(patch("session_usage.bind", return_value=("ready", (self.home, self.home, None))))
        self.collect = self.enterContext(patch("session_usage.usage.collect", return_value=self.doc))
        self.publish = self.enterContext(patch.object(log_session, "publish", return_value={"ok": True}))

    def sync(self, *opts):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(log_session.main(self.args + list(opts)), 0)
        return Path(json.loads(out.getvalue())["path"])

    def test_sync_local_valid_and_optional_publish(self):
        path = self.sync()
        self.publish.assert_not_called()
        _, raw = log_session.checked_log(path)
        data = json.loads(raw)
        self.assertEqual(data["kind"], "usage-sync")
        self.assertEqual(data["tasks"], [])
        self.assertEqual(data["t3"]["snapshot"], self.doc)
        self.assertEqual((data["vendor"], data["machine"]), ("openai", "c-win"))
        path = self.sync("--publish", "--include-history", "--milestone", "M3")
        self.publish.assert_called_once_with(self.home, path)
        self.assertEqual(json.loads(path.read_bytes())["milestone"], "M3")
        self.assertEqual(self.collect.call_count, 2)

    def test_check_warns_on_empty_legacy_or_unmatched(self):
        path = self.sync()
        data = json.loads(path.read_bytes())
        args = ["publish", "--session", str(path), "--check"]
        for source, warning in ((self.doc, True), (dict(self.doc, daily_time=[
                dict(date="2026-12-10", active_ms=1, exec_ms=1, compute_ms=1, turns=1, threads=1, sessions=1)]), True),
                ({k: v for k, v in self.doc.items() if k not in ("daily_time", "diagnostics")}, True),
                (None, False)):
            data["t3"] = (dict(status="collected", since=None, snapshot=source)
                          if source is not None else dict(status="not_installed"))
            path.write_bytes(json.dumps(data).encode())
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(log_session.main(args), 0)
            self.assertEqual("t3_usage.py doctor" in err.getvalue(), warning)
        self.publish.assert_not_called()

    def test_no_publication_when_collection_fails(self):
        with patch("session_usage.bind", return_value=("different_owner", None)), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(log_session.main(self.args + ["--publish"]), 2)
        self.collect.assert_not_called()
        self.publish.assert_not_called()


class TestInitWorktree(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_logwt_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, timeout=60)
        self.clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(bare), str(self.clone)], check=True, capture_output=True, timeout=60)
        git(self.clone, "config", "user.email", "t@t")
        git(self.clone, "config", "user.name", "t")
        git(self.clone, "checkout", "-q", "-B", "main")
        (self.clone / "README.md").write_text("x\n")
        git(self.clone, "add", ".")
        git(self.clone, "commit", "-q", "-m", "init")
        git(self.clone, "push", "-q", "-u", "origin", "main")
        self.wts = self.tmp / "wts"

    def finished(self, suffix):
        sid = f"2026-12-13_c_M1_{suffix}"
        log = self.tmp / "logs/sessions" / (sid + ".json")
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(json.dumps(dict(schema_version=2, session_id=sid, date="2026-12-13",
                                        contributor="c", milestone="M1", swarm={"stop_reason": "done"},
                                        started_at="2026-12-13T00:00:00+00:00",
                                        finished_at="2026-12-13T01:00:00+00:00",
                                        t3={"status": "not_installed"})).encode())
        return log

    def test_publish_rejects_multiple_fetch_urls(self):
        url = "https://github.com/cl4uneck/pig-game-development.git"
        git(self.clone, "remote", "set-url", "origin", url)
        git(self.clone, "remote", "set-url", "--push", "origin", url)
        git(self.clone, "remote", "set-url", "--add", "origin", url)
        with self.assertRaisesRegex(ValueError, "expected development origin"):
            log_session.check_origin(self.clone, url)

    @patch.object(log_session, "check_origin")  # local bare fixture, URLs tested in test_guard_main
    def test_publish_race_retry_and_idempotence(self, _origin):
        first, other = self.finished("first"), self.finished("other")
        original = git(self.clone, "rev-parse", "HEAD")
        run = subprocess.run
        pushes = []

        def race(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "push"]:
                self.assertNotIn("GIT_INDEX_FILE", kwargs["env"])
                self.assertNotIn("PIG_ALLOW_MAIN_PUSH", kwargs["env"])
                self.assertEqual(kwargs["cwd"], self.clone)
                pushes.append(cmd)
                if len(pushes) == 1:
                    log_session.publish(self.clone, other)
            return run(cmd, *args, **kwargs)

        with patch.object(subprocess, "run", race):
            self.assertFalse(log_session.publish(self.clone, first)["already_published"])
            self.assertTrue(log_session.publish(self.clone, first)["already_published"])
        self.assertEqual(len(pushes), 3)
        for cmd in pushes:
            self.assertRegex(cmd[-1], r"^[0-9a-f]{40}:refs/heads/session-logs$")
        self.assertEqual(git(self.clone, "rev-list", "--count", "origin/session-logs"), "2")
        self.assertEqual(git(self.clone, "rev-parse", "origin/main"), original)
        self.assertEqual(len(git(self.clone, "ls-tree", "-r", "origin/session-logs").splitlines()), 2)
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), original)
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")
        self.assertEqual(len(git(self.clone, "worktree", "list").splitlines()), 1)

    @patch.object(log_session, "check_origin")
    def test_publish_failure_preserves_source(self, _origin):
        log = self.finished("fail")
        raw = log.read_bytes()
        git(self.clone, "remote", "set-url", "--push", "origin", str(self.tmp / "missing"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(log_session.main(["--root", str(self.clone), "publish", "--session", str(log)]), 2)
        self.assertEqual(log.read_bytes(), raw)
        self.assertEqual(len(git(self.clone, "worktree", "list").splitlines()), 1)
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")

    def historical_log(self):
        log = self.finished("existing")
        dest = self.clone / "logs/sessions" / log.name
        dest.parent.mkdir(parents=True)
        dest.write_bytes(log.read_bytes() + b"\n")
        log.write_bytes(log.read_bytes() + b"\r\n")
        git(self.clone, "add", ".")
        git(self.clone, "commit", "-qm", "legacy")
        git(self.clone, "push", "-q", "origin", "main")
        return log, git(self.clone, "rev-parse", "origin/main")

    @patch.object(log_session, "check_origin")
    def test_main_history_is_idempotent_or_conflicting(self, _origin):
        log, main = self.historical_log()
        with patch.object(log_session.http.client, "HTTPSConnection", side_effect=AssertionError):
            result = log_session.publish(self.clone, log)
            self.assertTrue(result["already_published"])
            self.assertEqual((result["branch"], result["sha"]), ("main", main))
            log.write_bytes(log.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "different log"):
                log_session.publish(self.clone, log)
        self.assertFalse(git(self.clone, "ls-remote", "origin", "refs/heads/session-logs"))

    @patch.object(log_session, "check_origin")
    def test_main_only_log_with_existing_session_branch(self, _origin):
        log, main = self.historical_log()
        other = log_session.publish(self.clone, self.finished("other"))
        with patch.object(log_session, "_dispatch", side_effect=AssertionError):
            result = log_session.publish(self.clone, log)
        self.assertTrue(result["already_published"])
        self.assertEqual((result["branch"], result["sha"]), ("main", main))
        self.assertEqual(git(self.clone, "rev-parse", "origin/session-logs"), other["sha"])

    @patch.object(log_session, "check_origin")
    def test_auth_failure_is_not_bootstrap(self, _origin):
        git(self.clone, "remote", "set-url", "origin", str(self.tmp / "unreachable"))
        with patch.object(log_session.session_store, "fetch_branch", return_value=git(self.clone, "rev-parse", "HEAD")), \
                patch.object(log_session, "_commit_log", side_effect=AssertionError), self.assertRaises(ConnectionError):
            log_session.publish(self.clone, self.finished("auth"))

    @patch.object(log_session, "check_origin")
    def test_disappeared_branch_cannot_be_recreated(self, _origin):
        log = self.finished("original")
        with patch.object(log_session.http.client, "HTTPSConnection") as network:
            result = log_session.publish(self.clone, log)
            self.assertEqual(result["recheck"], "pending")
            network.assert_not_called()
        log.write_bytes(log.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "different log"):
            log_session.publish(self.clone, log)
        git(self.tmp / "remote.git", "update-ref", "-d", "refs/heads/session-logs")
        with self.assertRaisesRegex(ValueError, "disappeared"):
            log_session.publish(self.clone, self.finished("again"))

    def test_dispatch_minimal_and_nonfatal(self):
        url = "https://github.com/cl4uneck/pig-game-development.git"
        with patch.dict(log_session.os.environ, GH_TOKEN="only-in-memory"), \
                patch.object(log_session.http.client, "HTTPSConnection") as connection:
            conn = connection.return_value
            conn.getresponse.return_value.status = 204
            self.assertEqual(log_session._dispatch(self.clone, url, "a" * 40, "sid"), "requested")
            args = conn.request.call_args.args
            self.assertEqual(args[:2], ("POST", "/repos/cl4uneck/pig-game-development/dispatches"))
            self.assertEqual(json.loads(args[2]), {"event_type": "session-log-published",
                             "client_payload": {"sha": "a" * 40, "session_id": "sid"}})
            conn.request.side_effect = OSError("offline")
            self.assertEqual(log_session._dispatch(self.clone, url, "a" * 40, "sid"), "pending")

    def test_canonical_paths_and_mixed_case_contributor(self):
        from session_log_validator import validate_log
        data = json.loads(self.finished("abc").read_bytes())
        data["contributor"] = "Serafym-lab"
        data["session_id"] = "2026-12-13_Serafym-lab_M1_abc"
        raw = json.dumps(data).encode()
        path = "logs/sessions/" + data["session_id"] + ".json"
        validate_log(path, raw)
        for bad in (path.lower(), path.upper(), path + ".bak", "extra/" + path,
                    path.replace("sessions/", "sessions/../"), path.replace("M1", "M1/extra")):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                validate_log(bad, raw)

    def test_publish_rejects_before_git(self):
        log = self.finished("bad")
        data = json.loads(log.read_bytes())
        with patch.object(subprocess, "run", side_effect=AssertionError):
            for changes in (dict(schema_version=1), dict(date="2026-12-14"), dict(contributor="C"),
                            dict(session_id="bad"), dict(milestone="M2"), dict(swarm={}),
                            dict(notes="x" * 524288), dict(notes="github_pat_example")):
                with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                    log.write_text(json.dumps({**data, **changes}))
                    log_session.publish(self.clone, log)

    def run_init(self, *extra, root=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = log_session.main(["--root", str(root or self.clone), "init", "--contributor", "c", "--milestone", "m",
                                   "--branch", "b", "--orchestrator-model", "m", "--session-id", "S1", *extra])
        return rc, out.getvalue(), err.getvalue()

    def test_init_uses_logs_worktree_and_keeps_main_clean(self):
        rc, out, _ = self.run_init("--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 0)
        path = Path(json.loads(out)["path"])
        self.assertTrue(path.is_absolute() and path.is_file())
        self.assertEqual(path, self.wts / "dev-logs-S1" / "logs" / "sessions" / "S1.json")
        self.assertEqual(git(self.clone, "status", "--short"), "")
        self.assertEqual(git(self.wts / "dev-logs-S1", "rev-parse", "--abbrev-ref", "HEAD"), "logs/S1")

    def test_init_avoids_lfs_during_fetch_and_worktree_add(self):
        run = subprocess.run
        seen = []

        def capture(cmd, *args, **kwargs):
            if cmd[0] == "git" and ("fetch" in cmd or "worktree" in cmd):
                self.assertEqual(kwargs["env"]["GIT_LFS_SKIP_SMUDGE"], "1")
                self.assertEqual(cmd[3:5], ["-c", "lfs.fetchexclude=*"])
                seen.append("fetch" if "fetch" in cmd else "worktree")
            return run(cmd, *args, **kwargs)

        with patch.dict(log_session.os.environ, GIT_LFS_SKIP_SMUDGE="0"), patch.object(subprocess, "run", capture):
            rc, _, err = self.run_init("--worktrees-dir", str(self.wts))
            self.assertEqual(rc, 0, err)
            self.assertEqual(log_session.os.environ["GIT_LFS_SKIP_SMUDGE"], "0")
        self.assertEqual(seen, ["fetch", "worktree"])

    def test_second_init_reuses_worktree(self):
        self.assertEqual(self.run_init("--worktrees-dir", str(self.wts))[0], 0)
        rc, _, err = self.run_init("--worktrees-dir", str(self.wts))  # same session id: file exists
        self.assertEqual(rc, 2)
        self.assertIn("already exists", err)

    def test_inside_logs_worktree_stays_there(self):
        self.run_init("--worktrees-dir", str(self.wts))
        wt = self.wts / "dev-logs-S1"
        (wt / "logs/sessions/S1.json").unlink()
        rc, out, _ = self.run_init("--worktrees-dir", str(self.wts), root=wt)
        self.assertEqual(rc, 0)
        self.assertEqual(Path(json.loads(out)["path"]), wt / "logs/sessions/S1.json")

    def test_out_keeps_old_behaviour(self):
        target = self.tmp / "custom" / "L.json"
        rc, out, _ = self.run_init("--out", str(target), "--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 0)
        self.assertEqual(Path(json.loads(out)["path"]), target)
        self.assertFalse(self.wts.exists())

    def test_git_error_is_reported(self):
        self.wts.mkdir()
        (self.wts / "dev-logs-S1").mkdir()  # exists but not a checkout of logs/S1
        rc, _, err = self.run_init("--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 2)
        self.assertIn("error", err)

    def _check_relative(self, use_env):
        import os
        cwd = os.getcwd()
        old = os.environ.get(log_session.WORKTREES_ENV)
        os.chdir(self.tmp)
        try:
            if use_env:
                os.environ[log_session.WORKTREES_ENV] = "wts"
                rc, out, _ = self.run_init()
            else:
                rc, out, _ = self.run_init("--worktrees-dir", "wts")
        finally:
            os.chdir(cwd)
            if old is None:
                os.environ.pop(log_session.WORKTREES_ENV, None)
            else:
                os.environ[log_session.WORKTREES_ENV] = old
        self.assertEqual(rc, 0)
        path = Path(json.loads(out)["path"]).resolve()
        self.assertTrue(path.is_file())
        listed = [Path(l.split(" ", 1)[1]).resolve() for l in
                  git(self.clone, "worktree", "list", "--porcelain").splitlines() if l.startswith("worktree ")]
        self.assertTrue(any(w in path.parents for w in listed if w != self.clone.resolve()), (path, listed))

    def test_relative_worktrees_dir_option(self):
        self._check_relative(False)

    def test_relative_worktrees_dir_env(self):
        self._check_relative(True)

    def test_validator_rejects_extra_secrets_and_camel_case_fields(self):
        from session_log_validator import validate_log
        data = json.loads(self.finished("sec").read_bytes())
        path = "logs/sessions/" + data["session_id"] + ".json"
        bad_notes = [
            "sk-" + "svcacct-" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789012345",
            "xox" + "b-" + "1234567890-1234567890-abcdefghijklmnopqrstuvwx",
            "AIza" + "SyD-1234567890abcdef1234567890abcdef",
            "ssh://admin:" + "s3cr3tp4ss@internal.example.com/repo",
            "postgres://user:" + "pass123@db.internal:5432/app",
            "<Developer" + 'Data Value="AAAA"/>',
            "<License " + "id='Terminal'>",
            '"Connect' + 'Cache" { "foo" "bar" }',
        ]
        for note in bad_notes:
            with self.subTest(note=note[:20]), self.assertRaises(ValueError):
                validate_log(path, json.dumps({**data, "notes": note}).encode())
        for key in ("authToken", "accessToken", "passwordHash", "private_key", "session_cookie"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_log(path, json.dumps({**data, key: "synthetic"}).encode())


class TestBannedSubagentEffort(unittest.TestCase):
    def test_orchestrator_role_is_case_insensitive_and_trimmed(self):
        self.assertIsNone(log_session.is_banned_subagent_effort("max", role="orchestrator"))
        self.assertIsNone(log_session.is_banned_subagent_effort("max", role="Orchestrator"))
        self.assertIsNone(log_session.is_banned_subagent_effort("max", role=" ORCHESTRATOR "))
        self.assertEqual(log_session.is_banned_subagent_effort("max", role="worker"), "max")
        self.assertEqual(log_session.is_banned_subagent_effort("ULTRA", role=""), "ultra")


if __name__ == "__main__":
    unittest.main()
