import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import relay_common as relay
import relay_pr as pr

SID = "2026-01-03_Serafym-lab_M1_abcdef"
BRANCH = "task/42-fix"
REF = "refs/relay/" + BRANCH
HEAD = "a" * 40
TEAM = {"serafym-lab", "cl4uneck", "o-e-lytvynskyi"}


class RelayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dev = ["--repo", "dev", "--branch", BRANCH, "--repo-root", str(self.root)]
        self.manifest = dict(schema_version=1, repo="dev", branch=BRANCH, slug="task__42-fix",
                             author_handle="Serafym-lab", pr_title="Test title", session_id=SID,
                             head_sha=HEAD, flow_task_id="t1", has_analytics_bundle=True)
        self.body = f"Closes #42\nRelay-Author: SERAFYM-lab\nSession-ID: {SID}"
        self.calls = []
        self.login = "cl4uneck"
        self.head = HEAD
        self.fail = None
        self.existing = ""
        self.with_log = True
        self.bundle = None
        self.remotes = {}
        self.start_mock(patch.object(pr, "download", side_effect=self.download))
        self.start_mock(patch.object(pr.gate, "load_humans", return_value=TEAM))
        self.start_mock(patch.object(relay, "run", side_effect=self.command))
        self.output = self.start_mock(patch("sys.stdout", new_callable=io.StringIO))

    def start_mock(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def download(self, args, directory):
        (directory / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        (directory / "PR_BODY.md").write_text(self.body, encoding="utf-8")
        if self.with_log:
            log = directory / "logs" / "sessions" / f"{SID}.json"
            log.parent.mkdir(parents=True)
            log.write_bytes(b"log")
        if self.manifest["has_analytics_bundle"] if self.bundle is None else self.bundle:
            (directory / "analytics.bundle").write_bytes(b"bundle")

    def command(self, cmd, root=None, **kwargs):
        self.calls.append(cmd)
        if self.fail in cmd:
            raise subprocess.CalledProcessError(1, cmd)
        if cmd[:2] == ["gh", "api"]:
            return self.login
        if cmd[:2] == ["gh", "pr"]:
            return f"https://github.com/{cmd[4]}/pull/123"
        if cmd[0] == "git":
            if cmd[1] == "remote":
                self.assertEqual(cmd[2:5], ["get-url", "--push", "--all"])
                return self.remotes.get(cmd[-1], f"git@github.com:cl4uneck/{relay.REPOS[self.manifest['repo']]}.git")
            if cmd[1] == "push":
                if self.manifest["repo"] == "dev":
                    directory = Path(kwargs["env"]["PIG_RELAY_PUBLISH_DIR"])
                    self.assertTrue((directory / "manifest.json").is_file())
                else:
                    self.assertNotIn("env", kwargs)
            return {"for-each-ref": self.existing, "fetch": "", "rev-parse": self.head, "log": "stat",
                    "push": "", "merge-base": "", "update-ref": ""}[cmd[1]]
        if "publish" in cmd:
            path = Path(cmd[cmd.index("--session") + 1])
            self.assertEqual(path.parts[-3:], ("logs", "sessions", SID + ".json"))
            self.assertTrue(path.is_file())
            return ""
        self.assertIn("--import-bundle", cmd)
        return ""

    def assert_no_writes(self):
        for cmd in self.calls:
            self.assertNotIn("push", cmd)
            self.assertNotIn("--import-bundle", cmd)
            self.assertNotIn("create", cmd)
            if "publish" in cmd:
                self.assertIn("--check", cmd)

    def test_dry_run_fetches_verifies_and_deletes_only_temporary_ref(self):
        with patch("builtins.input", side_effect=AssertionError):
            pr.main(self.dev + ["--dry-run", "--yes"])
        self.assert_no_writes()
        fetch = next(cmd for cmd in self.calls if "fetch" in cmd)
        self.assertEqual(fetch[-2:], ["ssh://pig-git@51.170.177.224/srv/pig-mirror/repos/pig-game-development.git",
                                     f"refs/heads/{BRANCH}:{REF}"])
        self.assertIn(["git", "log", "--stat", f"origin/main..{REF}"], self.calls)
        self.assertTrue(any("--check" in cmd for cmd in self.calls))
        self.assertEqual(self.calls[-1], ["git", "update-ref", "-d", REF, HEAD])
        for value in ("Reviewer: o-e-lytvynskyi", "Integrator: cl4uneck", "Relay author: Serafym-lab",
                      "stat", self.body, "gh pr create", "--import-bundle"):
            self.assertIn(value, self.output.getvalue())

    def test_default_no_and_confirmation(self):
        with patch("builtins.input", return_value="") as prompt:
            pr.main(self.dev)
        prompt.assert_called_once_with("Publish branch, session log, and open PR on GitHub? [y/N]: ")
        self.assert_no_writes()
        self.assertEqual(self.calls[-1][1], "update-ref")
        self.calls.clear()
        self.remotes["origin"] = "pig-git@pig-vps:/srv/pig-mirror/repos/pig-game-development.git"
        with patch("builtins.input", return_value="y"):
            pr.main(self.dev + ["--github-remote", "github"])
        push, publish, analytics, create, cleanup = self.calls[-5:]
        self.assertEqual(push, ["git", "push", "github", f"{REF}:refs/heads/{BRANCH}"])
        self.assertEqual([c[-1] for c in self.calls if c[:2] == ["git", "remote"]], ["github"])
        self.assertIn(["git", "log", "--stat", f"github/main..{REF}"], self.calls)
        self.assertEqual(publish[-2:], ["--github-remote", "github"])
        self.assertIn("publish", publish)
        self.assertNotIn("--check", publish)
        self.assertIn("--import-bundle", analytics)
        self.assertIn(str(self.root / "logs/analytics"), analytics)
        self.assertIn(str(self.root / ".analytics-local"), analytics)
        self.assertIn(str(self.root / "logs/analytics/events"), self.output.getvalue())
        self.assertEqual(create[:12], ["gh", "pr", "create", "--repo", "cl4uneck/pig-game-development",
                                       "--base", "main", "--head", BRANCH, "--title", "Test title", "--body-file"])
        self.assertEqual(create[-2:], ["--reviewer", "o-e-lytvynskyi"])
        self.assertEqual(cleanup, ["git", "update-ref", "-d", REF, HEAD])
        for value in ("PR #123", "HEAD SHA: " + HEAD, "t1",
                      'python3 tools/flow.py submit --input "$SUBMIT_REQUEST" --worktree "$TASK_WORKTREE"'):
            self.assertIn(value, self.output.getvalue())

    def test_base_yes_skips_session_and_absent_analytics(self):
        self.manifest.update(repo="base", session_id=None, has_analytics_bundle=False)
        self.with_log = False
        self.body = self.body.split("Session-ID")[0]
        with patch("builtins.input", side_effect=AssertionError):
            pr.main(["--repo", "base", *self.dev[2:], "--yes", "--reviewer", "o-e-lytvynskyi"])
        self.assertFalse(any("publish" in cmd or "--import-bundle" in cmd for cmd in self.calls))
        self.assertIn("cl4uneck/pig-game-base", self.calls[-2])

    def test_bundle_mismatch_in_either_direction(self):
        for self.bundle in (False, True):
            self.manifest["has_analytics_bundle"] = not self.bundle
            with self.assertRaisesRegex(ValueError, "bundle"):
                pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_wrong_push_url_or_multiple_destinations(self):
        good = "https://github.com/cl4uneck/pig-game-development.git"
        for name in ("origin", "github"):
            for url in (good + ".evil", good.replace("cl4uneck", "other"), good + "\n" + good):
                self.remotes = {name: url}
                with self.assertRaisesRegex(ValueError, "push URL"):
                    pr.main(self.dev + ["--github-remote", name, "--yes"])
        self.assert_no_writes()

    def test_log_falls_back_to_verified_staged_base(self):
        self.manifest["base_sha"] = base = "b" * 40
        for self.fail in (None, "--quiet"):
            self.calls.clear()
            pr.main(self.dev + ["--dry-run"])
            self.assertIn(["git", "merge-base", "--is-ancestor", base, REF], self.calls)
            self.assertIn(["git", "log", "--stat", f"{base}..{REF}"], self.calls)
        self.assert_no_writes()

    def test_reject_invalid_branch_before_download(self):
        with self.assertRaises(ValueError):
            pr.main(["--repo", "dev", "--branch", "task/x..x", "--repo-root", str(self.root)])
        pr.download.assert_not_called()

    def test_reject_manifest_and_author_mismatches(self):
        for field, value in (("repo", "base"), ("branch", "main"), ("author_handle", "cl4uneck"),
                             ("schema_version", 2), ("author_handle", "stranger")):
            with self.subTest(field=field), patch.dict(self.manifest, {field: value}), self.assertRaises(ValueError):
                pr.main(self.dev)
        self.body += "\nRelay-Author: Serafym-lab"
        with self.assertRaises(ValueError):
            pr.main(self.dev)
        self.assertEqual(self.calls, [])

    def test_require_three_distinct_team_members(self):
        for self.login in ("outsider", "SERAFYM-LAB"):
            with self.assertRaisesRegex(ValueError, "Integrator"):
                pr.main(self.dev)
        self.login = "cl4uneck"
        for reviewer in ("outsider", "Cl4uneck", "SERAFYM-lab"):
            with self.assertRaisesRegex(ValueError, "Reviewer"):
                pr.main(self.dev + ["--reviewer", reviewer])
        with self.assertRaisesRegex(ValueError, "unique"):
            pr.participants(TEAM | {"fourth"}, "Serafym-lab", None)
        self.assert_no_writes()

    def test_mirror_or_session_mismatch_always_cleans_up(self):
        for changes in ({"head_sha": "b" * 40}, {"session_id": "other"}, {}):
            self.with_log = bool(changes)
            with patch.dict(self.manifest, changes), self.assertRaises(ValueError):
                pr.main(self.dev + ["--yes"])
            self.assertEqual(self.calls[-1], ["git", "update-ref", "-d", REF, HEAD])
        self.assert_no_writes()

    def test_check_failure_or_push_failure_stops_publication(self):
        for self.fail in ("--check", "push", "create"):
            self.calls.clear()
            with self.assertRaises(subprocess.CalledProcessError):
                pr.main(self.dev + ["--yes"])
            self.assertIn(self.fail, self.calls[-2])
            self.assertEqual(self.calls[-1], ["git", "update-ref", "-d", REF, HEAD])
            if self.fail == "--check":
                self.assert_no_writes()

    def test_never_overwrite_or_delete_existing_ref(self):
        self.existing = REF
        with self.assertRaisesRegex(ValueError, "already in use"):
            pr.main(self.dev)
        self.assertEqual(self.calls[-1][1], "for-each-ref")


class ArchiveTests(unittest.TestCase):
    def archive(self, name, kind=tarfile.REGTYPE):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = "../outside" if kind == tarfile.SYMTYPE else ""
            archive.addfile(info)
        stream.seek(0)
        return stream

    def test_tar_rejects_traversal_links_and_unexpected_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("../manifest.json", "unity_gate/../../oops.log", "/PR_BODY.md",
                         "unity_gate/C:/a.txt", r"unity_gate/..\oops.txt", "unity_gate/a.exe",
                         "unity_gate/Con.txt", "unity_gate/COM9/a.log", "unity_gate/aux .log"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    pr.unpack(self.archive(name), Path(tmp))
            with self.assertRaises(ValueError):
                pr.unpack(self.archive("PR_BODY.md", tarfile.SYMTYPE), Path(tmp))
            pr.unpack(self.archive("./PR_BODY.md"), Path(tmp))
            self.assertTrue((Path(tmp) / "PR_BODY.md").is_file())

    def test_tar_entry_and_size_limits(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name in ("manifest.json", "PR_BODY.md"):
                info = tarfile.TarInfo(name)
                info.size = 2
                archive.addfile(info, io.BytesIO(b"aa"))
        for limit, value in (("MAX_ENTRIES", 1), ("MAX_FILE", 1), ("MAX_TOTAL", 3)):
            stream.seek(0)
            with tempfile.TemporaryDirectory() as tmp, patch.object(pr, limit, value), \
                    self.assertRaisesRegex(ValueError, "limits"):
                pr.unpack(stream, Path(tmp))
