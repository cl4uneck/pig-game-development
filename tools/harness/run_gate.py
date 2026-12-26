#!/usr/bin/env python3
"""run_gate.py - run the definition-of-done checks of one task type and write the evidence manifest.

  python3 tools/harness/run_gate.py --type text-loc [--task 123] [--repo .] [--base origin/main]
  python3 tools/harness/run_gate.py --type asset-3d,animation      # a task that is legitimately two types

Reads tools/dod/<type>.yaml, runs every check with impl "ready" (planned checks are listed, not run),
verifies the evidence files each check promises, hashes the attachments the DoD requires, and writes
<repo>/.evidence/<task>/manifest.json (schema: tools/harness/evidence.schema.json).

Overall status:
  green       every ready check passed, every required attachment is present, no planned checks
  incomplete  every ready check passed and attachments are present, but the DoD still has planned checks
  red         a ready check failed (exit code, timeout, missing evidence), a required attachment is missing,
              a changed file is outside the type's applies_to, or HEAD, the tree or a selected DoD changed
  needs_human a Unity CLI check returned a code the DoD maps to needs_human (exit 18 = modal dialog, 3/4 = login or
              licence, errors[0].code OPEN_BLOCKED_BY_DIALOG*): do not rerun, call a human (AGENTS.md)

Exit codes: 0 green, 1 red, 3 incomplete, 4 needs_human, 2 usage or configuration error (bad DoD, no task id,
not a git repo).
Stdlib only. Placeholders in DoD commands: {repo} {tools} {evidence} {task} {python} {tools_python} {base} {inputs}.
Unity error policy per check (wf3 fix-tools-b): "on_error_code": {"18": "needs_human", "12": "retry", "17": "retry",
"OPEN_BLOCKED_BY_DIALOG*": "needs_human"}, "retry_max": 2, "until_ready_cmd": [...]. Numeric keys are the process
exit code of the Unity CLI (architecture-docs/unity/toolchain.md, table 'Коды возврата'); UPPER_CASE keys match
errors[0].code of its JSON answer (a trailing * = prefix). A string match wins. retry = run until_ready_cmd
(unity status --until-ready ...), then rerun, at most retry_max times; out of retries = red. If until_ready_cmd
itself maps to needs_human, its result is reported. On Unity lanes, exit 18 and OPEN_BLOCKED_BY_DIALOG*
always require a human. Subsequent ready checks on a blocked Unity lane are skipped for this run.
Scope (gate.scope): every changed file must match the applies_to of one of the chosen types, or be one of
progress.md and .task.json. Code also covers paired .meta files of changed Unity sources and their folders.
Several types: --type asset-3d,animation (all their checks run).
Ownership (wf3 fix-residual-tools, against "gate shopping"): a DoD may list "owns" globs. A changed file matched by
some type's "owns" belongs to the type whose matching glob has the longest literal prefix (text before the first
wildcard); if none of the chosen types is among those owners, gate.scope is red. Model specs (tools/assets/data/**)
belong to asset-3d, animation sets to animation, and gate-defining files (tools/dod/**, tools/harness/**,
*/checks/**, anim-thresholds.json, budgets.json, palettes, content/schemas/**) to tooling: a task that touches them
must be gated with tooling among its types.
Report attachments: a check with "report_attachments": {"report": "<evidence path>", "key": "attachments"} adds
every path listed in that JSON report (relative to the report's folder) as a required attachment, e.g. the
per-asset sheets models/sheets/<id>.png of the changed assets.
Inputs: a check with "inputs" runs when a changed file (also a deleted one) matches its globs ("changed_only": false
= any file in the repo); "if_empty": "run" runs it anyway.
"""
import argparse
from fnmatch import fnmatchcase
from functools import lru_cache
import hashlib
import json
import os
import pathlib
import platform
import subprocess
import sys
import time
import shutil

sys.dont_write_bytecode = True  # no __pycache__ in the worktree: it would count as a change
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gatelib as gl  # noqa: E402
import gate_contract as contract  # noqa: E402

VERSION = "0.5.0"
EXIT_GREEN, EXIT_RED, EXIT_USAGE, EXIT_INCOMPLETE, EXIT_NEEDS_HUMAN = 0, 1, 2, 3, 4
# files any task may touch besides its type's applies_to
ALWAYS_ALLOWED = ("progress.md", ".task.json")


def die(msg):
    print(msg, file=sys.stderr)
    print(json.dumps({"tool": "run_gate", "status": "error", "error": msg}, ensure_ascii=True))
    sys.exit(EXIT_USAGE)


def match_glob(path, pattern):
    parts, patterns = path.split("/"), pattern.split("/")

    @lru_cache(maxsize=None)
    def matches(i, j):
        if j == len(patterns):
            return i == len(parts)
        if patterns[j] == "**":
            return matches(i, j + 1) or (i < len(parts) and matches(i + 1, j))
        return i < len(parts) and fnmatchcase(parts[i], patterns[j]) and matches(i + 1, j + 1)

    return matches(0, 0)


def code_meta_paths(changed, patterns):
    """Use Git paths on both sides of a move, including folders no longer on disk."""
    assets = pathlib.PurePosixPath("game/Assets")
    paired = set()
    for source in changed:
        if not source.startswith("game/Assets/") or not source.endswith((".cs", ".asmdef")):
            continue
        if not any(match_glob(source, pattern) for pattern in patterns):
            continue
        path = pathlib.PurePosixPath(source)
        while path != assets:
            paired.add(path.as_posix() + ".meta")
            path = path.parent
    return paired.intersection(changed)


def dod_ref(path, dod, repo):
    # Bind the digest to the definition we validated, even for an external --dod-dir.
    data = path.read_bytes()
    if json.loads(data) != dod:
        raise ValueError(f"DoD changed while loading: {path}")
    return {"path": os.path.relpath(path, repo) if path.is_relative_to(repo) else str(path),
            "sha256": hashlib.sha256(data).hexdigest(), "version": dod["version"]}


def resolve_tools_python(tools_dir, explicit):
    if explicit:
        return explicit
    if os.environ.get("PIG_TOOLS_PYTHON"):
        return os.environ["PIG_TOOLS_PYTHON"]
    for cand in (os.path.join(tools_dir, ".venv"), os.path.join(os.path.dirname(tools_dir), ".venv")):
        for rel in ("bin/python", "Scripts/python.exe"):
            p = os.path.join(cand, rel)
            if os.path.exists(p):
                return p
    if sys.version_info < (3, 12):
        return shutil.which("python3.12") or sys.executable
    return sys.executable


def matching_inputs(repo, spec, changed):
    """Match names, including deletions, without opening paths supplied by a manifest."""
    globs = spec.get("globs", [])
    if spec.get("changed_only", True):
        pool = changed
    else:
        pool = sorted(set(changed) | {str(p.relative_to(repo).as_posix()) for p in pathlib.Path(repo).rglob("*")
                                      if p.is_file() and gl.EVIDENCE_DIRNAME not in p.parts and ".git" not in p.parts})
    return sorted({f for f in pool for g in globs if match_glob(f, g)})


def collect_inputs(repo, spec, changed):
    """Return (matched, existing): matched counts deleted files too (a deleted legal table must still run the check)."""
    matched = matching_inputs(repo, spec, changed)
    existing = [os.path.join(repo, f) for f in matched if os.path.isfile(os.path.join(repo, f))]
    return matched, existing


def policy_action(policy, exit_code, code0, *, unity_lane=False):
    """Unity error policy: errors[0].code string (exact or prefix*) first, then the process exit code."""
    if unity_lane and (exit_code == 18 or isinstance(code0, str) and code0.startswith("OPEN_BLOCKED_BY_DIALOG")):
        return "needs_human"
    if exit_code == 0 or not policy:
        return None
    if isinstance(code0, str):
        for k, v in policy.items():
            if (k.endswith("*") and code0.startswith(k[:-1])) or k == code0:
                return v
    return policy.get(str(exit_code))


def expand(cmd, ctx, inputs):
    out = []
    for a in cmd:
        if a == "{inputs}":
            out.extend(inputs)
        else:
            out.append(a.format(**ctx))
    return out


def summarize_stdout(text):
    """Pick a short summary from a JSON report on stdout (our tools and the Unity CLI both print JSON)."""
    try:
        data = json.loads(text)
    except ValueError:
        return None, None
    code = None
    if isinstance(data, dict):
        errs = data.get("errors")
        if isinstance(errs, list) and errs and isinstance(errs[0], dict):
            code = errs[0].get("code")
        summ = data.get("summary") if isinstance(data.get("summary"), dict) else None
        return summ, code
    return None, None


def run_cmd(argv, repo, timeout):
    try:
        p = subprocess.run(argv, cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError as e:
        return 127, "", "command not found: %s" % e
    except subprocess.TimeoutExpired as e:
        return 124, (e.stdout or "") if isinstance(e.stdout, str) else "", "timeout"


def run_builtin(check, repo, changed):
    b = check["builtin"]
    kind = b.get("kind")
    if kind == "require_changed":
        hits = [f for f in changed for g in b["globs"] if match_glob(f, g)]
        ok = bool(hits)
        return ok, {"kind": kind, "globs": b["globs"], "matched": sorted(set(hits))}
    if kind == "files_exist":
        missing = [p for p in b["paths"] if not os.path.exists(os.path.join(repo, p))]
        return not missing, {"kind": kind, "missing": missing}
    return False, {"kind": kind, "error": "unknown builtin"}


def literal_prefix(glob):
    """Text of a glob before its first wildcard: the longer it is, the more specific the glob."""
    cut = [i for i in (glob.find("*"), glob.find("?"), glob.find("[")) if i >= 0]
    return glob[:min(cut)] if cut else glob


def owners_of(path, all_dods):
    """Types whose 'owns' glob matches path with the longest literal prefix; empty set if no type owns it."""
    best, owners = -1, set()
    for t, d in all_dods.items():
        for g in d.get("owns", []):
            if match_glob(path, g):
                n = len(literal_prefix(g))
                if n > best:
                    best, owners = n, {t}
                elif n == best:
                    owners.add(t)
    return owners


def evidence_metadata(ev, rel):
    path = contract.evidence_file(ev, rel)
    if path is not None:
        try:
            return {"sha256": gl.sha256_file(path), "bytes": path.stat().st_size}
        except OSError:
            pass
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--type", help="task type = file name in the DoD dir without .yaml; a,b for two types")
    ap.add_argument("--fingerprint", action="store_true",
                    help="print {commit, worktree_tree} of the worktree as JSON and exit")
    ap.add_argument("--agent-vendor", choices=("claude", "codex"), help=argparse.SUPPRESS)
    ap.add_argument("--task", help="task id (default: PIG_TASK, .task.json, branch task/<id>-<slug>)")
    ap.add_argument("--repo", default=os.getcwd(), help="task worktree (default: cwd)")
    ap.add_argument("--tools", help="tools dir (default: the parent of this script's dir)")
    ap.add_argument("--dod-dir", help="DoD dir (default: <tools>/dod)")
    ap.add_argument("--base", default="origin/main", help="base ref for 'changed files' (default origin/main; falls back to main)")
    ap.add_argument("--tools-python", help="python for the checks (default: PIG_TOOLS_PYTHON or <tools>/.venv or ../.venv)")
    ap.add_argument("--only", action="append", help="run only these check ids (manifest is then marked partial and never green)")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()

    repo = gl.repo_root(os.path.abspath(a.repo))
    if not repo:
        die("not a git repository: %s" % a.repo)
    if a.fingerprint:
        print(json.dumps({"tool": "run_gate", "commit": gl.head_commit(repo), "worktree_tree": gl.worktree_fingerprint(repo)}))
        sys.exit(0)
    if not a.type:
        die("--type is required (or --fingerprint)")
    tools = os.path.abspath(a.tools or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    dod_dir = os.path.abspath(a.dod_dir or os.path.join(tools, "dod"))
    types = [t for t in a.type.split(",") if t]
    if not types or len(set(types)) != len(types):
        die("bad --type %r" % a.type)
    head = gl.head_commit(repo)
    branch = gl.current_branch(repo)
    tree = gl.worktree_fingerprint(repo)
    # Intermediate dirty runs are useful during development; stop_gate rejects them for completion.
    dirty = head is None or gl.git(repo, "rev-parse", f"{head}^{{tree}}") != tree
    try:
        index = contract.load_dods(dod_dir, tools, complete=not a.dod_dir and not a.tools)
        dods = [index[t] for t in types]
        refs = [dod_ref(path, definition, repo) for path, definition in dods]
    except KeyError as exc:
        die("no DoD for type %s in %s" % (exc, dod_dir))
    except (OSError, ValueError) as exc:
        die(str(exc))
    all_dods = {name: definition for name, (_, definition) in index.items()}
    all_checks = [c for _, d in dods for c in d["checks"]]
    if len({c["id"] for c in all_checks}) != len(all_checks):
        die("duplicate check IDs across selected DoDs")
    _, dod = dods[0]
    task, task_src = gl.resolve_task(repo, a.task)
    if not task or not gl.TASK_ID_RE.fullmatch(task):
        die("no valid task id (use --task, PIG_TASK, .task.json or branch task/<id>-<slug>)")
    exp = gl.expected_type(repo)
    if exp and sorted(exp.split(",")) != sorted(types):
        die(".task.json says type %r, gate asked for %r" % (exp, a.type))
    base = a.base
    if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", base], capture_output=True, encoding="utf-8", errors="replace").returncode != 0:
        base = "main" if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", "main"],
                                        capture_output=True, encoding="utf-8", errors="replace").returncode == 0 else None
    changed = gl.changed_files(repo, base)
    ev = gl.evidence_dir(repo, task)
    os.makedirs(os.path.join(ev, "logs"), exist_ok=True)
    ctx = {"repo": repo, "tools": tools, "evidence": ev, "task": task, "python": sys.executable,
           "tools_python": resolve_tools_python(tools, a.tools_python), "base": base or ""}

    checks_out, red, planned, needs_human = [], [], [], []
    # scope: every changed file must belong to one of the chosen types (no "gate shopping" with an empty type)
    scope = sorted({g for _p, d in dods for g in d.get("applies_to", [])})
    paired = code_meta_paths(changed, all_dods["code"]["applies_to"]) if "code" in types else set()
    outside = [f for f in changed if f not in ALWAYS_ALLOWED and f not in paired
               and not any(match_glob(f, g) for g in scope)]
    owned_elsewhere = []
    for f in changed:
        own = owners_of(f, all_dods)
        if own and not (own & set(types)):
            owned_elsewhere.append({"file": f, "owners": sorted(own)})
    bad_scope = bool(outside or owned_elsewhere)
    scope_rec = {"id": "gate.scope", "title": "Изменённые файлы входят в applies_to выбранного типа, чужие файлы (owns) не тронуты",
                 "impl": "ready", "required": True, "lane": "any", "status": "fail" if bad_scope else "pass",
                 "exit": 1 if bad_scope else 0, "started_utc": gl.utc_now(), "duration_s": 0.0, "log": "logs/gate.scope.log",
                 "detail": {"applies_to": scope, "always_allowed": list(ALWAYS_ALLOWED), "outside": outside,
                            "paired_meta": sorted(paired),
                            "owned_elsewhere": owned_elsewhere}}
    with open(os.path.join(ev, "logs", "gate.scope.log"), "w", encoding="utf-8") as f:
        json.dump(scope_rec["detail"], f, ensure_ascii=False, indent=2)
    if bad_scope:
        why = []
        if outside:
            why.append("changed files outside applies_to of %s: %s" % (a.type, ", ".join(outside[:10])))
        if owned_elsewhere:
            why.append("files owned by another type (add it to --type; gate-defining files need tooling): %s" % ", ".join(
                "%s -> %s" % (x["file"], ",".join(x["owners"])) for x in owned_elsewhere[:10]))
        scope_rec["reason"] = "; ".join(why)
        red.append("gate.scope")
    checks_out.append(scope_rec)
    report_atts = []  # (check id, spec) of checks that ran and list extra attachments in their report
    blocked_lanes = {}
    for c in all_checks:
        rec = {"id": c["id"], "title": c["title"], "impl": c["impl"], "required": c.get("required", True),
               "lane": c.get("lane", "any")}
        if a.only and c["id"] not in a.only:
            rec["status"] = "not_run"
            checks_out.append(rec)
            continue
        if c["impl"] != "ready":
            rec["status"] = "planned"
            rec["planned_in"] = c.get("planned_in")
            if rec["required"]:
                planned.append(c["id"])
            checks_out.append(rec)
            continue
        log_rel = "logs/%s.log" % c["id"]
        for stale in [log_rel] + list(c.get("evidence", [])):  # old evidence must never satisfy a new run
            sp = os.path.join(ev, stale)
            if os.path.lexists(sp):
                if contract.evidence_file(ev, stale) is None:
                    die("unsafe or invalid evidence file: " + stale)
                os.unlink(sp)
        lane = rec["lane"]
        if lane in blocked_lanes:
            rec.update(status="skipped", reason=f"Lane {lane} blocked by {blocked_lanes[lane]} (needs_human)")
            checks_out.append(rec)
            continue
        started = gl.utc_now()
        t0 = time.monotonic()
        if "builtin" in c:
            ok, detail = run_builtin(c, repo, changed)
            rec.update(status="pass" if ok else "fail", started_utc=started, duration_s=round(time.monotonic() - t0, 3),
                       exit=0 if ok else 1, detail=detail, cmd=["builtin:" + c["builtin"]["kind"]])
            with open(os.path.join(ev, log_rel), "w", encoding="utf-8") as f:
                json.dump(detail, f, ensure_ascii=False, indent=2)
            rec["log"] = log_rel
        else:
            matched, inputs = collect_inputs(repo, c.get("inputs", {}), changed) if c.get("inputs") else ([], [])
            if c.get("inputs") and not matched and c["inputs"].get("if_empty", "skip") == "skip":
                rec.update(status="skipped", reason="no matching input files", started_utc=started, duration_s=0.0)
                checks_out.append(rec)
                continue
            argv = expand(c["cmd"], ctx, inputs)
            rec["cmd"] = argv
            rec["inputs"] = [os.path.relpath(p, repo) for p in inputs]
            policy = {str(k): v for k, v in (c.get("on_error_code") or {}).items()}
            unity_lane = lane.startswith("unity-")
            source = "cmd"
            attempts = []
            retry_max = c.get("retry_max", 2)
            while True:
                exit_code, out, err = run_cmd(argv, repo, c.get("timeout_s", 1800))
                summ, code0 = summarize_stdout(out)
                action = policy_action(policy, exit_code, code0, unity_lane=unity_lane)
                attempts.append({"exit": exit_code, "errors0_code": code0, "action": action})
                if action == "retry" and len(attempts) <= retry_max:
                    if c.get("until_ready_cmd"):  # unity status --until-ready (exit 12/17: no editor answered / busy)
                        ur = expand(c["until_ready_cmd"], ctx, [])
                        u_exit, u_out, u_err = run_cmd(ur, repo, c.get("timeout_s", 1800))
                        u_summ, u_code0 = summarize_stdout(u_out)
                        u_action = policy_action(policy, u_exit, u_code0, unity_lane=unity_lane)
                        attempts[-1]["until_ready"] = {"cmd": ur, "exit": u_exit, "errors0_code": u_code0, "action": u_action}
                        if u_action == "needs_human":
                            # Keep the retry trigger in attempts and report the actual blocker.
                            source = "until_ready_cmd"
                            attempts[-1]["cmd"] = argv
                            rec["cmd"] = ur
                            exit_code, out, err = u_exit, u_out, u_err
                            summ, code0, action = u_summ, u_code0, u_action
                            break
                    continue
                break
            with open(os.path.join(ev, log_rel), "w", encoding="utf-8") as f:
                f.write("$ %s\n# exit %s\n# attempts %s\n--- stdout\n%s\n--- stderr\n%s\n" % (
                    " ".join(rec["cmd"]), exit_code, json.dumps(attempts), out, err))
            ok_exits = c.get("ok_exits", [0])
            rec.update(started_utc=started, duration_s=round(time.monotonic() - t0, 3), exit=exit_code, log=log_rel)
            if len(attempts) > 1 or source == "until_ready_cmd":
                rec["attempts"] = attempts
            if summ is not None:
                rec["summary"] = summ
            if code0 is not None:
                rec["errors0_code"] = code0
            if action == "needs_human":
                rec["status"] = "needs_human"
                rec["detail"] = {"source": source}
                if unity_lane:
                    blocked_lanes[lane] = c["id"]
                what = {"18": "modal dialog in the editor", "3": "not signed in to Unity", "4": "Unity needs configuration (licence)"}
                rec["reason"] = ("Unity CLI %s exit %s, errors[0].code %s: %s. Do not rerun; a human must act (AGENTS.md)."
                                 % (source, exit_code, code0, what.get(str(exit_code), "needs human intervention")))
                needs_human.append(c["id"])
            else:
                rec["status"] = "pass" if exit_code in ok_exits else "fail"
                if rec["status"] == "fail" and action == "retry":
                    rec["reason"] = "Unity CLI still busy or unreachable after %d retries (exit %s)" % (retry_max, exit_code)
        if c.get("report_attachments") and rec.get("status") in ("pass", "fail"):
            report_atts.append((c["id"], c["report_attachments"]))
        missing_ev = [e for e in c.get("evidence", []) if contract.evidence_file(ev, e) is None]
        if missing_ev and rec["status"] == "pass":
            rec["status"] = "fail"
            rec["reason"] = "missing evidence: %s" % ", ".join(missing_ev)
        rec["evidence"] = c.get("evidence", [])
        if rec["status"] == "fail" and rec["required"]:
            red.append(c["id"])
        checks_out.append(rec)

    att_list = [x for _p, d in dods for x in d.get("attachments", [])]
    for cid, spec in report_atts:
        try:
            report = contract.evidence_file(ev, spec["report"])
            if report is None:
                raise ValueError("missing or unsafe report")
            paths = contract.report_attachment_paths(spec, report.read_bytes())
        except (OSError, ValueError, RecursionError) as err:
            red.append("attachment-report:%s (%s: %s)" % (cid, spec["report"], err))
            continue
        for pth in paths:
            att_list.append({"path": pth, "title": "из отчёта проверки %s" % cid, "who": "agent", "required": True,
                             "source": cid})
    attachments = {}
    for att in att_list:
        path = att["path"]
        if path not in attachments or att.get("required", True):
            attachments[path] = att
    att_out = []
    for att in attachments.values():
        metadata = evidence_metadata(ev, att["path"])
        r = {"path": att["path"], "title": att.get("title", ""), "required": att.get("required", True),
             "who": att.get("who", "agent")}
        if att.get("source"):
            r["source"] = att["source"]
        if metadata is not None:
            r.update(present=True, **metadata)
        else:
            r["present"] = False
            if r["required"]:
                red.append("attachment:" + att["path"])
        att_out.append(r)

    files = []
    for root, dirs, names in os.walk(ev):
        dirs.sort()
        for n in sorted(names):
            rel = os.path.relpath(os.path.join(root, n), ev).replace(os.sep, "/")
            if rel in ("manifest.json", "stop_gate_state.json"):
                continue
            metadata = evidence_metadata(ev, rel)
            if metadata is None:
                red.append("attachment:" + rel)
                continue
            files.append({"path": rel, **metadata})

    # Never attribute earlier results to inputs observed after the checks.
    if gl.worktree_fingerprint(repo) != tree:
        red.append("gate.inputs: worktree changed")
    if gl.head_commit(repo) != head:
        red.append("gate.inputs: HEAD changed")
    for (path, definition), ref in zip(dods, refs):
        try:
            digest = gl.sha256_file(path)
        except OSError:
            digest = None
        if digest != ref["sha256"]:
            red.append("gate.inputs: DoD changed or unavailable: " + definition["type"])

    if needs_human:
        overall = "needs_human"
    elif red:
        overall = "red"
    elif a.only:
        overall = "partial"
    elif planned:
        overall = "incomplete"
    else:
        overall = "green"
    manifest = {
        "schema_version": gl.MANIFEST_SCHEMA_VERSION,
        "task": task, "task_source": task_src, "type": types[0],
        "dod": refs[0],
        "types": types, "extra_dods": refs[1:],
        "repo": {"commit": head, "branch": branch, "base": base,
                 "worktree_tree": tree, "dirty": dirty, "changed_files": changed},
        "created_utc": gl.utc_now(),
        "runner": {"tool": "run_gate.py", "version": VERSION, "python": platform.python_version(),
                   "platform": platform.platform(), "host": platform.node()},
        "overall": overall, "red": red, "planned": planned, "needs_human": needs_human,
        "checks": checks_out, "attachments": att_out, "files": files,
        "human_acceptance": dod.get("human_acceptance") if len(dods) == 1 else
        {"by_type": {d["type"]: d.get("human_acceptance") for _p, d in dods}},
    }
    errors = contract.manifest_errors(manifest)
    if errors:
        die("invalid generated manifest: " + "; ".join(errors))
    mpath = os.path.join(ev, "manifest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    if red:
        print("Failed: " + ", ".join(red), file=sys.stderr)
    print(json.dumps({"tool": "run_gate", "task": task, "type": a.type, "overall": overall, "red": red,
                      "planned": planned, "manifest": os.path.relpath(mpath, repo)}, ensure_ascii=True))
    sys.exit({"green": EXIT_GREEN, "red": EXIT_RED, "incomplete": EXIT_INCOMPLETE, "partial": EXIT_INCOMPLETE,
              "needs_human": EXIT_NEEDS_HUMAN}[overall])


if __name__ == "__main__":
    main()
