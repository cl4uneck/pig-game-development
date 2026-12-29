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
import log_session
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
                             head_sha=HEAD, has_analytics_bundle=True)
        self.task = dict(id="private-task", fence=3, branch=BRANCH, number=42, status="working",
                         owner="Serafym-lab", expiresAt=4102444800000, handoffRequired=False, baseSha="b" * 40)
        self.manifest["assignment"] = relay.guard.relay_binding(self.task, self.manifest)
        self.start_mock(patch.object(relay.guard, "coordinate",
                                     return_value=dict(active=True, actor="cl4uneck", tasks=[self.task])))
        self.remote_sha = None
        self.pulls = []
        self.closed_pulls = []
        self.fail_log = False
        self.lost_response = False
        self.final_sha = HEAD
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
        self.real_log_main = log_session.main
        self.log_main = self.start_mock(patch.object(log_session, "main", side_effect=self.publish_log))
        self.output = self.start_mock(patch("sys.stdout", new_callable=io.StringIO))

    def publish_log(self, argv, *, before_write):
        relay.run([sys.executable, log_session.__file__, *argv], self.root)
        return 0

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

    def pull(self, sha=HEAD):
        repo = {"full_name": "cl4uneck/" + relay.REPOS[self.manifest["repo"]]}
        return dict(number=123, state="open", user={"login": self.login}, title=self.manifest["pr_title"],
                    body=self.body, head=dict(repo=repo, ref=BRANCH, sha=sha), base=dict(repo=repo, ref="main"))

    def command(self, cmd, root=None, **kwargs):
        self.calls.append(cmd)
        if self.fail in cmd:
            raise subprocess.CalledProcessError(1, cmd)
        if cmd[:2] == ["gh", "api"]:
            if cmd[2] == "user":
                return self.login
            if self.manifest["repo"] == "base":
                self.assertTrue(cmd[2].startswith("repos/cl4uneck/pig-game-base/pulls?"))
                if "/pulls?state=closed&head=cl4uneck:" + BRANCH in cmd[2]:
                    return json.dumps(self.closed_pulls)
            self.assertIn("/pulls?state=open&head=cl4uneck:" + BRANCH, cmd[2])
            return json.dumps(self.pulls)
        if cmd[:2] == ["gh", "pr"]:
            body_file = Path(cmd[cmd.index("--body-file") + 1])
            self.assertEqual(body_file.read_text(encoding="utf-8"), self.body)
            self.pulls = [self.pull(self.final_sha)]
            if self.lost_response:
                raise subprocess.CalledProcessError(1, cmd)
            return f"https://github.com/{cmd[cmd.index('--repo') + 1]}/pull/123"
        if cmd[0] == "git":
            if cmd[1] == "remote":
                self.assertIn(cmd[2:-1], (["get-url", "--push", "--all"], ["get-url", "--all"]))
                return self.remotes.get(cmd[-1], f"git@github.com:cl4uneck/{relay.REPOS[self.manifest['repo']]}.git")
            if cmd[1] == "--no-replace-objects":
                return ""
            if cmd[1] == "ls-remote":
                return f"{self.remote_sha}\t{cmd[-1]}" if self.remote_sha else ""
            if cmd[1] in ("push", "hook"):
                self.remote_sha = HEAD
                if cmd[1] == "hook":
                    record = Path(cmd[3].split("=", 1)[1]).read_bytes()
                    self.assertEqual(record, f"{REF} {HEAD} refs/heads/{BRANCH} {HEAD}\n".encode())
                if self.manifest["repo"] == "dev":
                    directory = Path(kwargs["env"]["PIG_RELAY_PUBLISH_DIR"])
                    self.assertTrue((directory / "manifest.json").is_file())
                else:
                    self.assertNotIn("PIG_RELAY_PUBLISH_DIR", kwargs["env"])
            return {"for-each-ref": self.existing, "fetch": "", "rev-parse": self.head, "log": "stat",
                    "push": "", "hook": "", "merge-base": "", "update-ref": ""}[cmd[1]]
        if "publish" in cmd:
            if self.fail_log and "--check" not in cmd:
                raise subprocess.CalledProcessError(1, cmd)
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
            self.assertNotIn("edit", cmd)
            self.assertNotIn("hook", cmd)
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
        prompt.assert_called_once_with("Publish branch, session log, and create or update PR on GitHub? [y/N]: ")
        self.assert_no_writes()
        self.assertEqual(self.calls[-1][1], "update-ref")
        self.calls.clear()
        self.remotes["origin"] = "pig-git@pig-vps:/srv/pig-mirror/repos/pig-game-development.git"
        with patch("builtins.input", return_value="y"):
            pr.main(self.dev + ["--github-remote", "github"])
        push, publish, analytics, create, cleanup = [c for c in self.calls
            if c[1] in ("push", "update-ref", "pr") or ("publish" in c and "--check" not in c)
            or "--import-bundle" in c]
        self.assertEqual(push, ["git", "push", "github", f"{REF}:refs/heads/{BRANCH}"])
        self.assertEqual({c[-1] for c in self.calls if c[:2] == ["git", "remote"]}, {"github"})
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
        for private in ("private-task", "flow_task_id", "flow_fence", self.manifest["assignment"]):
            self.assertNotIn(private, self.output.getvalue())
        for value in ("PR #123", "HEAD SHA: " + HEAD,
                      'python3 tools/flow.py submit --input "$SUBMIT_REQUEST" --worktree "$TASK_WORKTREE"'):
            self.assertIn(value, self.output.getvalue())

    def test_base_yes_skips_session_and_absent_analytics(self):
        self.manifest.update(repo="base", has_analytics_bundle=False)
        self.with_log = False
        with patch("builtins.input", side_effect=AssertionError):
            pr.main(["--repo", "base", *self.dev[2:], "--yes", "--reviewer", "o-e-lytvynskyi"])
        self.assertFalse(any("publish" in cmd or "--import-bundle" in cmd for cmd in self.calls))
        relay.guard.coordinate.assert_not_called()
        for value in ("https://github.com/cl4uneck/pig-game-base/pull/123", "PR #123", HEAD,
                      "agreed pig-game-base submission process"):
            self.assertIn(value, self.output.getvalue())
        self.assertNotIn("flow.py submit", self.output.getvalue())

    def base_rework(self):
        self.manifest.update(repo="base", has_analytics_bundle=False)
        self.manifest.pop("assignment")
        self.with_log = False
        self.remote_sha = "c" * 40
        self.pulls = [dict(self.pull(self.remote_sha), title="Previous",
                           body=self.body.replace("abcdef", "123456"))]
        return ["--repo", "base", *self.dev[2:], "--yes"]

    def test_base_rework_fast_forwards_and_edits_same_pr_then_retries(self):
        args = self.base_rework()
        old = self.remote_sha
        pr.main(args)
        check = ["git", "--no-replace-objects", "merge-base", "--is-ancestor", old, HEAD]
        push = ["git", "push", "origin", f"{REF}:refs/heads/{BRANCH}"]
        self.assertLess(self.calls.index(check), self.calls.index(push))
        edit, = [c for c in self.calls if c[:2] == ["gh", "pr"]]
        self.assertEqual(edit[:-1], ["gh", "pr", "edit", "123", "--repo", "cl4uneck/pig-game-base",
                                     "--title", self.manifest["pr_title"], "--body-file"])
        pr.main(args)
        self.assertEqual(self.calls.count(push), 1)
        self.assertEqual(sum("edit" in c for c in self.calls), 2)
        self.assertFalse(any("create" in c or "submit" in c for c in self.calls))
        relay.guard.coordinate.assert_not_called()
        self.assertIn("PR #123\nHEAD SHA: " + HEAD, self.output.getvalue())
        self.assertNotIn("flow.py submit", self.output.getvalue())

    def test_base_rework_rejects_conflicting_or_diverged_pr_before_writes(self):
        args = self.base_rework()
        row, = self.pulls
        for self.pulls in ([row, dict(row, number=124)], [dict(row, state="closed")],
                           [dict(row, body=row["body"].replace("SERAFYM-lab", "cl4uneck"))],
                           [dict(row, base=dict(row["base"], ref="next"))],
                           [dict(row, head=dict(row["head"], ref="task/42-other"))]):
            with self.subTest(pulls=self.pulls), self.assertRaises(ValueError):
                pr.main(args)
        self.pulls = [row]
        self.fail = "--is-ancestor"
        with self.assertRaises(subprocess.CalledProcessError):
            pr.main(args)
        self.assert_no_writes()

    def test_base_closed_pr_hidden_from_open_list_blocks_creation(self):
        args = self.base_rework()
        self.closed_pulls = [dict(self.pulls.pop(), state="closed")]
        with self.assertRaisesRegex(ValueError, "closed PR"):
            pr.main(args)
        self.assert_no_writes()

    def test_base_rework_checks_final_head(self):
        args = self.base_rework()
        self.final_sha = "d" * 40
        with self.assertRaisesRegex(ValueError, "Published PR"):
            pr.main(args)
        self.assertNotIn("PR #123", self.output.getvalue())

    def test_rework_rejects_foreign_or_missing_pr_author_before_writes(self):
        for repo in ("base", "dev"):
            for user in ({"login": "foreign"}, None, {"login": 123}):
                with self.subTest(repo=repo, user=user):
                    self.calls.clear()
                    self.manifest["repo"] = repo
                    self.remote_sha = old = "c" * 40
                    self.task.update(pr=123, sha=old, status="rework")
                    self.pulls = [dict(self.pull(old), user=user)]
                    with self.assertRaisesRegex(ValueError, "PR author.*integrator"):
                        pr.main(["--repo", repo, *self.dev[2:], "--yes"])
                    self.assert_no_writes()

    def test_rework_accepts_case_insensitive_integrator_login(self):
        self.remote_sha = old = "c" * 40
        self.task.update(pr=123, sha=old, status="rework")
        self.pulls = [dict(self.pull(old), user={"login": "CL4UNECK"})]
        pr.main(self.dev + ["--yes"])
        self.assertTrue(any("edit" in cmd for cmd in self.calls))

    def test_both_repos_require_one_matching_session_id(self):
        original = self.body
        for repo in ("dev", "base"):
            self.manifest["repo"] = repo
            for self.body in (original.split("Session-ID")[0], original + "\nSession-ID: " + SID,
                              original.replace(SID, SID.replace("Serafym-lab", "cl4uneck")),
                              original.replace("abcdef", "aaaaaa")):
                with self.subTest(repo=repo, body=self.body), self.assertRaisesRegex(ValueError, "Session-ID"):
                    pr.main(["--repo", repo, *self.dev[2:], "--yes"])
        self.assertEqual(self.calls, [])

    def test_retry_after_log_failure_rechecks_guard_and_continues(self):
        self.fail_log = True
        with self.assertRaises(subprocess.CalledProcessError):
            pr.main(self.dev + ["--yes"])
        self.fail_log = False
        pr.main(self.dev + ["--yes"])
        for op in ("push", "hook", "create"):
            self.assertEqual(sum(op in c for c in self.calls), 1)
        self.assertEqual(sum("publish" in c and "--check" not in c for c in self.calls), 2)

    def test_lease_loss_after_log_push_blocks_retry_and_dispatch(self):
        self.log_main.side_effect = self.real_log_main
        url = b"https://github.com/cl4uneck/pig-game-development.git"
        store = log_session.session_store
        for code in (1, 0):
            self.calls.clear()
            self.remote_sha = None

            def push(cmd, **kwargs):
                self.assertEqual(cmd[:3], ["git", "push", "origin"])
                self.task.update(status="review", expiresAt=0, pr=123, sha=HEAD)
                return subprocess.CompletedProcess(cmd, code)

            with (
                self.subTest(push_exit=code), patch.dict(self.task),
                patch("sys.stderr", new_callable=io.StringIO) as errors,
                patch.object(log_session, "checked_log", return_value=("log", b"log")),
                patch.object(log_session, "git_bytes", side_effect=[url, b""]),
                patch.object(log_session, "check_origin"),
                patch.object(log_session, "_commit_log", return_value="c" * 40) as commit,
                patch.object(store, "snapshot_refs") as snapshot,
                patch.object(store, "fetch_branch", return_value="d" * 40),
                patch.object(store, "remote_head", side_effect=[None, "d" * 40, "d" * 40]),
                patch.object(subprocess, "run", side_effect=push) as pushes,
                patch.dict(log_session.os.environ, GH_TOKEN="mock"),
                patch.object(log_session.http.client, "HTTPSConnection") as connection,
            ):
                snapshot.return_value.find.return_value = None
                with self.assertRaisesRegex(ValueError, "Session log publication failed"):
                    pr.main(self.dev + ["--yes"])
                self.assertIn("assignment", errors.getvalue())
                self.assertEqual(commit.call_count, 2 if code else 1)
                pushes.assert_called_once()
                connection.return_value.request.assert_not_called()
                self.assertFalse(any("--import-bundle" in c or "pr" in c for c in self.calls))

    def test_guard_rejects_lost_lease_on_noop(self):
        self.remote_sha = HEAD
        self.fail = "pre-push"
        with self.assertRaises(subprocess.CalledProcessError):
            pr.main(self.dev + ["--yes"])
        self.assertTrue(any("hook" in c for c in self.calls))
        self.assertFalse(any("create" in c or ("publish" in c and "--check" not in c) for c in self.calls))

    def test_same_owner_reassigned_after_staging_fails_before_writes(self):
        self.remote_sha = HEAD
        self.task["fence"] += 1
        with self.assertRaisesRegex(ValueError, "assignment"):
            pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_rework_updates_existing_number_and_checks_ancestry(self):
        self.remote_sha = old = "c" * 40
        self.task.update(pr=123, sha=old, status="rework")
        self.pulls = [dict(self.pull(old), title="Previous", body=self.body.replace("abcdef", "123456"))]
        pr.main(self.dev + ["--yes"])
        self.assertIn(["git", "--no-replace-objects", "merge-base", "--is-ancestor", old, HEAD], self.calls)
        edit, = [c for c in self.calls if "edit" in c]
        self.assertEqual(edit[:4], ["gh", "pr", "edit", "123"])
        self.assertIn("--title", edit)
        self.assertIn("--body-file", edit)
        self.assertFalse(any("create" in c for c in self.calls))
        self.assertIn("PR #123", self.output.getvalue())

    def test_post_submit_retry_only_confirms_exact_pr(self):
        self.pulls = [dict(self.pull(), body=self.body.replace("\n", "\r\n") + "\r\n")]
        for status in ("submitted", "review"):
            with self.subTest(status=status), patch("builtins.input", side_effect=AssertionError):
                self.task.update(status=status, pr=123, sha=HEAD, expiresAt=0)
                self.output.seek(0)
                self.output.truncate()
                pr.main(self.dev)
                self.assert_no_writes()
                self.assertFalse(any("publish" in c for c in self.calls))
                self.assertIn("https://github.com/cl4uneck/pig-game-development/pull/123", self.output.getvalue())
                self.assertIn("PR #123\nHEAD SHA: " + HEAD, self.output.getvalue())
                self.assertNotIn("flow.py submit", self.output.getvalue())

    def test_post_submit_rejects_stale_evidence_or_conflicting_pr_without_writes(self):
        row = self.pull()
        for status in ("submitted", "review"):
            self.task.update(status=status, pr=123, sha=HEAD, expiresAt=0)
            for bad in (dict(title="New title"), dict(body=self.body + "\nNew evidence"),
                        dict(body=self.body.replace("abcdef", "123456")),
                        dict(body=self.body.replace("SERAFYM-lab", "other")),
                        dict(user={"login": "other"}), dict(number=124),
                        dict(head=dict(row["head"], sha="c" * 40)),
                        dict(head=dict(row["head"], ref="task/42-other")),
                        dict(base=dict(row["base"], repo={"full_name": "other/repo"})), None):
                self.pulls = [dict(row, **bad)] if bad else []
                with self.subTest(status=status, bad=bad), self.assertRaises(ValueError):
                    pr.main(self.dev + ["--yes"])
            self.pulls = [row]
            for changes in (dict(sha="d" * 40), dict(pr=None), dict(pr=124), dict(number=41),
                            dict(id="other"), dict(fence=4), dict(owner="other")):
                with self.subTest(status=status, changes=changes), patch.dict(self.task, changes), \
                        self.assertRaises(ValueError):
                    pr.main(self.dev + ["--yes"])
        self.assert_no_writes()
        self.assertFalse(any("publish" in c for c in self.calls))

    def test_expired_write_lease_stops_before_publication(self):
        for status in ("working", "rework"):
            for expires in (0, 1):
                self.task.update(status=status, expiresAt=expires)
                with self.subTest(status=status, expires=expires), self.assertRaisesRegex(ValueError, "assignment"):
                    pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_rework_assignment_changes_during_remote_lookup_stop_before_push(self):
        self.task.update(status="rework", pr=123, sha=HEAD)
        self.pulls = [self.pull()]
        for changes in (dict(status="review", expiresAt=0), dict(fence=4), dict(sha="c" * 40),
                        dict(pr=124), dict(expiresAt=0)):
            def lookup(*args):
                self.task.update(changes)
                return HEAD

            with self.subTest(changes=changes), patch.dict(self.task), \
                    patch.object(relay, "remote_head", side_effect=lookup), self.assertRaises(ValueError):
                pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_review_between_preflight_and_push_blocks_even_a_fast_forward(self):
        self.remote_sha = old = "c" * 40
        self.task.update(status="rework", pr=123, sha=old)
        self.pulls = [self.pull(old)]

        def confirm(prompt):
            self.task.update(status="review", sha=HEAD, expiresAt=0)
            return "yes"

        with patch("builtins.input", side_effect=confirm), self.assertRaisesRegex(ValueError, "assignment"):
            pr.main(self.dev)
        self.assert_no_writes()

    def test_losing_lease_after_each_write_blocks_the_next_command(self):
        for existing in (False, True):
            if existing:
                self.task.update(status="rework", pr=123, sha="c" * 40)
                self.pulls = [self.pull(self.task["sha"])]
            for stop_after in ("push", "publish", "--import-bundle"):
                self.calls.clear()
                self.remote_sha = self.task.get("sha")

                def command(cmd, *args, **kwargs):
                    result = self.command(cmd, *args, **kwargs)
                    if stop_after in cmd and "--check" not in cmd:
                        self.task.update(status="review", expiresAt=0, sha=HEAD, pr=123)
                    return result

                with self.subTest(existing=existing, stop_after=stop_after), patch.dict(self.task), \
                        patch.object(relay, "run", side_effect=command):
                    with self.assertRaisesRegex(ValueError, "assignment"):
                        pr.main(self.dev + ["--yes"])
                    writes = [c for c in self.calls if "--check" not in c and
                              any(op in c for op in ("push", "publish", "--import-bundle", "edit", "create"))]
                    self.assertIn(stop_after, writes[-1])

    def test_ambiguous_creation_reconciles_exact_existing_pr(self):
        self.lost_response = True
        with self.assertRaises(subprocess.CalledProcessError):
            pr.main(self.dev + ["--yes"])
        self.lost_response = False
        pr.main(self.dev + ["--yes"])
        self.assertEqual(sum("create" in c for c in self.calls), 1)
        self.assertEqual(sum("edit" in c for c in self.calls), 1)

    def test_first_publication_rejects_ambiguous_or_conflicting_matches(self):
        for self.pulls in ([self.pull(), self.pull()], [dict(self.pull(), user={"login": "other"})],
                           [dict(self.pull(), body=self.body + "\nOther")], [self.pull("d" * 40)]):
            with self.assertRaises(ValueError):
                pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_mismatched_or_closed_pr_and_diverged_history_stop_before_writes(self):
        old = self.remote_sha = "c" * 40
        self.task.update(pr=123, sha=old, status="rework")
        row = self.pull(old)
        foreign = {"full_name": "other/pig-game-development"}
        for bad in (dict(number=321), dict(state="closed"), dict(body="Relay-Author: other"),
                    dict(base=dict(row["base"], repo=foreign)), dict(base=dict(row["base"], ref="next")),
                    dict(head=dict(row["head"], repo=foreign)), dict(head=dict(row["head"], ref="task/42-other")),
                    dict(head=dict(row["head"], sha="d" * 40)), None):
            self.pulls = [dict(row, **bad)] if bad else []
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pr.main(self.dev + ["--yes"])
        self.pulls = [row]
        self.fail = old
        with self.assertRaises(subprocess.CalledProcessError):
            pr.main(self.dev + ["--yes"])
        self.assert_no_writes()

    def test_verify_final_head_before_reporting_success(self):
        self.final_sha = "d" * 40
        with self.assertRaisesRegex(ValueError, "Published PR"):
            pr.main(self.dev + ["--yes"])
        self.assertNotIn("flow.py submit", self.output.getvalue())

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
        for changes in ({"head_sha": "b" * 40}, {}):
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
