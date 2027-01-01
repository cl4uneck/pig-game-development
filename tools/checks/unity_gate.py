#!/usr/bin/env python3
"""unity-gate: the Unity gate for one worktree, one editor at a time (A6b, roadmap 1.11f).

    python3 tools/checks/unity_gate.py [--project <abs path to game>] [--steps recompile,editmode,playmode,build]
    python3 tools/checks/unity_gate.py --pack-report <report directory> <new.tar.xz> [--max-archive-bytes N]

Steps, in order, each through the Unity CLI (AGENTS.md section 10; architecture/unity/toolchain.md):
  1. recompile  unity open --batchmode --until-ready (own -logFile) -> unity command script eval (request a clean
                script build: a warm Library makes recompile answer up_to_date) -> unity recompile --strict ->
                compiler warnings in that Editor.log -> unity close --if-saved, only for the editor this
                run launched (open answered launchedPid and unity status still shows that pid for the project)
  2. editmode   unity test --mode EditMode (NUnit + JUnit XML; own -logFile passed after `--`)
  3. playmode   unity test --mode PlayMode (NUnit + JUnit XML; own -logFile passed after `--`)
  4. build      unity build --target <host default: StandaloneWindows64> --output <report>/build/...

Before the preflight the gate takes an exclusive file lock on the canonical (realpath) project path and
on the report directory, and holds both until gate.json is written: two gate runs on one project never
overlap, and a run that cannot get the lock writes nothing into the report directory of the other
(a missing Unity CLI included: its "blocked" is written under the same locks).
Then it takes a slot with tools/unity_slot.py (lease on this process) and releases it at the end.
Every Editor log in the report is written by Unity for this run (-logFile); the gate never copies the
shared per-user Editor.log. Hub access tokens in those logs are redacted on every exit of a step.
`unity close` is retried only after the project is seen again in the hands of the editor this run launched.

Report: <repo>/Reports/runs/<HEAD sha>/unity/ (gate.json, NUnit/JUnit XML, Editor logs, build log).

Result (gate.json "status" and the exit code):
  pass         0  every selected step passed; a full run also requires a clean start and a stable HEAD
  fail         1  compilation (warnings count, CS0618 included), a test, the build or a CLI call failed
  usage        2  bad arguments
  blocked      3  the gate cannot run here: no Unity CLI, editor version not installed, the project is
                  already open in another editor, another gate run holds the project, no free Unity slot,
                  or the full run cannot be attributed to one clean starting revision.
                  Not "skipped": nothing was proved.
  needs-human  4  exit 18 (modal dialog), exit 3/4 (Unity login or licence), OPEN_BLOCKED_BY_DIALOG*.
                  The command is not repeated; call the machine owner (label needs-human).
Exit 12/17 (no editor answered, editor busy) and 7 for recompile: unity status --until-ready, then retry,
at most RETRY_MAX times.

For game/ or sim/ changes the PR author runs all steps locally and attaches the report for HEAD.
The tools/check wrapper reports "blocked" without PIG_UNITY_GATE=1 and always with --ci.
Stdlib only.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import errno
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

TOOLS = Path(__file__).resolve().parents[1]
try:
    from . import unity_proof_privacy as privacy
    from .common import finding, git
except ImportError:  # run as a script
    sys.path.insert(0, str(TOOLS))
    from checks import unity_proof_privacy as privacy
    from checks.common import finding, git  # type: ignore[no-redef]

STEPS = ("recompile", "editmode", "playmode", "build")
ENABLE_ENV = "PIG_UNITY_GATE"

EXIT = {"pass": 0, "fail": 1, "usage": 2, "blocked": 3, "needs-human": 4}
RETRY_MAX = 2
OPEN_TIMEOUT = 900       # cold import of a fresh worktree is ~40 s (docs/team/unity-cold-import.md)
RECOMPILE_TIMEOUT = 300
READY_TIMEOUT = 180
CLOSE_TIMEOUT = 120
TEST_TIMEOUT = 1800
BUILD_TIMEOUT = 3600
SLOT_TIMEOUT = 900
LOCK_POLL = 0.2
LOCK_BYTES = 1           # the locked byte of a PathLock file (msvcrt needs a region, flock does not)
HOLDER_OFFSET = LOCK_BYTES  # holder metadata starts after it: Windows blocks reads of a locked byte
CLI_MARGIN = 120         # outer timeout over the CLI's own --timeout (toolchain.md: wrap every call)
MESSAGE_LIMIT = 1500

BUILD_TARGETS = {"StandaloneWindows64": "Game.exe", "StandaloneOSX": "Game.app", "StandaloneLinux64": "Game.x86_64"}
UNITY_ENV = {
    "UNITY_NON_INTERACTIVE": "1",
    "UNITY_NO_UPDATE_CHECK": "1",
    "UNITY_CLI_DEPRECATIONS": "error",
    "UNITY_NO_CLI_INVOKED_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "UNITY_NO_CRASH_REPORT": "1",
}
NEEDS_HUMAN_CODES = {18: "modal dialog in the editor", 3: "Unity login required", 4: "Unity setup or licence required"}
RETRY_CODES = {12, 17}
FORCE_COMPILE = ("UnityEditor.Compilation.CompilationPipeline.RequestScriptCompilation("
                 "UnityEditor.Compilation.RequestScriptCompilationOptions.CleanBuildCache); return \"requested\";")
DIAGNOSTIC_RE = re.compile(r"^\S.*?\.cs\(\d+,\d+\): (?:warning|error) CS\d+:.*$", re.MULTILINE)
# The CLI hands the editor a Hub session on its command line, and Unity prints it into the log.
SECRET_ARG_RE = re.compile(r"(-(?:accessToken|hubSessionId))(\s+)(\S+)")
REDACTED = "<redacted by unity-gate>"


@dataclass
class CliResult:
    argv: list[str]
    code: int
    payload: dict | None = None
    output: str = ""
    duration_s: float = 0.0

    @property
    def error_code(self) -> str | None:
        errors = (self.payload or {}).get("errors") or []
        if errors and isinstance(errors[0], dict):
            return errors[0].get("code")
        return None

    @property
    def error_messages(self) -> list[str]:
        errors = (self.payload or {}).get("errors") or []
        return [str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors]

    def record(self) -> dict:
        item = {"argv": self.argv, "exit_code": self.code, "error_code": self.error_code,
                "duration_s": round(self.duration_s, 3)}
        if self.code != 0:
            messages = self.error_messages
            item["errors"] = [m[:MESSAGE_LIMIT] for m in messages[:20]] if messages else \
                [self.output.strip()[-MESSAGE_LIMIT:]]
        return item


Cli = Callable[[list[str], float], CliResult]


def parse_json_output(text: str, *, single_envelope: bool = False) -> dict | None:
    """The CLI prints one JSON envelope with --format json; tolerate a banner or log lines before it."""
    text = text.strip()
    if not text:
        return None
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    if single_envelope:
        if start < 0:
            return None
        try:
            value, end = json.JSONDecoder().raw_decode(text[start:])
        except ValueError:
            return None
        return value if isinstance(value, dict) and not text[start + end:].strip() else None
    while start != -1:
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(value, dict) and "success" in value:
                return value
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None


def quote_arg(value: str, *, windows: bool | None = None) -> str:
    """One argument of `unity open --args`, quoted for the parser that will read it.

    `--args` reaches the editor as its own command line, so it is split with the Windows C runtime
    rules on Windows and with POSIX shell rules elsewhere. `shlex.quote` is always POSIX: on Windows
    it wraps a path in single quotes (`-logFile 'C:\\...'`), the editor passes them on literally and
    no report log is written. POSIX shells also need quoting to preserve backslashes."""
    if windows is None:
        windows = os.name == "nt"
    return subprocess.list2cmdline([value]) if windows else shlex.quote(value)


def make_cli(unity: str) -> Cli:
    env = dict(os.environ, **UNITY_ENV)
    env.pop("UNITY_PROJECT_PATH", None)  # every call names --project-path itself (AGENTS.md 10.1)

    def run(args: list[str], timeout: float) -> CliResult:
        argv = [unity, *args]
        started = time.monotonic()
        try:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, timeout=timeout)
            stdout = proc.stdout.decode("utf-8", errors="strict")
            stderr = proc.stderr.decode("utf-8", errors="strict")
        except subprocess.TimeoutExpired as exc:
            def decode_stream(value: str | bytes | None) -> str:
                if value is None:
                    return ""
                if isinstance(value, bytes):
                    return value.decode("utf-8", errors="replace")
                return value

            out = decode_stream(exc.stdout) + decode_stream(exc.stderr)
            return CliResult(argv, 14, {"success": False, "errors": [
                {"code": "GATE_OUTER_TIMEOUT", "message": f"no answer in {timeout:.0f} s"}]}, out,
                time.monotonic() - started)
        except OSError as exc:
            return CliResult(argv, 127, {"success": False, "errors": [{"code": "GATE_EXEC", "message": str(exc)}]},
                             "", time.monotonic() - started)
        except UnicodeDecodeError:
            return CliResult(argv, proc.returncode or 1, {"success": False, "errors": [
                {"code": "GATE_ENCODING", "message": "Unity CLI output is not valid UTF-8"}]},
                "", time.monotonic() - started)
        return CliResult(argv, proc.returncode, parse_json_output(stdout, single_envelope=args[:1] == ["status"]),
                         stdout + stderr, time.monotonic() - started)

    return run


def classify(result: CliResult, *, retry_codes: frozenset[int] = frozenset(RETRY_CODES)) -> str:
    """ok | retry | needs-human | fail for one CLI answer (toolchain.md, table 'Коды возврата')."""
    if result.code in NEEDS_HUMAN_CODES:
        return "needs-human"
    if (result.error_code or "").startswith("OPEN_BLOCKED_BY_DIALOG"):
        return "needs-human"
    if result.code == 0:
        return "fail" if (result.payload or {}).get("success") is False else "ok"
    if result.code in retry_codes:
        return "retry"
    return "fail"


def status_instances(result: CliResult) -> list[dict] | None:
    """Validate status before using it to decide whether an editor can be closed."""
    payload = result.payload
    if result.code in (1, 12) and result.error_code == "STATUS_NO_INSTANCES" and isinstance(payload, dict):
        data = payload.get("data")
        if payload.get("success") is False and isinstance(data, dict) and data.get("instances") == []:
            return []
        return None
    if result.code != 0 or not isinstance(payload, dict) or payload.get("success") is not True:
        return None
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("instances"), list):
        return None
    instances = data["instances"]
    if any(not isinstance(i, dict) or not isinstance(i.get("projectPath") or i.get("project"), str)
           or not (i.get("projectPath") or i.get("project"))
           or type(i.get("pid")) is not int or i["pid"] <= 0 for i in instances):
        return None
    return instances


def needs_human_reason(result: CliResult) -> str:
    if (result.error_code or "").startswith("OPEN_BLOCKED_BY_DIALOG"):
        return f"modal dialog blocks the editor ({result.error_code})"
    return NEEDS_HUMAN_CODES.get(result.code, "Unity needs a human")


def summarize_nunit(path: Path) -> dict:
    """Totals and failed tests from a Unity NUnit 3 results file."""
    root = ET.parse(path).getroot()
    if root.tag != "test-run":
        raise ValueError(f"expected NUnit test-run, got {root.tag}")
    if not root.get("result", "").strip():
        raise ValueError("missing test-run result")

    observed = dict.fromkeys(("passed", "failed", "skipped", "inconclusive"), 0)
    totals = {}
    for key in ("total", *observed):
        value = root.get(key, "")
        if not value.isascii() or not value.isdecimal():
            raise ValueError(f"expected non-negative integer for {key}, got {value!r}")
        totals[key] = int(value)
    if totals["total"] != sum(totals[key] for key in observed):
        raise ValueError("total does not match passed + failed + skipped + inconclusive")

    failed = []
    for case in root.iter("test-case"):
        # Unity may append a label, e.g. Skipped(Ignored) or Failed(Error).
        outcome = case.get("result", "").partition("(")[0].lower()
        if outcome not in observed:
            raise ValueError(f"invalid test-case result: {case.get('result')!r}")
        observed[outcome] += 1
        if outcome == "failed":
            message = ""
            node = case.find("failure/message")
            if node is not None and node.text:
                message = node.text.strip()[:MESSAGE_LIMIT]
            failed.append({"name": case.get("fullname") or case.get("name") or "?", "message": message})
    if len(failed) > totals["failed"]:
        raise ValueError(f"failed={totals['failed']} omits failed test-case {failed[totals['failed']]['name']}")
    for key, count in observed.items():
        if count != totals[key]:
            raise ValueError(f"{key}={totals[key]} disagrees with test-case count {count}")
    return {"result": root.get("result"), **totals, "failed_tests": failed}


def compiler_diagnostics(payload: dict | None) -> list[str]:
    """Raw compiler warnings and errors from a `unity recompile` answer."""
    data = (payload or {}).get("data") or {}
    items = []
    for key in ("errors", "warnings"):
        for entry in data.get(key) or []:
            text = entry
            if isinstance(entry, dict):
                text = entry.get("raw") or entry.get("message") or entry.get("code")
            detail = str(text or f"compiler {key} entry without details")
            items.append(SECRET_ARG_RE.sub(r"\1\2" + REDACTED, detail)[:MESSAGE_LIMIT])
    return items


def log_diagnostics(log: Path) -> list[str]:
    """Distinct `<file>.cs(line,col): warning|error CSxxxx:` lines in an Editor.log."""
    text = log.read_text(encoding="utf-8", errors="replace")
    return list(dict.fromkeys(m.group(0).strip()[:MESSAGE_LIMIT] for m in DIAGNOSTIC_RE.finditer(text)))


def redact_log(log: Path) -> bool:
    """Redact Hub credentials and return whether the log was readable and nonempty."""
    try:
        text = log.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return False
    clean = SECRET_ARG_RE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    if clean != text:
        log.write_text(clean, encoding="utf-8", errors="surrogateescape")
    return bool(text)


def valid_player(output: Path) -> bool:
    def nonempty_file(path: Path) -> bool:
        return not path.is_symlink() and path.is_file() and path.stat().st_size > 0

    if output.suffix != ".app":
        return nonempty_file(output)
    # The executable name follows the Unity product name, which can differ from the bundle name.
    contents = output / "Contents"
    binaries = contents / "MacOS"
    return (all(not path.is_symlink() and path.is_dir() for path in (output, contents, binaries))
            and any(nonempty_file(path) for path in binaries.iterdir()))


def log_mentions_project(log: Path, project: Path) -> bool:
    """True when the log names this project (Unity prints -projectPath and the resolved path at start)."""
    try:
        with log.open("rb") as handle:
            head = handle.read(400_000).decode("utf-8", errors="replace")
    except OSError:
        return False
    names = {str(project), os.path.realpath(project)}
    return any(name and name in head for name in names)


def default_build_target() -> str:
    # Win64 Mono is the build the plan asks for (parallel-plan.md, "Unity на main"); Windows module is on every machine.
    return "StandaloneWindows64"


def project_editor_version(project: Path) -> str | None:
    version_file = project / "ProjectSettings" / "ProjectVersion.txt"
    try:
        for line in version_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("m_EditorVersion:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        return None
    return None


def same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def default_lock_dir() -> Path:
    """Machine-wide directory for gate locks, next to the unity-slot pool (tools/unity_slot.py)."""
    if os.name == "nt":
        base = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
    else:
        base = Path("/var/tmp")
    return base / "pig-game" / "unity-gate"


def canonical(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


@dataclass
class PathLock:
    """Exclusive OS file lock named after one canonical path (flock on POSIX, msvcrt on Windows).

    The OS drops the lock when the process dies, so a crashed gate never blocks the next run.

    Windows byte locks also block reads of the locked bytes by other processes, so the holder
    metadata starts after the locked region (HOLDER_OFFSET): the blocked run can always name the
    pid that holds the lock. The layout is the same on POSIX, where flock is advisory."""
    target: Path
    lock_dir: Path
    handle: object | None = None

    @property
    def key(self) -> str:
        return canonical(self.target)

    @property
    def file(self) -> Path:
        return self.lock_dir / (hashlib.sha256(self.key.encode("utf-8")).hexdigest()[:32] + ".lock")

    def try_lock(self) -> bool:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        handle = open(self.file, "a+b")  # noqa: SIM115 -- held open while the lock lives
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, LOCK_BYTES)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            raise
        self.handle = handle
        try:  # who holds it, for the blocked message of the next run; best effort
            handle.seek(HOLDER_OFFSET)
            handle.truncate()
            handle.write(json.dumps({"pid": os.getpid(), "path": self.key, "since_utc": utc_now()}).encode())
            handle.flush()
        except OSError:
            pass
        return True

    def holder(self) -> str:
        try:  # read past the locked byte: Windows refuses to read a byte another process locked
            with self.file.open("rb") as handle:
                handle.seek(HOLDER_OFFSET)
                return handle.read().decode("utf-8", errors="replace").strip() or "unknown"
        except OSError:
            return "unknown"

    def release(self) -> None:
        if self.handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, LOCK_BYTES)
            else:
                import fcntl

                fcntl.flock(self.handle, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.handle.close()
            self.handle = None


def acquire_locks(locks: list[PathLock], timeout: float) -> str | None:
    """Take every lock (all or none) within timeout seconds; None on success, else why not."""
    deadline = time.monotonic() + max(timeout, 0)
    while True:
        busy = None
        for lock in locks:
            try:
                taken = lock.try_lock()
            except OSError as exc:
                for held in locks:
                    held.release()
                return f"cannot take the gate lock {lock.file} for {lock.key}: {exc}"
            if not taken:
                busy = lock
                break
        if busy is None:
            return None
        for lock in locks:
            lock.release()
        if time.monotonic() >= deadline:
            return (f"another unity-gate run holds {busy.key} (lock {busy.file}, holder {busy.holder()}); "
                    f"waited {timeout:.0f} s")
        time.sleep(LOCK_POLL)


@dataclass
class Slot:
    """Lease from tools/unity_slot.py held by this process until release()."""
    unity_slot: Path
    project: Path
    timeout: float
    token: str | None = None

    def acquire(self) -> tuple[bool, str]:
        cmd = [sys.executable, "-B", str(self.unity_slot), "acquire", "--pid", str(os.getpid()),
               "--project-path", str(self.project), "--timeout", str(self.timeout)]
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=self.timeout + 60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"unity-slot failed: {exc}"
        event = parse_json_output(proc.stdout) or {}
        for line in proc.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
        if proc.returncode == 0 and event.get("event") == "acquired":
            self.token = event.get("token")
            return True, f"slot {self.token} ({event.get('slots')} on this machine)"
        detail = (proc.stdout + proc.stderr).strip()[-MESSAGE_LIMIT:]
        return False, f"no free Unity slot within {self.timeout:.0f} s: {detail}"

    def release(self) -> None:
        if self.token:
            subprocess.run([sys.executable, "-B", str(self.unity_slot), "release", self.token],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            self.token = None


@dataclass
class Gate:
    repo: Path
    project: Path
    report_dir: Path | None
    cli: Cli
    steps: tuple[str, ...] = STEPS
    build_target: str = field(default_factory=default_build_target)
    slot: Slot | None = None
    lock_dir: Path = field(default_factory=default_lock_dir)
    lock_timeout: float = SLOT_TIMEOUT
    record: dict = field(default_factory=dict)
    editor_pid: int | None = None  # pid of the editor this run launched with `unity open`, None otherwise
    red_fixture: bool = False

    # -- helpers -----------------------------------------------------------------------------------------------
    def call(self, step: dict, args: list[str], timeout: float, *, retry_codes=frozenset(RETRY_CODES),
             outputs: tuple[Path, ...] = (),
             before_attempt: Callable[[], None] | None = None) -> tuple[str, CliResult]:
        """Run one CLI command with the 12/17 retry policy. Never repeats a needs-human answer."""
        attempt = 0
        while True:
            # Neither a previous run of this SHA nor a busy editor's partial output proves this attempt.
            for stale in outputs:
                stale.unlink(missing_ok=True)
            if before_attempt:
                before_attempt()
            result = self.cli(args, timeout + CLI_MARGIN)
            step["commands"].append(result.record())
            verdict = classify(result, retry_codes=retry_codes)
            if verdict != "retry" or attempt >= RETRY_MAX:
                return ("fail" if verdict == "retry" else verdict), result
            attempt += 1
            ready = self.cli(["status", "--until-ready", "--project-path", str(self.project),
                              "--timeout", str(READY_TIMEOUT), "--format", "json"], READY_TIMEOUT + CLI_MARGIN)
            step["commands"].append(ready.record())
            if classify(ready) == "needs-human":
                return "needs-human", ready

    def needs_human(self, step: dict, result: CliResult) -> None:
        step["status"] = "needs-human"
        self.record["needs_human"] = {
            "label": "needs-human", "step": step["name"], "reason": needs_human_reason(result),
            "argv": result.argv, "exit_code": result.code, "error_code": result.error_code,
            "action": "Do not rerun the command. Ask the machine owner to answer the dialog / sign in / "
                      "activate the licence (needs-human task with what was done), then rerun the gate.",
        }

    def fail(self, step: dict, message: str) -> None:
        step["status"] = "fail"
        step.setdefault("messages", []).append(message[:MESSAGE_LIMIT])

    def check_editor_log(self, step: dict, log: Path) -> bool:
        """The step's own -logFile: redact it and confirm it belongs to this project before it counts."""
        if not log.is_file():
            step["editor_log"] = {"path": None, "project_verified": False,
                                  "note": f"Unity did not write {log.name}: Editor log not confirmed"}
            return False
        try:
            redacted = redact_log(log)
        except OSError:
            redacted = False
        if not redacted:
            # An unverified editor log can still contain Hub credentials.
            note = f"cannot read or redact {log.name}: Editor log not confirmed"
            try:
                log.unlink(missing_ok=True)
            except OSError:
                note += "; unsafe log remains, do not share the report"
            step["editor_log"] = {"path": None, "project_verified": False, "note": note}
            return False
        verified = log_mentions_project(log, self.project)
        step["editor_log"] = {"path": log.name, "project_verified": verified}
        if not verified:
            step["editor_log"]["note"] = f"{log.name} does not name {self.project}: Editor log not confirmed"
        return verified

    # -- steps ---------------------------------------------------------------------------------------------------
    def step_recompile(self, step: dict) -> None:
        assert self.report_dir is not None
        log = self.report_dir / "Editor.log"
        log.unlink(missing_ok=True)
        try:
            self.recompile_with_log(step, log)
        finally:
            # Redact on every exit, including lines printed during close. Preserve needs-human and failures.
            if not self.check_editor_log(step, log) and step.get("status") == "pass":
                self.fail(step, step["editor_log"]["note"])
        if step.get("status") == "pass":
            try:
                logged = log_diagnostics(log)
            except OSError as exc:
                self.fail(step, f"cannot read {log.name}: {exc}")
                return
            if logged:
                self.fail(step, f"compiler warnings/errors in {log.name}: " + "; ".join(logged[:20]))

    def recompile_with_log(self, step: dict, log: Path) -> None:
        project = str(self.project)
        verdict, opened = self.call(step, ["open", project, "--batchmode", "--until-ready",
                                           "--timeout", str(OPEN_TIMEOUT),
                                           "--args", f"-logFile {quote_arg(str(log))}",
                                           "--format", "json"], OPEN_TIMEOUT, retry_codes=frozenset())
        step["editor_log"] = {"path": log.name}
        opened_data = (opened.payload or {}).get("data") or {}
        if opened_data.get("alreadyOpen"):
            # Another editor took the project between the preflight and `open`: not ours, never closed by us.
            step["status"] = "fail"
            step.setdefault("messages", []).append(
                f"{project} was opened by another editor (pid {opened_data.get('pid')}) after the preflight; "
                "the gate does not use or close it")
            return
        if isinstance(opened_data.get("launchedPid"), int):
            self.editor_pid = opened_data["launchedPid"]
        if verdict == "needs-human":
            self.needs_human(step, opened)
            return
        try:
            if verdict != "ok":
                self.fail(step, f"unity open failed (exit {opened.code}, {opened.error_code}): "
                                + "; ".join(opened.error_messages))
                return
            # A warm Library makes `unity recompile` answer up_to_date and hide the warnings of cached
            # assemblies, so the gate asks for a clean script build first (checked live: CS0618 was missed
            # without it).
            verdict, forced = self.call(step, ["command", "script", "eval", FORCE_COMPILE, "--project-path", project,
                                               "--format", "json"], RECOMPILE_TIMEOUT)
            if verdict == "needs-human":
                self.needs_human(step, forced)
                return
            if verdict != "ok":
                self.fail(step, f"cannot request a clean script build (exit {forced.code}, {forced.error_code}): "
                                + "; ".join(forced.error_messages))
                return
            verdict, compiled = self.call(step, ["recompile", "--strict", "--project-path", project,
                                                 "--timeout", str(RECOMPILE_TIMEOUT), "--format", "json"],
                                          RECOMPILE_TIMEOUT, retry_codes=frozenset(RETRY_CODES | {7}))
            if verdict == "needs-human":
                self.needs_human(step, compiled)
                return
            diagnostics = compiler_diagnostics(compiled.payload)
            step["compiler"] = {"status": ((compiled.payload or {}).get("data") or {}).get("status"),
                                "diagnostics": diagnostics[:50]}
            if verdict != "ok":
                details = "; ".join(diagnostics[:20] or compiled.error_messages) \
                    or compiled.output.strip()[-MESSAGE_LIMIT:]
                self.fail(step, f"unity recompile --strict failed (exit {compiled.code}, "
                                f"{compiled.error_code}): {details}")
                return
            if diagnostics:
                self.fail(step, "compiler warnings/errors in recompile: " + "; ".join(diagnostics[:20]))
                return
            step["status"] = "pass"
        finally:
            if step.get("status") != "needs-human":
                self.close(step)

    def close(self, step: dict) -> None:
        """`unity close --if-saved` only for the editor this run launched and that still has the project."""
        pid, self.editor_pid = self.editor_pid, None
        if pid is None:
            step.setdefault("messages", []).append("no editor was closed: this run did not launch one")
            return
        attempt = 0
        while True:
            # `close` names the project, not the pid: before every attempt (the first and each retry after
            # 12/17) the gate checks that the project is still held by its own editor, so a retry never
            # closes an editor that a colleague opened after ours exited.
            status = self.cli(["status", "--project-path", str(self.project), "--format", "json"], 60 + CLI_MARGIN)
            step["commands"].append(status.record())
            if classify(status) == "needs-human":
                self.needs_human(step, status)
                return
            instances = status_instances(status)
            if instances is None:
                self.fail(step, "invalid Unity status output or error; the gate did not close the editor")
                return
            holders = [i["pid"] for i in instances
                       if same_path(i.get("projectPath") or i["project"], self.project)]
            if len(holders) != 1 or type(pid) is not int or pid <= 0 or holders[0] != pid:
                if holders:
                    self.fail(step, f"the project is held by pid {', '.join(map(str, holders))}, not by the "
                                    f"editor this run launched (pid {pid}); the gate did not close it")
                return
            verdict, closed = self.call(step, ["close", str(self.project), "--if-saved",
                                               "--timeout", str(CLOSE_TIMEOUT), "--format", "json"],
                                        CLOSE_TIMEOUT, retry_codes=frozenset())  # no blind retry in call()
            if closed.code in RETRY_CODES and attempt < RETRY_MAX:
                attempt += 1
                ready = self.cli(["status", "--until-ready", "--project-path", str(self.project),
                                  "--timeout", str(READY_TIMEOUT), "--format", "json"], READY_TIMEOUT + CLI_MARGIN)
                step["commands"].append(ready.record())
                if classify(ready) == "needs-human":
                    self.needs_human(step, ready)
                    return
                continue
            break
        if verdict == "needs-human":
            self.needs_human(step, closed)
        elif verdict != "ok" and step.get("status") == "pass":
            self.fail(step, f"unity close --if-saved failed (exit {closed.code}, {closed.error_code}): "
                            + "; ".join(closed.error_messages))

    def step_tests(self, step: dict, mode: str) -> None:
        assert self.report_dir is not None
        stem = mode.lower()
        nunit = self.report_dir / f"{stem}.xml"
        junit = self.report_dir / f"{stem}.junit.xml"
        log = self.report_dir / f"{stem}-Editor.log"
        # Everything after `--` goes to the editor: its own log, never the shared per-user Editor.log
        # (checked live with CLI 1.3.0 / 6000.3.30f1: the editor command line ends with this -logFile).
        try:
            filter_args = ["--filter", "Pig.GateFixtures.EditMode.GateRedFixture"] if self.red_fixture and mode == "EditMode" else []
            verdict, result = self.call(step, ["test", str(self.project), "--mode", mode, *filter_args, "--output", str(nunit),
                                               "--report-format", "nunit,junit", "--junit-output", str(junit),
                                               "--timeout", str(TEST_TIMEOUT), "--format", "json",
                                               "--", "-logFile", str(log)], TEST_TIMEOUT, outputs=(nunit, junit, log))
        except OSError as exc:
            if any(cmd["argv"][1] == "test" for cmd in step["commands"]):
                self.check_editor_log(step, log)
            self.fail(step, f"{mode}: cannot prepare or run test: {exc}")
            return
        log_ok = self.check_editor_log(step, log)
        if verdict == "needs-human":
            self.needs_human(step, result)
            return
        summary = None
        if nunit.is_file():
            try:
                summary = summarize_nunit(nunit)
            except (ET.ParseError, ValueError) as exc:
                self.fail(step, f"cannot parse {nunit.name}: {exc}")
                return
            step["reports"] = [nunit.name] + ([junit.name] if junit.is_file() else [])
            step["tests"] = summary
        if summary is None:
            self.fail(step, f"no NUnit report (unity test exit {result.code}, {result.error_code}): "
                            + ("; ".join(result.error_messages) or result.output.strip()[-MESSAGE_LIMIT:]))
            return
        if self.red_fixture and mode == "EditMode" and not summary["failed"]:
            self.fail(step, "red fixture did not produce a failing EditMode test")
            return
        if summary["failed"] or summary["result"] != "Passed" or verdict != "ok":
            names = ", ".join(t["name"] for t in summary["failed_tests"][:20])
            self.fail(step, f"{mode} ({nunit.name}): {summary['failed']} of {summary['total']} tests failed"
                            + (f": {names}" if names else f" (unity test exit {result.code}, result "
                                                         f"{summary['result']})"))
            return
        if not log_ok:
            self.fail(step, f"{mode}: {step['editor_log']['note']}; the run is not proved for this project")
            return
        step["status"] = "pass"
        if summary["total"] == 0:
            step.setdefault("messages", []).append(f"{mode}: no tests in the project yet")

    @staticmethod
    def finish_build_log(step: dict, log: Path) -> bool:
        """Only advertise a verified log. Discard anything we could not safely redact."""
        try:
            if not log.is_symlink() and log.is_file() and redact_log(log):
                step["build"]["log"] = log.name
                return True
        except OSError:
            pass
        try:
            log.unlink(missing_ok=True)
            if log.exists() or log.is_symlink():
                raise OSError("build.log remains")
        except OSError:
            step.setdefault("messages", []).append(
                "Cannot remove unverified build.log. It may contain credentials. Please do not share this report.")
        return False

    def step_build(self, step: dict) -> None:
        assert self.report_dir is not None
        if self.build_target not in BUILD_TARGETS:
            self.fail(step, f"unsupported build target: {self.build_target}")
            return
        root = self.report_dir / "build"
        output = root / self.build_target / BUILD_TARGETS[self.build_target]
        log = self.report_dir / "build.log"
        step["build"] = {"target": self.build_target, "output": output.relative_to(self.report_dir).as_posix(),
                         "log": None}
        attempted = False

        def prepare_build() -> None:
            nonlocal attempted
            if root.is_symlink() or getattr(root, "is_junction", lambda: False)():
                raise OSError("unsafe build directory")
            if output.parent.exists():
                shutil.rmtree(output.parent)
            # Exclusive creation also detects a cleanup that silently left the previous result.
            output.parent.mkdir(parents=True)
            log.unlink(missing_ok=True)
            if log.exists() or log.is_symlink():
                raise OSError("previous build.log remains")
            attempted = True

        args = ["build", str(self.project), "--target", self.build_target,
                "--output", str(output), "--log-file", str(log), "--no-tail",
                "--allow-dirty-build", "--timeout", str(BUILD_TIMEOUT), "--format", "json"]
        try:
            verdict, result = self.call(step, args, BUILD_TIMEOUT, before_attempt=prepare_build)
        except OSError as exc:
            self.fail(step, f"cannot prepare clean build for {self.build_target} and build.log: {exc}")
            if not attempted:
                step["messages"].append("Previous build.log was not verified. Please do not share this report.")
            return
        finally:
            # A failed retry cleanup may leave the preceding attempt's raw log in the report.
            log_ok = attempted and self.finish_build_log(step, log)
        if verdict == "needs-human":
            self.needs_human(step, result)
            return
        if verdict != "ok":
            self.fail(step, f"unity build {self.build_target} failed (exit {result.code}, {result.error_code}): "
                            + ("; ".join(result.error_messages) or result.output.strip()[-MESSAGE_LIMIT:]))
            return
        try:
            player_ok = not output.parent.is_symlink() and valid_player(output)
        except OSError:
            player_ok = False
        if not player_ok:
            self.fail(step, f"unity build reported success but {output.name} is missing, empty or invalid")
            return
        if not log_ok:
            self.fail(step, "unity build reported success but build.log is missing, empty or cannot be read or redacted")
            return
        step["status"] = "pass"

    # -- preflight -----------------------------------------------------------------------------------------------
    def preflight(self) -> tuple[str, str] | None:
        """None when the gate can run, else (status, reason)."""
        if not (self.project / "ProjectSettings" / "ProjectVersion.txt").is_file():
            return "blocked", f"no Unity project at {self.project}"
        version = self.cli(["version", "--format", "json"], 60)
        self.record["preflight"].append(version.record())
        if version.code != 0:
            return "blocked", f"Unity CLI unavailable (exit {version.code}): " + "; ".join(version.error_messages)
        self.record["unity_cli"] = ((version.payload or {}).get("data") or {}).get("version")
        wanted = project_editor_version(self.project)
        self.record["editor_version"] = wanted
        if not wanted:
            return "fail", "ProjectSettings/ProjectVersion.txt is missing m_EditorVersion"
        editors = self.cli(["editors", "--installed", "--format", "json"], 60)
        self.record["preflight"].append(editors.record())
        verdict = classify(editors)
        if verdict == "needs-human":
            return "needs-human", needs_human_reason(editors)
        items = ((editors.payload or {}).get("data") or {}).get("items") or []
        if verdict != "ok" or wanted not in {item.get("version") for item in items if isinstance(item, dict)}:
            return "blocked", f"Unity editor {wanted} is not installed on this machine"
        status = self.cli(["status", "--project-path", str(self.project), "--format", "json"], 60)
        self.record["preflight"].append(status.record())
        if classify(status) == "needs-human":
            return "needs-human", needs_human_reason(status)
        instances = status_instances(status)
        if instances is None:
            return "fail", "invalid Unity status output or error"
        open_here = [i for i in instances if isinstance(i, dict)
                     and same_path(str(i.get("projectPath") or i.get("project") or ""), self.project)]
        if open_here:
            pids = ", ".join(str(i.get("pid")) for i in open_here)
            return "blocked", (f"{self.project} is already open in an editor (pid {pids}); the gate needs its own "
                               "worktree or `unity close <project> --if-saved` first")
        return None

    # -- main ------------------------------------------------------------------------------------------------------
    @property
    def full_run(self) -> bool:
        # --steps may list the whole gate in any order, even with repeated names.
        return set(STEPS).issubset(self.steps)

    def revision_problem(self, state: dict, when: str, *, require_clean: bool = False) -> str | None:
        if not state["head"]:
            return f"{when}: unknown HEAD"
        if state["head"] != self.record["head"]:
            return f"{when}: HEAD changed from {self.record['head']} to {state['head']}"
        if require_clean and state["dirty"] is not False:
            return f"{when}: worktree is dirty" if state["dirty"] else f"{when}: unknown worktree status"
        return None

    def run(self) -> dict:
        initial = repo_state(self.repo)
        if self.report_dir is None:
            # Name and lock the default report directory from the same snapshot as gate.json.
            self.report_dir = (self.repo / "Reports" / "runs" / (initial["head"] or "nogit") / "unity").resolve()
        self.record.update({
            **initial,
            "schema": 1, "gate": "unity-gate", "status": None, "project": str(self.project),
            "report_dir": str(self.report_dir), "steps_selected": list(self.steps),
            "red_fixture_filter": "Pig.GateFixtures.EditMode.GateRedFixture" if self.red_fixture else None,
            "started_utc": utc_now(), "preflight": [], "steps": [], "needs_human": None, "blocked": None,
        })
        # One gate run per project and per report directory, from before the preflight until gate.json is written.
        locks = [PathLock(self.project, self.lock_dir), PathLock(self.report_dir, self.lock_dir)]
        busy = acquire_locks(locks, self.lock_timeout)
        if busy is not None:
            # The other run owns the report directory: write nothing there.
            self.record.update({"status": "blocked", "blocked": busy, "report_written": False,
                                "finished_utc": utc_now(), "exit_code": EXIT["blocked"]})
            return self.record
        try:
            return self.run_locked()
        finally:
            for lock in reversed(locks):
                lock.release()

    def run_locked(self) -> dict:
        assert self.report_dir is not None
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self.record["locks"] = [canonical(self.project), canonical(self.report_dir)]
        changes_before = project_changes(self.repo, self.project)
        started = time.monotonic()
        try:
            if self.full_run:
                locked = repo_state(self.repo)
                reason = (self.revision_problem(self.record, "at start", require_clean=True)
                          or self.revision_problem(locked, "after acquiring locks", require_clean=True))
                if reason:
                    self.record.update(status="blocked", blocked=reason)
                    return self.record
            blocked = self.preflight()
            if blocked is None and self.slot is not None:
                ok, message = self.slot.acquire()
                self.record["slot"] = message
                if not ok:
                    blocked = ("blocked", message)
            if blocked is not None:
                status, reason = blocked
                if status == "needs-human":
                    self.record["needs_human"] = {"label": "needs-human", "step": "preflight", "reason": reason}
                else:
                    self.record["blocked"] = reason
                self.record["status"] = status
                return self.record
            self.run_steps()
        finally:
            if self.slot is not None:
                try:
                    self.slot.release()
                except Exception as exc:
                    message = f"slot release failed: {exc}"
                    self.record["blocked"] = (
                        f"{self.record['blocked']}; {message}" if self.record.get("blocked") else message
                    )
                    if self.record.get("status") != "needs-human":
                        self.record["status"] = "fail"
            self.record["finished_utc"] = utc_now()
            self.record["duration_s"] = round(time.monotonic() - started, 3)
            # Unity rewrites some tracked files on open/build (URP prefiltering, batching, scene templates).
            # The gate reports them; it never reverts the worktree itself.
            self.record["changed_by_unity"] = sorted(project_changes(self.repo, self.project) - changes_before)
            final = repo_state(self.repo)
            self.record.update(head_after=final["head"], dirty_after=final["dirty"])
            if self.full_run and self.record["status"] == "pass":
                reason = self.revision_problem(final, "at completion")
                if reason:
                    self.record.update(status="blocked", blocked=reason)
            self.write()
        return self.record

    def run_steps(self) -> None:
        stop = False
        for name in STEPS:
            if name not in self.steps:
                continue
            if self.full_run and not stop:
                # The slot wait can outlast the preflight. Unity itself may dirty the tree after we start.
                reason = self.revision_problem(repo_state(self.repo), f"before {name}", require_clean=name == STEPS[0])
                if reason:
                    self.record.update(status="blocked", blocked=reason)
                    return
            step = {"name": name, "status": "not-run", "commands": []}
            self.record["steps"].append(step)
            if stop:
                continue
            step_started = time.monotonic()
            if name == "recompile":
                self.step_recompile(step)
            elif name == "build":
                self.step_build(step)
            else:
                self.step_tests(step, "EditMode" if name == "editmode" else "PlayMode")
            step["duration_s"] = round(time.monotonic() - step_started, 3)
            # Without a clean strict compile the tests and the build prove nothing; a dialog stops the line.
            if step["status"] == "needs-human" or (name == "recompile" and step["status"] != "pass"):
                stop = True
        statuses = {s["status"] for s in self.record["steps"]}
        if "needs-human" in statuses:
            self.record["status"] = "needs-human"
        elif statuses - {"pass"}:
            self.record["status"] = "fail"
        else:
            self.record["status"] = "pass"

    def write(self) -> None:
        assert self.report_dir is not None
        self.record["exit_code"] = EXIT[self.record["status"] or "fail"]
        self.record["report_written"] = True
        (self.report_dir / "gate.json").write_text(json.dumps(self.record, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")


_PRIVATE_OPTION = (rf"(?:{privacy.KEY}|host(?:[-_]?name)?|user[-_]?name|project|out|"
                   r"(?:[\w-]+[-_]|project|build|report|test|log|junit|output|results)?"
                   r"(?:path|file|dir|directory|output|results))")
_PRIVATE_FLAG = re.compile(r"--?" + _PRIVATE_OPTION + r"(?=$|[\s:=])", re.I)
_ASSIGNMENT = re.compile(r"(--?[\w-]+)([:=])(.*)", re.S)


def _path_argument(value: str) -> bool:
    return "/" in value or "\\" in value or ".." in value


def _masked_argv(argv: list[str]) -> list[str]:
    """Keep argument boundaries and option names, including for --option=value."""
    result = []
    for i, arg in enumerate(argv):
        if i and _PRIVATE_FLAG.fullmatch(argv[i - 1].strip()):
            result.append(privacy.MASK)
        elif match := _ASSIGNMENT.fullmatch(arg):
            option, sep, value = match.groups()
            if _PRIVATE_FLAG.fullmatch(option) or _path_argument(value) or _PRIVATE_FLAG.search(value):
                arg = option + sep + privacy.MASK
            result.append(arg)
        elif _path_argument(arg) or (_PRIVATE_FLAG.search(arg) and not _PRIVATE_FLAG.fullmatch(arg)):
            # An embedded command line can contain quoted or whitespace-separated values.
            result.append(privacy.MASK)
        else:
            result.append(arg)
    return result


def _check_argv(argv) -> None:
    if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) and arg.strip() for arg in argv):
        raise ValueError("Invalid command argv.")


def _check_archive_structure(report: dict) -> None:
    if not isinstance(report, dict) or not isinstance(report.get("steps"), list):
        raise ValueError("Invalid gate steps.")
    for step in report["steps"]:
        if not isinstance(step, dict) or not isinstance(step.get("commands"), list):
            raise ValueError("Invalid gate commands.")
        for command in step["commands"]:
            _check_argv(command.get("argv") if isinstance(command, dict) else None)


_EVIDENCE_FIELDS = {"path", "log", "xml", "reports", "editor_log"}
_REPORT_PATH_FIELDS = {"project", "report_dir", "locks", "output"} | _EVIDENCE_FIELDS
_ARCHIVE_NAMES = privacy.REQUIRED | privacy.OPTIONAL


def _masked_report_path(key: str, value):
    # Only published evidence filenames are safe, even for single-component relative paths.
    if isinstance(value, list):
        return [_masked_report_path(key, item) for item in value]
    if value is None or (key in _EVIDENCE_FIELDS and isinstance(value, str) and value in _ARCHIVE_NAMES):
        return value
    return privacy.MASK


def _archive_fields(value, *, mask: bool) -> None:
    """Check keys at every depth and cover argv in preflight and needs_human too."""
    if isinstance(value, list):
        for item in value:
            _archive_fields(item, mask=mask)
    elif isinstance(value, dict):
        for key, item in value.items():
            # Gate field names are identifiers. Renaming private keys can cause collisions.
            if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][\w-]*", key)
                    or privacy.FIELD.fullmatch(key) or re.fullmatch(r"host(?:[-_]?name)?", key, re.I)):
                raise ValueError("Unsafe gate field.")
            if key == "argv":
                _check_argv(item)
                safe = _masked_argv(item)
                if mask:
                    value[key] = safe
                elif item != safe:
                    raise ValueError("Unsafe command arguments.")
            elif key in _REPORT_PATH_FIELDS and not (key == "editor_log" and isinstance(item, dict)):
                safe = _masked_report_path(key, item)
                if mask:
                    value[key] = safe
                elif item != safe:
                    raise ValueError("Unsafe gate report path.")
            else:
                _archive_fields(item, mask=mask)


def validate_archive_report(report: dict) -> None:
    """Reject malformed or unsanitized gate.json evidence. This does not certify a passing gate."""
    _check_archive_structure(report)
    _archive_fields(report, mask=False)
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False)
    identity = privacy.identities({"gate.json": raw}, [])
    if (json.loads(privacy.clean_file("gate.json", raw, identity)) != report
            or any(pattern.search(raw) for _, pattern in privacy.PATTERNS)
            or any(identity.search(part) or privacy.licensing_residual(part)
                   for part in privacy.identity_sources("gate.json", raw))):
        raise ValueError("Unsafe gate report.")


def _check_directory(path: Path) -> None:
    for component in reversed((path, *path.parents)):
        info = component.lstat()
        if (not stat.S_ISDIR(info.st_mode) or component.is_symlink()
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Unsafe report directory.")


def _prepare_archive(source: Path, snapshot: Path, clean: Path) -> None:
    """Feed the privacy checker exactly the files and raw commands we inspected."""
    _check_directory(source)
    snapshot.mkdir(mode=0o700)
    names = privacy.REQUIRED | (privacy.OPTIONAL & {p.name for p in source.iterdir()})
    for name in names:
        path = source / name
        info = path.lstat()
        if (path.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Unsafe report file.")
        with path.open("rb") as stream, (snapshot / name).open("xb") as target:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                raise ValueError("Report file changed.")
            shutil.copyfileobj(stream, target)

    gate = snapshot / "gate.json"
    raw = gate.read_text(encoding="utf-8-sig")
    report = json.loads(raw)
    _check_archive_structure(report)
    # Preserve accounts learned from paths even when we mask those arguments first.
    accounts = [name.strip() for part in privacy.identity_sources("gate.json", raw)
                for name in privacy.HOME.findall(part)]
    _archive_fields(report, mask=True)
    gate.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    privacy.process(snapshot, clean, accounts, prepare=True)


def _publish_archive(dest: Path, data: memoryview) -> None:
    _check_directory(dest.parent)
    if dest.is_symlink() or os.path.lexists(dest):
        raise FileExistsError("Archive destination already exists.")
    tmp = tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".unity-gate-pack-", suffix=".tmp", delete=False)
    try:
        with tmp:
            if tmp.write(data) != len(data):
                raise OSError("Incomplete archive write.")
            tmp.flush()
            os.fsync(tmp.fileno())
        # A concurrent creator (including a dangling symlink) wins without being overwritten.
        os.link(tmp.name, dest)
    finally:
        os.unlink(tmp.name)


def pack_report(source: Path, dest: Path, max_bytes: int | None = None) -> None:
    """Pack only privacy-checked evidence. Never truncate commands, XML or logs to fit."""
    with tempfile.TemporaryDirectory() as temp:
        clean = Path(temp) / "unity"
        _prepare_archive(source, Path(temp) / "source", clean)
        report = json.loads((clean / "gate.json").read_bytes())
        for minimal in (False, True):
            if minimal:
                # Drop local context and timings, retaining the original command objects in order.
                for key in ("project", "report_dir", "locks", "slot", "preflight", "started_utc", "finished_utc",
                            "duration_s"):
                    report.pop(key, None)
                for step in report["steps"]:
                    step.pop("duration_s", None)
                    for command in step["commands"]:
                        command.pop("duration_s", None)
            validate_archive_report(report)
            data = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode="w:xz") as archive:
                # Build headers from scratch: filesystem owner names are private too.
                for path in sorted(clean.iterdir()):
                    entry = tarfile.TarInfo(path.name)
                    if path.name == "gate.json":
                        entry.size = len(data)
                        archive.addfile(entry, io.BytesIO(data))
                    else:
                        entry.size = path.stat().st_size
                        with path.open("rb") as stream:
                            archive.addfile(entry, stream)
            if max_bytes is None or output.tell() <= max_bytes:
                _publish_archive(dest, output.getbuffer())
                return
        raise ValueError("Unity evidence exceeds the archive budget.")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_state(repo: Path) -> dict:
    try:
        dirty = bool(git(repo, "status", "--porcelain=v1", "--untracked-files=normal"))
    except (OSError, RuntimeError):
        dirty = None
    # Read HEAD last, especially on exit where status may take time to scan a Unity worktree.
    try:
        head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    except (OSError, RuntimeError):
        head = None
    return {"head": head, "dirty": dirty}


def project_changes(repo: Path, project: Path) -> set[str]:
    """`git status --porcelain` lines (status + path) under the project, so new edits by Unity show up."""
    try:
        out = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", str(project))
    except (OSError, RuntimeError):
        return set()
    return {entry.decode("utf-8", errors="replace") for entry in out.split(b"\0") if entry}


def missing_cli(reason: str) -> Cli:
    """Stand-in CLI when `unity` is not on PATH: every call fails, so the preflight reports blocked."""
    def run(args: list[str], timeout: float) -> CliResult:
        return CliResult(["unity", *args], 127, {"success": False, "errors": [{"code": "GATE_NO_CLI",
                                                                                 "message": reason}]})
    return run


def build_gate(repo: Path, project: Path, *, steps=STEPS, report_dir: Path | None = None,
               build_target: str | None = None, unity: str | None = None, use_slot: bool = True,
               slot_timeout: float = SLOT_TIMEOUT, lock_timeout: float = SLOT_TIMEOUT,
               lock_dir: Path | None = None) -> Gate:
    """A Gate wired to the real Unity CLI. Without the CLI the Gate still runs: it takes the project and
    report-directory locks and writes "blocked" from the preflight, never past another run's lock."""
    unity = unity or shutil.which("unity")
    cli = make_cli(unity) if unity else missing_cli(
        "Unity CLI `unity` not found on PATH (architecture/unity/toolchain.md, setup)")
    slot = Slot(TOOLS / "unity_slot.py", project, slot_timeout) if use_slot else None
    return Gate(repo=repo, project=project, report_dir=report_dir, cli=cli, steps=tuple(steps),
                build_target=build_target or default_build_target(), slot=slot, lock_timeout=lock_timeout,
                lock_dir=lock_dir or default_lock_dir())


def findings_from(record: dict) -> list[dict]:
    """tools/check findings for one gate record."""
    report = record.get("report_dir")
    status = record.get("status")
    if status == "blocked":
        return [finding("blocked", f"unity-gate blocked: {record.get('blocked')}", report)]
    if status == "needs-human":
        human = record.get("needs_human") or {}
        return [finding("error", f"needs-human ({human.get('step')}): {human.get('reason')}; do not rerun, "
                                 "call the machine owner", report)]
    items = []
    for step in record.get("steps", []):
        for message in step.get("messages", []):
            severity = "error" if step["status"] == "fail" else "info"
            items.append(finding(severity, f"{step['name']}: {message}", report))
        if step["status"] == "fail" and not step.get("messages"):
            items.append(finding("error", f"{step['name']} failed", report))
    if status == "fail" and not any(item["severity"] == "error" for item in items):
        items.append(finding("error", f"unity-gate failed: {record.get('blocked') or 'unknown error'}", report))
    for path in record.get("changed_by_unity") or []:
        items.append(finding("warning", f"Unity changed {path!r} during the gate; do not commit it by accident",
                             report))
    items.append(finding("info", f"unity-gate {status}: " + ", ".join(f"{s['name']}={s['status']}"
                                                                     for s in record.get("steps", [])), report))
    return items


def run(repo: Path, ci: bool) -> list[dict]:
    """Local tools/check integration. Hosted CI cannot attest to the author's run."""
    if ci:
        return [finding("blocked", "unity-gate is local only; the PR author runs "
                                   "python3 tools/checks/unity_gate.py and attaches the report for HEAD")]
    if os.environ.get(ENABLE_ENV) != "1":
        return [finding("blocked", f"unity-gate: set {ENABLE_ENV}=1 locally or run "
                                   "python3 tools/checks/unity_gate.py")]
    project = repo / "game"
    return findings_from(build_gate(repo, project).run())


def print_summary(record: dict) -> None:
    print(f"unity-gate: {str(record['status']).upper()} (exit {record['exit_code']})")
    if record.get("blocked"):
        print(f"  blocked: {record['blocked']}")
    if record.get("needs_human"):
        human = record["needs_human"]
        print(f"  needs-human at {human.get('step')}: {human.get('reason')} -- do not rerun, call the machine owner")
    for step in record.get("steps", []):
        extra = ""
        if "tests" in step:
            t = step["tests"]
            extra = f" [{t['passed']}/{t['total']} passed, {t['failed']} failed]"
        print(f"  [{step['status'].upper():11}] {step['name']} ({step.get('duration_s', 0)}s){extra}")
        for message in step.get("messages", []):
            print(f"      {message}")
        for command in step.get("commands", []):
            if command["exit_code"] != 0:
                print(f"      exit {command['exit_code']} {command.get('error_code') or ''}: "
                      f"{' '.join(command['argv'][1:3])} ...")
    for path in record.get("changed_by_unity") or []:
        print(f"  warning: Unity changed {path!r} in the worktree during the gate (not reverted)")
    if record.get("report_written") is False:
        print(f"  report: not written ({record['report_dir']} belongs to the run that holds the lock)")
    else:
        print(f"  report: {record['report_dir']}/gate.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="unity_gate.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, help="repository root (default: this checkout)")
    parser.add_argument("--project", type=Path, help="absolute path to the Unity project (default: <repo>/game)")
    parser.add_argument("--steps", help="comma-separated subset of " + ",".join(STEPS))
    parser.add_argument("--report-dir", type=Path, help="default: <repo>/Reports/runs/<HEAD sha>/unity")
    parser.add_argument("--build-target", choices=sorted(BUILD_TARGETS), help="default: StandaloneWindows64")
    parser.add_argument("--unity", help="Unity CLI binary (default: unity on PATH)")
    parser.add_argument("--slot-timeout", type=float, help="seconds to wait for a Unity slot")
    parser.add_argument("--no-slot", action="store_true", help="do not take a tools/unity_slot.py lease")
    parser.add_argument("--lock-timeout", type=float,
                        help="seconds to wait while another gate run holds the project or report directory")
    parser.add_argument("--json", action="store_true", help="print gate.json instead of the summary")
    parser.add_argument("--pack-report", nargs=2, type=Path, metavar=("SOURCE", "DEST"),
                        help="sanitize and pack an existing report as tar.xz without running Unity")
    parser.add_argument("--max-archive-bytes", type=int, help="size limit for --pack-report")
    parser.add_argument("--red-fixture", action="store_true", help="isolated negative fixture only; never a full gate")
    try:
        args = parser.parse_args(argv)
        if args.pack_report:
            for name, value in vars(args).items():
                if name not in {"pack_report", "max_archive_bytes"} and value is not None and value is not False:
                    parser.error(f"--pack-report cannot be combined with --{name.replace('_', '-')}")
        if args.max_archive_bytes is not None and (not args.pack_report or args.max_archive_bytes < 1):
            parser.error("--max-archive-bytes requires --pack-report and a positive byte count")
    except SystemExit as exc:
        return EXIT["usage"] if exc.code else 0
    if args.pack_report:
        try:
            pack_report(*args.pack_report, max_bytes=args.max_archive_bytes)
        except (OSError, ValueError, TypeError, KeyError, ET.ParseError, RuntimeError, tarfile.TarError):
            # Paths and parse errors may contain sensitive values.
            print("Cannot pack Unity evidence. Check privacy, report format, size limit and destination.",
                  file=sys.stderr)
            return EXIT["fail"]
        return 0
    steps = STEPS if args.steps is None else tuple(s.strip() for s in args.steps.split(",") if s.strip())
    unknown = [s for s in steps if s not in STEPS]
    if not steps or unknown:
        print(f"unity_gate.py: unknown or empty --steps {unknown or ''}; choose from {', '.join(STEPS)}",
              file=sys.stderr)
        return EXIT["usage"]
    repo = (args.repo or TOOLS.parent).resolve()
    project = (args.project or repo / "game").resolve()
    report_dir = args.report_dir.resolve() if args.report_dir else None
    if args.red_fixture and (steps != ("recompile", "editmode") or report_dir is None
                             or report_dir.parent.name != "unity-red"):
        print("unity_gate.py: --red-fixture requires recompile,editmode and a separate unity-red/<run> report directory", file=sys.stderr)
        return EXIT["usage"]
    gate = build_gate(repo, project, steps=steps, report_dir=report_dir, build_target=args.build_target,
                      unity=args.unity, use_slot=not args.no_slot,
                      slot_timeout=SLOT_TIMEOUT if args.slot_timeout is None else args.slot_timeout,
                      lock_timeout=SLOT_TIMEOUT if args.lock_timeout is None else args.lock_timeout)
    gate.red_fixture = args.red_fixture
    record = gate.run()
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False))
    else:
        print_summary(record)
    return record["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
