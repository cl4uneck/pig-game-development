#!/usr/bin/env python3
"""FIFO reservations for Unity Editors across worktrees.

For acquire, hold the returned token until release. By default the lease lives
as long as the calling process (the parent of this script). Pass --pid $PID
when invoking through the Windows py launcher, or use run for a foreground job.
Use --project-path to wait until no reservation or Editor holds that project.
All slot events are JSON. For run, events go to stderr and the child keeps stdout.

For separate service accounts on POSIX, provision the state directory with
their common group and mode 2770 under a traversable parent. When migrating
an existing pool, stop its users and give state.lock the same group and mode
0660. On Windows, grant both accounts Modify access to the state directory
and its contents via inherited ACLs.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import ctypes
import errno
import json
import math
import os
import signal
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents/skills/continue-work/scripts"))
from checks.common import machine_label  # noqa: E402
from unity_slots import parse_machines, total_slots  # noqa: E402

POLL_INTERVAL = 0.25
# Windows CLI cold starts can take more than 20 seconds.
STATUS_TIMEOUT = 45
SHARED_DIRECTORY_MODE = 0o2770
SHARED_FILE_MODE = 0o660
STATUS_STATES = {
    "STATUS_NO_INSTANCES", "STATUS_PIPELINE_LOAD_PENDING", "STATUS_NOT_READY",
    "STATUS_BLOCKED_BY_DIALOG", "STATUS_SAFE_MODE", "STATUS_ALL_UNREACHABLE",
}


def default_state_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
    else:
        base = Path("/var/tmp")
    return base / "pig-game" / "unity-slot"


def capacity(root: Path, label: str) -> int:
    inventory = root / "docs/team/machines.yaml"
    if inventory.is_file():
        for machine in parse_machines(inventory.read_text(encoding="utf-8")):
            if machine.get("label") == label:
                limits = {field: machine[field] for field in ("unity_editor_slots", "ram_gb")
                          if type(machine.get(field)) is int}
                if limits:
                    return total_slots(limits, {})[0]
                break
    return 2


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) terminates a process on Windows. Open a wait-only handle.
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        api.OpenProcess.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.CloseHandle.argtypes = (wintypes.HANDLE,)
        api.CloseHandle.restype = wintypes.BOOL
        handle = api.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            # Invalid PID means there is no owner. Treat inaccessible owners as live.
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER
        try:
            return api.WaitForSingleObject(handle, 0) != 0  # WAIT_OBJECT_0 means exited
        finally:
            api.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_file(file) -> None:
    # The OS drops either lock if the process dies. Keep this inode stable.
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            time.sleep(0.025)


@contextmanager
def shared_creation():
    if os.name == "nt":
        yield
        return
    # The CLI creates shared files before starting any child processes.
    previous = os.umask(0o007)
    try:
        yield
    finally:
        os.umask(previous)


@contextmanager
def hold_run_lock(path: Path):
    flags = os.O_RDONLY | os.O_CREAT | os.O_EXCL
    if os.name == "nt":
        # The file disappears when the monitor's handle closes.
        flags |= os.O_TEMPORARY
    with shared_creation():
        fd = os.open(path, flags, SHARED_FILE_MODE)
    try:
        if os.name != "nt":
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def run_lock_alive(path: Path) -> bool:
    if os.name == "nt":
        return path.exists()
    import fcntl

    try:
        with path.open("rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    return True
                raise
    except FileNotFoundError:
        return False
    path.unlink(missing_ok=True)
    return False


def canonical_path(path: str) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def read_editors(command: list[str], *, status: bool) -> list[dict]:
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                            encoding="utf-8-sig", timeout=STATUS_TIMEOUT)
    try:
        payload = json.loads(result.stdout)
    except ValueError as exc:
        raise ValueError(f"Unity editor discovery returned invalid JSON (exit {result.returncode})") from exc
    if not isinstance(payload, dict):
        raise ValueError("expected an object from Unity editor discovery")
    errors = payload.get("errors") or []
    code = errors[0].get("code") if isinstance(errors, list) and errors and isinstance(errors[0], dict) else None
    if result.returncode or payload.get("success") is False:
        if not status or code not in STATUS_STATES:
            raise ValueError(f"Unity editor discovery failed (exit {result.returncode}, {code})")
    data = payload.get("data")
    rows = data.get("instances") if isinstance(data, dict) else None
    if rows is None and status and code == "STATUS_NO_INSTANCES":
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("missing data.instances array in Unity editor discovery")
    return rows


def running_editors(status_override: list[str] | None) -> list[dict]:
    rows = read_editors(status_override or ["unity", "status", "--format", "json"], status=True)
    if status_override is None:
        # status can omit Editors without a Pipeline connection, including batch jobs.
        rows += read_editors(["unity", "editors", "running", "--format", "json"], status=False)
    pids = {}
    without_pid = []
    for row in rows:
        pid = row.get("pid")
        path = row.get("projectPath") or row.get("project")
        project = canonical_path(path) if isinstance(path, str) and path else None
        if type(pid) is int and pid > 0:
            pids[pid] = {"pid": pid, "project_path": project or pids.get(pid, {}).get("project_path")}
        else:
            without_pid.append({"pid": None, "project_path": project})
    known_projects = {row["project_path"] for row in pids.values()} - {None}
    return list(pids.values()) + [row for row in without_pid if row["project_path"] not in known_projects]


def occupancy(state: dict, editors: list[dict]) -> dict:
    # Match each reservation to at most one observed Editor. A pending launch
    # still consumes capacity, so max(len(active), len(editors)) is insufficient.
    unmatched = list(state["active"])
    unidentified = []
    for editor in editors:
        match = next((lease for lease in unmatched if lease["pid"] == editor["pid"]), None)
        if match is None:
            unidentified.append(editor)
        else:
            unmatched.remove(match)
    external = []
    for editor in unidentified:
        match = next((lease for lease in unmatched
                      if editor["project_path"] and lease["project_path"] == editor["project_path"]), None)
        if match is None:
            external.append(editor)
        else:
            unmatched.remove(match)
    return {
        "running_editors": len(editors),
        "external_editors": external,
        "occupied": len(state["active"]) + len(external),
    }


class SlotPool:
    def __init__(self, directory: Path, configured_slots: int, status_override: list[str] | None):
        self.directory = directory
        self.configured_slots = configured_slots
        self.status_override = status_override

    def run_lock_path(self, token: str) -> Path:
        return self.directory / f"run-{token}.lock"

    def lease_alive(self, lease: dict) -> bool:
        if lease.get("run_lock"):
            return run_lock_alive(self.run_lock_path(lease["token"]))
        return pid_alive(lease["pid"])

    @contextmanager
    def transaction(self):
        with shared_creation():
            self.directory.parent.mkdir(parents=True, exist_ok=True)
            try:
                self.directory.mkdir(mode=SHARED_DIRECTORY_MODE)
            except FileExistsError:
                if not self.directory.is_dir():
                    raise
            else:
                if os.name != "nt":
                    # A new directory need not inherit setgid from its parent.
                    self.directory.chmod(SHARED_DIRECTORY_MODE)
            mutex_fd = os.open(self.directory / "state.lock", os.O_RDWR | os.O_CREAT, SHARED_FILE_MODE)
        path = self.directory / "state.json"
        with os.fdopen(mutex_fd, "r+b") as mutex:
            lock_file(mutex)
            try:
                original = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                original = None
            state = json.loads(original) if original is not None else {
                "active": [], "queue": [], "slots": self.configured_slots,
            }
            state["active"] = [lease for lease in state["active"] if self.lease_alive(lease)]
            state["queue"] = [request for request in state["queue"]
                              if pid_alive(request["requester_pid"]) and pid_alive(request["pid"])]
            if not (state["active"] or state["queue"]):
                state["slots"] = self.configured_slots
            try:
                yield state
            finally:
                updated = json.dumps(state)
                if updated != original:
                    fd, name = tempfile.mkstemp(prefix="state-", suffix=".tmp", dir=self.directory)
                    temporary = Path(name)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as file:
                            if os.name != "nt":
                                os.fchmod(file.fileno(), SHARED_FILE_MODE)
                            file.write(updated)
                        temporary.replace(path)
                    finally:
                        temporary.unlink(missing_ok=True)

    def remove(self, token: str) -> bool:
        with self.transaction() as state:
            lease = next((lease for lease in state["active"] if lease["token"] == token), None)
            state["active"] = [lease for lease in state["active"] if lease["token"] != token]
            state["queue"] = [request for request in state["queue"] if request["token"] != token]
        if lease and lease.get("run_lock"):
            self.run_lock_path(token).unlink(missing_ok=True)
        return lease is not None

    def status(self) -> dict:
        with self.transaction() as state:
            observed = occupancy(state, running_editors(self.status_override))
            exclusive = any(lease["exclusive"] for lease in state["active"])
            available = 0 if exclusive or state["queue"] else max(0, state["slots"] - observed["occupied"])
            return {**state, **observed, "exclusive": exclusive, "available": available}

    def acquire(self, request: dict, timeout: float | None, explicit_slots: int | None,
                *, run_resources: ExitStack | None = None) -> dict:
        token = request["token"]
        granted = False
        deadline = None if timeout is None else time.monotonic() + timeout
        try:
            with self.transaction() as state:
                if explicit_slots is not None and explicit_slots != state["slots"]:
                    raise ValueError(f"the active pool is configured for {state['slots']} slots")
                if not pid_alive(request["pid"]):
                    raise ValueError(f"owner PID {request['pid']} is not alive")
                state["queue"].append(request)
            while True:
                lease = None
                with self.transaction() as state:
                    queue = state["queue"]
                    if not any(waiter["token"] == token for waiter in queue):
                        raise ValueError("slot request lost its owner")
                    active = state["active"]
                    blocked = any(lease["exclusive"] for lease in active)
                    at_head = queue[0]["token"] == token
                    observed = {}
                    if at_head and not blocked:
                        editors = running_editors(self.status_override)
                        observed = occupancy(state, editors)
                        occupied = observed["occupied"]
                        fits = occupied < state["slots"] and (not request["exclusive"] or occupied == 0)
                        # A PID-matched Editor can supply a path missing from its lease.
                        project = request["project_path"]
                        project_busy = project is not None and any(
                            row["project_path"] == project for row in active + editors
                        )
                        if fits and not project_busy:
                            lease = dict(queue.pop(0))
                            del lease["requester_pid"]
                            if run_resources is not None:
                                # Publish a live lock before the command can start.
                                run_resources.enter_context(hold_run_lock(self.run_lock_path(token)))
                                lease["run_lock"] = True
                            active.append(lease)
                    result = {"slots": state["slots"], **observed}
                if lease is not None:
                    granted = True
                    return {"event": "acquired", **lease, "slots": result["slots"]}
                if deadline is None:
                    time.sleep(POLL_INTERVAL)
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return {"event": "timeout", "exclusive": request["exclusive"], **result}
                    time.sleep(min(POLL_INTERVAL, remaining))
        finally:
            if not granted:
                self.remove(token)


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def seconds(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be a finite, nonnegative number")
    return number


def emit(event: dict, *, stderr: bool = False) -> None:
    print(json.dumps(event), file=sys.stderr if stderr else sys.stdout, flush=True)


def terminate(signum, _frame) -> None:
    raise SystemExit(128 + signum)


def keep_monitor_alive(_signum, _frame) -> None:
    # A terminal signal can reach the monitor and the job together. Keep waiting
    # for the job and let it handle the signal with its normal disposition.
    pass


def main(argv: list[str] | None = None, *, requester_pid: int | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="unity-slot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slots", type=positive, help="override the inventory limit for this pool")
    parser.add_argument("--label", help="machine inventory label (defaults to the local marker)")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir(),
                        help="shared local state directory (defaults to %(default)s on this OS)")
    parser.add_argument("--unity-status-cmd", default=os.environ.get("PIG_UNITY_STATUS_CMD"),
                        help="replace editor discovery with a command as a JSON array of arguments")
    parser.add_argument("--json", action="store_true", help="emit JSON (the default)")
    subcommands = parser.add_subparsers(dest="action", required=True)
    subcommands.add_parser("status", help="report capacity, occupancy and queue, pruning dead owners")
    release = subcommands.add_parser("release", help="release a reservation by its token")
    release.add_argument("token")
    for action in ("acquire", "run"):
        sub = subcommands.add_parser(action)
        sub.add_argument("--exclusive", action="store_true")
        sub.add_argument("--timeout", type=seconds, help="seconds to wait for a slot (0 takes one check)")
        sub.add_argument("--project-path", help="project whose Editor will use this reservation")
        if action == "acquire":
            sub.add_argument("--pid", type=positive, default=os.getppid(), help="PID of the lease owner")
        else:
            sub.add_argument("command", nargs=argparse.REMAINDER, help="foreground command after --")

    args = parser.parse_args(argv)
    try:
        override = json.loads(args.unity_status_cmd) if args.unity_status_cmd is not None else None
        if args.unity_status_cmd is not None and (
            not isinstance(override, list) or not override or not override[0]
            or not all(isinstance(arg, str) for arg in override)
        ):
            raise ValueError("--unity-status-cmd must be a nonempty JSON array of arguments")
        slots = args.slots if args.slots is not None else capacity(ROOT, args.label or machine_label())
        pool = SlotPool(args.state_dir, slots, override)
        if args.action == "status":
            emit({"event": "status", **pool.status()})
            return 0
        if args.action == "release":
            emit({"event": "released", "token": args.token, "released": pool.remove(args.token)})
            return 0

        running = args.action == "run"
        if running:
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            if not command:
                raise ValueError("run requires a foreground command after --")
            if requester_pid is None:
                # The monitor acquires the slot itself before it starts the job.
                # Killing this client cannot close the monitor's lock.
                return subprocess.Popen([
                    sys.executable, str(Path(__file__).resolve()), "--run-monitor", str(os.getpid()), *argv,
                ]).wait()
        request = {
            "token": uuid.uuid4().hex,
            "pid": os.getpid() if running else args.pid,
            "requester_pid": requester_pid if running else os.getpid(),
            "project_path": canonical_path(args.project_path) if args.project_path else None,
            "exclusive": args.exclusive,
        }
        with ExitStack() as run_resources:
            event = pool.acquire(
                request, args.timeout, args.slots, run_resources=run_resources if running else None,
            )
            if event["event"] == "timeout":
                emit(event, stderr=running)
                return 1
            keep = False
            try:
                emit(event, stderr=running)
                if running:
                    return subprocess.Popen(command).wait()
                keep = True
                return 0
            finally:
                if not keep:
                    removed = pool.remove(request["token"])
                    if running:
                        emit({"event": "released", "token": request["token"], "released": removed}, stderr=True)
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError) as exc:
        emit({"event": "error", "error": str(exc)}, stderr=True)
        return 2
    except KeyboardInterrupt:
        emit({"event": "interrupted"}, stderr=True)
        return 130


if __name__ == "__main__":
    if sys.argv[1:2] == ["--run-monitor"]:
        signal.signal(signal.SIGINT, keep_monitor_alive)
        signal.signal(signal.SIGTERM, keep_monitor_alive)
        if os.name != "nt":
            signal.signal(signal.SIGHUP, keep_monitor_alive)
        sys.exit(main(sys.argv[3:], requester_pid=int(sys.argv[2])))
    if os.name != "nt":
        signal.signal(signal.SIGTERM, terminate)
    sys.exit(main())
