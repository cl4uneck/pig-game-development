"""Process-level tests of the Unity slot CLI, with no installed Unity required."""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/unity_slot.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "tools"))

import unity_slot  # noqa: E402


class UnitySlotLauncherTests(unittest.TestCase):
    def test_editor_discovery_allows_windows_cold_start(self):
        result = subprocess.CompletedProcess([], 0, '{"data": {"instances": []}}', '')
        with patch.object(unity_slot.subprocess, "run", return_value=result) as run:
            self.assertEqual(unity_slot.read_editors(["fake-status"], status=True), [])
        self.assertGreaterEqual(run.call_args.kwargs["timeout"], 30)

    def test_uses_versioned_python_when_python3_is_too_old(self):
        shell = shutil.which("sh")
        if shell is None and os.name == "nt":
            git = shutil.which("git")
            if git:
                git_shell = Path(git).resolve().parents[1] / "bin/sh.exe"
                if git_shell.is_file():
                    shell = str(git_shell)
        if shell is None:
            self.skipTest("requires a POSIX shell")

        for version in ("python3.12", "python3.13", "python3.14"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temp:
                bin_dir = Path(temp)
                scripts = {
                    "dirname": """printf '%s\\n' "${2%/*}"\n""",
                    "python3": "exit 1\n",
                    version: """if [ "$1" = -c ]; then exit 0; fi
printf '%s\\n' "${0##*/}" "$@"
""",
                }
                for name, script in scripts.items():
                    executable = bin_dir / name
                    executable.write_bytes(("#!/bin/sh\n" + script).encode("ascii"))
                    executable.chmod(0o755)
                result = subprocess.run(
                    [shell, "-c", 'PATH=.; export PATH; exec /bin/sh "$@"', "test-unity-slot",
                     TOOL.with_name("unity-slot").as_posix(), "--json", "status"],
                    cwd=bin_dir, capture_output=True, text=True, timeout=10,
                    encoding="utf-8", errors="replace",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                interpreter, module, *args = result.stdout.splitlines()
                self.assertEqual(interpreter, version)
                self.assertTrue(module.endswith("/tools/unity_slot.py"), module)
                self.assertEqual(args, ["--json", "status"])


class UnitySlotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.report = self.root / "editors.json"
        self.editors()
        # Passing paths in argv also exercises spaces without OS-specific quoting.
        probe = self.root / "fake unity status.py"
        probe.write_text(
            "import pathlib, sys\n"
            "payload = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "print(payload)\n"
            "sys.exit(int(sys.argv[2]))\n",
            encoding="utf-8",
        )
        self.probe = [sys.executable, "-B", str(probe), str(self.report), "0"]

    def editors(self, *rows):
        pool = unity_slot.SlotPool(self.state, 2, None)
        with pool.transaction():
            self.report.write_text(json.dumps({"success": True, "data": {"instances": rows}}),
                                   encoding="utf-8")

    def cli(self, *args):
        return [sys.executable, "-B", str(TOOL), "--state-dir", str(self.state),
                "--slots", "2", "--json", "--unity-status-cmd", json.dumps(self.probe), *args]

    def call(self, *args, code=0, stream="stdout"):
        result = subprocess.run(self.cli(*args), capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        events = [json.loads(line) for line in getattr(result, stream).splitlines()]
        return events[0] if len(events) == 1 else events

    def acquire(self, *options, pid=None, code=0):
        return self.call("acquire", "--pid", str(pid or os.getpid()), "--timeout", "0", *options, code=code)

    def wait_for_slot(self, *options):
        process = subprocess.Popen(self.cli("acquire", "--pid", str(os.getpid()), "--timeout", "15",
                                           *options), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="replace")
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def queued(self, *processes):
        expected = [process.pid for process in processes]
        deadline = time.monotonic() + 10
        while True:
            # The public status command takes the same mutex as the writers.
            status = self.call("status")
            actual = [request["requester_pid"] for request in status["queue"]]
            if actual == expected:
                return
            if time.monotonic() >= deadline or any(p.poll() is not None for p in processes):
                self.fail(f"expected queue {expected}, got {actual}")
            time.sleep(0.025)

    def granted(self, process):
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, (stdout, stderr))
        grant = json.loads(stdout)
        self.assertEqual(grant["event"], "acquired")
        return grant["token"]

    def release(self, token):
        self.assertTrue(self.call("release", token)["released"])

    def test_third_acquire_waits_until_one_of_two_slots_is_released(self):
        first = self.acquire()["token"]
        second = self.acquire()["token"]
        third = self.wait_for_slot()
        self.queued(third)
        self.release(second)
        self.granted(third)
        self.assertIn(first, {lease["token"] for lease in self.call("status")["active"]})

    def test_fifo_preserves_arrival_order(self):
        self.acquire()
        second = self.acquire()["token"]
        first_waiter = self.wait_for_slot()
        self.queued(first_waiter)
        later_waiter = self.wait_for_slot()
        self.queued(first_waiter, later_waiter)
        self.release(second)
        next_token = self.granted(first_waiter)
        self.queued(later_waiter)
        self.release(next_token)
        self.granted(later_waiter)

    def assert_project_blocked(self, project):
        alias = str(project / ".." / project.name)
        blocked = self.acquire("--project-path", alias, code=1)
        self.assertEqual((blocked["event"], blocked["occupied"]), ("timeout", 1))
        marker = self.root / "started"
        command = ("run", "--project-path", alias, "--timeout", "0", "--", sys.executable,
                   "-B", "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).touch()", str(marker))
        self.assertEqual(self.call(*command, code=1, stream="stderr")["event"], "timeout")
        self.assertFalse(marker.exists())
        other = self.acquire("--project-path", str(self.root / "other"))
        self.assertEqual(other["event"], "acquired")
        self.release(other["token"])

    def test_reserved_project_blocks_acquire_and_run_until_release(self):
        project = self.root / "game"
        project.mkdir()
        token = self.acquire("--project-path", str(project))["token"]
        self.assert_project_blocked(project)
        self.release(token)
        self.assertEqual(self.acquire("--project-path", str(project))["event"], "acquired")

    def test_external_project_blocks_acquire_and_run_until_editor_exits(self):
        project = self.root / "game"
        project.mkdir()
        self.editors({"pid": 9121, "projectPath": str(project)})
        self.assert_project_blocked(project)
        self.editors()
        events = self.call("run", "--project-path", str(project), "--timeout", "0", "--",
                           sys.executable, "-B", "-c", "pass", stream="stderr")
        self.assertEqual([event["event"] for event in events], ["acquired", "released"])

    def test_pid_matched_editor_blocks_its_project_but_counts_only_once(self):
        project = str(self.root / "game")
        self.acquire()
        self.editors({"pid": os.getpid(), "project": project})
        blocked = self.acquire("--project-path", project, code=1)
        self.assertEqual(blocked["event"], "timeout")
        self.assertEqual(blocked["external_editors"], [])
        self.assertEqual(blocked["occupied"], 1)
        self.assertEqual(self.acquire()["event"], "acquired")

    def test_waiter_for_busy_project_keeps_fifo_priority(self):
        project = str(self.root / "game")
        first = self.acquire("--project-path", project)["token"]
        waiting = self.wait_for_slot("--project-path", project)
        self.queued(waiting)
        later = self.acquire("--project-path", str(self.root / "other"), code=1)
        self.assertEqual(later["event"], "timeout")
        self.release(first)
        self.granted(waiting)

    def test_exclusive_drains_the_pool_and_blocks_later_ordinary_request(self):
        first = self.acquire()["token"]
        second = self.acquire()["token"]
        exclusive = self.wait_for_slot("--exclusive")
        self.queued(exclusive)
        ordinary = self.wait_for_slot()
        self.queued(exclusive, ordinary)
        self.release(first)
        self.queued(exclusive, ordinary)
        status = self.call("status")
        self.assertEqual(status["occupied"], 1)
        self.assertEqual(status["available"], 0)
        self.release(second)
        exclusive_token = self.granted(exclusive)
        self.queued(ordinary)
        self.assertTrue(self.call("status")["exclusive"])
        self.release(exclusive_token)
        self.granted(ordinary)

    def test_bypass_editor_counts_alongside_pending_reservations(self):
        project = self.root / "reserved project"
        other_project = self.root / "second reserved project"
        first = self.acquire("--project-path", str(project))["token"]
        second = self.acquire("--project-path", str(other_project))["token"]
        managed = {"pid": 9120, "projectPath": str(project)}
        bypass = {"pid": 9121, "projectPath": str(self.root / "outside project")}
        other_managed = {"pid": 9122, "projectPath": str(other_project)}
        self.editors(managed, other_managed, bypass)
        status = self.call("status")
        self.assertEqual(status["running_editors"], 3)
        self.assertEqual(status["occupied"], 3)
        self.assertEqual([editor["pid"] for editor in status["external_editors"]], [9121])
        # A reservation with no visible Editor still counts against capacity.
        self.editors(managed, bypass)
        self.assertEqual(self.call("status")["occupied"], 3)
        self.release(second)
        red = self.call("acquire", "--pid", str(os.getpid()), "--timeout", "0", code=1)
        self.assertEqual(red["event"], "timeout")
        self.assertEqual(red["occupied"], 2)
        self.assertEqual(self.call("status")["queue"], [])
        waiting = self.wait_for_slot()
        self.queued(waiting)
        self.editors(managed)
        self.granted(waiting)
        self.release(first)

    def test_exclusive_waits_for_an_external_editor_with_no_reservations(self):
        self.editors({"pid": 9122, "projectPath": str(self.root / "outside project")})
        waiting = self.wait_for_slot("--exclusive")
        self.queued(waiting)
        self.editors()
        self.granted(waiting)
        self.assertTrue(self.call("status")["exclusive"])

    def test_recovers_dead_lease_owner_and_dead_queue_head(self):
        owner = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.stop, owner)
        dead_token = self.acquire(pid=owner.pid)["token"]
        live_token = self.acquire()["token"]
        head = self.wait_for_slot()
        self.queued(head)
        next_request = self.wait_for_slot()
        self.queued(head, next_request)
        self.stop(head)
        self.stop(owner)
        next_token = self.granted(next_request)
        status = self.call("status")
        self.assertEqual({lease["token"] for lease in status["active"]}, {live_token, next_token})
        self.assertNotIn(dead_token, {lease["token"] for lease in status["active"]})
        self.assertEqual(status["queue"], [])

    def test_crashed_mutex_owner_does_not_block_the_pool(self):
        owner = subprocess.Popen(
            [sys.executable, "-B", "-c",
             "import sys; from pathlib import Path; "
             "sys.path.insert(0, sys.argv[1]); from unity_slot import SlotPool; "
             "pool = SlotPool(Path(sys.argv[2]), 2, None); "
             "with_lock = pool.transaction(); with_lock.__enter__(); "
             "print('locked', flush=True); sys.stdin.read()",
             str(TOOL.parent), str(self.state)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace",
        )
        self.addCleanup(self.stop, owner)
        # The child blocks on stdin after taking the OS lock. A separate read
        # deadline ensures a setup failure cannot hang the suite.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(1) as executor:
            ready = executor.submit(owner.stdout.readline)
            try:
                self.assertEqual(ready.result(timeout=5).strip(), "locked")
            finally:
                owner.kill()
        self.stop(owner)
        self.assertEqual(self.acquire()["event"], "acquired")

    def test_run_preserves_exit_code_and_releases_on_failure(self):
        result = subprocess.run(self.cli("run", "--", sys.executable, "-B", "-c",
                                         "print('child output'); raise SystemExit(23)"),
                                capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(result.stdout.strip(), "child output")
        acquired, released = map(json.loads, result.stderr.splitlines())
        self.assertEqual(acquired["event"], "acquired")
        self.assertEqual(released["event"], "released")
        self.assertEqual(acquired["token"], released["token"])
        self.assertEqual(self.call("status")["active"], [])
        self.assertEqual(self.acquire()["event"], "acquired")

    def test_run_releases_when_child_cannot_start(self):
        events = self.call("run", "--exclusive", "--", str(self.root / "missing"), code=2, stream="stderr")
        self.assertEqual([event["event"] for event in events], ["acquired", "released", "error"])
        self.assertTrue(events[1]["released"])
        self.assertTrue(events[2]["error"])
        self.assertEqual(list(self.state.glob("run-*.lock")), [])
        self.assertEqual(self.call("status")["active"], [])
        self.assertEqual(self.acquire("--exclusive")["event"], "acquired")

    def test_exclusive_run_blocks_until_child_exits_after_wrapper_is_killed(self):
        ready = self.root / "child-ready"
        stop = self.root / "child-stop"
        child_code = (
            "import sys, time; from pathlib import Path\n"
            "import os; os.closerange(3, 256)\n"
            "Path(sys.argv[1]).touch()\n"
            "deadline = time.monotonic() + 20\n"
            "while not Path(sys.argv[2]).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.025)\n"
        )
        wrapper = subprocess.Popen(
            self.cli("run", "--exclusive", "--", sys.executable, "-B", "-c", child_code, str(ready), str(stop)),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop, wrapper)
        try:
            deadline = time.monotonic() + 8
            while not ready.exists():
                if wrapper.poll() is not None or time.monotonic() >= deadline:
                    self.fail("the guarded command did not start")
                time.sleep(0.025)
            self.stop(wrapper)
            blocked = self.call("acquire", "--exclusive", "--pid", str(os.getpid()), "--timeout", "0", code=1)
            self.assertEqual(blocked["event"], "timeout")
            lease, = self.call("status")["active"]
            self.assertNotEqual(lease["pid"], wrapper.pid)
            self.assertTrue(unity_slot.pid_alive(lease["pid"]))
            waiting = self.wait_for_slot("--exclusive")
            self.queued(waiting)
        finally:
            stop.touch()
        self.granted(waiting)
        self.assertEqual(list(self.state.glob("run-*.lock")), [])

    @unittest.skipUnless(os.name == "posix", "requires POSIX permissions")
    def test_state_modes_survive_restrictive_umask_and_replacement(self):
        # On macOS, /tmp has group wheel (gid 0); a non-member's mkdir inherits gid 0
        # and chmod(0o2770) silently strips setgid unless the parent uses the user's group.
        isolated = self.root / "user-group"
        isolated.mkdir()
        os.chown(isolated, -1, os.getgid())
        self.state = isolated / "new-state"
        previous = os.umask(0o077)
        try:
            token = self.acquire()["token"]
            self.release(token)
            self.assertEqual(os.umask(0o077), 0o077)
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o2770)
        for name in ("state.lock", "state.json"):
            self.assertEqual(stat.S_IMODE((self.state / name).stat().st_mode), 0o660)

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0,
                         "requires Linux root to launch both test identities")
    def test_two_users_can_acquire_and_release_in_the_same_group(self):
        shared_group = 65532
        first_uid, second_uid = 65533, 65534
        self.root.chmod(0o755)
        self.report.chmod(0o644)
        Path(self.probe[2]).chmod(0o644)
        shared = self.root / "shared"
        shared.mkdir()
        os.chown(shared, -1, shared_group)
        shared.chmod(0o2770)
        self.state = shared / "slots"

        def as_user(uid, *args):
            result = subprocess.run(
                self.cli(*args), user=uid, group=uid, extra_groups=[shared_group], umask=0o077,
                capture_output=True, text=True, timeout=15,
                encoding="utf-8", errors="replace",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        for owner, releaser in ((first_uid, second_uid), (second_uid, first_uid)):
            token = as_user(owner, "acquire", "--pid", str(os.getpid()), "--timeout", "0")["token"]
            self.assertTrue(as_user(releaser, "release", token)["released"])
            state = (self.state / "state.json").stat()
            self.assertEqual((state.st_uid, state.st_gid, stat.S_IMODE(state.st_mode)),
                             (releaser, shared_group, 0o660))
        self.assertEqual((self.state / "state.lock").stat().st_gid, shared_group)

    def test_status_counts_unready_editors_and_accepts_no_instances(self):
        self.probe[-1] = "12"
        self.report.write_text(json.dumps({
            "success": False, "errors": [{"code": "STATUS_ALL_UNREACHABLE"}],
            "data": {"instances": [{"pid": 9123, "state": "unreachable"}]},
        }), encoding="utf-8")
        self.assertEqual(self.call("status")["running_editors"], 1)
        self.report.write_text(json.dumps({
            "success": False, "errors": [{"code": "STATUS_NO_INSTANCES"}],
        }), encoding="utf-8")
        self.assertEqual(self.call("status")["running_editors"], 0)

    def test_discovery_failure_does_not_grant_or_leave_a_waiter(self):
        self.report.write_text("{}", encoding="utf-8")
        event = self.call("acquire", "--timeout", "0", "--pid", str(os.getpid()),
                          code=2, stream="stderr")
        self.assertEqual(event["event"], "error")
        self.editors()
        status = self.call("status")
        self.assertEqual((status["active"], status["queue"]), ([], []))

    def test_running_discovery_merges_process_scan_and_status_by_pid(self):
        connected = {"pid": 9124, "projectPath": str(self.root / "connected")}
        batch = {"pid": 9125, "projectPath": str(self.root / "batch")}
        with patch.object(unity_slot, "read_editors", side_effect=[[connected], [connected, batch]]) as read:
            editors = unity_slot.running_editors(None)
        self.assertEqual({editor["pid"] for editor in editors}, {9124, 9125})
        self.assertEqual(len(editors), 2)
        self.assertEqual(read.call_args_list[0].args[0], ["unity", "status", "--format", "json"])
        self.assertEqual(read.call_args_list[1].args[0], ["unity", "editors", "running", "--format", "json"])

    def test_capacity_uses_override_then_inventory_ram_then_default(self):
        inventory = self.root / "docs/team/machines.yaml"
        inventory.parent.mkdir(parents=True)
        inventory.write_text('machines:\n- label: "custom"\n  ram_gb: 32\n  unity_editor_slots: 1\n'
                             '- label: "ram"\n  ram_gb: 24\n- label: "small"\n  ram_gb: 6\n',
                             encoding="utf-8")
        self.assertEqual(unity_slot.capacity(self.root, "custom"), 1)
        self.assertEqual(unity_slot.capacity(self.root, "ram"), 2)
        self.assertEqual(unity_slot.capacity(self.root, "small"), 1)
        self.assertEqual(unity_slot.capacity(self.root, "unknown"), 2)
        with patch.object(unity_slot, "capacity", side_effect=AssertionError("must use --slots")):
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(unity_slot.main(["--slots", "3", "--state-dir", str(self.state),
                                                 "--unity-status-cmd", json.dumps(self.probe),
                                                 "status"]), 0)
        self.assertEqual(json.loads(output.getvalue())["slots"], 3)


if __name__ == "__main__":
    unittest.main()
