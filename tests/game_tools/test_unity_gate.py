"""tools/checks/unity_gate.py without Unity: a fake CLI drives every branch (codes, reports, statuses)."""
from __future__ import annotations

import errno
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TOOLS))

import check as check_runner  # noqa: E402
from checks import unity_gate  # noqa: E402
from checks.unity_gate import CliResult, Gate  # noqa: E402

NUNIT_PASSED = """<?xml version="1.0" encoding="utf-8"?>
<test-run id="2" testcasecount="2" result="Passed" total="2" passed="2" failed="0" inconclusive="0" skipped="0">
  <test-suite type="TestFixture" name="Ok" result="Passed">
    <test-case id="1" name="A" fullname="Pig.Ok.A" result="Passed" />
    <test-case id="2" name="B" fullname="Pig.Ok.B" result="Passed" />
  </test-suite>
</test-run>
"""
NUNIT_FAILED = """<?xml version="1.0" encoding="utf-8"?>
<test-run id="2" testcasecount="2" result="Failed(Child)" total="2" passed="1" failed="1" inconclusive="0" skipped="0">
  <test-suite type="TestFixture" name="GateRedFixture" result="Failed">
    <test-case id="1" name="FailsOnPurpose" fullname="Pig.GateFixtures.EditMode.GateRedFixture.FailsOnPurpose"
               result="Failed">
      <failure><message><![CDATA[unity-gate fixture: a failing EditMode test must make the gate red]]></message></failure>
    </test-case>
    <test-case id="2" name="PassesAlongside" fullname="Pig.GateFixtures.EditMode.GateRedFixture.PassesAlongside"
               result="Passed" />
  </test-suite>
</test-run>
"""


def envelope(success: bool = True, data=None, error: tuple[str, str] | None = None) -> dict:
    return {"success": success, "command": "x", "data": data or {},
            "errors": [{"code": error[0], "message": error[1]}] if error else [], "warnings": []}


class FakeUnity:
    """Answers Unity CLI argv like the real 1.3.0 CLI; overrides per subcommand are queues of (code, payload)."""

    def __init__(self, project: Path, version: str = "6000.3.30f1"):
        self.project = project
        self.version = version
        self.calls: list[list[str]] = []
        self.queues: dict[str, list[tuple[int, dict | None]]] = {}
        self.instances: list[dict] = []
        self.nunit = {"EditMode": NUNIT_PASSED, "PlayMode": NUNIT_PASSED}
        self.test_attempts: list[tuple[int, str | None, str | None, str | None]] = []
        self.test_codes = {"EditMode": 0, "PlayMode": 0}
        # What the editor writes into the -logFile given after `--` (None: Unity writes no log).
        self.test_log: str | None = (f"COMMAND LINE ARGUMENTS:\n-batchmode\n-runTests\n-projectPath\n{project}\n"
                                     "-accessToken\nSECRET-TOKEN-123\n-hubSessionId\nSESSION-456\n")
        self.open_log: str | None = f"-projectPath\n{project}\n"
        self.on_build: Callable[[Path, Path], None] | None = None
        self.next_pid = 5001
        self.on_open: Callable[[], None] | None = None

    def answer(self, sub: str, *answers: tuple[int, dict | None]) -> None:
        self.queues.setdefault(sub, []).extend(answers)

    def __call__(self, args: list[str], timeout: float) -> CliResult:
        argv = ["unity", *args]
        self.calls.append(argv)
        sub = args[0]
        if sub == "open" and self.open_log is not None:
            log = Path(args[args.index("--args") + 1].split(" ", 1)[1].strip('"'))
            log.write_text(self.open_log, encoding="utf-8")
        if self.queues.get(sub):
            code, payload = self.queues[sub].pop(0)
            return CliResult(argv, code, payload, json.dumps(payload) if payload else "")
        if sub == "version":
            return CliResult(argv, 0, envelope(data={"version": "1.3.0"}))
        if sub == "editors":
            return CliResult(argv, 0, envelope(data={"items": [{"version": self.version}]}))
        if sub == "status":
            if self.instances:
                return CliResult(argv, 0, envelope(data={"instances": self.instances}))
            return CliResult(argv, 12, envelope(False, {"instances": []}, ("STATUS_NO_INSTANCES", "none")))
        if sub == "open":
            if self.on_open:
                self.on_open()
            mine = [i for i in self.instances if i.get("projectPath") == str(self.project)]
            if mine:  # the real CLI 1.3.0 answers success with alreadyOpen for a project held by an editor
                return CliResult(argv, 0, envelope(data={"projectPath": str(self.project), "alreadyOpen": True,
                                                         "pid": mine[0]["pid"]}))
            pid, self.next_pid = self.next_pid, self.next_pid + 1
            self.instances.append({"projectPath": str(self.project), "pid": pid})
            return CliResult(argv, 0, envelope(data={"projectPath": str(self.project), "launchedPid": pid,
                                                     "ready": {"outcome": "ready"}}))
        if sub == "close":
            closed = [i for i in self.instances if i.get("projectPath") == str(self.project)]
            self.instances = [i for i in self.instances if i not in closed]
            return CliResult(argv, 0, envelope(data={"closed": bool(closed)}))
        if sub == "test":
            mode = args[args.index("--mode") + 1]
            code, nunit, junit, log = (self.test_attempts.pop(0) if self.test_attempts else
                                       (self.test_codes[mode], self.nunit[mode], None, self.test_log))
            if nunit is not None:
                Path(args[args.index("--output") + 1]).write_text(nunit, encoding="utf-8")
            if junit is not None:
                Path(args[args.index("--junit-output") + 1]).write_text(junit, encoding="utf-8")
            extra = args[args.index("--") + 1:]
            if log is not None and "-logFile" in extra:
                Path(extra[extra.index("-logFile") + 1]).write_text(log, encoding="utf-8")
            return CliResult(argv, code, envelope(code == 0, {}, None if code == 0 else ("TESTS_FAILED", "failed")))
        if sub == "build":
            output = Path(args[args.index("--output") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            log = Path(args[args.index("--log-file") + 1])
            if self.on_build:
                self.on_build(output, log)
            else:
                player = output / "Contents/MacOS/Game" if output.suffix == ".app" else output
                player.parent.mkdir(parents=True, exist_ok=True)
                player.write_bytes(b"binary")
                log.write_text("build log", encoding="utf-8")
            return CliResult(argv, 0, envelope(data={"output": str(output)}))
        return CliResult(argv, 0, envelope())

    def subcommands(self) -> list[str]:
        return [c[1] for c in self.calls]


class FakeSlot:
    def __init__(self, ok: bool = True):
        self.ok = ok
        self.events: list[str] = []

    def acquire(self):
        self.events.append("acquire")
        return self.ok, "slot test" if self.ok else "no free Unity slot within 0 s"

    def release(self):
        self.events.append("release")


class GateCase(unittest.TestCase):
    HEAD = "a" * 40

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        self.project = self.repo / "game"
        (self.project / "ProjectSettings").mkdir(parents=True)
        (self.project / "ProjectSettings" / "ProjectVersion.txt").write_text(
            "m_EditorVersion: 6000.3.30f1\nm_EditorVersionWithRevision: 6000.3.30f1 (2fdaaa454674)\n",
            encoding="utf-8")
        self.lock_dir = self.repo / "locks"
        self.report_dir = self.repo / "Reports" / "runs" / "sha" / "unity"
        self.unity = FakeUnity(self.project)
        self.slot = FakeSlot()
        # Most FakeUnity projects are plain temporary directories without a Git checkout.
        self.state_patch = mock.patch.object(unity_gate, "repo_state", return_value={"head": self.HEAD, "dirty": False})
        self.state = self.state_patch.start()
        self.addCleanup(self.state_patch.stop)

    def gate(self, steps=unity_gate.STEPS, *, project: Path | None = None, report_dir: Path | None = None,
             cli=None) -> Gate:
        return Gate(repo=self.repo, project=project or self.project, report_dir=report_dir or self.report_dir,
                    cli=cli or self.unity, steps=tuple(steps), slot=self.slot, lock_dir=self.lock_dir,
                    lock_timeout=0)

    def gate_json(self) -> dict:
        return json.loads((self.report_dir / "gate.json").read_text(encoding="utf-8"))


class ArchiveArgvTest(GateCase):
    def test_archive_masks_relative_report_paths(self):
        self.gate().run()
        report = self.gate_json()
        report.update(project=r"..\confidential\Game", report_dir="../confidential/Reports",
                      locks=["confidential/game.lock", r"confidential\report.lock"],
                      changed_by_unity=[" M game/Assets/Example.cs"], build_target="StandaloneWindows64")
        step = report["steps"][0]
        step["editor_log"]["path"] = "confidential/Editor.log"
        step["reports"] = ["editmode.xml", "confidential/test.xml"]
        step["build"] = {"output": r"confidential\player", "log": "../confidential/build.log"}
        (self.report_dir / "gate.json").write_text(json.dumps(report), encoding="utf-8")
        dest = self.repo / "report.tar.xz"
        unity_gate.pack_report(self.report_dir, dest)
        with tarfile.open(dest, "r:xz") as archive:
            for member in archive:
                self.assertNotIn(b"confidential", archive.extractfile(member).read())
            packed = json.load(archive.extractfile("gate.json"))
        unity_gate.validate_archive_report(packed)
        for key in ("project", "report_dir"):
            self.assertEqual(packed[key], "***")
        self.assertEqual(packed["locks"], ["***", "***"])
        self.assertEqual(packed["steps"][0]["reports"], ["editmode.xml", "***"])
        self.assertEqual(packed["steps"][0]["name"], step["name"])
        for key in ("schema", "gate", "head", "status", "exit_code", "started_utc", "finished_utc",
                    "changed_by_unity", "build_target"):
            self.assertEqual(packed[key], report[key])

    def test_validator_rejects_relative_report_paths(self):
        report = {"head": self.HEAD, "status": "pass", "exit_code": 0, "steps": [{"commands": []}]}
        unity_gate.validate_archive_report(report)
        for key, value in (("project", r"..\confidential\Game"), ("report_dir", "../confidential/Reports"),
                           ("locks", ["***", "confidential/game.lock"]), ("output", r"build\player"),
                           ("log", "logs/build.log"), ("xml", "../tests.xml"), ("path", ".."),
                           ("reports", ["editmode.xml", "local/test.xml"])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                unity_gate.validate_archive_report({**report, key: value})

    def test_archive_masks_and_validator_rejects_paths_and_private_flags(self):
        self.gate().run()
        report = self.gate_json()
        safe = ["unity", "recompile", "--strict", "EditMode", "StandaloneWindows64", "--args", "-batchmode"]
        cases = [
            (["--project-path", r"..\confidential\Game"], ["--project-path", "***"]),
            (["--args", "-logFile ../confidential/Editor.log"], ["--args", "***"]),
            (["--option=local/log"], ["--option=***"]),
            (["--host-name=FakeMachine"], ["--host-name=***"]),
            (["--args=-logFile Editor.log"], ["--args=***"]),
            (["-logFile Editor.log"], ["***"]),
            ([".."], ["***"]),
            ([r"data\file"], ["***"]),
        ]
        for flag in ("-projectPath", "-logFile", "--output", "--report-dir", "--results", "--junit-output", "--path",
                     "--host-name", "--hostname", "--host", "--username", "--email", "--password", "--token",
                     "--serial", "--access-token", "-accessToken", "-hubSessionId"):
            cases.append(([flag, "FakeMachine"], [flag, "***"]))
        commands = report["steps"][0]["commands"]
        commands[:] = [{"argv": safe + args} for args, _ in cases]
        commands.append({"argv": ["unity", "--user", "FakeMachine"]})
        for command in commands:
            with self.subTest(command=command), self.assertRaises(ValueError):
                unity_gate.validate_archive_report({"head": self.HEAD, "status": "pass", "exit_code": 0,
                                                    "steps": [{"commands": [command]}]})
        report["preflight"][0]["argv"] = ["unity", "--host-name", "FakeMachine"]
        (self.report_dir / "gate.json").write_text(json.dumps(report), encoding="utf-8")
        dest = self.repo / "report.tar.xz"
        unity_gate.pack_report(self.report_dir, dest)
        with tarfile.open(dest, "r:xz") as archive:
            packed = json.load(archive.extractfile("gate.json"))
        unity_gate.validate_archive_report(packed)
        result = [cmd["argv"] for cmd in packed["steps"][0]["commands"]]
        self.assertEqual(result[:-1], [safe + expected for _, expected in cases])
        self.assertEqual(result[-1][-1], "***")
        self.assertEqual(packed["preflight"][0]["argv"][-1], "***")
        self.assertEqual(self.gate_json(), report)

    def test_private_keys_rejected_at_any_depth_before_compaction(self):
        self.gate().run()
        report = {"head": self.HEAD, "status": "pass", "exit_code": 0, "steps": []}
        dest = self.repo / "report.tar.xz"
        for key in ("--password=Sample123", "--host-name FakeMachine", "nested/path", "name@example.com",
                    "192.168.0.1", "ghp_" + "x" * 36):
            with self.subTest(key=key):
                report["preflight"] = [{"metadata": {key: "ok"}}]
                with self.assertRaises(ValueError):
                    unity_gate.validate_archive_report(report)
                (self.report_dir / "gate.json").write_text(json.dumps(report), encoding="utf-8")
                with self.assertRaises(ValueError):
                    unity_gate.pack_report(self.report_dir, dest)
                self.assertFalse(dest.exists())

    def test_blank_password_value_rejected_before_masking(self):
        self.gate().run()
        report = self.gate_json()
        report["steps"][-1]["commands"][0]["argv"] = ["unity", "--password", "  "]
        (self.report_dir / "gate.json").write_text(json.dumps(report), encoding="utf-8")
        dest = self.repo / "report.tar.xz"
        with self.assertRaisesRegex(ValueError, "Invalid command argv"):
            unity_gate.pack_report(self.report_dir, dest)
        self.assertFalse(dest.exists())

    def test_pack_flags_exclude_gate_run_options_even_at_defaults(self):
        pack = ["--pack-report", str(self.report_dir), str(self.repo / "report.tar.xz")]
        for args in (["--steps", ",".join(unity_gate.STEPS)], ["--red-fixture"], ["--json"], ["--project", "."],
                     ["--report-dir", "."], ["--build-target", "StandaloneWindows64"], ["--unity", "unity"],
                     ["--no-slot"], ["--slot-timeout", str(unity_gate.SLOT_TIMEOUT)], ["--lock-timeout", "0"],
                     ["--repo", str(TOOLS.parent)]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(unity_gate.main(pack + args), 2)
                self.assertIn("--pack-report", stderr.getvalue())
                self.assertIn(args[0], stderr.getvalue())
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(unity_gate.main(["--max-archive-bytes", "100"]), 2)
            self.assertIn("--pack-report", stderr.getvalue())

    def test_pack_rejects_hardlinked_input(self):
        self.gate().run()
        outside = self.repo / "outside"
        outside.write_text("external content", encoding="utf-8")
        log = self.report_dir / "Editor.log"
        log.unlink()
        os.link(outside, log)
        dest = self.repo / "report.tar.xz"
        with self.assertRaises(ValueError):
            unity_gate.pack_report(self.report_dir, dest)
        self.assertFalse(dest.exists())

    def test_pack_rejects_symlinked_directories_and_dangling_dest(self):
        self.gate().run()
        dest = self.repo / "report.tar.xz"
        alias = self.repo / "alias"
        source_link = self.repo / "source-link"
        dangling = self.repo / "dangling"
        try:
            source_link.symlink_to(self.report_dir, target_is_directory=True)
            alias.symlink_to(self.report_dir.parent, target_is_directory=True)
            dangling.symlink_to(dest)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        for source, target in ((source_link, dest), (alias / "unity", dest), (self.report_dir, alias / "new.tar.xz"),
                               (self.report_dir, dangling)):
            with self.subTest(source=source, target=target), self.assertRaises((ValueError, FileExistsError)):
                unity_gate.pack_report(source, target)
        self.assertTrue(dangling.is_symlink())
        self.assertFalse(dest.exists())
        self.assertFalse((alias / "new.tar.xz").exists())

    def test_pack_does_not_replace_concurrently_created_destination(self):
        self.gate().run()
        dest = self.repo / "report.tar.xz"
        link = os.link

        def race(tmp, path):
            dest.write_bytes(b"other writer")
            link(tmp, path)

        with mock.patch.object(os, "link", side_effect=race), self.assertRaises(FileExistsError):
            unity_gate.pack_report(self.report_dir, dest)
        self.assertEqual(dest.read_bytes(), b"other writer")
        self.assertEqual(list(self.repo.glob(".unity-gate-pack-*.tmp")), [])

    def test_write_failure_leaves_no_destination_or_temporary_file(self):
        self.gate().run()
        dest = self.repo / "report.tar.xz"
        create = tempfile.NamedTemporaryFile

        def short_write(*args, **kwargs):
            tmp = create(*args, **kwargs)
            write = tmp.write

            def fail(data):
                self.assertEqual(write(data[:12]), 12)
                raise OSError(errno.ENOSPC, "disk full")

            tmp.write = fail
            return tmp

        args = ["--pack-report", str(self.report_dir), str(dest)]
        with mock.patch.object(tempfile, "NamedTemporaryFile", side_effect=short_write) as opened, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(unity_gate.main(args), 1)
            opened.assert_called_once()
        self.assertFalse(os.path.lexists(dest))
        self.assertEqual(list(self.repo.glob(".unity-gate-pack-*.tmp")), [])
        self.assertEqual(unity_gate.main(args), 0)

    def test_all_archive_sizes_keep_every_sanitized_command(self):
        self.gate().run()
        raw = self.gate_json()
        commands = raw["steps"][0]["commands"]
        commands.append({"exit_code": 0, "argv": ["unity", "recompile", "--strict"]})
        commands[0]["argv"] = ["unity", "open", "--project-path", r"C:\Users\Private Name\game",
                               "--out=/home/private/build", "-accessToken", "fake value",
                               "--hubSessionId=fake-session", "--hostname", "fake-host"]
        source = self.report_dir / "gate.json"
        source.write_text(json.dumps(raw), encoding="utf-8")
        full = self.repo / "full.tar.xz"
        tight = self.repo / "tight.tar.xz"
        args = ["--pack-report", str(self.report_dir)]
        self.assertEqual(unity_gate.main([*args, str(full)]), 0)
        limit = full.stat().st_size - 1
        self.assertEqual(unity_gate.main([*args, str(tight), "--max-archive-bytes", str(limit)]), 0)
        self.assertLessEqual(tight.stat().st_size, limit)
        self.assertEqual(self.gate_json(), raw)
        packed_args = []
        for path in (full, tight):
            with self.subTest(path=path.name), tarfile.open(path, "r:xz") as archive:
                self.assertIn("editmode.xml", archive.getnames())
                report = json.load(archive.extractfile("gate.json"))
                unity_gate.validate_archive_report(report)
                self.assertEqual("duration_s" in report, path == full)
                args_by_step = [[c["argv"] for c in s["commands"]] for s in report["steps"]]
                self.assertEqual(args_by_step[0][0], ["unity", "open", "--project-path", "***",
                                                     "--out=***", "-accessToken", "***",
                                                     "--hubSessionId=***", "--hostname", "***"])
                self.assertEqual(args_by_step[0][-1], ["unity", "recompile", "--strict"])
                self.assertEqual([len(cmds) for cmds in args_by_step], [len(s["commands"]) for s in raw["steps"]])
                packed_args.append(args_by_step)
        self.assertEqual(packed_args[0], packed_args[1])

    def test_invalid_or_private_argv_rejected_even_after_valid_command(self):
        good = {"exit_code": 0, "argv": ["unity", "test", "--password", "***"]}
        step = {"name": "editmode", "status": "pass", "commands": [good]}
        report = {"head": self.HEAD, "dirty": False, "status": "pass", "exit_code": 0, "steps": [step]}
        unity_gate.validate_archive_report(report)
        for value in (None, [], "unity", 1, [1], ["unity", None], [" "], ["unity", ""], ["unity", "/home/test/game"],
                      ["unity", r"C:\Users\Private\game"], ["unity", "-accessToken", "fake value"],
                      ["unity", "--password=fake"], ["unity", "--hostname", "fake-host"],
                      ["unity", "ghp_" + "x" * 36]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                step["commands"] = [good, {"exit_code": 0, "argv": value}]
                unity_gate.validate_archive_report(report)
        step["commands"] = [good, {"exit_code": 0}]
        with self.assertRaises(ValueError):
            unity_gate.validate_archive_report(report)

    def test_packing_refuses_missing_argv_or_impossible_budget_without_output(self):
        self.gate().run()
        dest = self.repo / "report.tar.xz"
        args = ["--pack-report", str(self.report_dir), str(dest)]
        with redirect_stderr(io.StringIO()):
            self.assertEqual(unity_gate.main([*args, "--max-archive-bytes", "1"]), 1)
            self.assertFalse(dest.exists())
            report = self.gate_json()
            del report["steps"][-1]["commands"][0]["argv"]
            (self.report_dir / "gate.json").write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(unity_gate.main(args), 1)
            self.assertFalse(dest.exists())


class ClassifyTest(unittest.TestCase):
    def result(self, code, error=None, success=None):
        payload = envelope(success if success is not None else code == 0, {}, (error, "msg") if error else None)
        return CliResult(["unity"], code, payload)

    def test_codes(self):
        cases = {
            (0, None): "ok", (18, None): "needs-human", (3, None): "needs-human", (4, None): "needs-human",
            (12, None): "retry", (17, None): "retry", (6, "COMPILE_FAILED"): "fail", (8, None): "fail",
            (14, None): "fail", (7, None): "fail", (6, "OPEN_BLOCKED_BY_DIALOG_SAFE_MODE"): "needs-human",
        }
        for (code, error), verdict in cases.items():
            with self.subTest(code=code, error=error):
                self.assertEqual(unity_gate.classify(self.result(code, error)), verdict)

    def test_exit_zero_with_success_false_is_a_failure(self):
        self.assertEqual(unity_gate.classify(self.result(0, "X", success=False)), "fail")

    def test_error_code_ignores_non_dict_errors(self):
        result = CliResult(["unity"], 6, {"success": False, "errors": ["plain text"]})
        self.assertIsNone(result.error_code)
        self.assertEqual(result.error_messages, ["plain text"])
        self.assertEqual(unity_gate.classify(result), "fail")

    def test_recompile_retries_network_code(self):
        self.assertEqual(unity_gate.classify(self.result(7), retry_codes=frozenset({7, 12, 17})), "retry")

    def test_parse_json_output_tolerates_banner(self):
        self.assertEqual(unity_gate.parse_json_output('banner\n{"success": true, "data": {}}\n'),
                         {"success": True, "data": {}})
        self.assertIsNone(unity_gate.parse_json_output("not json"))

    def test_parse_json_output_ignores_non_envelope_values(self):
        for text in ("[1, 2]", '"text"', "42", ""):
            with self.subTest(text=text):
                self.assertIsNone(unity_gate.parse_json_output(text))
                self.assertIsNone(unity_gate.parse_json_output(text, single_envelope=True))
        self.assertIsNone(unity_gate.parse_json_output('banner\n{"data": {}}\n'))


class NunitTest(unittest.TestCase):
    def test_failed_and_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.xml"
            path.write_text(NUNIT_FAILED, encoding="utf-8")
            summary = unity_gate.summarize_nunit(path)
            self.assertEqual((summary["total"], summary["passed"], summary["failed"]), (2, 1, 1))
            self.assertEqual(summary["failed_tests"][0]["name"],
                             "Pig.GateFixtures.EditMode.GateRedFixture.FailsOnPurpose")
            self.assertIn("must make the gate red", summary["failed_tests"][0]["message"])
            path.write_text(NUNIT_PASSED, encoding="utf-8")
            self.assertEqual(unity_gate.summarize_nunit(path)["failed_tests"], [])


class ArgumentQuotingTest(unittest.TestCase):
    """`unity open --args` is split by the editor: POSIX rules on POSIX, Windows rules on Windows."""

    def test_simple_native_paths_stay_bare(self):
        posix_path = "/tmp/run/Reports/runs/sha/unity/Editor.log"
        windows_path = r"C:\Users\user\AppData\Local\Temp\run\Reports\runs\sha\unity\Editor.log"
        self.assertEqual(unity_gate.quote_arg(posix_path, windows=False), posix_path)
        self.assertEqual(unity_gate.quote_arg(windows_path, windows=True), windows_path)

    def test_default_parser_preserves_backslashes(self):
        value = r"C:\run\Editor.log"
        quoted = unity_gate.quote_arg(value)
        if os.name == "nt":
            self.assertEqual(quoted, value)
        else:
            self.assertEqual(shlex.split(quoted), [value])

    def test_windows_path_with_spaces_is_double_quoted(self):
        value = r"C:\Users\user\My Games\run\Editor.log"
        quoted = unity_gate.quote_arg(value, windows=True)
        self.assertEqual(quoted, f'"{value}"')
        self.assertNotIn("'", quoted)  # single quotes reach the editor literally: no log, no report

    def test_posix_path_with_spaces_is_shell_quoted(self):
        value = "/tmp/with space/Editor.log"
        self.assertEqual(unity_gate.quote_arg(value, windows=False), shlex.quote(value))


class PathLockTest(unittest.TestCase):
    """Holder metadata must sit outside the locked byte: Windows refuses to read a locked byte."""

    def test_holder_metadata_is_written_after_the_locked_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = unity_gate.PathLock(Path(tmp) / "project", Path(tmp) / "locks")
            self.assertTrue(lock.try_lock())
            try:
                with lock.file.open("rb") as handle:  # a read from byte 0 hits the locked byte on Windows
                    handle.seek(unity_gate.HOLDER_OFFSET)
                    raw = handle.read()
                holder = json.loads(raw.decode("utf-8"))
                self.assertEqual(holder["pid"], os.getpid())
                self.assertEqual(holder["path"], unity_gate.canonical(Path(tmp) / "project"))
                self.assertEqual(json.loads(lock.holder()), holder)
            finally:
                lock.release()


class GateRevisionTest(GateCase):
    def test_full_gate_requires_known_clean_start_even_if_clean_after_lock(self):
        clean = self.state.return_value
        for head, dirty, reason in ((None, False, "HEAD"), (self.HEAD, None, "unknown"),
                                    (self.HEAD, True, "dirty")):
            with self.subTest(head=head, dirty=dirty):
                self.state.side_effect = [{"head": head, "dirty": dirty}, clean, clean]
                self.gate(steps=reversed(unity_gate.STEPS)).run()
                report = self.gate_json()
                self.assertEqual((report["head"], report["dirty"]), (head, dirty))
                self.assertEqual((report["status"], report["exit_code"]), ("blocked", 3))
                self.assertIn(reason, report["blocked"])
                self.assertEqual(self.unity.calls, [])

    def test_state_rechecked_under_lock_before_preflight(self):
        clean = self.state.return_value
        for head, dirty in (("b" * 40, False), (None, False), (self.HEAD, True), (self.HEAD, None)):
            with self.subTest(head=head, dirty=dirty):
                # The checkout is back at its original revision by the time the report is written.
                self.state.side_effect = [clean, {"head": head, "dirty": dirty}, clean]
                self.gate().run()
                report = self.gate_json()
                self.assertEqual((report["head"], report["status"], report["exit_code"]), (self.HEAD, "blocked", 3))
                self.assertIn("lock", report["blocked"])
                self.assertEqual(self.unity.calls, [])

    def test_dirty_while_waiting_for_slot_prevents_first_step(self):
        def acquire():
            self.state.return_value = {"head": self.HEAD, "dirty": True}
            return True, "slot test"

        self.slot.acquire = acquire
        self.gate().run()
        report = self.gate_json()
        self.assertEqual((report["status"], report["exit_code"]), ("blocked", 3))
        self.assertIn("dirty", report["blocked"])
        self.assertNotIn("open", self.unity.subcommands())
        self.assertIn("release", self.slot.events)

    def test_revision_change_between_steps_stops_the_run(self):
        def change_head():
            self.state.return_value = {"head": "b" * 40, "dirty": True}

        self.unity.on_open = change_head
        self.gate().run()
        report = self.gate_json()
        self.assertEqual((report["head"], report["status"], report["exit_code"]), (self.HEAD, "blocked", 3))
        self.assertIn("editmode", report["blocked"])
        self.assertNotIn("test", self.unity.subcommands())
        self.assertIn("close", self.unity.subcommands())

    def test_changed_or_lost_head_during_build_invalidates_four_passing_steps(self):
        def build(args, timeout):
            if args[0] == "build":
                self.state.return_value = {"head": after, "dirty": False}
            return self.unity(args, timeout)

        for after in ("b" * 40, None):
            with self.subTest(after=after):
                self.state.return_value = {"head": self.HEAD, "dirty": False}
                self.gate(cli=build).run()
                report = self.gate_json()
                self.assertEqual([s["status"] for s in report["steps"]], ["pass"] * 4)
                self.assertEqual((report["head"], report["status"], report["exit_code"]), (self.HEAD, "blocked", 3))
                self.assertEqual(report["head_after"], after)
                self.assertIn("HEAD", report["blocked"])

    def test_single_step_is_still_available_for_diagnostics(self):
        self.state.return_value = {"head": None, "dirty": True}
        self.gate(steps=("build",)).run()
        report = self.gate_json()
        self.assertEqual((report["head"], report["status"], report["exit_code"]), (None, "pass", 0))

    def test_default_report_path_uses_the_same_starting_head_as_the_gate(self):
        other = {"head": "b" * 40, "dirty": False}
        self.state.side_effect = [self.state.return_value, other, other]
        gate = unity_gate.build_gate(self.repo, self.project, use_slot=False, lock_dir=self.lock_dir)
        gate.cli = self.unity
        gate.run()
        path = self.repo / "Reports" / "runs" / self.HEAD / "unity" / "gate.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((report["head"], report["status"], report["exit_code"]), (self.HEAD, "blocked", 3))
        self.assertEqual(report["head_after"], other["head"])
        self.assertEqual(self.unity.calls, [])


class GateFlowTest(GateCase):
    def test_status_no_instances_uses_observed_windows_exit_one(self):
        payload = envelope(False, {"count": 0, "instances": [], "items": [], "total": 0,
                                   "nextPage": None, "partial": False}, ("STATUS_NO_INSTANCES", "none"))
        self.assertEqual(unity_gate.status_instances(CliResult(["unity"], 1, payload)), [])
        payload["data"]["instances"] = [{"projectPath": str(self.project), "pid": 5001}]
        self.assertIsNone(unity_gate.status_instances(CliResult(["unity"], 1, payload)))

    def test_status_rejects_trailing_json_or_garbage_but_accepts_banner(self):
        status = json.dumps(envelope(data={"instances": [{"projectPath": str(self.project), "pid": 5001}]}))
        for suffix in (" trailing", ' {"success":true,"data":{"instances":[]}}'):
            with self.subTest(suffix=suffix):
                result = subprocess.CompletedProcess(["unity"], 0, ("banner\n" + status + suffix).encode(), b"")
                with mock.patch.object(unity_gate.subprocess, "run", return_value=result):
                    parsed = unity_gate.make_cli("unity")(["status"], 10)
                gate = self.gate(cli=lambda args, timeout: parsed)
                gate.editor_pid = 5001
                step = {"status": "pass", "commands": []}
                gate.close(step)
                self.assertEqual(step["status"], "fail")
                self.assertEqual(len(step["commands"]), 1)
        result = subprocess.CompletedProcess(["unity"], 0, ("banner\n" + status).encode(), b"")
        with mock.patch.object(unity_gate.subprocess, "run", return_value=result):
            parsed = unity_gate.make_cli("unity")(["status"], 10)
        self.assertEqual(unity_gate.status_instances(parsed)[0]["pid"], 5001)

    def test_utf8_status_closes_only_owned_editor(self):
        project = self.repo / "пиггейм" / "game"
        project.mkdir(parents=True)
        script = self.repo / "fake_cli.py"
        calls = self.repo / "calls.jsonl"
        script.write_text(textwrap.dedent("""\
            import json, pathlib, sys
            calls = pathlib.Path(sys.argv[1])
            pid = int(sys.argv[2])
            args = sys.argv[3:]
            with calls.open("a", encoding="utf-8") as f:
                f.write(json.dumps(args, ensure_ascii=False) + "\\n")
            project = args[args.index("--project-path") + 1] if args[0] == "status" else args[1]
            data = {"instances": [{"projectPath": project, "pid": pid}]} if args[0] == "status" else {}
            sys.stdout.buffer.write(json.dumps({"success": True, "data": data}, ensure_ascii=False).encode("utf-8"))
            """), encoding="utf-8")
        real_cli = unity_gate.make_cli(sys.executable)
        for holder, should_close in ((5001, True), (5002, False)):
            with self.subTest(holder=holder):
                calls.unlink(missing_ok=True)
                cli = lambda args, timeout: real_cli(["-B", str(script), str(calls), str(holder), *args], timeout)
                gate = self.gate(project=project, cli=cli)
                gate.editor_pid = 5001
                step = {"status": "pass", "commands": []}
                gate.close(step)
                recorded = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
                self.assertEqual([args[0] for args in recorded], ["status", "close"] if should_close else ["status"])
                if should_close:
                    self.assertIn("--if-saved", recorded[1])
                    self.assertEqual(step["status"], "pass")
                else:
                    self.assertEqual(step["status"], "fail")

    def test_invalid_utf8_status_fails_without_close(self):
        script = self.repo / "invalid_cli.py"
        script.write_text("import sys\nsys.stdout.buffer.write(b'\\xff')\n", encoding="ascii")
        real_cli = unity_gate.make_cli(sys.executable)
        cli = lambda args, timeout: real_cli(["-B", str(script), *args], timeout)
        gate = self.gate(cli=cli)
        gate.editor_pid = 5001
        step = {"status": "pass", "commands": []}
        gate.close(step)
        self.assertEqual(step["status"], "fail")
        self.assertEqual(len(step["commands"]), 1)
        self.assertIn("invalid Unity status", " ".join(step.get("messages", [])))

    def test_status_decode_error_preserves_exit_18(self):
        script = self.repo / "invalid_stderr.py"
        script.write_text("import sys\nsys.stderr.buffer.write(b'\\xff')\nsys.exit(18)\n", encoding="ascii")
        result = unity_gate.make_cli(sys.executable)(["-B", str(script)], 10)
        self.assertEqual((result.code, result.error_code), (18, "GATE_ENCODING"))
        gate = self.gate(cli=lambda args, timeout: result)
        gate.editor_pid = 5001
        step = {"name": "recompile", "status": "pass", "commands": []}
        gate.close(step)
        self.assertEqual(step["status"], "needs-human")
        self.assertEqual(len(step["commands"]), 1)

    def test_invalid_status_and_ambiguous_owners_never_close(self):
        cases = [
            (1, envelope(False, {}, ("OTHER_ERROR", "failure"))),
            (0, None),
            (0, envelope(data={"instances": "invalid"})),
            (0, envelope(data={"instances": [{"projectPath": str(self.project), "pid": 5001},
                                             {"projectPath": str(self.project), "pid": 5002}]})),
        ]
        for code, payload in cases:
            with self.subTest(code=code, payload=payload):
                self.unity.calls.clear()
                self.unity.answer("status", (code, payload))
                gate = self.gate()
                gate.editor_pid = 5001
                step = {"status": "pass", "commands": []}
                gate.close(step)
                self.assertEqual(step["status"], "fail")
                self.assertNotIn("close", self.unity.subcommands())

    def test_preflight_rejects_bad_status_and_stops_on_18(self):
        for code, payload, expected in ((0, None, "fail"),
                                         (1, envelope(False, {}, ("ERROR", "failed")), "fail"),
                                         (18, envelope(False, {}, ("DIALOG", "blocked")), "needs-human")):
            with self.subTest(code=code):
                self.unity.calls.clear()
                self.unity.answer("status", (code, payload))
                record = self.gate(steps=("recompile",)).run()
                self.assertEqual(record["status"], expected)
                self.assertNotIn("open", self.unity.subcommands())

    def test_green_runs_every_step_in_order_with_one_editor(self):
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("pass", 0))
        self.assertEqual(self.unity.subcommands(),
                         ["version", "editors", "status", "open", "command", "recompile", "status", "close", "test",
                          "test", "build"])
        evaluated = next(c for c in self.unity.calls if c[1] == "command")
        self.assertEqual(evaluated[2:4], ["script", "eval"])
        self.assertIn("CleanBuildCache", evaluated[4])
        modes = [c[c.index("--mode") + 1] for c in self.unity.calls if c[1] == "test"]
        self.assertEqual(modes, ["EditMode", "PlayMode"])
        open_call = next(c for c in self.unity.calls if c[1] == "open")
        self.assertIn("--batchmode", open_call)
        self.assertNotIn("--accept-upgrades", open_call)
        log_arg = open_call[open_call.index("--args") + 1]
        self.assertEqual(log_arg, f"-logFile {unity_gate.quote_arg(str(self.report_dir / 'Editor.log'))}")
        if os.name == "nt":  # shlex.quote would send 'C:\...' to the editor and Unity would write no log
            self.assertNotIn("'", log_arg)
        close_call = next(c for c in self.unity.calls if c[1] == "close")
        self.assertIn("--if-saved", close_call)
        self.assertNotIn("--force", close_call)
        for call in self.unity.calls:
            self.assertNotIn("--wait", call)
            self.assertNotIn(call[1], {"auth", "license", "terms", "setup"})
            if call[1] not in {"version", "editors"}:
                self.assertIn(str(self.project), call)
        self.assertEqual(self.slot.events, ["acquire", "release"])
        for name in ("gate.json", "Editor.log", "editmode.xml", "playmode.xml", "editmode-Editor.log", "playmode-Editor.log",
                     "build.log"):
            self.assertTrue((self.report_dir / name).is_file(), name)
        report = self.gate_json()
        self.assertEqual((report["head"], report["head_after"], report["dirty"]), (self.HEAD, self.HEAD, False))
        self.assertEqual((report["status"], report["exit_code"]), ("pass", 0))
        self.assertEqual([s["status"] for s in report["steps"]], ["pass"] * 4)
        self.assertTrue(report["steps"][0]["editor_log"]["project_verified"])
        self.assertTrue(report["steps"][1]["editor_log"]["project_verified"])
        self.assertEqual(report["steps"][1]["tests"]["total"], 2)
        self.assertTrue(report["report_written"])
        self.assertEqual(self.unity.instances, [])  # the editor this run launched is closed

    def test_red_cs0618_stops_after_recompile_and_still_closes(self):
        # Shape of the real answer (CLI 1.3.0, live red run of this task).
        self.unity.answer("recompile", (6, envelope(False, {"status": "completed", "warnings": [{
            "type": "compile-warning", "code": "CS0618",
            "raw": "Assets/GateFixtures/GateObsoleteCall.cs(15,36): warning CS0618: 'GateObsoleteCall.Old()' is obsolete",
        }]}, ("RECOMPILE_STRICT_WARNINGS", "Compilation succeeded, but 1 warning is treated as an error."))))
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertEqual(self.unity.subcommands(), ["version", "editors", "status", "open", "command", "recompile",
                                                       "status", "close"])
        recompile = record["steps"][0]
        self.assertEqual(recompile["status"], "fail")
        self.assertIn("GateObsoleteCall.cs(15,36): warning CS0618", recompile["messages"][0])
        self.assertEqual(recompile["compiler"]["status"], "completed")
        self.assertEqual([s["status"] for s in record["steps"][1:]], ["not-run"] * 3)
        self.assertEqual(self.slot.events, ["acquire", "release"])

    def assert_recompile_stopped(self, fake):
        self.gate(cli=fake).run()
        report = self.gate_json()
        self.assertEqual((report["status"], report["exit_code"]), ("fail", 1))
        self.assertEqual([step["status"] for step in report["steps"]], ["fail"] + ["not-run"] * 3)
        self.assertEqual(fake.subcommands(), ["version", "editors", "status", "open", "command", "recompile",
                                              "status", "close"])
        return report["steps"][0]

    def test_recompile_diagnostics_override_exit_zero_with_clean_log(self):
        for key, entry, expected in (
            ("warnings", {"raw": "X.cs(2,4): warning CS0618: old -accessToken SECRET-123"}, "CS0618"),
            ("errors", {"message": "error CS1002: ; expected"}, "CS1002"),
            ("warnings", {"code": "CS0618"}, "CS0618"),
        ):
            with self.subTest(entry=entry):
                fake = FakeUnity(self.project)
                fake.answer("recompile", (0, envelope(data={"status": "completed", key: [entry]})))
                step = self.assert_recompile_stopped(fake)
                self.assertIn(expected, step["compiler"]["diagnostics"][0])
                self.assertIn(expected, step["messages"][0])
                self.assertNotIn("SECRET-123", json.dumps(self.gate_json()))

    def test_recompile_requires_own_log_even_if_previous_run_left_one(self):
        for content in (None, "", "-projectPath /another/game"):
            with self.subTest(content=content):
                self.report_dir.mkdir(parents=True, exist_ok=True)
                (self.report_dir / "Editor.log").write_text(str(self.project), encoding="utf-8")
                fake = FakeUnity(self.project)
                fake.open_log = content
                step = self.assert_recompile_stopped(fake)
                self.assertFalse(step["editor_log"]["project_verified"])
                self.assertIn("Editor.log", step["messages"][0])

    def test_recompile_fails_on_first_log_read_error_and_discards_unredacted_log(self):
        log = self.report_dir / "Editor.log"
        self.unity.open_log += "-accessToken\nSECRET-123\n"
        read = Path.read_text
        failed = False

        def fail_once(path, *args, **kwargs):
            nonlocal failed
            if path == log and not failed:
                failed = True
                raise PermissionError("denied")
            return read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", fail_once):
            step = self.assert_recompile_stopped(self.unity)
        self.assertTrue(failed)
        self.assertFalse(log.exists())
        self.assertIsNone(step["editor_log"]["path"])
        self.assertFalse(step["editor_log"]["project_verified"])
        self.assertIn("cannot read or redact Editor.log", step["messages"][0])
        self.assertNotIn("SECRET-123", json.dumps(self.gate_json()))
        self.assertEqual(self.slot.events, ["acquire", "release"])

    def test_recompile_warns_if_unredacted_log_cannot_be_removed(self):
        log = self.report_dir / "Editor.log"
        self.unity.open_log += "-hubSessionId SESSION-456\n"
        unlink = Path.unlink

        def deny_removal(path, *args, **kwargs):
            if path == log and path.exists():
                raise PermissionError("denied")
            return unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", deny_removal), \
                mock.patch.object(unity_gate, "redact_log", side_effect=PermissionError("SESSION-456")):
            step = self.assert_recompile_stopped(self.unity)
        self.assertTrue(log.exists())
        self.assertIsNone(step["editor_log"]["path"])
        self.assertIn("do not share", step["messages"][0])
        self.assertNotIn("SESSION-456", json.dumps(self.gate_json()))

    def test_recompile_unreadable_log_fails_even_with_verified_header(self):
        with mock.patch.object(unity_gate, "log_diagnostics", side_effect=PermissionError("denied")):
            step = self.assert_recompile_stopped(self.unity)
        self.assertIn("cannot read Editor.log", step["messages"][0])

    def test_red_warning_printed_while_opening_is_caught_from_editor_log(self):
        self.unity.open_log += "Assets/X.cs(3,5): warning CS0618: 'Old' is obsolete\n" * 2
        record = self.gate(steps=("recompile", "editmode")).run()
        self.assertEqual(record["status"], "fail")
        self.assertEqual(record["steps"][0]["messages"],
                         ["compiler warnings/errors in Editor.log: Assets/X.cs(3,5): warning CS0618: 'Old' is obsolete"])
        self.assertIn("close", self.unity.subcommands())

    def test_eval_failure_is_red_and_closes(self):
        self.unity.answer("command", (13, envelope(False, {}, ("COMMAND_FAILED", "eval disabled"))))
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(record["status"], "fail")
        self.assertNotIn("recompile", self.unity.subcommands())
        self.assertIn("close", self.unity.subcommands())

    def test_invalid_nunit_fails_both_modes_even_when_cli_succeeds(self):
        invalid = [
            ("<other/>", "test-run"),
            (NUNIT_PASSED.replace('result="Passed"', '', 1), "result"),
            (NUNIT_PASSED.replace('passed="2"', 'passed="3"').replace('failed="0"', 'failed="-1"'), "failed"),
            (NUNIT_PASSED.replace('total="2"', 'total="1"'), "total"),
            (NUNIT_PASSED.replace('skipped="0"', 'skipped="oops"'), "skipped"),
            (NUNIT_PASSED.replace('fullname="Pig.Ok.A" result="Passed"', 'fullname="Pig.Ok.A" result="Failed"'),
             "Pig.Ok.A"),
            (NUNIT_PASSED.replace('passed="2"', 'passed="1"').replace('skipped="0"', 'skipped="1"'), "test-case"),
        ]
        for field in ('total="2"', 'passed="2"', 'failed="0"', 'skipped="0"', 'inconclusive="0"'):
            invalid.append((NUNIT_PASSED.replace(field, ""), field.split("=")[0]))
        for xml, reason in invalid:
            with self.subTest(reason=reason, xml=xml):
                self.unity.nunit = dict.fromkeys(("EditMode", "PlayMode"), xml)
                self.gate(steps=("editmode", "playmode")).run()
                report = self.gate_json()
                self.assertEqual((report["status"], report["exit_code"]), ("fail", 1))
                self.assertEqual([step["status"] for step in report["steps"]], ["fail", "fail"])
                for mode, step in zip(("editmode", "playmode"), report["steps"]):
                    self.assertIn(mode + ".xml", step["messages"][0])
                    self.assertIn(reason, step["messages"][0])

    def test_nunit_skipped_and_empty_selection_pass(self):
        self.unity.nunit["EditMode"] = (NUNIT_PASSED.replace('passed="2"', 'passed="1"')
                                        .replace('skipped="0"', 'skipped="1"')
                                        .replace('fullname="Pig.Ok.B" result="Passed"',
                                                 'fullname="Pig.Ok.B" result="Skipped(Ignored)"'))
        self.unity.nunit["PlayMode"] = (
            '<test-run result="Passed" total="0" passed="0" failed="0" skipped="0" inconclusive="0"/>')
        self.gate(steps=("editmode", "playmode")).run()
        report = self.gate_json()
        self.assertEqual((report["status"], report["exit_code"]), ("pass", 0))
        self.assertEqual(report["steps"][0]["tests"]["skipped"], 1)
        self.assertIn("no tests", report["steps"][1]["messages"][0])

    def test_red_failing_editmode_test_keeps_running_other_suites(self):
        self.unity.nunit["EditMode"] = NUNIT_FAILED
        self.unity.test_codes["EditMode"] = 8
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertEqual([s["status"] for s in record["steps"]], ["pass", "fail", "pass", "pass"])
        self.assertIn("GateRedFixture.FailsOnPurpose", record["steps"][1]["messages"][0])
        findings = unity_gate.findings_from(record)
        self.assertTrue(any(f["severity"] == "error" and "FailsOnPurpose" in f["message"] for f in findings))

    def test_red_fixture_is_filtered_and_normal_gate_is_not(self):
        self.unity.nunit["EditMode"] = NUNIT_FAILED
        self.unity.test_codes["EditMode"] = 8
        gate = self.gate(steps=("recompile", "editmode"), report_dir=self.repo / "unity-red" / "case")
        gate.red_fixture = True
        record = gate.run()
        test_call = next(call for call in self.unity.calls if call[1] == "test")
        self.assertEqual(test_call[test_call.index("--filter") + 1], "Pig.GateFixtures.EditMode.GateRedFixture")
        self.assertEqual(record["red_fixture_filter"], "Pig.GateFixtures.EditMode.GateRedFixture")
        self.assertEqual(record["status"], "fail")
        self.assertFalse(gate.full_run)
        self.unity.calls.clear()
        self.gate(steps=("editmode",)).run()
        test_call = next(call for call in self.unity.calls if call[1] == "test")
        self.assertNotIn("--filter", test_call)

    def test_red_fixture_never_passes_with_empty_or_passing_results(self):
        for xml in (NUNIT_PASSED,
                    '<test-run result="Passed" total="0" passed="0" failed="0" skipped="0" inconclusive="0"/>'):
            with self.subTest(xml=xml):
                self.unity.nunit["EditMode"] = xml
                gate = self.gate(steps=("editmode",), report_dir=self.repo / "unity-red" / "case")
                gate.red_fixture = True
                record = gate.run()
                self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
                self.assertIn("did not produce a failing", record["steps"][0]["messages"][0])

    def test_red_fixture_rejects_full_gate_and_default_report(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(unity_gate.main(["--red-fixture"]), 2)
            self.assertEqual(unity_gate.main(["--red-fixture", "--steps", "recompile,editmode"]), 2)
            self.assertEqual(unity_gate.main(["--red-fixture", "--steps", "recompile,editmode",
                                              "--report-dir", str(self.report_dir)]), 2)
            self.assertEqual(unity_gate.main(["--red-fixture", "--report-dir",
                                              str(self.repo / "unity-red" / "case")]), 2)

    def test_stale_report_of_the_same_sha_is_not_reused(self):
        self.report_dir.mkdir(parents=True)
        (self.report_dir / "editmode.xml").write_text(NUNIT_PASSED, encoding="utf-8")
        self.unity.answer("test", (6, envelope(False, {}, ("TEST_RUN_FAILED", "editor crashed"))))
        record = self.gate(steps=("editmode",)).run()
        self.assertEqual(record["status"], "fail")
        self.assertIn("no NUnit report", record["steps"][0]["messages"][0])

    def test_code_18_is_needs_human_without_retry(self):
        self.unity.answer("recompile", (18, envelope(False, {}, ("EDITOR_BLOCKED_BY_DIALOG", "modal"))))
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("needs-human", 4))
        self.assertEqual(self.unity.subcommands().count("recompile"), 1)
        self.assertNotIn("close", self.unity.subcommands())  # nothing else is sent to a blocked editor
        self.assertNotIn("test", self.unity.subcommands())
        self.assertEqual(record["needs_human"]["label"], "needs-human")
        self.assertEqual(record["needs_human"]["exit_code"], 18)
        self.assertEqual(self.gate_json()["status"], "needs-human")

    def test_code_18_on_tests_and_close(self):
        self.unity.answer("test", (18, envelope(False, {}, ("EDITOR_BLOCKED_BY_DIALOG", "modal"))))
        record = self.gate(steps=("editmode", "playmode")).run()
        self.assertEqual(record["status"], "needs-human")
        self.assertEqual([s["status"] for s in record["steps"]], ["needs-human", "not-run"])
        self.unity = FakeUnity(self.project)
        self.unity.answer("close", (18, envelope(False, {}, ("EDITOR_BLOCKED_BY_DIALOG", "save scene?"))))
        record = self.gate(steps=("recompile", "editmode")).run()
        self.assertEqual(record["status"], "needs-human")
        self.assertEqual(self.unity.subcommands().count("close"), 1)
        self.assertNotIn("test", self.unity.subcommands())

    def test_open_blocked_by_dialog_and_login_are_needs_human(self):
        for sub, code, error in (("open", 6, "OPEN_BLOCKED_BY_DIALOG_SAFE_MODE"), ("open", 3, "NOT_SIGNED_IN"),
                                 ("build", 4, "NEEDS_CONFIG")):
            with self.subTest(sub=sub, code=code):
                self.unity = FakeUnity(self.project)
                self.unity.answer(sub, (code, envelope(False, {}, (error, "human"))))
                record = self.gate().run()
                self.assertEqual((record["status"], record["exit_code"]), ("needs-human", 4))
                self.assertEqual(self.unity.subcommands().count(sub), 1)

    def test_codes_12_and_17_retry_after_until_ready(self):
        self.unity.answer("recompile", (12, envelope(False, {}, ("NO_EDITOR", "x"))),
                          (17, envelope(False, {}, ("EDITOR_BUSY", "x"))))
        self.unity.instances = [{"projectPath": "/elsewhere", "pid": 1}]
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(record["status"], "pass")
        calls = self.unity.subcommands()
        self.assertEqual(calls.count("recompile"), 3)
        ready = [c for c in self.unity.calls if c[1] == "status" and "--until-ready" in c]
        self.assertEqual(len(ready), 2)

    def test_retries_are_limited(self):
        busy = (17, envelope(False, {}, ("EDITOR_BUSY", "x")))
        self.unity.answer("recompile", *[busy] * (unity_gate.RETRY_MAX + 1))
        self.unity.instances = [{"projectPath": "/elsewhere", "pid": 1}]
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(record["status"], "fail")
        self.assertEqual(self.unity.subcommands().count("recompile"), unity_gate.RETRY_MAX + 1)

    def test_build_cleanup_must_remove_previous_target_before_cli(self):
        old = self.report_dir / "build/StandaloneWindows64/Game.exe"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
        for error in (PermissionError("busy"), None):
            with self.subTest(error=error), mock.patch.object(unity_gate.shutil, "rmtree", side_effect=error):
                record = self.gate(steps=("build",)).run()
                self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
                self.assertIn("StandaloneWindows64", record["steps"][0]["messages"][0])
                self.assertNotIn("build", self.unity.subcommands())

    def test_build_requires_fresh_player_of_target_type(self):
        for target, name in unity_gate.BUILD_TARGETS.items():
            for kind in ("missing", "empty", "directory", "wrong_bundle"):
                if kind == "wrong_bundle" and target != "StandaloneOSX":
                    continue

                def build(output, log):
                    log.write_bytes(b"log")
                    if kind == "empty":
                        player = output / "Contents/MacOS/Game" if output.suffix == ".app" else output
                        player.parent.mkdir(parents=True, exist_ok=True)
                        player.touch()
                    elif kind == "directory":
                        output.mkdir()
                    elif kind == "wrong_bundle":
                        output.write_bytes(b"binary")

                with self.subTest(target=target, kind=kind):
                    if kind == "missing":
                        old = self.report_dir / "build" / target / name
                        old.parent.mkdir(parents=True)
                        old.write_bytes(b"old")
                    self.unity.on_build = build
                    gate = self.gate(steps=("build",))
                    gate.build_target = target
                    record = gate.run()
                    self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))

    def test_build_fresh_players_preserve_other_targets(self):
        for target in unity_gate.BUILD_TARGETS:
            with self.subTest(target=target):
                gate = self.gate(steps=("build",))
                gate.build_target = target
                record = gate.run()
                self.assertEqual((record["status"], record["exit_code"]), ("pass", 0))
        for target, name in unity_gate.BUILD_TARGETS.items():
            self.assertTrue((self.report_dir / "build" / target / name).exists())

    def test_build_requires_own_readable_log(self):
        log = self.report_dir / "build.log"
        self.report_dir.mkdir(parents=True)
        log.write_bytes(b"previous run")
        self.unity.on_build = lambda output, log: output.write_bytes(b"binary")
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertIn("build.log", record["steps"][-1]["messages"][0])

    @staticmethod
    def build_with_token(output, log):
        output.write_bytes(b"binary")
        log.write_text("fresh build\n-accessToken SECRET-TOKEN-123\n", encoding="utf-8")

    def test_build_discards_unreadable_log(self):
        self.unity.on_build = self.build_with_token
        log = self.report_dir / "build.log"
        read_text = Path.read_text

        def read_except_log(path, *args, **kwargs):
            if path == log:
                raise PermissionError("busy")
            return read_text(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", read_except_log):
            record = self.gate(steps=("build",)).run()
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertFalse(log.exists())
        self.assertIsNone(self.gate_json()["steps"][0]["build"]["log"])

    def run_build_with_locked_log(self, code):
        self.unity.on_build = self.build_with_token
        log = self.report_dir / "build.log"
        unlink = Path.unlink

        def deny_cleanup(path, *args, **kwargs):
            if path == log and path.exists():
                raise PermissionError("busy")
            return unlink(path, *args, **kwargs)

        def cli(args, timeout):
            result = self.unity(args, timeout)
            if args[0] == "build" and code:
                return CliResult(result.argv, code, envelope(False))
            return result

        with mock.patch.object(Path, "unlink", deny_cleanup):
            self.gate(steps=("build",), cli=cli).run()
        return self.gate_json()

    def test_build_does_not_publish_locked_log_from_previous_run(self):
        self.report_dir.mkdir(parents=True)
        (self.report_dir / "build.log").write_bytes(b"old")
        record = self.run_build_with_locked_log(0)
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertNotIn("build", self.unity.subcommands())
        self.assertIsNone(record["steps"][0]["build"]["log"])
        self.assertIn("do not share", " ".join(record["steps"][0]["messages"]))

    def test_build_redacts_log_when_retry_cleanup_fails(self):
        record = self.run_build_with_locked_log(17)
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        self.assertEqual(self.unity.subcommands().count("build"), 1)
        self.assertIn("cannot prepare", record["steps"][0]["messages"][0])
        self.assertEqual((self.report_dir / "build.log").read_text(encoding="utf-8"),
                         f"fresh build\n-accessToken {unity_gate.REDACTED}\n")

    def test_build_warns_if_unredacted_log_cannot_be_removed(self):
        for code, expected in ((0, ("fail", 1)), (18, ("needs-human", 4))):
            with self.subTest(code=code), mock.patch.object(unity_gate, "redact_log", side_effect=PermissionError):
                record = self.run_build_with_locked_log(code)
                self.assertEqual((record["status"], record["exit_code"]), expected)
                self.assertIsNone(record["steps"][0]["build"]["log"])
                self.assertIn("do not share", " ".join(record["steps"][0]["messages"]))
                self.assertNotIn("SECRET-TOKEN-123", json.dumps(record))
            (self.report_dir / "build.log").unlink()

    def test_build_retry_keeps_only_fresh_log(self):
        def retry(args, timeout):
            result = self.unity(args, timeout)
            if args[0] == "build" and self.unity.subcommands().count("build") == 1:
                self.unity.on_build = self.build_with_token
                return CliResult(result.argv, 12, envelope(False))
            return result

        record = self.gate(steps=("build",), cli=retry).run()
        self.assertEqual((record["status"], record["exit_code"]), ("pass", 0))
        self.assertEqual(self.unity.subcommands().count("build"), 2)
        self.assertEqual((self.report_dir / "build.log").read_text(encoding="utf-8"),
                         f"fresh build\n-accessToken {unity_gate.REDACTED}\n")

    def test_build_retry_cannot_reuse_failed_attempt(self):
        def retry(args, timeout):
            result = self.unity(args, timeout)
            if args[0] == "build" and self.unity.subcommands().count("build") == 1:
                self.unity.answer("build", (0, envelope()))
                return CliResult(result.argv, 12, envelope(False))
            return result

        record = self.gate(steps=("build",), cli=retry).run()
        self.assertEqual(self.unity.subcommands().count("build"), 2)
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))

    def test_build_redacts_log(self):
        self.unity.on_build = self.build_with_token
        record = self.gate(steps=("build",)).run()
        self.assertEqual((record["status"], record["exit_code"]), ("pass", 0))
        self.assertEqual(record["steps"][0]["build"]["log"], "build.log")
        self.assertEqual((self.report_dir / "build.log").read_text(encoding="utf-8"),
                         f"fresh build\n-accessToken {unity_gate.REDACTED}\n")

    def test_build_failure_is_red(self):
        self.unity.answer("build", (6, envelope(False, {}, ("BUILD_FAILED", "error CS0103"))))
        record = self.gate(steps=("build",)).run()
        self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
        build = next(c for c in self.unity.calls if c[1] == "build")
        self.assertEqual(build[build.index("--target") + 1], "StandaloneWindows64")

    def test_files_unity_changes_are_reported_not_reverted(self):
        self.state_patch.stop()

        def git(*args):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, timeout=60)
        git("init", "-q")
        (self.repo / ".gitignore").write_text("/Reports/\n/locks/\n", encoding="utf-8")
        git("add", "game", ".gitignore")
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")
        settings = self.project / "ProjectSettings" / "ProjectVersion.txt"

        def touch_settings():
            settings.write_text(settings.read_text(encoding="utf-8") + "m_Touched: 1\n", encoding="utf-8")

        self.unity.on_open = touch_settings
        record = self.gate().run()
        self.assertEqual(record["status"], "pass")
        self.assertEqual((record["dirty"], record["dirty_after"]), (False, True))
        self.assertEqual(record["changed_by_unity"], [" M game/ProjectSettings/ProjectVersion.txt"])
        self.assertIn("m_Touched", settings.read_text(encoding="utf-8"))
        self.assertTrue(any(f["severity"] == "warning" for f in unity_gate.findings_from(record)))


class GateFailureTest(GateCase):
    def test_preflight_failure_fails_check(self):
        record = {"status": "fail", "steps": [], "blocked": "invalid Unity status"}
        findings = unity_gate.findings_from(record)
        with mock.patch.object(unity_gate, "run", return_value=findings), redirect_stdout(io.StringIO()):
            code = check_runner.main(["--only", "unity-gate", "--repo", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertTrue(any(f["severity"] == "error" and record["blocked"] in f["message"] for f in findings))

    def test_missing_editor_version_fails_preflight(self):
        (self.project / "ProjectSettings" / "ProjectVersion.txt").write_text(
            "m_EditorVersionWithRevision: 6000.3.30f1", encoding="utf-8")
        record = self.gate().run()
        self.assertEqual((record["status"], record["steps"]), ("fail", []))
        self.assertIn("m_EditorVersion", record["blocked"])

    def test_timeout_preserves_partial_streams(self):
        timeout = subprocess.TimeoutExpired(["unity"], 1, output=b"out\xff", stderr="ошибка".encode())
        with mock.patch.object(subprocess, "run", side_effect=timeout):
            result = unity_gate.make_cli("unity")([], 1)
        self.assertEqual(result.error_code, "GATE_OUTER_TIMEOUT")
        self.assertIn("out\ufffd", result.output)
        self.assertIn("ошибка", result.output)

    def test_slot_release_error_still_writes_report(self):
        with mock.patch.object(self.slot, "release", side_effect=OSError("busy")):
            record = self.gate().run()
        self.assertEqual(self.gate_json(), record)
        self.assertEqual(record["status"], "fail")
        self.assertIn("release", record["blocked"])


class BlockedTest(GateCase):
    def test_cli_missing_is_blocked_not_skipped(self):
        with mock.patch.object(unity_gate.shutil, "which", return_value=None), redirect_stdout(io.StringIO()):
            code = unity_gate.main(["--repo", str(self.repo), "--report-dir", str(self.report_dir)])
        self.assertEqual(code, 3)
        self.assertEqual(self.gate_json()["status"], "blocked")

    def test_editor_not_installed(self):
        self.unity.version = "6000.0.1f1"
        record = self.gate().run()
        self.assertEqual((record["status"], record["exit_code"]), ("blocked", 3))
        self.assertIn("not installed", record["blocked"])
        self.assertNotIn("acquire", self.slot.events)

    def test_project_open_in_another_editor(self):
        self.unity.instances = [{"projectPath": str(self.project), "pid": 4242}]
        record = self.gate().run()
        self.assertEqual(record["status"], "blocked")
        self.assertIn("4242", record["blocked"])
        self.assertNotIn("open", self.unity.subcommands())

    def test_no_free_slot(self):
        self.slot.ok = False
        record = self.gate().run()
        self.assertEqual(record["status"], "blocked")
        self.assertNotIn("open", self.unity.subcommands())
        self.assertEqual(self.slot.events, ["acquire", "release"])

    def test_no_project(self):
        (self.project / "ProjectSettings" / "ProjectVersion.txt").unlink()
        self.assertEqual(self.gate().run()["status"], "blocked")
        self.assertEqual(self.unity.calls, [])


class ProjectLockTest(GateCase):
    """Two gate runs on one project (review of PR #770): the second never runs, writes or closes anything."""

    def test_second_run_on_the_same_project_is_blocked_before_preflight(self):
        second_unity = FakeUnity(self.project)
        other_report = self.repo / "Reports" / "runs" / "other" / "unity"
        seen = {}

        def second_run_while_first_holds_the_editor():
            # Same project, its own report directory, and through a symlink: one canonical path, one lock.
            alias = self.repo / "alias"
            alias.symlink_to(self.project, target_is_directory=True)
            seen["second"] = self.gate(project=alias, report_dir=other_report, cli=second_unity).run()
            seen["same_report"] = self.gate(cli=second_unity).run()

        self.unity.on_open = second_run_while_first_holds_the_editor
        first = self.gate().run()
        self.assertEqual(first["status"], "pass")
        for name in ("second", "same_report"):
            with self.subTest(name):
                record = seen[name]
                self.assertEqual((record["status"], record["exit_code"]), ("blocked", 3))
                self.assertIn("another unity-gate run holds", record["blocked"])
                self.assertIs(record["report_written"], False)
        self.assertEqual(second_unity.calls, [])  # no preflight, no open, no close of the first editor
        self.assertFalse(other_report.exists())
        self.assertEqual(self.gate_json()["status"], "pass")  # the first run's report is not overwritten
        self.assertEqual(self.gate_json()["locks"],
                         [os.path.normcase(os.path.realpath(self.project)),
                          os.path.normcase(os.path.realpath(self.report_dir))])
        # Locks are released with gate.json written: the next run goes through.
        self.unity = FakeUnity(self.project)
        self.assertEqual(self.gate(steps=("editmode",)).run()["status"], "pass")

    def test_lock_held_by_another_process_blocks(self):
        holder = textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {str(TOOLS)!r})
            from pathlib import Path
            from checks.unity_gate import PathLock
            lock = PathLock(Path({str(self.project)!r}), Path({str(self.lock_dir)!r}))
            assert lock.try_lock()
            print("locked", flush=True)
            sys.stdin.read()
        """)
        from concurrent.futures import ThreadPoolExecutor

        proc = subprocess.Popen([sys.executable, "-B", "-c", holder], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        try:
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                self.assertEqual(executor.submit(proc.stdout.readline).result(timeout=10).strip(), "locked")
            finally:
                executor.shutdown(wait=False)
            record = self.gate().run()
            self.assertEqual(record["status"], "blocked")
            self.assertIn(f'"pid": {proc.pid}', record["blocked"])
            self.assertEqual(self.unity.calls, [])
            self.assertFalse((self.report_dir / "gate.json").exists())
        finally:
            try:
                proc.communicate("", timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=10)
        self.assertEqual(self.gate().run()["status"], "pass")  # the OS dropped the lock with the process

    def test_editor_opened_by_someone_else_after_preflight_is_not_closed(self):
        def neighbour_opens():
            self.unity.instances.append({"projectPath": str(self.project), "pid": 777})

        self.unity.on_open = neighbour_opens
        record = self.gate(steps=("recompile", "editmode")).run()
        self.assertEqual(record["status"], "fail")
        self.assertIn("pid 777", record["steps"][0]["messages"][0])
        self.assertNotIn("close", self.unity.subcommands())
        self.assertNotIn("command", self.unity.subcommands())
        self.assertEqual(self.unity.instances, [{"projectPath": str(self.project), "pid": 777}])

    def test_failed_open_without_a_launched_editor_closes_nothing(self):
        self.unity.answer("open", (6, envelope(False, {}, ("OPEN_FAILED", "editor exited"))))
        self.unity.instances = [{"projectPath": "/elsewhere", "pid": 1}]
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(record["status"], "fail")
        self.assertNotIn("close", self.unity.subcommands())
        self.assertIn("did not launch", " ".join(record["steps"][0]["messages"]))

    def test_close_skipped_when_the_project_is_held_by_another_pid(self):
        original = self.unity.__call__

        def swap_before_close(args, timeout):
            if args[0] == "recompile":  # our editor died, a neighbour opened the project
                self.unity.instances = [{"projectPath": str(self.project), "pid": 888}]
            return original(args, timeout)

        fake = self.unity
        record = self.gate(steps=("recompile",), cli=swap_before_close).run()
        self.assertEqual(record["status"], "fail")
        self.assertNotIn("close", fake.subcommands())
        self.assertIn("pid 888", " ".join(record["steps"][0]["messages"]))


class SecondReviewTest(GateCase):
    """Second review of PR #770: redaction on every recompile exit, pid before every close, blocked under locks."""

    TOKEN_LOG = "-projectPath {project}\n-accessToken SECRET-TOKEN-123 -hubSessionId SESSION-456\n"

    def test_recompile_log_is_redacted_on_every_exit(self):
        cs0618 = (6, envelope(False, {"status": "completed", "warnings": [
            {"raw": "Assets/GateFixtures/GateObsoleteCall.cs(15,36): warning CS0618: obsolete"}]},
            ("RECOMPILE_STRICT_WARNINGS", "1 warning")))
        cases = {
            "red-cs0618": ("recompile", cs0618, "fail"),
            "eval-failed": ("command", (13, envelope(False, {}, ("COMMAND_FAILED", "eval disabled"))), "fail"),
            "open-failed": ("open", (6, envelope(False, {}, ("OPEN_FAILED", "editor exited"))), "fail"),
            "needs-human": ("recompile", (18, envelope(False, {}, ("EDITOR_BLOCKED_BY_DIALOG", "modal"))),
                            "needs-human"),
            "pass": (None, None, "pass"),
        }
        for name, (sub, answer, status) in cases.items():
            with self.subTest(name):
                fake = FakeUnity(self.project)
                if sub:
                    fake.answer(sub, answer)
                # The log is written on `open` even when open fails: Unity started and printed its command line.
                fake.open_log = self.TOKEN_LOG.format(project=self.project)
                record = self.gate(steps=("recompile",), cli=fake).run()
                self.assertEqual(record["status"], status)
                text = (self.report_dir / "Editor.log").read_text(encoding="utf-8")
                self.assertNotIn("SECRET-TOKEN-123", text)
                self.assertNotIn("SESSION-456", text)
                self.assertIn("-accessToken " + unity_gate.REDACTED, text)

    def test_close_retry_checks_the_pid_again(self):
        busy = (17, envelope(False, {}, ("EDITOR_BUSY", "x")))
        self.unity.answer("close", busy)

        def neighbour_takes_over(args, timeout):
            if args[0] == "status" and "--until-ready" in args and self.unity.subcommands().count("close"):
                # Our editor exited while busy; a colleague opened the same project.
                self.unity.instances = [{"projectPath": str(self.project), "pid": 999}]
            return self.unity(args, timeout)

        record = self.gate(steps=("recompile",), cli=neighbour_takes_over).run()
        self.assertEqual(self.unity.subcommands().count("close"), 1)  # no second close by project path
        self.assertEqual(self.unity.instances, [{"projectPath": str(self.project), "pid": 999}])
        self.assertEqual(record["status"], "fail")
        self.assertIn("pid 999", " ".join(record["steps"][0]["messages"]))

    def test_close_is_retried_while_our_editor_still_holds_the_project(self):
        self.unity.answer("close", (17, envelope(False, {}, ("EDITOR_BUSY", "x"))))
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(record["status"], "pass")
        self.assertEqual(self.unity.subcommands()[-5:], ["status", "close", "status", "status", "close"])
        self.assertEqual(self.unity.instances, [])

    def test_close_retries_are_limited(self):
        busy = (17, envelope(False, {}, ("EDITOR_BUSY", "x")))
        self.unity.answer("close", *[busy] * (unity_gate.RETRY_MAX + 1))
        record = self.gate(steps=("recompile",)).run()
        self.assertEqual(self.unity.subcommands().count("close"), unity_gate.RETRY_MAX + 1)
        self.assertEqual(record["status"], "fail")

    def test_missing_cli_does_not_overwrite_a_report_under_lock(self):
        self.report_dir.mkdir(parents=True)
        (self.report_dir / "gate.json").write_text('{"status": "running-first"}', encoding="utf-8")
        held = [unity_gate.PathLock(self.project, self.lock_dir), unity_gate.PathLock(self.report_dir, self.lock_dir)]
        for target in held:
            with self.subTest(locked=str(target.target)):
                self.assertTrue(target.try_lock())
                try:
                    with mock.patch.object(unity_gate.shutil, "which", return_value=None), \
                            mock.patch.object(unity_gate, "default_lock_dir", return_value=self.lock_dir), \
                            redirect_stdout(io.StringIO()):
                        code = unity_gate.main(["--repo", str(self.repo), "--report-dir", str(self.report_dir),
                                                "--lock-timeout", "0", "--no-slot"])
                finally:
                    target.release()
                self.assertEqual(code, 3)
                self.assertEqual(self.gate_json(), {"status": "running-first"})
        # Without a competing run the missing CLI is reported as blocked in gate.json, as before.
        with mock.patch.object(unity_gate.shutil, "which", return_value=None), \
                mock.patch.object(unity_gate, "default_lock_dir", return_value=self.lock_dir), \
                redirect_stdout(io.StringIO()):
            code = unity_gate.main(["--repo", str(self.repo), "--report-dir", str(self.report_dir), "--no-slot"])
        self.assertEqual(code, 3)
        report = self.gate_json()
        self.assertEqual((report["status"], report["report_written"]), ("blocked", True))
        self.assertIn("not found on PATH", report["blocked"])


class EditorLogTest(GateCase):
    """Test steps keep only the log Unity wrote for this run (review of PR #770), never the shared Editor.log."""

    def retry_tests(self, mode, code, *, missing=None):
        fake = FakeUnity(self.project)
        fake.test_attempts = [
            (code, NUNIT_PASSED.replace("Pig.Ok", "Pig.Stale"), '<testsuite name="Stale"/>', fake.test_log),
            (0, None if missing == "nunit" else NUNIT_PASSED, None if missing else '<testsuite name="Fresh"/>',
             None if missing == "log" else fake.test_log),
        ]
        record = self.gate(steps=(mode.lower(),), cli=fake).run()
        step = record["steps"][0]
        self.assertEqual([c["argv"][1] for c in step["commands"]], ["test", "status", "test"])
        self.assertIn("--until-ready", step["commands"][1]["argv"])
        self.assertEqual([c["exit_code"] for c in step["commands"][::2]], [code, 0])
        for log in self.report_dir.glob("*Editor.log"):
            text = log.read_text(encoding="utf-8")
            self.assertNotIn("SECRET-TOKEN-123", text)
            self.assertNotIn("SESSION-456", text)
        return record, step

    def test_retry_requires_fresh_nunit_and_log(self):
        for mode, code in (("EditMode", 17), ("PlayMode", 12)):
            for missing in ("nunit", "log"):
                with self.subTest(mode=mode, missing=missing):
                    record, step = self.retry_tests(mode, code, missing=missing)
                    self.assertEqual((record["status"], record["exit_code"]), ("fail", 1))
                    self.assertIn("no NUnit" if missing == "nunit" else "Editor log not confirmed",
                                  step["messages"][0])

    def test_retry_publishes_only_fresh_reports(self):
        for mode, code in (("EditMode", 12), ("PlayMode", 17)):
            stem = mode.lower()
            for missing in (None, "junit"):
                with self.subTest(mode=mode, missing=missing):
                    record, step = self.retry_tests(mode, code, missing=missing)
                    self.assertEqual((record["status"], record["exit_code"]), ("pass", 0))
                    self.assertEqual(step["reports"], [f"{stem}.xml"] + ([] if missing else [f"{stem}.junit.xml"]))
                    self.assertIn("Pig.Ok.A", (self.report_dir / f"{stem}.xml").read_text(encoding="utf-8"))
                    junit = self.report_dir / f"{stem}.junit.xml"
                    if missing:
                        self.assertFalse(junit.exists())
                    else:
                        self.assertIn("Fresh", junit.read_text(encoding="utf-8"))

    def test_retry_xml_cleanup_failure_redacts_log_and_finishes_report(self):
        unlink = Path.unlink
        for mode, code, suffix in (("editmode", 17, ".xml"), ("playmode", 12, ".junit.xml")):
            with self.subTest(mode=mode, suffix=suffix):
                fake = FakeUnity(self.project)
                fake.test_attempts = [(code, NUNIT_PASSED, "<testsuite/>", fake.test_log)]
                target = self.report_dir / (mode + suffix)

                def deny_cleanup(path, *args, **kwargs):
                    if path == target and path.exists():
                        raise PermissionError(f"cannot remove {path.name}")
                    return unlink(path, *args, **kwargs)

                with mock.patch.object(Path, "unlink", deny_cleanup):
                    record = self.gate(steps=(mode,), cli=fake).run()
                report = self.gate_json()
                self.assertEqual(report, record)
                self.assertEqual((report["status"], report["exit_code"]), ("fail", 1))
                step = report["steps"][0]
                self.assertEqual(step["status"], "fail")
                self.assertIn(target.name, step["messages"][0])
                self.assertNotIn("reports", step)
                self.assertNotIn("tests", step)
                self.assertEqual([c["argv"][1] for c in step["commands"]], ["test", "status"])
                self.assertEqual(fake.subcommands().count("test"), 1)
                log = (self.report_dir / f"{mode}-Editor.log").read_text(encoding="utf-8")
                self.assertNotIn("SECRET-TOKEN-123", log)
                self.assertNotIn("SESSION-456", log)
                self.assertIn(unity_gate.REDACTED, log)

    def test_initial_cleanup_failure_does_not_claim_a_previous_log(self):
        self.report_dir.mkdir(parents=True)
        (self.report_dir / "editmode.xml").mkdir()
        log = self.report_dir / "editmode-Editor.log"
        log.write_text("previous run", encoding="utf-8")
        self.gate(steps=("editmode",)).run()
        report = self.gate_json()
        self.assertEqual((report["status"], report["exit_code"]), ("fail", 1))
        self.assertEqual(report["steps"][0]["commands"], [])
        self.assertNotIn("editor_log", report["steps"][0])
        self.assertEqual(log.read_text(encoding="utf-8"), "previous run")

    def test_retry_stops_at_dialog_or_limit_and_redacts_last_log(self):
        for codes, status in (([17, 18], "needs-human"), ([12] * (unity_gate.RETRY_MAX + 1), "fail")):
            with self.subTest(codes=codes):
                fake = FakeUnity(self.project)
                fake.test_attempts = [(code, NUNIT_PASSED, None, fake.test_log) for code in codes]
                record = self.gate(steps=("editmode",), cli=fake).run()
                self.assertEqual(record["status"], status)
                self.assertEqual(fake.subcommands().count("test"), len(codes))
                log = (self.report_dir / "editmode-Editor.log").read_text(encoding="utf-8")
                self.assertNotIn("SECRET-TOKEN-123", log)
                self.assertNotIn("SESSION-456", log)

    def test_tests_get_their_own_log_file(self):
        record = self.gate(steps=("editmode",)).run()
        self.assertEqual(record["status"], "pass")
        call = next(c for c in self.unity.calls if c[1] == "test")
        self.assertEqual(call[-3:], ["--", "-logFile", str(self.report_dir / "editmode-Editor.log")])
        self.assertEqual(record["steps"][0]["editor_log"], {"path": "editmode-Editor.log", "project_verified": True})

    def test_shared_editor_log_of_a_neighbour_is_never_read(self):
        shared = self.repo / "shared-Editor.log"
        shared.write_text(f"-projectPath\n{self.project}\nneighbour data\n", encoding="utf-8")
        self.unity.test_log = None  # Unity wrote no log for this run
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("no shared log reads")):
            record = self.gate(steps=("editmode",)).run()
        step = record["steps"][0]
        self.assertEqual((record["status"], step["status"]), ("fail", "fail"))
        self.assertEqual(step["editor_log"]["path"], None)
        self.assertFalse(step["editor_log"]["project_verified"])
        self.assertIn("Editor log not confirmed", step["messages"][0])
        self.assertNotIn("editmode-Editor.log", {p.name for p in self.report_dir.iterdir()})
        self.assertNotIn("neighbour data", (self.report_dir / "gate.json").read_text(encoding="utf-8"))

    def test_log_of_another_project_is_not_confirmed(self):
        self.unity.test_log = "COMMAND LINE ARGUMENTS:\n-projectPath\n/Users/someone/other-worktree/game\n"
        record = self.gate(steps=("editmode",)).run()
        step = record["steps"][0]
        self.assertEqual(step["status"], "fail")
        self.assertFalse(step["editor_log"]["project_verified"])
        self.assertIn("does not name", step["messages"][0])

    def test_hub_token_is_redacted_in_report_logs(self):
        self.gate(steps=("editmode",)).run()
        text = (self.report_dir / "editmode-Editor.log").read_text(encoding="utf-8")
        self.assertNotIn("SECRET-TOKEN-123", text)
        self.assertNotIn("SESSION-456", text)
        self.assertIn("-accessToken\n" + unity_gate.REDACTED, text)


class CheckIntegrationTest(unittest.TestCase):
    def test_workflows_do_not_request_self_hosted_runners(self):
        workflows = ROOT / ".github" / "workflows"
        for workflow in workflows.iterdir():
            if workflow.suffix.lower() in {".yml", ".yaml"}:
                with self.subTest(workflow=workflow.name):
                    source = workflow.read_text(encoding="utf-8").lower()
                    self.assertNotIn("self-hosted", source)
                    self.assertNotIn("unity_gate_runner", source)

    def test_registered_but_blocked_in_ci_or_without_local_opt_in(self):
        self.assertIn("unity-gate", check_runner.CHECKS)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for ci, env in ((True, {"PIG_UNITY_GATE": "1"}), (False, {"PIG_UNITY_GATE": ""})):
                with self.subTest(ci=ci), mock.patch.dict(os.environ, env):
                    findings = unity_gate.run(repo, ci)
                    self.assertEqual([f["severity"] for f in findings], ["blocked"])
                    self.assertIn("python3 tools/checks/unity_gate.py", findings[0]["message"])
            with mock.patch.dict(os.environ, {"PIG_UNITY_GATE": ""}):
                result = check_runner.run_check("unity-gate", repo, False, repo)
            self.assertEqual((result["status"], result["ok"]), ("blocked", True))

    def test_blocked_never_hides_an_error(self):
        findings = [{"severity": "blocked", "message": "x"}, {"severity": "error", "message": "y"}]
        module = mock.Mock(run=mock.Mock(return_value=findings))
        with mock.patch.object(check_runner.importlib, "import_module", return_value=module):
            result = check_runner.run_check("unity-gate", Path("."), False, Path("."))
        self.assertEqual((result["status"], result["ok"]), ("fail", False))

    def test_enabled_gate_maps_needs_human_to_error(self):
        record = {"status": "needs-human", "report_dir": "r", "steps": [],
                  "needs_human": {"step": "recompile", "reason": "modal dialog in the editor"}}
        findings = unity_gate.findings_from(record)
        self.assertEqual([f["severity"] for f in findings], ["error"])
        self.assertIn("needs-human", findings[0]["message"])

    def test_script_usage_errors_exit_2(self):
        proc = subprocess.run([sys.executable, "-B", str(TOOLS / "checks" / "unity_gate.py"), "--steps", "deploy"],
                              capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 2, proc.stderr)


if __name__ == "__main__":
    unittest.main()
