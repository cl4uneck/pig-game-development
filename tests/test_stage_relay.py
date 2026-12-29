import io
import json
from pathlib import Path, PureWindowsPath
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import stage_relay as stage
import relay_common as relay

SID = "2026-01-03_Serafym-lab_M1_abcdef"
BRANCH = "task/42-fix"
BODY = f"Refs #42\nRelay-Author: Serafym-lab\nSession-ID: {SID}\n"


class StageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.body = self.root / "PR_BODY.md"
        self.body.write_text(BODY, encoding="utf-8")
        self.log = self.root / "logs" / "sessions" / f"{SID}.json"
        self.log.parent.mkdir(parents=True)
        self.log.write_text(json.dumps(dict(schema_version=2, date="2026-01-03", contributor="Serafym-lab",
                                            session_id=SID, milestone="M1", swarm={"stop_reason": "done"},
                                            started_at="2026-01-03T00:00:00Z", finished_at="2026-01-03T01:00:00Z",
                                            t3={"status": "not_installed"})), encoding="utf-8")
        self.args = ["--repo-root", str(self.root), "--title", "Fix", "--pr-body", str(self.body)]
        self.dev = self.args + ["--repo", "dev", "--session", str(self.log)]
        self.branch = BRANCH
        self.dirty = ""
        self.commits = "Serafym\0abc@example.org"
        self.calls = []
        self.remote_sha = None
        self.record = None
        self.lease = dict(id="private-task", fence=3)
        self.task = dict(**self.lease, branch=BRANCH, owner="Serafym-lab", status="working", number=42,
                         baseSha="b" * 40, expiresAt=4102444800000, handoffRequired=False)
        self.enter_patch(patch.object(relay.guard, "receipt", return_value=(None, self.lease)))
        self.enter_patch(patch.object(relay.guard, "coordinate",
                                      return_value=dict(actor="Serafym-lab", active=True, tasks=[self.task])))
        self.real_run = relay.run
        self.enter_patch(patch.object(relay, "run", side_effect=self.run_command))
        self.enter_patch(patch.object(stage.gate, "load_humans", return_value={"serafym-lab", "cl4uneck"}))
        self.output = self.enter_patch(patch("sys.stdout", new_callable=io.StringIO))

    def enter_patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def run_command(self, cmd, root=None, **kwargs):
        self.calls.append(cmd)
        if cmd[0] == "git":
            if cmd[1] == "remote":
                repo = "development" if "--check" in sum(self.calls, []) else "base"
                return f"pig-git@pig-vps:/srv/pig-mirror/repos/pig-game-{repo}.git"
            if cmd[1] == "ls-remote":
                return f"{self.remote_sha}\t{cmd[-1]}" if self.remote_sha else ""
            if cmd[1] == "push":
                self.remote_sha = "a" * 40
            if cmd[1] == "hook":
                self.record = Path(cmd[3].split("=", 1)[1]).read_bytes()
                return ""
            if cmd[1] == "--no-replace-objects":
                return ""
            if cmd[1] == "rev-parse":
                return ("a" if cmd[2] == "HEAD" else "b") * 40
            return {"branch": self.branch, "status": self.dirty, "log": self.commits, "push": ""}[cmd[1]]
        if "--export-bundle" in cmd:
            self.assertIn(str(self.root / "logs/analytics"), cmd)
            self.assertIn(str(self.root / ".analytics-local"), cmd)
            Path(cmd[-1]).write_bytes(b"bundle")
            return ""
        self.assertIn("--check", cmd)
        return self.real_run(cmd, root)

    def test_dev_dry_run_real_log_check_no_upload(self):
        with patch.object(stage, "upload") as upload:
            stage.main(self.dev + ["--dry-run", "--author", "SERAFYM-LAB"])
        upload.assert_not_called()
        self.assertFalse(any(c[1] == "push" for c in self.calls))
        self.assertIn(["publish", "--session", str(self.log), "--check"], [c[-4:] for c in self.calls])
        self.assertIn('"slug": "task__42-fix"', self.output.getvalue())
        self.assertIn(f"python3 tools/relay_pr.py --repo dev --branch {BRANCH}", self.output.getvalue())

    def test_stage_without_path_is_junction(self):
        reports = self.root / "reports"
        reports.mkdir()
        (reports / "gate.json").write_text("{}")
        # Simulate pre-3.12 pathlib for the session, its parents and Unity reports.
        if hasattr(Path, "is_junction"):
            self.addCleanup(setattr, Path, "is_junction", Path.is_junction)
            del Path.is_junction
        stage.main(self.dev + ["--dry-run", "--unity-report", str(reports)])
        self.assertIn('"has_unity_report": true', self.output.getvalue())

    def test_staged_layout_and_push(self):
        reports = self.root / "reports"
        reports.mkdir()
        for name in ("gate.json", "tests.xml", "a.log", "b.txt", "c.md", "bad.exe", ".hidden.txt"):
            (reports / name).write_text("ok", encoding="utf-8")

        def inspect(args, directory):
            self.assertIn(["git", "push", "pig-vps", f"HEAD:refs/heads/{BRANCH}"], self.calls)
            self.assertEqual(str(args.target), "/srv/pig-mirror/submissions/dev/task__42-fix")
            self.assertEqual((directory / "logs/sessions" / self.log.name).read_bytes(), self.log.read_bytes())
            self.assertEqual((directory / "PR_BODY.md").read_bytes(), self.body.read_bytes())
            self.assertEqual((directory / "analytics.bundle").read_bytes(), b"bundle")
            self.assertEqual({p.name for p in (directory / "unity_gate").iterdir()},
                             {"gate.json", "tests.xml", "a.log", "b.txt", "c.md"})
            data = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(data["session_id"], SID)
            self.assertEqual(data["assignment"], relay.guard.relay_binding(self.lease, data))
            for private in ("private-task", "fence", "flow_task_id", data["assignment"]):
                self.assertNotIn(private, self.output.getvalue())
            self.assertNotIn("private-task", json.dumps(data))
            self.assertEqual(data["base_sha"], "b" * 40)
            self.assertTrue(data["has_analytics_bundle"] and data["has_unity_report"])

        with patch.object(stage, "upload", side_effect=inspect) as upload:
            stage.main(self.dev + ["--flow-task", "private-task", "--remote", "pig-vps", "--export-analytics",
                                   "--unity-report", str(reports)])
        upload.assert_called_once()

    def test_base_needs_no_session(self):
        stage.main(self.args + ["--repo", "base", "--dry-run"])
        self.assertIn(f'"session_id": "{SID}"', self.output.getvalue())
        relay.guard.receipt.assert_not_called()

    def test_base_requires_one_matching_sid_even_with_optional_file(self):
        for body in (BODY.split("Session-ID")[0], BODY + "Session-ID: " + SID,
                     BODY.replace(SID, SID.replace("Serafym-lab", "cl4uneck"))):
            self.body.write_text(body, encoding="utf-8")
            for opt in ([], ["--session", str(self.log)]):
                with self.subTest(body=body, opt=opt), self.assertRaises(ValueError):
                    stage.main(self.args + ["--repo", "base", "--dry-run", *opt])

    def test_ssh_failure_retries_with_one_guard_record(self):
        with patch.object(stage, "upload", side_effect=[OSError(), None]) as upload:
            with self.assertRaises(OSError):
                stage.main(self.dev)
            stage.main(self.dev)
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(sum(c[1] == "push" for c in self.calls), 1)
        self.assertEqual(self.record, f"HEAD {'a' * 40} refs/heads/{BRANCH} {'a' * 40}\n".encode())

    def test_reject_reassigned_task_and_bad_fences_before_upload(self):
        with patch.object(stage, "upload") as upload:
            for fence in (4, True, 0, -1, None):
                self.task["fence"] = fence
                with self.subTest(fence=fence), self.assertRaisesRegex(ValueError, "assignment"):
                    stage.main(self.dev)
            self.task["fence"] = 3
            with self.assertRaisesRegex(ValueError, "assignment"):
                stage.main(self.dev + ["--flow-task", "other"])
        upload.assert_not_called()
        self.assertFalse(any("push" in c for c in self.calls))

    def test_changed_remote_after_recheck_stops_upload(self):
        with patch.object(stage, "upload") as upload, \
                patch.object(relay, "remote_head", side_effect=["a" * 40, "b" * 40]), \
                self.assertRaisesRegex(ValueError, "Remote branch changed"):
            stage.main(self.dev)
        upload.assert_not_called()
        self.assertIsNotNone(self.record)

    def test_submit_during_remote_lookup_stops_mirror_push_and_upload(self):
        def lookup(*args):
            self.task.update(status="submitted", sha="a" * 40, pr=123, expiresAt=0)
            return None

        with patch.object(stage, "upload") as upload, patch.object(relay, "remote_head", side_effect=lookup), \
                self.assertRaisesRegex(ValueError, "assignment"):
            stage.main(self.dev)
        upload.assert_not_called()
        self.assertFalse(any("push" in c or "hook" in c for c in self.calls))

    def test_base_checks_optional_session_parent_and_content(self):
        misplaced = self.root / self.log.name
        misplaced.write_bytes(self.log.read_bytes())
        args = self.args + ["--repo", "base", "--dry-run", "--session"]
        with self.assertRaisesRegex(ValueError, "logs/sessions"):
            stage.main(args + [str(misplaced)])
        self.log.write_text("{}")
        with self.assertRaises(subprocess.CalledProcessError):
            stage.main(args + [str(self.log)])

    def test_windows_home_variants(self):
        home = PureWindowsPath(r"C:\Users\Test")
        self.assertEqual(stage.redact_home(r"c:\users\TEST C:\\Users\\Test C:/users/test", home), "~ ~ ~")

    def test_ssh_config_and_git_use_same_command(self):
        parser = relay.parser("test", staging=True)
        args = parser.parse_args(["--repo", "dev", "--repo-root", str(self.root),
                                  "--ssh-config", str(self.body), "--ssh-key", str(self.log)])
        with patch.object(relay, "ssh_binary", return_value=("native ssh.exe", "NUL")):
            relay.prepare(args, "pig-vps", staging=True)
            self.assertEqual(shlex.split(args.git_env["GIT_SSH_COMMAND"]), args.ssh)
            self.assertEqual(args.ssh[args.ssh.index("-F") + 1], self.body.as_posix())
            args.ssh_config = None
            relay.prepare(args, "pig-vps", staging=True)
            self.assertEqual(args.ssh[args.ssh.index("-F") + 1], "NUL")

    def test_reject_dirty_wrong_branch_and_unsafe_input(self):
        for extra in (["--branch", "task/other"], ["--vps-host=-oProxyCommand=x"],
                      ["--submissions-root", "/tmp/../a"], ["--submissions-root", "/tmp/;echo"]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                stage.main(self.dev + extra)
        self.dirty = "?? somefile"
        with self.assertRaisesRegex(ValueError, "clean"):
            stage.main(self.dev)
        self.dirty = ""
        for self.branch in ("main", "", "task/..", "task/a..b", "task/a/b", "task/a;id", "task/a\n"):
            with self.subTest(branch=self.branch), self.assertRaises(ValueError):
                stage.main(self.dev)

    def test_reject_unknown_ambiguous_or_missing_fields(self):
        for body in (BODY.replace("Refs", "Review"), BODY + "Relay-Author: Serafym-lab",
                     BODY.replace("Serafym-lab", "unknown"), BODY + "Session-ID: " + SID,
                     BODY.split("Session-ID")[0], "~~~\n" + BODY + "~~~\n", BODY.replace(SID, "../log")):
            self.body.write_text(body, encoding="utf-8")
            with self.subTest(body=body), self.assertRaises(ValueError):
                stage.main(self.dev)

    def test_reject_other_human_but_allow_display_name_variant(self):
        for self.commits in ("", "Cl4uneck\0other@example.test", "Another\x00123+cl4uneck@users.noreply.github.com"):
            with self.subTest(commits=self.commits), self.assertRaises(ValueError):
                stage.main(self.dev + ["--author", "Serafym-lab"])
        with self.assertRaisesRegex(ValueError, "Relay-Author"):
            stage.main(self.dev + ["--author", "cl4uneck"])

    def test_missing_mismatched_and_failed_log_check(self):
        for extra in ([], ["--session", str(self.body)]):
            with self.assertRaises(ValueError):
                stage.main(self.args + ["--repo", "dev"] + extra)
        self.log.write_text("{}", encoding="utf-8")
        with self.assertRaises(subprocess.CalledProcessError):
            stage.main(self.dev)
        self.assertFalse(any(c[1] == "push" for c in self.calls))

    def test_report_rejects_secrets(self):
        source = self.root / "reports"
        source.mkdir()
        (source / "secret.log").write_text("token=placeholder", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "credentials"):
            stage.copy_reports(source, self.root / "unused-relay-dir")

    def test_tar_upload_uses_binary_stdin_and_explicit_key(self):
        def inspect(command, stdin, check):
            executable, null = relay.ssh_binary()
            self.assertEqual(command[:-1], [executable, "-o", "BatchMode=yes", "-F", null, "-o",
                                            "IdentitiesOnly=yes", "-i", self.body.as_posix(),
                                            "--", "pig-git@51.170.177.224"])
            self.assertIn("tar -xf -", command[-1])
            self.assertIn("trap cleanup EXIT", command[-1])
            self.assertIn('mv -T -- "$old" "$target"', command[-1])
            with tarfile.open(fileobj=stdin) as archive:
                self.assertIn("./manifest.json", archive.getnames())

        with patch.object(subprocess, "run", side_effect=inspect) as ssh:
            stage.main(self.args + ["--repo", "base", "--ssh-key", str(self.body)])
        ssh.assert_called_once()
