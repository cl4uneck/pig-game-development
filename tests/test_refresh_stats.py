import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import refresh_stats as rs
import t3_usage


class RefreshStats(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out, self.stage = self.root / "out", self.root / "stage"
        self.logs = self.stage / "logs/sessions"
        self.logs.mkdir(parents=True)
        self.out.mkdir()
        self.session(self.logs, "published")

    def session(self, folder, key, finished=True):
        sid = "2026-12-16_alice_swarm_" + key
        data = dict(session_id=sid, schema_version=2, date="2026-12-16",
                    contributor="alice", milestone="swarm", tasks=[])
        if finished:
            data.update(finished_at="2026-12-16T20:00:00Z", swarm=dict(stop_reason="done"))
        p = folder / (sid + ".json")
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_refresh_fetches_both_refs_without_checkout(self):
        source, clone = self.root / "origin", self.root / "single-branch"
        source.mkdir()

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=t@example.org",
                                   "-c", "commit.gpgsign=false", *args], cwd=source, check=True,
                                  capture_output=True, timeout=60).stdout.decode().strip()

        git("init", "-b", "main")
        for name in ("README.md", "subagents.md", "docs/team/machines.yaml", "tools/example.py",
                     ".agents/skills/example.md", "logs/contributors/alice.json"):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")
        folder = source / "logs/sessions"
        folder.mkdir()
        first = self.session(folder, "first")
        git("add", ".")
        git("commit", "-qm", "history")
        sha = git("rev-parse", "HEAD")
        git("clone", "-q", "--single-branch", "--branch", "main", source.as_uri(), str(clone))
        with patch.object(rs, "DEV_URL") as dev:
            dev.fullmatch.return_value = True
            self.assertEqual(rs.snapshot(clone, self.out, False), (sha, False))
            self.assertEqual(len(list((self.out / "logs/sessions").glob("*.json"))), 1)
            git("switch", "--orphan", "session-logs")
            folder.mkdir(parents=True, exist_ok=True)
            second = self.session(folder, "second")
            git("add", ".")
            git("commit", "-qm", "publication")
            for offline in (False, True):
                stage = self.root / str(offline)
                self.assertEqual(rs.snapshot(clone, stage, offline), (sha, offline))
                self.assertEqual({p.name for p in (stage / "logs/sessions").glob("*.json")},
                                 {first.name, second.name})
                self.assertFalse((clone / "logs/sessions" / second.name).exists())

    def test_only_finished_local_once_and_no_edits(self):
        self.session(self.out, "published")
        local = self.session(self.out, "local")
        draft = self.session(self.out, "draft", False)
        self.session(self.out, "invalid").write_text("{", encoding="utf-8")
        self.assertEqual(rs.include_local(self.stage, [self.out], "alice"), (1, 1, 2))
        self.assertEqual(rs.include_local(self.stage, [self.out], "alice"), (2, 0, 2))
        self.assertEqual((self.logs / local.name).read_bytes(), local.read_bytes())
        self.assertFalse((self.logs / draft.name).exists())

    def test_lock_releases_and_same_output_is_not_rewritten(self):
        guard = self.root / "lock"
        with rs.lock(guard):
            with self.assertRaises(OSError), rs.lock(guard):
                self.fail("concurrent run")
        with rs.lock(guard):
            dest = self.out / "README.md"
            self.assertTrue(rs.replace_changed(dest, b"report"))
            self.assertFalse(rs.replace_changed(dest, b"report"))

    def test_watch_retries_busy_lock_runs_again_and_stops_on_disable(self):
        link = self.root / "startup.lnk"
        link.touch()
        runs = []

        def run():
            runs.append(len(runs))
            if len(runs) == 1:
                raise BlockingIOError()
            if len(runs) == 3:
                link.unlink()

        with patch.object(rs.time, "sleep"), patch.object(rs.time, "monotonic", side_effect=range(20)):
            rs.watch(link, run, interval=2)
        self.assertEqual(len(runs), 3)

    def test_fallback_prefers_latest_gate_and_usage(self):
        usage = Path("logs/usage/alice.json")
        for root, day in [(self.out, "2026-12-16"), (self.stage, "2026-12-15")]:
            (root / usage).parent.mkdir(parents=True)
            (root / rs.GATES).write_text(json.dumps(dict(checked_on=day)))
            row = dict.fromkeys(t3_usage.FIELDS, 0)
            row.update(day=day, model="unknown", turns=1, complete=1)
            report = dict(version=1, handle="alice", rates_date=day,
                          fallback_date=day, fallback_models=[], daily=[row])
            (root / usage).write_text(json.dumps(report))
        for path in [rs.GATES, usage]:
            rs.seed_cache(self.stage, self.out, path)
            self.assertEqual((self.stage / path).read_bytes(), (self.out / path).read_bytes())

    def test_failed_fetch_uses_cached_revision(self):
        def git(repo, *args, **kw):
            if args[0] == "remote":
                return b"https://github.com/cl4uneck/pig-game-development.git"
            if args[0] == "fetch":
                raise subprocess.TimeoutExpired("git", 90)
            if args[0] == "rev-parse":
                return b"abc"
            if args[0] == "archive":
                buf = rs.io.BytesIO()
                with rs.zipfile.ZipFile(buf, "w") as archive:
                    archive.writestr("README.md", "text")
                return buf.getvalue()
            return b""
        records = rs.session_store.Snapshot(refs={"main": "abc"})
        records.add(rs.session_store.Record("remote.json", b'{"session_id":"remote"}', "session-logs"))
        with patch.object(rs, "git", git), patch.object(rs.session_store, "snapshot",
                side_effect=[subprocess.TimeoutExpired("git", 90), records]) as lookup:
            self.assertEqual(rs.snapshot(self.root, self.stage, False), ("abc", True))
        self.assertEqual([call.kwargs.get("fetch", False) for call in lookup.call_args_list], [True, False])
        self.assertEqual((self.logs / "remote.json").read_bytes(), b'{"session_id":"remote"}')

    def test_local_session_cannot_shadow_published_id(self):
        local = self.session(self.out, "PUBLISHED")
        original = next(self.logs.glob("*.json")).read_bytes()
        self.assertEqual(rs.include_local(self.stage, [self.out], "alice"), (1, 0, 1))
        self.assertEqual(next(self.logs.glob("*.json")).read_bytes(), original)
        self.assertNotEqual(local.read_bytes(), original)

    def test_second_machine_and_enrollment_cutoff(self):
        args = SimpleNamespace(output=self.out, repo=self.root, contributor="alice", offline=True,
                               data_dir=None, workspace=self.root, sessions=[], since="2026-12-17T00:00:00+00:00")
        (self.stage / "README.md").write_text("previous")
        remote = self.stage / "logs/usage/alice.json"
        remote.parent.mkdir(parents=True)
        other = json.dumps(dict(version=2, handle="alice", machine="m-000000000000"))
        remote.write_text(other)
        machine = "m-1234567890ab"
        with patch.object(rs, "snapshot", return_value=("abc", True)), \
                patch.object(rs, "local_dirs", return_value=[]), \
                patch.object(t3_usage, "machine_alias", return_value=machine), \
                patch.object(rs.subprocess, "run", side_effect=subprocess.CalledProcessError(2, "t3")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                rs.refresh(args, self.stage)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--since") + 1], args.since)
        self.assertEqual(command[command.index("--output") + 1], str(remote.with_name(f"alice.{machine}.json")))
        self.assertEqual(remote.read_text(), other)

    def test_t3_timeout_does_not_clear_last_report_on_failed_build(self):
        args = SimpleNamespace(output=self.out, repo=self.root, contributor="alice",
                               offline=True, data_dir=None, workspace=self.root, sessions=[])
        for root in (self.out, self.stage):
            (root / "README.md").write_text("existing")
        errors = [subprocess.TimeoutExpired("t3", 300), subprocess.CalledProcessError(2, "sync")]
        with patch.object(rs, "snapshot", return_value=("abc", True)), \
                patch.object(rs, "local_dirs", return_value=[]), \
                patch.object(rs.subprocess, "run", side_effect=errors) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                rs.refresh(args, self.stage)
            self.assertEqual(run.call_count, 2)
        self.assertEqual((self.out / "README.md").read_text(), "existing")
