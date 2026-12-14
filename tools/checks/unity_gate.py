#!/usr/bin/env python3
"""unity-gate: the Unity gate for one worktree, one editor at a time (A6b, roadmap 1.11f).

    python3 tools/checks/unity_gate.py [--project <abs path to game>] [--steps recompile,editmode,playmode,build]

Steps, in order, each through the Unity CLI (AGENTS.md section 10; architecture/unity/toolchain.md):
  1. recompile  unity open --batchmode --until-ready (own -logFile) -> unity command script eval (request a clean
                script build: a warm Library makes recompile answer up_to_date) -> unity recompile --strict ->
                compiler warnings in that Editor.log -> unity close --if-saved
  2. editmode   unity test --mode EditMode (NUnit + JUnit XML)
  3. playmode   unity test --mode PlayMode (NUnit + JUnit XML)
  4. build      unity build --target <host default: StandaloneWindows64> --output <report>/build/...

Before the first step the gate takes a slot with tools/unity_slot.py (lease on this process) and
releases it at the end. Never more than one editor of the gate runs at a time.

Report: <repo>/Reports/runs/<HEAD sha>/unity/ (gate.json, NUnit/JUnit XML, Editor logs, build log).

Result (gate.json "status" and the exit code):
  pass         0  every selected step passed
  fail         1  compilation (warnings count, CS0618 included), a test, the build or a CLI call failed
  usage        2  bad arguments
  blocked      3  the gate cannot run here: no Unity CLI, editor version not installed, the project is
                  already open in another editor, no free Unity slot. Not "skipped": nothing was proved.
  needs-human  4  exit 18 (modal dialog), exit 3/4 (Unity login or licence), OPEN_BLOCKED_BY_DIALOG*.
                  The command is not repeated; call the machine owner (label needs-human).
Exit 12/17 (no editor answered, editor busy) and 7 for recompile: unity status --until-ready, then retry,
at most RETRY_MAX times.

As a tools/check check the gate is opt-in until A6b.2 (cl4uneck/pig-game-development#37) wires it into
CI: without PIG_UNITY_GATE=1, and always with --ci, it reports status "blocked".
Stdlib only.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

TOOLS = Path(__file__).resolve().parents[1]
try:
    from .common import finding, git
except ImportError:  # run as a script
    sys.path.insert(0, str(TOOLS))
    from checks.common import finding, git  # type: ignore[no-redef]

STEPS = ("recompile", "editmode", "playmode", "build")
ENABLE_ENV = "PIG_UNITY_GATE"
FOLLOW_UP = "cl4uneck/pig-game-development#37 (A6b.2)"

EXIT = {"pass": 0, "fail": 1, "usage": 2, "blocked": 3, "needs-human": 4}
RETRY_MAX = 2
OPEN_TIMEOUT = 900       # cold import of a fresh worktree is ~40 s (docs/team/unity-cold-import.md)
RECOMPILE_TIMEOUT = 300
READY_TIMEOUT = 180
CLOSE_TIMEOUT = 120
TEST_TIMEOUT = 1800
BUILD_TIMEOUT = 3600
SLOT_TIMEOUT = 900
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


def parse_json_output(text: str) -> dict | None:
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
    while start != -1:
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(value, dict) and "success" in value:
                return value
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None


def make_cli(unity: str) -> Cli:
    env = dict(os.environ, **UNITY_ENV)
    env.pop("UNITY_PROJECT_PATH", None)  # every call names --project-path itself (AGENTS.md 10.1)

    def run(args: list[str], timeout: float) -> CliResult:
        argv = [unity, *args]
        started = time.monotonic()
        try:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, errors="replace", env=env, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            return CliResult(argv, 14, {"success": False, "errors": [
                {"code": "GATE_OUTER_TIMEOUT", "message": f"no answer in {timeout:.0f} s"}]}, out,
                time.monotonic() - started)
        except OSError as exc:
            return CliResult(argv, 127, {"success": False, "errors": [{"code": "GATE_EXEC", "message": str(exc)}]},
                             "", time.monotonic() - started)
        return CliResult(argv, proc.returncode, parse_json_output(proc.stdout),
                         proc.stdout + proc.stderr, time.monotonic() - started)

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


def needs_human_reason(result: CliResult) -> str:
    if (result.error_code or "").startswith("OPEN_BLOCKED_BY_DIALOG"):
        return f"modal dialog blocks the editor ({result.error_code})"
    return NEEDS_HUMAN_CODES.get(result.code, "Unity needs a human")


def summarize_nunit(path: Path) -> dict:
    """Totals and failed tests from a Unity NUnit 3 results file."""
    root = ET.parse(path).getroot()
    totals = {key: int(root.get(key, "0") or 0) for key in ("total", "passed", "failed", "skipped", "inconclusive")}
    failed = []
    for case in root.iter("test-case"):
        if case.get("result") == "Failed":
            message = ""
            node = case.find("failure/message")
            if node is not None and node.text:
                message = node.text.strip()[:MESSAGE_LIMIT]
            failed.append({"name": case.get("fullname") or case.get("name") or "?", "message": message})
    return {"result": root.get("result"), **totals, "failed_tests": failed}


def compiler_diagnostics(payload: dict | None) -> list[str]:
    """Raw compiler warnings and errors from a `unity recompile` answer."""
    data = (payload or {}).get("data") or {}
    items = []
    for key in ("errors", "warnings"):
        for entry in data.get(key) or []:
            text = entry.get("raw") or entry.get("message") if isinstance(entry, dict) else entry
            if text:
                items.append(str(text)[:MESSAGE_LIMIT])
    return items


def log_diagnostics(log: Path) -> list[str]:
    """Distinct `<file>.cs(line,col): warning|error CSxxxx:` lines in an Editor.log."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return list(dict.fromkeys(m.group(0).strip()[:MESSAGE_LIMIT] for m in DIAGNOSTIC_RE.finditer(text)))


def default_editor_log() -> Path:
    """Where a batch editor started without -logFile writes (unity test has no log option)."""
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library/Logs/Unity/Editor.log"
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Unity/Editor/Editor.log"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "unity3d/Editor.log"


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
    report_dir: Path
    cli: Cli
    steps: tuple[str, ...] = STEPS
    build_target: str = field(default_factory=default_build_target)
    slot: Slot | None = None
    editor_log: Callable[[], Path] = default_editor_log
    record: dict = field(default_factory=dict)

    # -- helpers -----------------------------------------------------------------------------------------------
    def call(self, step: dict, args: list[str], timeout: float, *, retry_codes=frozenset(RETRY_CODES)) -> tuple[str, CliResult]:
        """Run one CLI command with the 12/17 retry policy. Never repeats a needs-human answer."""
        attempt = 0
        while True:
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

    def copy_editor_log(self, step: dict, name: str, started: float) -> None:
        source = self.editor_log()
        target = self.report_dir / name
        try:
            if source.stat().st_mtime + 1 < started:
                step["editor_log"] = {"path": None, "note": f"{source} was not written by this step"}
                return
            data = source.read_bytes()
        except OSError as exc:
            step["editor_log"] = {"path": None, "note": f"cannot read {source}: {exc}"}
            return
        target.write_bytes(data)
        head = data[:200_000].decode("utf-8", errors="replace")
        step["editor_log"] = {"path": target.name, "source": str(source),
                              "project_verified": str(self.project) in head}

    # -- steps ---------------------------------------------------------------------------------------------------
    def step_recompile(self, step: dict) -> None:
        log = self.report_dir / "Editor.log"
        log.unlink(missing_ok=True)
        project = str(self.project)
        verdict, opened = self.call(step, ["open", project, "--batchmode", "--until-ready",
                                           "--timeout", str(OPEN_TIMEOUT),
                                           "--args", f"-logFile {shlex.quote(str(log))}",
                                           "--format", "json"], OPEN_TIMEOUT, retry_codes=frozenset())
        step["editor_log"] = {"path": log.name}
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
            # Second line of defence: warnings printed while the editor opened (own -logFile).
            logged = log_diagnostics(log)
            if logged:
                self.fail(step, f"compiler warnings/errors in {log.name}: " + "; ".join(logged[:20]))
                return
            step["status"] = "pass"
        finally:
            if step.get("status") != "needs-human":
                self.close(step)

    def close(self, step: dict) -> None:
        verdict, closed = self.call(step, ["close", str(self.project), "--if-saved",
                                           "--timeout", str(CLOSE_TIMEOUT), "--format", "json"], CLOSE_TIMEOUT)
        if verdict == "needs-human":
            self.needs_human(step, closed)
        elif verdict != "ok" and step.get("status") == "pass":
            self.fail(step, f"unity close --if-saved failed (exit {closed.code}, {closed.error_code}): "
                            + "; ".join(closed.error_messages))

    def step_tests(self, step: dict, mode: str) -> None:
        stem = mode.lower()
        nunit = self.report_dir / f"{stem}.xml"
        junit = self.report_dir / f"{stem}.junit.xml"
        for stale in (nunit, junit, self.report_dir / f"{stem}-Editor.log"):
            stale.unlink(missing_ok=True)  # a report left by an earlier run of this SHA must not count
        started = time.time()
        verdict, result = self.call(step, ["test", str(self.project), "--mode", mode, "--output", str(nunit),
                                           "--report-format", "nunit,junit", "--junit-output", str(junit),
                                           "--timeout", str(TEST_TIMEOUT), "--format", "json"], TEST_TIMEOUT)
        self.copy_editor_log(step, f"{stem}-Editor.log", started)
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
        if summary["failed"] or summary["result"] not in ("Passed", None) or verdict != "ok":
            names = ", ".join(t["name"] for t in summary["failed_tests"][:20])
            self.fail(step, f"{mode}: {summary['failed']} of {summary['total']} tests failed"
                            + (f": {names}" if names else f" (unity test exit {result.code}, result "
                                                         f"{summary['result']})"))
            return
        step["status"] = "pass"
        if summary["total"] == 0:
            step.setdefault("messages", []).append(f"{mode}: no tests in the project yet")

    def step_build(self, step: dict) -> None:
        name = BUILD_TARGETS.get(self.build_target, "Game")
        output = self.report_dir / "build" / self.build_target / name
        log = self.report_dir / "build.log"
        shutil.rmtree(output.parent, ignore_errors=True)
        log.unlink(missing_ok=True)
        verdict, result = self.call(step, ["build", str(self.project), "--target", self.build_target,
                                           "--output", str(output), "--log-file", str(log), "--no-tail",
                                           "--allow-dirty-build", "--timeout", str(BUILD_TIMEOUT),
                                           "--format", "json"], BUILD_TIMEOUT)
        step["build"] = {"target": self.build_target, "output": output.relative_to(self.report_dir).as_posix(),
                         "log": log.name}
        if verdict == "needs-human":
            self.needs_human(step, result)
            return
        if verdict != "ok":
            self.fail(step, f"unity build {self.build_target} failed (exit {result.code}, {result.error_code}): "
                            + ("; ".join(result.error_messages) or result.output.strip()[-MESSAGE_LIMIT:]))
            return
        if not output.exists():
            self.fail(step, f"unity build reported success but {output.name} is missing")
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
        instances = ((status.payload or {}).get("data") or {}).get("instances") or []
        open_here = [i for i in instances if isinstance(i, dict)
                     and same_path(str(i.get("projectPath") or i.get("project") or ""), self.project)]
        if open_here:
            pids = ", ".join(str(i.get("pid")) for i in open_here)
            return "blocked", (f"{self.project} is already open in an editor (pid {pids}); the gate needs its own "
                               "worktree or `unity close <project> --if-saved` first")
        return None

    # -- main ------------------------------------------------------------------------------------------------------
    def run(self) -> dict:
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self.record.update({
            "schema": 1, "gate": "unity-gate", "status": None, "project": str(self.project),
            "report_dir": str(self.report_dir), "steps_selected": list(self.steps),
            "started_utc": utc_now(), "preflight": [], "steps": [], "needs_human": None, "blocked": None,
        })
        self.record.update(repo_state(self.repo))
        changes_before = project_changes(self.repo, self.project)
        started = time.monotonic()
        try:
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
                self.slot.release()
            self.record["finished_utc"] = utc_now()
            self.record["duration_s"] = round(time.monotonic() - started, 3)
            self.record["dirty_after"] = repo_state(self.repo)["dirty"]
            # Unity rewrites some tracked files on open/build (URP prefiltering, batching, scene templates).
            # The gate reports them; it never reverts the worktree itself.
            self.record["changed_by_unity"] = sorted(project_changes(self.repo, self.project) - changes_before)
            self.write()
        return self.record

    def run_steps(self) -> None:
        stop = False
        for name in STEPS:
            if name not in self.steps:
                continue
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
        self.record["exit_code"] = EXIT[self.record["status"] or "fail"]
        (self.report_dir / "gate.json").write_text(json.dumps(self.record, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_state(repo: Path) -> dict:
    try:
        head = git(repo, "rev-parse", "--verify", "HEAD").decode().strip()
    except (OSError, RuntimeError):
        head = None
    try:
        dirty = bool(git(repo, "status", "--porcelain=v1", "--untracked-files=normal"))
    except (OSError, RuntimeError):
        dirty = None
    return {"head": head, "dirty": dirty}


def project_changes(repo: Path, project: Path) -> set[str]:
    """`git status --porcelain` lines (status + path) under the project, so new edits by Unity show up."""
    try:
        out = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", str(project))
    except (OSError, RuntimeError):
        return set()
    return {entry.decode("utf-8", errors="replace") for entry in out.split(b"\0") if entry}


def default_report_dir(repo: Path) -> Path:
    head = repo_state(repo)["head"] or "nogit"
    return repo / "Reports" / "runs" / head / "unity"


def build_gate(repo: Path, project: Path, *, steps=STEPS, report_dir: Path | None = None,
               build_target: str | None = None, unity: str | None = None, use_slot: bool = True,
               slot_timeout: float = SLOT_TIMEOUT) -> Gate | str:
    """A Gate wired to the real Unity CLI, or a reason string when the CLI is missing."""
    unity = unity or shutil.which("unity")
    report_dir = report_dir or default_report_dir(repo)
    if unity is None:
        return "Unity CLI `unity` not found on PATH (architecture/unity/toolchain.md, setup)"
    slot = Slot(TOOLS / "unity_slot.py", project, slot_timeout) if use_slot else None
    return Gate(repo=repo, project=project, report_dir=report_dir, cli=make_cli(unity), steps=tuple(steps),
                build_target=build_target or default_build_target(), slot=slot)


def blocked_record(repo: Path, project: Path, report_dir: Path, reason: str) -> dict:
    report_dir.mkdir(parents=True, exist_ok=True)
    record = {"schema": 1, "gate": "unity-gate", "status": "blocked", "blocked": reason, "project": str(project),
              "report_dir": str(report_dir), "started_utc": utc_now(), "finished_utc": utc_now(),
              "steps": [], "needs_human": None, "exit_code": EXIT["blocked"], **repo_state(repo)}
    (report_dir / "gate.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return record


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
    for path in record.get("changed_by_unity") or []:
        items.append(finding("warning", f"Unity changed {path!r} during the gate; do not commit it by accident",
                             report))
    items.append(finding("info", f"unity-gate {status}: " + ", ".join(f"{s['name']}={s['status']}"
                                                                     for s in record.get("steps", [])), report))
    return items


def run(repo: Path, ci: bool) -> list[dict]:
    """tools/check entry point. Blocked (never skipped) until A6b.2 enables it."""
    if ci:
        return [finding("blocked", f"unity-gate is not enabled in CI yet ({FOLLOW_UP}); "
                                   "run tools/checks/unity_gate.py on a machine with Unity")]
    if os.environ.get(ENABLE_ENV) != "1":
        return [finding("blocked", f"unity-gate is opt-in until {FOLLOW_UP}: set {ENABLE_ENV}=1 or run "
                                   "python3 tools/checks/unity_gate.py")]
    project = repo / "game"
    gate = build_gate(repo, project)
    if isinstance(gate, str):
        return findings_from(blocked_record(repo, project, default_report_dir(repo), gate))
    return findings_from(gate.run())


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
    print(f"  report: {record['report_dir']}/gate.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="unity_gate.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=TOOLS.parent, help="repository root (default: this checkout)")
    parser.add_argument("--project", type=Path, help="absolute path to the Unity project (default: <repo>/game)")
    parser.add_argument("--steps", default=",".join(STEPS), help="comma-separated subset of " + ",".join(STEPS))
    parser.add_argument("--report-dir", type=Path, help="default: <repo>/Reports/runs/<HEAD sha>/unity")
    parser.add_argument("--build-target", choices=sorted(BUILD_TARGETS), help="default: StandaloneWindows64")
    parser.add_argument("--unity", help="Unity CLI binary (default: unity on PATH)")
    parser.add_argument("--slot-timeout", type=float, default=SLOT_TIMEOUT, help="seconds to wait for a Unity slot")
    parser.add_argument("--no-slot", action="store_true", help="do not take a tools/unity_slot.py lease")
    parser.add_argument("--json", action="store_true", help="print gate.json instead of the summary")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return EXIT["usage"] if exc.code else 0
    steps = tuple(s.strip() for s in args.steps.split(",") if s.strip())
    unknown = [s for s in steps if s not in STEPS]
    if not steps or unknown:
        print(f"unity_gate.py: unknown or empty --steps {unknown or ''}; choose from {', '.join(STEPS)}",
              file=sys.stderr)
        return EXIT["usage"]
    repo = args.repo.resolve()
    project = (args.project or repo / "game").resolve()
    report_dir = (args.report_dir or default_report_dir(repo)).resolve()
    gate = build_gate(repo, project, steps=steps, report_dir=report_dir, build_target=args.build_target,
                      unity=args.unity, use_slot=not args.no_slot, slot_timeout=args.slot_timeout)
    record = blocked_record(repo, project, report_dir, gate) if isinstance(gate, str) else gate.run()
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False))
    else:
        print_summary(record)
    return record["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
