"""Offline contract tests for the public Flow adapter. No live profile or service."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/flow/issue.json"
SPEC = importlib.util.spec_from_file_location("flow_adapter", ROOT / "tools/flow.py")
flow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(flow)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="adapter with spaces ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.profile = self.root / "Flow release", self.root / "Team profile"
        self.profile.mkdir()
        self.manifest = {"schemaVersion": 1, "sourceSha": "1" * 40, "version": flow.VERSION,
                         "name": "t3-multi-agent-workflow", "files": {}}
        for rel in flow.REQUIRED | {name + "/stub.ts" for name in flow.RUNTIME}:
            path = self.home / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self.manifest, sort_keys=True).encode() if rel == "flow.json" else b"// fake"
            path.write_bytes(payload)
            self.manifest["files"][rel] = hashlib.sha256(payload).hexdigest()
        self.manifest_file = self.home / "flow-manifest.json"
        self.secret = "private-data-must-stay-out"
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, FLOW_HOME=str(self.home),
                                            T3_FLOW_PROFILE=str(self.profile), NODE_OPTIONS=self.secret,
                                            UNRELATED_SECRET=self.secret))
        self.pin()
        self.stack.enter_context(patch.object(flow.shutil, "which", return_value=sys.executable))
        self.process = self.stack.enter_context(patch.object(flow.subprocess, "run", side_effect=self.fake_node))
        self.version = b"v24.24.0"
        self.response = None
        self.sent = []
        self.issue = json.loads(FIXTURE.read_bytes())
        self.state = self.root / "isolated state"

    def pin(self):
        data = json.dumps(self.manifest).encode()
        self.manifest_file.write_bytes(data)
        os.environ["FLOW_MANIFEST_SHA256"] = hashlib.sha256(data).hexdigest()

    def fake_node(self, argv, **options):
        self.assertEqual(options["cwd"], self.home)
        self.assertFalse(options["shell"])
        self.assertNotIn(self.secret, str(options["env"]))
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, self.version)
        self.sent.append(argv)
        self.assertEqual(argv[1], "cli/main.ts")
        self.assertIn("--json", argv)
        if self.response:
            return self.response
        if argv[2:4] == ["telemetry", "status"]:
            reply = dict(ok=True, command="telemetry", projects=[
                dict(projectId=flow.PROJECT, mode="team", enabled=True, endpointHost=self.secret,
                     journal=dict(ok=True, reason=self.secret), queue=dict(queued=2, delivered=5, hidden=self.secret))
            ])
        elif argv[2:4] == ["telemetry", "test"]:
            reply = dict(ok=True, command="telemetry", projectId=flow.PROJECT, status="verified",
                         eventId="test", comparison=dict(matches=True, events=2,
                             receiver=dict(count=3, probes=1, other=self.secret)))
        elif argv[2] == "ingest":
            reply = self.ingest_reply(argv)
        else:
            reply = dict(ok=True, command="coordinate", op=argv[argv.index("--op") + 1],
                         project="pig-game-development", version=flow.VERSION, token=self.secret,
                         task=dict(id="DEMO", fence=1, owner="fixture", history=[self.secret]))
        return subprocess.CompletedProcess(argv, 0, json.dumps(reply).encode(), self.secret.encode())

    def test_self_check_preserves_only_known_ids(self):
        version = "project.policy.FLOW_VERSION_MISMATCH"
        result = dict(ok=False, command="setup", code="SELF_CHECK_FAILED",
                      selfCheck=dict(ok=False, failed=[version, "journal.local", str(self.root), self.secret]))
        self.response = subprocess.CompletedProcess([], 1, json.dumps(result).encode())
        with self.assertRaisesRegex(flow.Refused, "^SELF_CHECK_FAILED$") as error:
            flow.runtime(self.home)("setup")
        self.assertEqual(error.exception.failed, (version, "journal.local", "unknown", "unknown"))

    def test_main_emits_refused_failed_in_stderr_json(self):
        version = "project.policy.FLOW_VERSION_MISMATCH"
        result = dict(ok=False, command="coordinate", code="SELF_CHECK_FAILED",
                      selfCheck=dict(ok=False, failed=[version, "journal.local", self.secret]))
        self.response = subprocess.CompletedProcess([], 1, json.dumps(result).encode())
        error = self.invoke("doctor", rc=1)
        self.assertEqual(error["code"], "SELF_CHECK_FAILED")
        self.assertEqual(error["failed"], [version, "journal.local", "unknown"])

    def test_checked_path_allows_macos_tmp_and_var_symlinks_only(self):
        if sys.platform != "darwin":
            self.skipTest("macOS /tmp and /var system symlink regression")
        tmp_path = Path("/tmp") / f"flow_test_1566_{os.getpid()}"
        var_path = Path("/var") / "tmp" / f"flow_test_1566_{os.getpid()}"
        self.assertEqual(flow.checked_path(tmp_path), tmp_path.absolute())
        self.assertEqual(flow.checked_path(var_path), var_path.absolute())
        custom_link = self.root / "custom_link"
        target = self.root / "target_dir"
        target.mkdir()
        custom_link.symlink_to(target)
        with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
            flow.checked_path(custom_link / "child")
        with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
            flow.checked_path(Path("/tmp/foo/../bar"))
        fake_junction = self.root / "jdir"
        fake_junction.mkdir()
        orig_path = flow.Path

        class JunctionPath(type(Path())):
            def is_junction(self):
                return str(self) == str(fake_junction)

        with patch.object(flow, "Path", JunctionPath):
            with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
                flow.checked_path(fake_junction / "child")
        self.assertIs(flow.Path, orig_path)

    def test_checked_path_darwin_tmp_and_var_mocked(self):
        real_targets = {"/tmp": "/private/tmp", "/var": "/private/var"}
        orig_path = flow.Path

        def make_path_cls(symlink_paths):
            class MockPath(PurePosixPath):
                def absolute(self):
                    return self

                def is_symlink(self):
                    return str(self) in symlink_paths

                def is_junction(self):
                    return False

            return MockPath

        def fake_realpath(value):
            return real_targets.get(value, value)

        with patch.object(flow.sys, "platform", "darwin"), \
                patch.object(flow.os.path, "realpath", side_effect=fake_realpath), \
                patch.object(flow, "Path", make_path_cls({"/tmp", "/var"})):
            self.assertEqual(flow.checked_path("/tmp/flow_mock/req.json"), PurePosixPath("/tmp/flow_mock/req.json"))
            self.assertEqual(flow.checked_path("/var/tmp/flow_mock/req.json"), PurePosixPath("/var/tmp/flow_mock/req.json"))

        with patch.object(flow.sys, "platform", "darwin"), \
                patch.object(flow.os.path, "realpath", side_effect=lambda v: "/other/tmp" if v == "/tmp" else v), \
                patch.object(flow, "Path", make_path_cls({"/tmp"})):
            with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
                flow.checked_path("/tmp/flow_mock/req.json")

        with patch.object(flow.sys, "platform", "darwin"), \
                patch.object(flow.os.path, "realpath", side_effect=fake_realpath), \
                patch.object(flow, "Path", make_path_cls({"/tmp", "/tmp/custom_link"})):
            with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
                flow.checked_path("/tmp/custom_link/req.json")

        with patch.object(flow.sys, "platform", "linux"), \
                patch.object(flow.os.path, "realpath", side_effect=fake_realpath), \
                patch.object(flow, "Path", make_path_cls({"/tmp"})):
            with self.assertRaisesRegex(flow.Refused, "^UNSAFE_PATH$"):
                flow.checked_path("/tmp/flow_mock/req.json")
        self.assertIs(flow.Path, orig_path)

    def invoke(self, *args, rc=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["flow.py", *map(str, args)]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            self.assertEqual(flow.main(), rc, (out.getvalue(), err.getvalue()))
        self.assertNotIn(self.secret, out.getvalue() + err.getvalue())
        self.assertNotIn(str(self.root), out.getvalue() + err.getvalue())
        return json.loads((err if rc else out).getvalue())

    def test_team_only_argv_handles_spaces_and_omits_secrets(self):
        worktree = self.root / "linked checkout"
        worktree.mkdir()
        request = self.root / "request $(echo inert).json"
        request.write_text('{"id":"DEMO","fence":1}', encoding="utf-8")
        response = self.invoke("start", "--input", request, "--worktree", worktree)
        self.assertEqual(response["task"]["fence"], 1)
        self.assertEqual(self.sent[0][2:], ["coordinate", "--project", "pig-game-development",
                                           "--op", "start", "--profile", str(self.profile),
                                           "--input", str(request), "--worktree", str(worktree), "--json"])
        for op in ("doctor", "list", "next", "resolve", "defer-handoff", "migrate", "pause", "activate"):
            self.assertEqual(self.invoke(op)["op"], op)
        self.invoke("run", rc=1)
        self.invoke("telemetry", rc=1)
        self.invoke("start", rc=1)
        self.invoke("submit", "--input", request, rc=1)
        self.invoke("list", "--state-dir", self.state, rc=1)
        self.assertEqual(len(self.sent), 10)

    def test_delivery_diagnostics_do_not_print_private_settings(self):
        delivery = self.invoke("doctor")["delivery"]
        self.assertEqual(delivery["queue"], {"queued": 2, "delivered": 5})
        self.assertEqual(self.invoke("status")["delivery"], delivery)
        self.assertEqual(self.invoke("telemetry-test")["delivery"]["received"], 3)
        self.invoke("telemetry-test", "--input", FIXTURE, rc=1)

    def test_untrusted_manifest_version_paths_and_malformed_data_never_launch(self):
        os.environ["FLOW_MANIFEST_SHA256"] = "0" * 64
        self.invoke("list", rc=1)
        for key, bad in (("version", "1.4.0"), ("name", "other"), ("sourceSha", "bad")):
            old = self.manifest[key]
            self.manifest[key] = bad
            self.pin()
            self.invoke("list", rc=1)
            self.manifest[key] = old
        self.manifest["files"]["../outside"] = "0" * 64
        self.pin()
        self.invoke("list", rc=1)
        self.manifest_file.write_bytes(b"{")
        os.environ["FLOW_MANIFEST_SHA256"] = hashlib.sha256(b"{").hexdigest()
        self.invoke("list", rc=1)
        self.manifest_file.unlink()
        self.invoke("list", rc=1)
        self.process.assert_not_called()

    def test_unsupported_release_suggests_upgrade(self):
        self.manifest["version"] = "1.6.0"
        self.pin()
        error = self.invoke("doctor", rc=1)
        self.assertEqual(error["code"], "UNSUPPORTED_RELEASE")
        self.assertEqual(error["hint"], "Run: python3 tools/flow_setup.py --upgrade")
        self.process.assert_not_called()

    def test_added_deleted_and_corrupt_runtime(self):
        extra = self.home / "cli/extra.ts"
        extra.touch()
        self.invoke("list", rc=1)
        extra.unlink()
        main = self.home / "cli/main.ts"
        main.write_text(self.secret, encoding="utf-8")
        self.invoke("list", rc=1)
        main.unlink()
        self.invoke("list", rc=1)
        self.process.assert_not_called()

    def test_linked_runtime_is_rejected_even_with_matching_hash(self):
        path = self.home / "cli/main.ts"
        target = self.root / "outside.ts"
        path.rename(target)
        try:
            path.symlink_to(target)
        except OSError:
            os.link(target, path)
        self.invoke("list", rc=1)
        self.process.assert_not_called()

    def test_missing_runtime_profile_and_unsafe_state(self):
        with patch.object(flow.shutil, "which", return_value=None):
            self.invoke("doctor", rc=1)
        with patch.dict(os.environ, FLOW_HOME=""):
            failure = self.invoke("list", rc=1)
            self.assertEqual(failure["code"], "MISSING_FLOW_HOME")
            self.assertIn("FLOW_MANIFEST_SHA256", failure["recovery"])
            self.assertIn("tools/flow.py doctor", failure["recovery"])
        self.version = b"v22.1.0"
        self.invoke("list", rc=1)
        self.version = b"v24.0.0"
        with patch.dict(os.environ, T3_FLOW_PROFILE=""):
            self.invoke("list", rc=1)
        (self.root / ".git").touch()
        self.invoke("next", rc=1)
        self.invoke("ingest", "--input", FIXTURE, "--state-dir", self.state, rc=1)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.sent, [])

    def test_failed_cli_and_malformed_stdout_never_fall_back(self):
        for status, payload in ((1, b'{"ok":false,"command":"coordinate","code":"PAUSED"}'),
                                (0, b'{"ok":true,"command":"coordinate","project":"foreign"}'),
                                (0, self.secret.encode())):
            self.response = subprocess.CompletedProcess([], status, payload, self.secret.encode())
            self.invoke("list", rc=1)
        self.assertEqual(len(self.sent), 3)

    def test_reject_non_synthetic_issue_and_forged_marker(self):
        path = self.root / "issue input.json"
        for change in (dict(sourceId="fake"), dict(id=1), dict(number=10), dict(title="[OTHER] title"),
                       dict(body="[SYNTHETIC] no marker"), dict(body=self.issue["body"] * 2),
                       dict(body=self.issue["body"].replace("tools/demo.py", "game/file.cs")),
                       dict(repository={"id": 5}), dict(updated_at="not-date"), dict(pull_request={})):
            path.write_text(json.dumps(dict(self.issue, **change)), encoding="utf-8")
            self.invoke("ingest", "--input", path, "--state-dir", self.state, rc=1)
        self.assertEqual(self.sent, [])

    def ingest_reply(self, argv):
        def arg(flag):
            return argv[argv.index(flag) + 1]
        self.assertEqual(json.loads(Path(arg("--input")).read_bytes()), self.issue)
        self.assertEqual([arg(k) for k in ("--project", "--host", "--repo-id", "--state-dir")],
                         ["synthetic-pilot", "github.com", "999001", str(self.state)])
        queue = self.state / "queues" / (hashlib.sha256(b"synthetic-pilot").hexdigest() + ".json")
        queue.parent.mkdir(parents=True, exist_ok=True)
        changed = not queue.exists()
        content = dict(title=self.issue["title"], body=self.issue["body"], labels=["status:ready", "type:task"],
                       state="open", url=self.issue["html_url"])
        hash_value = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        ident = dict(sourceId="github:github.com:999001:10001", kind="github", issueId="10001", revision=1,
                     needsRefetch=False)
        row = dict(ident, host="github.com", repoId="999001", snapshotHash=hash_value,
                   snapshot=dict(content, updatedAt=self.issue["updated_at"], author="synthetic-user"))
        row.update(self.damage)
        queue.write_text(json.dumps(dict(schemaVersion=1, project="synthetic-pilot",
                                         records={ident["sourceId"]: row})), encoding="utf-8")
        return dict(ok=True, command="ingest", project="synthetic-pilot", queuePath=str(queue),
                    identities=[dict(ident, title=self.issue["title"], changed=changed)],
                    totals=dict(inQueue=1, imported=1, staleEvents=0, pullRequestsSkipped=0,
                                changed=int(changed), revisionsBumped=int(changed)))

    def test_ingest_and_duplicate_require_matching_queue(self):
        args = ["ingest", "--input", FIXTURE, "--state-dir", self.state]
        self.damage = {}
        first = self.invoke(*args)
        self.assertTrue(first["changed"])
        self.assertTrue((self.state / first["queuePath"]).is_file())
        self.assertFalse(Path(first["queuePath"]).is_absolute())
        self.assertFalse(self.invoke(*args)["changed"])
        for damage in (dict(needsRefetch=True), dict(issueId="123"), dict(snapshotHash="0" * 64)):
            self.damage = damage
            self.invoke(*args, rc=1)


if __name__ == "__main__":
    unittest.main()
