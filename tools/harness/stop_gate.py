#!/usr/bin/env python3
"""stop_gate.py - Stop hook for Claude Code and Codex: an agent may not finish a task with a missing, stale or red manifest.

Hook use (reads the hook JSON from stdin):
  python3 tools/harness/stop_gate.py --vendor claude      # .claude/settings.json -> hooks.Stop
  python3 tools/harness/stop_gate.py --vendor codex       # $CODEX_HOME/hooks.json -> hooks.Stop (user layer)
Install check (for env-check / C):
  python3 tools/harness/stop_gate.py --check-install --repo <worktree> [--codex-home ~/.codex]
  (checks .claude/settings.json in the repo, that $CODEX_HOME/hooks.json runs the same Stop command as the
  repo template tools/harness/codex-hooks.json, same gate flags for both vendors, and that the repo has no
  .codex/hooks.json: Codex silently ignores a project hooks file inside a git worktree, openai/codex#27133)

Decision (same for both vendors, both document decision/reason on Stop):
  allow     print nothing (claude) or {} (codex), exit 0
  block     print {"decision": "block", "reason": "..."}, exit 0; the reason becomes the agent's next prompt
  give up   after --max-blocks consecutive blocks while stop_hook_active is true:
            print {"continue": false, "stopReason": "..."}; the turn ends and a human must look
            (state in .evidence/<task>/stop_gate_state.json, needs_human=true)

Blocks when, for the active task (PIG_TASK, .task.json or branch task/<id>-<slug>):
  unknown_base    neither origin/main nor main is available, or the merge base is unknown
  no_manifest     the worktree has changes but .evidence/<task>/manifest.json is missing
  bad_manifest    manifest is not valid JSON or misses required fields
  no_task_json    --require-task-json and the worktree has changes but no task type: no .task.json with a type
                  (optional task metadata) and, with --check-issue-label, no 'type:<x>' label.
                  The type is fixed before work starts, not picked by the agent at the end.
  wrong_type      .task.json (or the issue label) says another task type than the manifest
  label_mismatch  --check-issue-label: the issue labels 'type:<x>' differ from .task.json
  label_unavailable  --check-issue-label and gh could not read the issue (fail closed)
  needs_human     the gate hit a Unity CLI code mapped to needs_human (18 = modal dialog): the turn ends
                  at once with continue:false; never asks the agent to rerun
  red             manifest overall is red (lists the failed checks)
  incomplete      planned checks remain (allowed only with --accept-incomplete, bootstrap period)
  partial         gate was run with --only
  stale_commit    HEAD changed after the gate run
  dirty_tree      evidence was collected from uncommitted changes
  stale_tree      a file changed after the gate run (worktree fingerprint differs)
  stale_dod       the DoD file changed after the gate run
  evidence_changed  an evidence file is missing or its sha256 differs from the manifest
  internal_error  stop_gate itself failed (fail closed)
Allows: not a git repo, not a task worktree, or a task worktree with no changes and no manifest.

Exit codes: 0 in hook mode (the decision is in JSON). --verify and --check-install return 1 for a failed check.
Stdlib only.
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the worktree: it would count as a change
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gatelib as gl  # noqa: E402
import gate_contract as contract  # noqa: E402
from run_gate import matching_inputs  # noqa: E402

VERSION = "0.5.0"
STATE_FILE = "stop_gate_state.json"


def evaluate(repo, task, accept_incomplete, require_task_json=False, check_issue_label=False):
    """Return (ok, code, reason). Pure function of the worktree state (and of the issue labels with check_issue_label)."""
    ev = gl.evidence_dir(repo, task)
    mpath = os.path.join(ev, "manifest.json")
    exp = gl.expected_type(repo)
    base_error = None
    try:
        changed = gl.changed_files(repo, _base(repo), require_base=True)
    except gl.ComparisonBaseError as exc:
        # An unavailable comparison can never prove completion. Still honor a
        # modal dialog for this task before asking the agent to do more work.
        changed = None
        base_error = str(exc)
    has_changes = bool(changed)
    if check_issue_label and has_changes:
        labels, err = gl.issue_label_types(repo, task)
        if labels is None:
            return False, "label_unavailable", ("Не удалось прочитать метки issue #%s через gh (%s). Проверь вход gh "
                                                "(машинный пользователь) или позови человека (C)." % (task, err))
        labels = [label for label in labels if label in contract.TASK_TYPES]
        if exp and labels and sorted(exp.split(",")) != labels:
            return False, "label_mismatch", ("В .task.json тип %s, а метки issue #%s: %s. Тип задаёт метка issue; "
                                             "позови человека (C)." % (exp, task, ",".join("type:" + x for x in labels)))
        if not exp and labels:
            exp = ",".join(labels)
    if require_task_json and not exp and has_changes:
        return False, "no_task_json", ("Нет .task.json с типом задачи. Укажи тип в метаданных задачи или метке issue.")
    if not os.path.isfile(mpath):
        if base_error is not None:
            return False, "unknown_base", base_error
        if not has_changes:
            return True, "no_changes", "task worktree has no changes"
        return False, "no_manifest", ("Нет манифеста доказательств %s. Запусти: python3 tools/harness/run_gate.py "
                                      "--type <тип задачи> --task %s, исправь красные проверки и запусти снова."
                                      % (os.path.relpath(mpath, repo), task))
    try:
        m = gl.load_json(mpath)
    except (OSError, ValueError) as e:
        return False, "bad_manifest", "Манифест не читается (%s). Перезапусти run_gate.py." % e
    errors = contract.manifest_errors(m)
    if errors:
        return False, "bad_manifest", "; ".join(errors)
    if m["task"] != task:
        return False, "bad_manifest", "Манифест от другой задачи. Перезапусти run_gate.py."
    got = m["types"]
    if exp and sorted(exp.split(",")) != sorted(got):
        return False, "wrong_type", "Тип задачи %s, а манифест собран для %s. Запусти run_gate.py --type %s." % (exp, ",".join(got), exp)
    if m["overall"] == "needs_human":
        return False, "needs_human", ("Unity CLI вернул код, который требует человека (%s; 18 = модальное окно в редакторе). "
                                      "Команду не повторяй. Человек закрывает окно, потом агент запускает run_gate.py снова."
                                      % ", ".join(m.get("needs_human", [])))
    if base_error is not None:
        return False, "unknown_base", base_error
    if m["overall"] == "red":
        failed = [c for c in m["checks"] if c.get("status") == "fail"]
        lines = ["- %s: exit %s, лог .evidence/%s/%s%s" % (c["id"], c.get("exit"), task, c.get("log", "?"),
                 (" (" + c["reason"] + ")") if c.get("reason") else "") for c in failed]
        lines += ["- %s" % r for r in m.get("red", []) if r.startswith(("attachment:", "attachment-report:"))]
        return False, "red", "Гейт красный. Исправь и запусти run_gate.py снова:\n" + "\n".join(lines)
    if m["overall"] == "partial":
        return False, "partial", "Гейт запускали с --only. Запусти run_gate.py без --only."
    if m["overall"] == "incomplete" and not accept_incomplete:
        return False, "incomplete", ("В «готово» остались непостроенные проверки: %s. Задачу нельзя закрыть, пока "
                                     "их нет. Позови человека (C), если это ожидаемо." % ", ".join(m.get("planned", [])))
    if m["overall"] not in ("green", "incomplete"):
        return False, "bad_manifest", "Неизвестный статус манифеста: %r" % m["overall"]
    definitions = []
    for task_type, ref in zip(got, [m["dod"], *m["extra_dods"]]):
        path = Path(repo) / ref["path"]
        if not path.is_file() or gl.sha256_file(path) != ref["sha256"]:
            return False, "stale_dod", "Файл «готово» %s изменился после прогона. Запусти run_gate.py снова." % path
        try:
            definition = contract.load_dod(path, check_commands=False)
        except ValueError as exc:
            return False, "bad_manifest", str(exc)
        if definition["type"] != task_type or definition["version"] != ref["version"]:
            return False, "bad_manifest", "DoD reference differs from definition: %s" % path
        definitions.append(definition)
    checks = {c["id"]: c for c in m["checks"]}
    declared = {c["id"]: c for d in definitions for c in d["checks"]}
    if set(checks) != {"gate.scope", *declared}:
        return False, "bad_manifest", "Список проверок не соответствует DoD."
    # A shortened manifest must not hide a matching input, including a deletion.
    input_paths = set(changed).union(m["repo"]["changed_files"])
    reports = {}
    for cid, spec in declared.items():
        check = checks[cid]
        if (check["required"] != spec.get("required", True) or check["impl"] != spec["impl"]
                or (check["status"] == "planned") != (spec["impl"] == "planned")
                or (check["status"] == "pass" and check.get("evidence", []) != spec.get("evidence", []))):
            return False, "bad_manifest", "Проверка %s не соответствует DoD." % cid
        if check["status"] == "pass":
            ok_exits = [0] if "builtin" in spec else spec.get("ok_exits", [0])
            if check["exit"] not in ok_exits:
                return False, "bad_manifest", f"{cid}: exit {check['exit']} не входит в {ok_exits}."
        reported = "report_attachments" in spec and spec["impl"] == "ready"
        # Only a command skipped by run_gate for empty inputs may omit its result in a full run.
        if check["status"] == "skipped" and (check["required"] or reported):
            inputs = spec.get("inputs")
            if "builtin" in spec or not inputs or inputs.get("if_empty", "skip") != "skip":
                return False, "bad_manifest", f"{cid}: DoD не разрешает пропуск проверки."
            if matching_inputs(repo, inputs, input_paths):
                return False, "bad_manifest", f"{cid}: проверка пропущена при наличии подходящих входов."
        # Even an optional failure produces required attachments.
        if not reported or check["status"] == "skipped":
            continue
        if check["status"] not in ("pass", "fail"):
            return False, "bad_manifest", f"{cid}: недопустимый статус источника отчёта: {check['status']}."
        source = spec["report_attachments"]
        reports.setdefault(source["report"], []).append(source)
    unindexed = reports.keys() - {f["path"] for f in m["files"]}
    if unindexed:
        return False, "bad_manifest", "В индексе нет отчётов DoD: " + ", ".join(sorted(unindexed))
    if m["repo"]["commit"] != gl.head_commit(repo):
        return False, "stale_commit", "HEAD изменился после прогона гейта. Запусти run_gate.py снова."
    # A matching fingerprint alone only proves the same uncommitted state, not HEAD.
    # run_gate may collect intermediate results, but completion requires committed evidence.
    if m["repo"]["dirty"] or m["repo"]["worktree_tree"] != gl.git(repo, "rev-parse", "HEAD^{tree}"):
        return False, "dirty_tree", "Evidence was collected from a dirty tree. Commit changes and rerun run_gate.py."
    fp = gl.worktree_fingerprint(repo)
    if fp != m["repo"].get("worktree_tree"):
        return False, "stale_tree", "Файлы изменились после прогона гейта. Запусти run_gate.py снова на текущем состоянии."
    required = {a["path"] for d in definitions for a in d.get("attachments", []) if a.get("required", True)}
    bad = []
    for f in m["files"]:
        rel = f["path"]
        path = contract.evidence_file(ev, rel)
        if path is None:
            bad.append(rel)
            continue
        try:
            # Read each report once so the list comes from the exact bytes we hashed.
            raw = path.read_bytes() if rel in reports else None
            digest = hashlib.sha256(raw).hexdigest() if raw is not None else gl.sha256_file(path)
        except OSError:
            bad.append(rel)
            continue
        if digest != f["sha256"]:
            bad.append(rel)
            continue
        for source in reports.get(rel, []):
            try:
                required.update(contract.report_attachment_paths(source, raw))
            except (ValueError, RecursionError) as exc:
                return False, "bad_manifest", f"Некорректный отчёт {rel}: {exc}"
    if bad:
        return False, "evidence_changed", "Доказательства изменились или пропали после прогона: %s. Запусти run_gate.py снова." % ", ".join(bad)
    # manifest_errors already binds every present attachment to its indexed SHA-256.
    missing = required - {a["path"] for a in m["attachments"] if a["required"] and a["present"]}
    if missing:
        return False, "bad_manifest", "В манифесте отсутствуют обязательные вложения из DoD: " + ", ".join(sorted(missing))
    return True, "green" if m["overall"] == "green" else "incomplete_accepted", "manifest ok"


def _base(repo):
    for ref in ("refs/remotes/origin/main", "refs/heads/main"):
        if gl.git(repo, "rev-parse", "--verify", "--quiet", ref, check=False):
            return ref
    return None


def load_state(path):
    try:
        return gl.load_json(path)
    except (OSError, ValueError):
        return {"consecutive_blocks": 0}


def save_state(path, state):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def emit_allow(vendor):
    if vendor == "codex":
        print("{}")  # Codex: Stop expects JSON on stdout when the hook exits 0
    sys.exit(0)


def hook_mode(a):
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        payload = {}
    cwd = a.repo or payload.get("cwd") or os.getcwd()
    repo = gl.repo_root(cwd)
    if not repo:
        emit_allow(a.vendor)
    task, _src = gl.resolve_task(repo, a.task)
    if not task:
        emit_allow(a.vendor)
    if not gl.TASK_ID_RE.fullmatch(task):
        print(json.dumps({"decision": "block", "reason": "[stop_gate:bad_task] Invalid task ID"}))
        sys.exit(0)
    state_path = os.path.join(gl.evidence_dir(repo, task), STATE_FILE)
    try:
        ok, code, reason = evaluate(repo, task, a.accept_incomplete, a.require_task_json, a.check_issue_label)
    except Exception as e:  # fail closed: a broken gate must not let the agent finish silently
        ok, code, reason = False, "internal_error", "stop_gate.py упал: %s: %s. Позови человека (C)." % (type(e).__name__, e)
    state = load_state(state_path)
    if ok:
        if state.get("consecutive_blocks"):
            save_state(state_path, {"consecutive_blocks": 0, "last_code": code, "updated_utc": gl.utc_now()})
        emit_allow(a.vendor)
    active = bool(payload.get("stop_hook_active"))
    if code == "needs_human":  # a modal dialog will not go away by retrying: end the turn now
        save_state(state_path, {"consecutive_blocks": 0, "last_code": code, "updated_utc": gl.utc_now(), "needs_human": True})
        print(json.dumps({"continue": False, "stopReason": "stop_gate: [needs_human] " + reason}, ensure_ascii=True))
        sys.exit(0)
    # count blocks inside one turn: a fresh turn (stop_hook_active false) starts again at 1
    n = int(state.get("consecutive_blocks", 0)) + 1 if active else 1
    new_state = {"consecutive_blocks": n, "last_code": code, "updated_utc": gl.utc_now(), "needs_human": False}
    if active and n > a.max_blocks:
        new_state["needs_human"] = True
        save_state(state_path, new_state)
        print(json.dumps({"continue": False, "stopReason": "stop_gate: %d блокировок подряд (%s). Задача НЕ готова, "
                          "нужен человек. Последняя причина: %s" % (n - 1, code, reason)}, ensure_ascii=True))
        sys.exit(0)
    save_state(state_path, new_state)
    print(json.dumps({"decision": "block", "reason": "[stop_gate:%s] %s" % (code, reason)}, ensure_ascii=True))
    sys.exit(0)


def _commands(hooks_json):
    out = []
    for grp in (hooks_json.get("hooks", {}) or {}).get("Stop", []) or []:
        for h in grp.get("hooks", []) or []:
            if h.get("type") == "command":
                out.append(h.get("command", "") + " " + " ".join(h.get("args", []) or []))
    return out


def check_install(a):
    repo = gl.repo_root(os.path.abspath(a.repo or os.getcwd()))
    if not repo:
        print(json.dumps({"tool": "stop_gate", "mode": "check-install", "error": "not a git repo"}))
        sys.exit(2)
    problems, info = [], {}
    gate = os.path.join(repo, "tools", "harness", "stop_gate.py")
    if not os.path.isfile(gate):
        problems.append({"code": "gate_missing", "message": "tools/harness/stop_gate.py not found in repo"})
    else:
        info["gate_sha256"] = gl.sha256_file(gate)
    cs = os.path.join(repo, ".claude", "settings.json")
    try:
        cmds = [c for c in _commands(gl.load_json(cs)) if "stop_gate.py" in c]
        if not cmds:
            problems.append({"code": "claude_hook_missing", "message": ".claude/settings.json has no Stop hook with stop_gate.py"})
        for c in cmds:
            if "--vendor claude" not in c:
                problems.append({"code": "claude_vendor_flag", "message": "Claude Stop hook lacks --vendor claude"})
            path_ok = "${CLAUDE_PROJECT_DIR}/tools/harness/stop_gate.py" in c or '"$CLAUDE_PROJECT_DIR"/tools/harness/stop_gate.py' in c \
                or "$CLAUDE_PROJECT_DIR/tools/harness/stop_gate.py" in c
            if not path_ok:
                problems.append({"code": "claude_hook_path", "message": "command must call $CLAUDE_PROJECT_DIR/tools/harness/stop_gate.py "
                                 "(a wrong path exits 2 with 'No such file', which does not block reliably)"})
    except (OSError, ValueError) as e:
        problems.append({"code": "claude_settings_unreadable", "message": str(e)})
    # Codex: user layer $CODEX_HOME/hooks.json (https://developers.openai.com/codex/hooks lists user and project layers).
    # The project layer is not used: Codex silently ignores <repo>/.codex/hooks.json inside a git worktree
    # (https://github.com/openai/codex/issues/27133, open on 2026-12-09) and every agent line is a worktree.
    # The repo ships the template tools/harness/codex-hooks.json; a human copies it into $CODEX_HOME/hooks.json.
    codex_home = a.codex_home or os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    ch = os.path.join(codex_home, "hooks.json")
    tpl = os.path.join(repo, "tools", "harness", "codex-hooks.json")
    if os.path.exists(os.path.join(repo, ".codex", "hooks.json")):
        problems.append({"code": "codex_project_hooks", "message": ".codex/hooks.json in the repo: Codex ignores it inside a git "
                         "worktree (openai/codex#27133); keep the hook in $CODEX_HOME/hooks.json and delete the project file"})
    try:
        cmds = [c for c in _commands(gl.load_json(ch)) if "stop_gate.py" in c]
        info["codex_hooks_sha256"] = gl.sha256_file(ch)
        if not cmds:
            problems.append({"code": "codex_hook_missing", "message": "%s has no Stop hook with stop_gate.py" % ch})
        elif len(cmds) > 1:
            problems.append({"code": "codex_hook_duplicate", "message": "%s runs stop_gate.py %d times" % (ch, len(cmds))})
        for c in cmds:
            if "--vendor codex" not in c:
                problems.append({"code": "codex_vendor_flag", "message": "Codex Stop hook lacks --vendor codex"})
            if "git rev-parse --show-toplevel" not in c:
                problems.append({"code": "codex_hook_path", "message": "hook must find the repo with $(git rev-parse --show-toplevel)"})
        try:
            want = [c for c in _commands(gl.load_json(tpl)) if "stop_gate.py" in c]
            if cmds and want and sorted(cmds) != sorted(want):
                problems.append({"code": "codex_hook_drift", "message": "%s differs from the repo template "
                                 "tools/harness/codex-hooks.json: copy the template again" % ch})
        except (OSError, ValueError) as e:
            problems.append({"code": "codex_template_unreadable", "message": "%s: %s" % (tpl, e)})
    except (OSError, ValueError) as e:
        problems.append({"code": "codex_hook_missing", "message": "%s: %s" % (ch, e)})
    flags = {}
    for name, path in (("claude", cs), ("codex", ch)):
        try:
            flags[name] = sorted({f.strip('";') for c in _commands(gl.load_json(path)) if "stop_gate.py" in c
                                  for seg in c.split(";") if "--vendor" in seg  # the segment that runs the gate
                                  for f in seg.split() if f.startswith("--") and f.strip('";') != "--vendor"})
        except (OSError, ValueError):
            pass
    if len(flags) == 2 and flags["claude"] != flags["codex"]:
        problems.append({"code": "hook_flags_differ", "message": "Claude and Codex Stop hooks use different gate flags: %s vs %s"
                         % (flags["claude"], flags["codex"])})
    print(json.dumps({"tool": "stop_gate", "mode": "check-install", "repo": repo, "ok": not problems,
                      "problems": problems, "info": info,
                      "manual": ["Codex: open /hooks and trust the Stop hook (hash-based trust "
                                 "cannot be checked from outside; changed hooks are skipped until trusted again)"]},
                     ensure_ascii=True, indent=2))
    sys.exit(0 if not problems else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vendor", choices=["claude", "codex"], default="claude")
    ap.add_argument("--repo", help="worktree (default: cwd from the hook JSON, then the process cwd)")
    ap.add_argument("--task", help="task id override (default: PIG_TASK, .task.json, branch)")
    ap.add_argument("--accept-incomplete", action="store_true", help="bootstrap period: allow 'incomplete' manifests")
    ap.add_argument("--require-task-json", action="store_true", help="block a changed task worktree without .task.json {task, type}")
    ap.add_argument("--check-issue-label", action="store_true",
                    help="also read the issue labels type:<x> with gh (fail closed if gh cannot read them)")
    ap.add_argument("--max-blocks", type=int, default=3, help="consecutive blocks before giving up with continue:false (default 3)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check-install", action="store_true", help="verify hook configs for Claude and Codex")
    mode.add_argument("--verify", action="store_true", help="verify a manifest and report a failing exit status without hook state")
    ap.add_argument("--codex-home", help="Codex home for --check-install (default CODEX_HOME or ~/.codex)")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()
    if a.check_install:
        check_install(a)
    if a.verify:
        repo = gl.repo_root(a.repo or os.getcwd())
        task = gl.resolve_task(repo, a.task)[0] if repo else None
        if not task or not gl.TASK_ID_RE.fullmatch(task):
            ap.error("--verify requires a task in a Git worktree")
        ok, code, reason = evaluate(repo, task, a.accept_incomplete, a.require_task_json, a.check_issue_label)
        manifest = os.path.join(gl.evidence_dir(repo, task), "manifest.json")
        if ok and not os.path.isfile(manifest):
            ok, code, reason = False, "no_manifest", "No evidence manifest to verify"
        if not ok:
            print(reason, file=sys.stderr)
        print(json.dumps({"tool": "stop_gate", "ok": ok, "code": code, "reason": reason}, ensure_ascii=True))
        sys.exit(0 if ok else 1)
    hook_mode(a)


if __name__ == "__main__":
    main()
