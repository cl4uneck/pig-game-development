"""Exercise real Git objects, including an orphan history and linked worktrees."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import session_store as store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "checkout"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.logs = self.repo / store.DIRECTORY
        self.logs.mkdir(parents=True)
        self.legacy = self.logs / "legacy name.json"
        self.raw = b'{"session_id":"SHORT", "schema_version":1}\n'
        self.legacy.write_bytes(self.raw)
        self.git("add", ".")
        self.git("commit", "-qm", "history")
        self.main = self.git("rev-parse", "HEAD")

    def git(self, *args, data=None):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                               "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                              input=data, cwd=self.repo, capture_output=True, check=True, timeout=60).stdout.decode().strip()

    def orphan(self, *items):
        self.git("read-tree", "--empty")
        for name, raw, mode in items:
            oid = self.git("hash-object", "-w", "--stdin", data=raw)
            self.git("update-index", "--add", "--cacheinfo", mode, oid, store.DIRECTORY + "/" + name)
        commit = self.git("commit-tree", self.git("write-tree"), "-m", "orphan")
        self.git("update-ref", "refs/remotes/origin/session-logs", commit)
        self.git("read-tree", self.main)
        return commit

    def test_local_main_before_bootstrap_and_isolated_directory(self):
        with patch.object(store, "remote_head", side_effect=AssertionError):
            records = store.snapshot(self.repo, strict=True)
        self.assertEqual(len(records), 1)
        self.assertEqual(records.refs["main"], self.main)
        self.assertIsNone(records.refs["session-logs"])
        folder = self.repo / "nested" / store.DIRECTORY
        folder.mkdir(parents=True)
        (folder / "a.json").write_text('{"session_id":"draft"}')
        with patch.object(store, "_run", side_effect=AssertionError):
            self.assertEqual(len(store.snapshot_directory(folder)), 1)
            self.assertEqual([r.stem for r in store.snapshot(self.repo / "nested")], ["a"])

    def test_batch_union_and_fresh_decodes(self):
        sha = self.orphan(("new.json", b'{"session_id":"new"}', "100644"),
                          ("also.json", self.raw, "100644"))
        self.git("update-ref", "refs/remotes/origin/main", self.main)
        with patch.object(store, "_run", wraps=store._run) as run:
            records = store.snapshot(self.repo, strict=True)
        batches = [c for c in run.call_args_list if "cat-file" in c.args]
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0].kwargs["input"].splitlines()), 2)
        self.assertEqual(records.refs["session-logs"], sha)
        self.assertEqual(len(records), 2)
        entry = records.find("missing", "short")
        entry.decode()["schema_version"] = 9
        self.assertEqual(entry.decode()["schema_version"], 1)
        self.git("update-ref", "refs/heads/session-logs", sha)
        self.git("update-ref", "-d", "refs/remotes/origin/session-logs")
        self.assertEqual(len(store.snapshot(self.repo)), 2)

    def test_cross_branch_crlf_copy_is_one_unmodified_record(self):
        crlf = self.raw.replace(b"\n", b"\r\n")
        self.orphan((self.legacy.name, crlf, "100644"))
        records = store.snapshot(self.repo, strict=True)
        self.assertEqual((len(records), records.diagnostics), (1, []))
        self.assertEqual(records.find(self.legacy.name, "SHORT").raw, crlf)

    def test_remote_conflict_by_filename_or_casefolded_id(self):
        for name, raw in [("other.json", b'{"session_id":"short"}'), ("LEGACY NAME.json", b'{}')]:
            self.orphan((name, raw, "100644"))
            with self.assertRaisesRegex(ValueError, "conflict"):
                store.snapshot(self.repo, strict=True)
            result = store.snapshot(self.repo)
            self.assertEqual(len(result), 1)
            self.assertIn("conflict", result.diagnostics[0]["error"])

    def test_windows_checkout_modified_copy_and_worktree_draft(self):
        other = self.tmp / "other checkout"
        self.git("worktree", "add", "-q", "--detach", str(other))
        (other / store.DIRECTORY / "draft.json").write_bytes(b'{"session_id":"draft"}')
        self.legacy.write_bytes(self.raw.replace(b"\n", b"\r\n"))
        result = store.snapshot(self.repo, include_local=True, strict=True)
        self.assertEqual((len(result), result.diagnostics), (2, []))
        self.legacy.write_bytes(b'{"session_id":"SHORT", "edit":true}')
        result = store.snapshot(self.repo, include_local=True, strict=True)
        self.assertEqual(result.find(self.legacy.name, "SHORT").raw, self.raw)
        self.assertIn("local", result.diagnostics[0]["error"])
        self.assertEqual(len(store.snapshot(self.repo)), 1)
        with patch.object(store, "_common", side_effect=[self.repo / ".git", self.tmp / "foreign"]):
            self.assertEqual(list(store.local_dirs(self.repo)), [self.logs])

    def test_unsafe_entries(self):
        self.orphan(("nested/bad.json", b"{}", "100644"), ("link.json", b"../a", "120000"),
                    ("exe.json", b"{}", "100755"))
        result = store.snapshot(self.repo)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result.diagnostics), 3)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            store.snapshot(self.repo, strict=True)
        for bad in ("../bad.json", "a\\b.json", "C:foo.json", "NUL.json"):
            self.assertFalse(store.safe_name(bad))

    def test_real_historical_records(self):
        if not store.is_checkout(ROOT) or not store.resolve(ROOT, "main"):
            self.skipTest("main is not available in this checkout")
        sha = store.resolve(ROOT, "main")
        records = store.snapshot_refs(ROOT, {"main": sha}, strict=True)
        names = subprocess.check_output(["git", "ls-tree", "-rz", "--name-only", sha, "--", store.DIRECTORY],
                                        cwd=ROOT).decode().split("\0")
        self.assertEqual({r.name for r in records}, {Path(n).name for n in names if n.endswith(".json")})
        self.assertGreaterEqual(len(records), 137)
        self.assertTrue(any(r.decode().get("schema_version", 1) == 1 for r in records))
        self.assertGreaterEqual(sum(not r.decode().get("finished_at") for r in records), 94)
        self.assertEqual(records.find("", "b7c73f").name, "2026-12-12_o-e-lytvynskyi_swarm_b7c73f.json")


if __name__ == "__main__":
    unittest.main()
