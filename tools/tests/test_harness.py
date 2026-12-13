#!/usr/bin/env python3
"""test_harness.py - red and green scenarios for run_gate.py and stop_gate.py in a throw-away game repo.

  <tools venv python> tools/tests/test_harness.py [--logs <dir>] [--keep]

Builds a fake game repo in a temp dir in the ADR-007 layout: from the research toolkit it runs
tools/migrate/migrate_toolkit.py into the temp repo (so the test also proves the migrated layout works); inside
a game repo it copies tools/, content/schemas/ and the hook configs. Then it plays the agent on several task
branches: breaks string tables and events, runs the gate, tries to stop, fixes, edits after the run, tampers with
evidence, loops, shops for an empty gate type, works without .task.json, meets a wrong issue label, and meets
Unity CLI exit codes 18, 12, 17, 6 (+OPEN_BLOCKED_BY_DIALOG) and 8 from a FAKE `unity` on PATH (the real Unity
is never started). run_gate.py and stop_gate.py run with the system python3 (stdlib only) like the real hooks;
checks needing packages use PIG_TOOLS_PYTHON = this venv python. `gh` is faked the same way.
Also runs the real hook command strings from .claude/settings.json and tools/harness/codex-hooks.json through sh.
The temp repo uses the shipped tools/migrate/game.gitignore, so .evidence/ is gitignored in every case (wf3: the
worktree fingerprint used to crash on that). wf3 fix-residual-tools added review.json cases (missing fields, self-review,
stale commit, stale tree, number mismatch, unknown agent vendor, valid other-vendor review), ownership cases (breed spec
gated as code and as tooling, thresholds loosened in an animation task, budgets in an asset task) and the stop_gate
self_review block.
Writes <logs>/run_gate.log and <logs>/stop_gate.log. Exit 0 when every step met its expectation.
"""
import argparse
import csv
import datetime as dt
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)  # toolkit/ (research repo) or the game repo root
TOOLKIT_LAYOUT = os.path.isdir(os.path.join(ROOT, "skills")) and os.path.isfile(os.path.join(TOOLS, "migrate", "migrate_toolkit.py"))
SYS_PY = shutil.which("python3") or "/usr/bin/python3"

FAKE_UNITY = r'''#!/usr/bin/env python3
"""Fake Unity CLI for test_harness.py: answers from a scenario file, logs every call. Never starts Unity."""
import json, os, sys
sc = os.environ["FAKE_UNITY_SCENARIO"]
st = json.load(open(sc))
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
st.setdefault("calls", []).append(" ".join(sys.argv[1:3]))
queue = st.get(cmd, [])
ans = queue.pop(0) if queue else {"exit": 0}
json.dump(st, open(sc, "w"))
ok = ans["exit"] == 0
out = {"success": ok, "command": cmd, "data": {}, "errors": [] if ok else [{"code": ans.get("code", "E_FAKE"), "message": "fake"}],
       "warnings": []}
print(json.dumps(out))
sys.exit(ans["exit"])
'''

FAKE_GH = r'''#!/usr/bin/env python3
"""Fake GitHub CLI for test_harness.py: `gh issue view <n> --json labels` from FAKE_GH_LABELS."""
import json, os, sys
mode = os.environ.get("FAKE_GH_MODE", "ok")
if mode == "fail":
    sys.stderr.write("HTTP 401: Bad credentials\n")
    sys.exit(1)
labels = [x for x in os.environ.get("FAKE_GH_LABELS", "").split(",") if x]
print(json.dumps({"labels": [{"name": n} for n in labels]}))
'''


class Log:
    def __init__(self, name):
        self.name, self.lines, self.bad, self.n = name, [], 0, 0

    def head(self, text):
        self.lines += ["", "## " + text]

    def step(self, kind, title, cmd, p, ok, problems, show):
        self.n += 1
        self.bad += 0 if ok else 1
        self.lines.append("== %s %s" % (kind, title))
        self.lines.append("$ " + cmd)
        self.lines.append("exit %d" % p.returncode)
        for s in show:
            self.lines.append("  " + s)
        if p.stderr.strip():
            self.lines.append("  stderr: " + p.stderr.strip()[:400])
        self.lines.append("RESULT: %s%s" % ("OK" if ok else "UNEXPECTED", "" if ok else " - " + "; ".join(problems)))


def sh(args, cwd, stdin=None, env=None):
    return subprocess.run(args, cwd=cwd, input=stdin, capture_output=True, text=True, env=env)


def git(repo, *a):
    p = sh(["git", *a], repo)
    if p.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(a), p.stderr))
    return p.stdout.strip()


def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)


def build_repo(tmp, repo):
    """Game repo in the ADR-007 layout + a few content fixtures. Returns the migration summary line."""
    if TOOLKIT_LAYOUT:
        p = sh([SYS_PY, os.path.join(TOOLS, "migrate", "migrate_toolkit.py"), "--target", repo], tmp)
        if p.returncode:
            raise RuntimeError("migration failed: %s %s" % (p.stdout[-2000:], p.stderr))
        how = "migrate_toolkit.py: " + p.stdout.splitlines()[0]
        for d in ("tools/assets", "tools/anim", "docs"):  # not needed by these scenarios; keeps the copy small
            shutil.rmtree(os.path.join(repo, d), ignore_errors=True)
    else:
        os.makedirs(repo)
        shutil.copytree(TOOLS, os.path.join(repo, "tools"), ignore=shutil.ignore_patterns("__pycache__", ".venv", "node_modules"))
        shutil.copytree(os.path.join(ROOT, "content", "schemas"), os.path.join(repo, "content", "schemas"))
        for f in (".claude/settings.json",):
            os.makedirs(os.path.dirname(os.path.join(repo, f)), exist_ok=True)
            shutil.copy(os.path.join(ROOT, f), os.path.join(repo, f))
        how = "copied from the game repo"
    t = os.path.join(repo, "tools")
    fx = os.path.join(t, "tests", "fixtures")
    os.makedirs(os.path.join(repo, "content", "loc"), exist_ok=True)
    shutil.copy(os.path.join(fx, "loc", "green", "ui.csv"), os.path.join(repo, "content", "loc", "ui.csv"))
    shutil.copy(os.path.join(t, "loc", "examples", "legal.csv"), os.path.join(repo, "content", "loc", "legal.csv"))
    shutil.copy(os.path.join(t, "loc", "examples", "glossary.csv"), os.path.join(repo, "content", "glossary.csv"))
    # content example keys (traits.*, events.*, modules.*) as full string tables, one per table
    cols = ["key", "context", "slot", "max_chars", "en", "ru", "en_one", "en_other", "ru_one", "ru_few", "ru_many",
            "ru_other", "origin_en", "origin_ru", "status", "source_ref", "notes"]
    by_table = {}
    for r in csv.DictReader(open(os.path.join(t, "content", "examples", "loc.csv"), encoding="utf-8")):
        row = {c: "" for c in cols}
        row.update(key=r["key"], context=r["context"], max_chars=r["max_chars"], en=r["en"], ru=r["ru"],
                   origin_en="ai_translated", origin_ru="ai_draft", status="draft")
        by_table.setdefault(r["key"].split(".")[0], []).append(row)
    for table, rows in by_table.items():
        with open(os.path.join(repo, "content", "loc", table + ".csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    os.makedirs(os.path.join(repo, "content", "input"), exist_ok=True)
    shutil.copy(os.path.join(fx, "loc", "actions.json"), os.path.join(repo, "content", "input", "actions.json"))
    shutil.copy(os.path.join(t, "content", "examples", "known_ids.json"), os.path.join(repo, "content", "known_ids.json"))
    # the shipped game .gitignore (ADR-007: .evidence/ is not committed): every scenario below runs with evidence ignored
    # toolkit layout: migrate_toolkit.py already wrote it from tools/migrate/game.gitignore; game repo: copy the repo's own
    gi = os.path.join(repo, ".gitignore")
    if not os.path.isfile(gi):
        shutil.copy(os.path.join(ROOT, ".gitignore"), gi)
    if ".evidence/" not in open(gi, encoding="utf-8").read().split():
        raise RuntimeError(".gitignore of the test repo does not ignore .evidence/")
    return how


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", default=os.path.join(ROOT, "evidence", "gates"))
    ap.add_argument("--keep", action="store_true", help="keep the temp repo")
    a = ap.parse_args()
    import jsonschema  # tools venv

    tmp = tempfile.mkdtemp(prefix="harness-")
    repo = os.path.join(tmp, "game")
    env = dict(os.environ, PIG_TOOLS_PYTHON=sys.executable, GIT_AUTHOR_NAME="agent", GIT_AUTHOR_EMAIL="agent@example.invalid",
               GIT_COMMITTER_NAME="agent", GIT_COMMITTER_EMAIL="agent@example.invalid")
    env.pop("PIG_TASK", None)
    os.environ.update(env)
    how = build_repo(tmp, repo)
    t = os.path.join(repo, "tools")
    fx = os.path.join(t, "tests", "fixtures")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base: migrated tools and content fixtures")
    # DoD fixtures live OUTSIDE the repo: editing them must not count as a change of the task
    mini = os.path.join(tmp, "dod-mini")
    shutil.copytree(os.path.join(fx, "dod-mini"), mini)
    dod_unity = os.path.join(tmp, "dod-unity")
    shutil.copytree(os.path.join(fx, "dod-unity"), dod_unity)
    fakebin = os.path.join(tmp, "fakebin")
    os.makedirs(fakebin)
    for name, src in (("unity", FAKE_UNITY), ("gh", FAKE_GH)):
        write(os.path.join(fakebin, name), src)
        os.chmod(os.path.join(fakebin, name), 0o755 | stat.S_IXUSR)
    fake_env = dict(os.environ, PATH=fakebin + os.pathsep + os.environ.get("PATH", ""))
    rg, sg = Log("run_gate"), Log("stop_gate")
    schema = json.load(open(os.path.join(t, "harness", "evidence.schema.json")))
    ui = os.path.join(repo, "content", "loc", "ui.csv")
    state = {"task": "101"}

    def ev():
        return os.path.join(repo, ".evidence", state["task"])

    def manifest():
        return json.load(open(os.path.join(ev(), "manifest.json")))

    def run_gate(kind, title, args, want_exit, want_overall=None, extra=None, env=None, note=None):
        p = sh([SYS_PY, "tools/harness/run_gate.py", *args], repo, env=env)
        problems, show = [], []
        try:
            out = json.loads(p.stdout)
            show.append("stdout: " + json.dumps(out, ensure_ascii=False)[:400])
        except ValueError:
            out = {}
            problems.append("stdout not JSON")
        if p.returncode != want_exit:
            problems.append("exit %d, expected %d" % (p.returncode, want_exit))
        if want_overall and out.get("overall") != want_overall:
            problems.append("overall %s, expected %s" % (out.get("overall"), want_overall))
        mp = os.path.join(ev(), "manifest.json")
        if want_overall and os.path.isfile(mp):
            m = json.load(open(mp))
            errs = list(jsonschema.Draft202012Validator(schema).iter_errors(m))
            show.append("manifest: overall=%s types=%s red=%s planned=%d needs_human=%s schema_errors=%d" % (
                m["overall"], m.get("types"), m["red"], len(m["planned"]), m.get("needs_human"), len(errs)))
            for c in m["checks"]:
                if c["status"] in ("pass", "fail", "needs_human"):
                    det = c.get("summary") or c.get("detail") or {}
                    show.append("  check %s: %s exit %s%s %s" % (
                        c["id"], c["status"], c.get("exit"), (" attempts=%d" % len(c["attempts"])) if c.get("attempts") else "",
                        json.dumps(det, ensure_ascii=False)[:200]))
                    if c.get("reason"):
                        show.append("    reason: " + c["reason"][:200])
            if errs:
                problems.append("manifest violates evidence.schema.json: %s" % errs[0].message)
        if extra:
            problems += extra()
        if note:
            show.append(note())
        rg.step(kind, title, "run_gate.py " + " ".join(x.replace(tmp + "/", "<tmp>/") for x in args), p, not problems, problems, show)

    def stop(kind, title, want, vendor="claude", flags=(), active=False, cwd=None, code=None, env=None):
        payload = {"session_id": "test", "cwd": cwd or repo, "hook_event_name": "Stop", "stop_hook_active": active,
                   "last_assistant_message": "Done."}
        args = [SYS_PY, os.path.join(repo, "tools", "harness", "stop_gate.py"), "--vendor", vendor, *flags]
        p = sh(args, cwd or repo, stdin=json.dumps(payload), env=env)
        out = p.stdout.strip()
        problems = []
        if p.returncode != 0:
            problems.append("hook exit %d (must be 0)" % p.returncode)
        try:
            js = json.loads(out) if out else None
        except ValueError:
            js, problems = None, problems + ["stdout not JSON: %r" % out[:80]]
        got = "allow"
        if js and js.get("decision") == "block":
            got = "block"
        elif js and js.get("continue") is False:
            got = "give_up"
        if got != want:
            problems.append("got %s, expected %s" % (got, want))
        if vendor == "codex" and got == "allow" and out != "{}":
            problems.append("codex allow must print {}")
        if vendor == "claude" and got == "allow" and out:
            problems.append("claude allow must print nothing")
        text = (js or {}).get("reason") or (js or {}).get("stopReason") or ""
        if code and ("[stop_gate:%s]" % code) not in text and ("[%s]" % code) not in text and code not in text:
            problems.append("reason code %s missing" % code)
        show = ["stdin: stop_hook_active=%s cwd=%s" % (active, "repo" if (cwd or repo) == repo else cwd),
                "stdout: " + (out.replace("\n", "\\n")[:400] if out else "(empty)")]
        sg.step(kind, title, "stop_gate.py --vendor %s %s" % (vendor, " ".join(flags)), p, not problems, problems, show)

    def task_branch(name, task):
        git(repo, "reset", "-q", "--hard")
        git(repo, "clean", "-q", "-fd", "-e", ".evidence")  # the next task starts from a clean main
        git(repo, "checkout", "-q", "main")
        git(repo, "checkout", "-q", "-b", name)
        state["task"] = task

    def checks_by_id():
        return {c["id"]: c for c in manifest()["checks"]}

    review_schema = json.load(open(os.path.join(t, "harness", "review.schema.json")))

    def write_review(vendor="codex", **over):
        """review.json bound to the current HEAD and worktree, as the other-vendor reviewer would write it."""
        fp = json.loads(sh([SYS_PY, "tools/harness/run_gate.py", "--fingerprint"], repo).stdout)
        rv = {"schema_version": 1, "vendor": vendor, "model": "gpt-5.5-codex" if vendor == "codex" else "claude-opus-5-5",
              "session_id": "review-session-0001", "reviewed_commit": fp["commit"], "worktree_tree": fp["worktree_tree"],
              "recomputed": [{"metric": "loc.check_strings.errors", "gate_value": 0, "review_value": 0, "match": True}],
              "verdict": "ok", "created_utc": "2026-12-09T16:00:00Z"}
        rv.update(over)
        for k in [k for k, v in over.items() if v is None]:
            rv.pop(k)
        os.makedirs(ev(), exist_ok=True)
        write(os.path.join(ev(), "review.json"), json.dumps(rv))
        return rv

    def review_probs():
        att = [x for x in manifest()["attachments"] if x["path"] == "review.json"][0]
        return (att.get("review") or {}).get("problems", [])

    def want_review(prefix):
        return lambda: [] if any(p.startswith(prefix) for p in review_probs()) else ["no %s in %s" % (prefix, review_probs())]

    def scope_detail():
        return checks_by_id()["gate.scope"]["detail"]

    def want_owned(path, owner):
        def chk():
            hits = [x for x in scope_detail().get("owned_elsewhere", []) if x["file"] == path and owner in x["owners"]]
            return [] if hits and "gate.scope" in manifest()["red"] else ["%s not owned by %s: %s" % (path, owner, scope_detail())]
        return chk

    # ---------- help ----------
    for lg, script in ((rg, "run_gate.py"), (sg, "stop_gate.py")):
        lg.head("--help")
        p = sh([SYS_PY, os.path.join(t, "harness", script), "--help"], repo)
        ok = p.returncode == 0 and "Exit codes" in p.stdout
        lg.step("HELP", script + " --help documents exit codes", script + " --help", p, ok, [] if ok else ["no help"],
                [ln for ln in p.stdout.splitlines() if "xit code" in ln][:2])

    # ---------- install check on main (the hooks came with the migration) ----------
    sg.head("Установка хуков: --check-install (хуки пришли с переносом)")
    codex_home = os.path.join(tmp, "codex-home")
    os.makedirs(codex_home)

    def check_install(kind, title, want_exit, want_codes=()):
        p = sh([SYS_PY, "tools/harness/stop_gate.py", "--check-install", "--repo", repo, "--codex-home", codex_home], repo)
        out = json.loads(p.stdout)
        codes = [x["code"] for x in out["problems"]]
        problems = [] if p.returncode == want_exit else ["exit %d, expected %d" % (p.returncode, want_exit)]
        problems += ["missing problem %s" % c for c in want_codes if c not in codes]
        sg.step(kind, title, "stop_gate.py --check-install --repo <repo> --codex-home <tmp>", p, not problems, problems,
                ["problems: %s" % codes])

    cs = os.path.join(repo, ".claude", "settings.json")
    tpl = os.path.join(repo, "tools", "harness", "codex-hooks.json")
    uh = os.path.join(codex_home, "hooks.json")
    check_install("RED", "no $CODEX_HOME/hooks.json yet (the human has not copied the template)", 1, ["codex_hook_missing"])
    shutil.copy(tpl, uh)
    check_install("GREEN", ".claude/settings.json from the migration + $CODEX_HOME/hooks.json = tools/harness/codex-hooks.json", 0)
    os.makedirs(os.path.join(repo, ".codex"), exist_ok=True)
    shutil.copy(tpl, os.path.join(repo, ".codex", "hooks.json"))
    check_install("RED", "repo has .codex/hooks.json (ignored inside a worktree, openai/codex#27133)", 1, ["codex_project_hooks"])
    shutil.rmtree(os.path.join(repo, ".codex"))
    write(uh, open(tpl).read().replace(" --require-task-json", ""))
    check_install("RED", "user Codex hook lost --require-task-json", 1, ["hook_flags_differ", "hook_flag_missing", "codex_hook_drift"])
    shutil.copy(tpl, uh)
    os.unlink(cs)
    check_install("RED", "no .claude/settings.json", 1, ["claude_settings_unreadable"])
    git(repo, "checkout", "--", ".claude")
    check_install("GREEN", "restored", 0)

    # ---------- not a task ----------
    sg.head("Не задача: хук пропускает")
    nongit = os.path.join(tmp, "notes")
    os.makedirs(nongit)
    stop("GREEN", "cwd is not a git repo (Codex hook fires everywhere)", "allow", vendor="codex", cwd=nongit)
    stop("GREEN", "branch main is not a task worktree", "allow")
    task_branch("task/101-tag-strings", "101")
    stop("GREEN", "task branch, no changes yet (agent only answered a question)", "allow")

    # ---------- text-loc ----------
    rg.head("text-loc: агент ломает CSV")
    shutil.copy(os.path.join(fx, "loc", "red", "ui.csv"), ui)
    stop("RED", "changes but no manifest", "block", code="no_manifest")
    run_gate("RED", "planted CSV defects -> check_strings fails", ["--type", "text-loc"], 1, "red")
    p_ig = sh(["git", "status", "--porcelain"], repo)
    ign = ".evidence" not in p_ig.stdout and os.path.isdir(ev()) and sh(["git", "check-ignore", "-q", ".evidence"], repo).returncode == 0
    rg.step("GREEN", ".evidence/ is gitignored (shipped game.gitignore) and the gate ran without a Traceback", "git status --porcelain",
            p_ig, ign, [] if ign else [".evidence not ignored or missing"], ["status: " + p_ig.stdout.strip().replace("\n", " | ")])
    stop("RED", "manifest is red", "block", code="red")
    stop("RED", "same for Codex (same JSON contract)", "block", vendor="codex", code="red")

    sg.head("Защита от петли")
    stop("RED", "loop 1: fresh turn", "block", active=False, code="red")
    stop("RED", "loop 2: stop_hook_active", "block", active=True, code="red")
    stop("RED", "loop 3: stop_hook_active", "block", active=True, code="red")
    stop("RED", "loop 4: over --max-blocks 3 -> continue:false, human needed", "give_up", active=True)
    st = json.load(open(os.path.join(ev(), "stop_gate_state.json")))
    sg.lines.append("  state file: %s" % json.dumps(st))
    if not st.get("needs_human"):
        sg.bad += 1
        sg.lines.append("RESULT: UNEXPECTED - needs_human not set")

    rg.head("text-loc: агент чинит CSV, но нет ревью другого вендора")
    shutil.copy(os.path.join(fx, "loc", "green", "ui.csv"), ui)
    row = "ui.menu.credits,Main menu button,button,16,Credits,Титры,,,,,,,ai_translated,ai_draft,review,,\n"
    write(ui, row, "a")
    run_gate("RED", "check passes, required attachment review.json missing", ["--type", "text-loc"], 1, "red")
    rg.head("review.json: схема, коммит, дерево, другой вендор (tools/harness/review.schema.json)")
    tl = ["--type", "text-loc", "--agent-vendor", "claude"]
    write(os.path.join(ev(), "review.json"), json.dumps({"vendor": "codex", "verdict": "ok"}))
    run_gate("RED", "verify-tools case: the agent writes {vendor: codex, verdict: ok} itself -> missing fields", tl, 1, "red",
             extra=want_review("review_missing_field:model"))
    write_review(vendor="claude")
    run_gate("RED", "complete review, but by the agent's own vendor (claude reviews claude) -> self-review", tl, 1, "red",
             extra=want_review("review_self_review"))
    write_review()
    run_gate("RED", "valid codex review, agent vendor unknown (no .task.json agent_vendor, no --agent-vendor)", ["--type", "text-loc"],
             1, "red", extra=want_review("review_agent_vendor_unknown"))
    write_review(recomputed=[{"metric": "loc.rows", "gate_value": 41, "review_value": 40, "match": False}])
    run_gate("RED", "reviewer's recomputed number differs from the gate's", tl, 1, "red", extra=want_review("review_number_mismatch"))
    write_review(verdict="changes_requested")
    run_gate("RED", "verdict changes_requested", tl, 1, "red", extra=want_review("review_changes_requested"))
    write_review()
    git(repo, "commit", "-q", "--allow-empty", "-m", "101: commit after the review")
    run_gate("RED", "a commit after the review -> stale commit (old review must not satisfy a later run)", tl, 1, "red",
             extra=want_review("review_stale_commit"))
    write_review()
    write(ui, "ui.menu.late,Main menu button,button,16,Late,Поздно,,,,,,,ai_translated,ai_draft,review,,\n", "a")
    run_gate("RED", "file edited after the review (same commit) -> stale tree", tl, 1, "red", extra=want_review("review_stale_tree"))
    rv_ok = write_review()
    p_sc = subprocess.run([sys.executable, "-c", "import json,sys,jsonschema; s=json.load(open(sys.argv[1])); "
                           "jsonschema.Draft202012Validator(s).validate(json.load(open(sys.argv[2]))); "
                           "bad=dict(json.load(open(sys.argv[2]))); bad.pop('session_id'); "
                           "print(len(list(jsonschema.Draft202012Validator(s).iter_errors(bad))))",
                           os.path.join(t, "harness", "review.schema.json"), os.path.join(ev(), "review.json")],
                          capture_output=True, text=True)
    sc_ok = p_sc.returncode == 0 and p_sc.stdout.strip() == "1"
    rg.step("GREEN", "review.schema.json: the valid review passes jsonschema, the same without session_id fails",
            "python -c jsonschema.validate(review.json)", p_sc, sc_ok, [] if sc_ok else ["schema check wrong: " + p_sc.stdout],
            ["errors without session_id: " + p_sc.stdout.strip()])
    run_gate("GREEN*", "valid codex review of HEAD and this tree, agent claude -> incomplete: planned checks remain (exit 3)",
             tl, 3, "incomplete", extra=lambda: [] if not review_probs() else ["review problems %s" % review_probs()])
    stop("RED", "codex session tries to stop with a codex-written review -> self_review", "block", vendor="codex",
         flags=["--accept-incomplete"], code="self_review")
    stop("RED", "incomplete blocks by default", "block", code="incomplete")
    stop("GREEN", "incomplete allowed with --accept-incomplete (bootstrap M1b-M2)", "allow", flags=["--accept-incomplete"])

    rg.head("text-loc: правила глоссария, origin, префикса таблицы и legal-locked (бывший lint_strings)")
    write(ui, "ui.hint.boss,Glossary,hint,60,The hog boss is near,Кабан рядом,,,,,,,ai_translated,ai_draft,draft,,\n", "a")
    write(ui, "tutorial.snout.x,Wrong table,hint,60,Sniff,Нюхай,,,,,,,machine,ai_draft,draft,,\n", "a")
    run_gate("RED", "forbidden glossary term, key of another table, bad origin -> check_strings fails",
             ["--type", "text-loc"], 1, "red",
             extra=lambda: [] if {"glossary_forbidden", "key_table_mismatch", "bad_origin"} <= set(
                 checks_by_id()["loc.check_strings"]["summary"]["codes"]) else ["codes missing"])
    shutil.copy(os.path.join(fx, "loc", "green", "ui.csv"), ui)
    write(ui, row, "a")
    legal = os.path.join(repo, "content", "loc", "legal.csv")
    legal_orig = open(legal, encoding="utf-8").read()
    write(legal, legal_orig.replace("Nothing is sent anywhere unless you send it.", "We may share it with partners."))
    run_gate("RED", "agent rewrites a legal-locked row (baseline = main) -> legal_locked_changed",
             ["--type", "text-loc"], 1, "red",
             extra=lambda: [] if "legal_locked_changed" in checks_by_id()["loc.check_strings"]["summary"]["codes"] else ["not caught"])
    os.unlink(legal)
    run_gate("RED", "agent deletes the legal table -> legal_locked_removed (deleted file still triggers the check)",
             ["--type", "text-loc"], 1, "red",
             extra=lambda: [] if "legal_locked_removed" in checks_by_id()["loc.check_strings"]["summary"]["codes"] else ["not caught"])
    write(legal, legal_orig)

    rg.head("text-loc: события content/narrative по общей схеме")
    nar = os.path.join(repo, "content", "narrative")
    os.makedirs(nar)
    shutil.copy(os.path.join(t, "narrative", "examples-red", "stage1.u_fact.event.json"), nar)
    shutil.copy(os.path.join(t, "narrative", "examples-red", "stage1.missing_key.event.json"), nar)
    run_gate("RED", "event with evidence U and a missing string key -> narrative.lint_event fails", ["--type", "text-loc"], 1, "red",
             extra=lambda: [] if checks_by_id()["narrative.lint_event"]["status"] == "fail" else ["lint_event did not fail"])
    for f in os.listdir(nar):
        os.unlink(os.path.join(nar, f))
    for f in os.listdir(os.path.join(t, "narrative", "examples")):
        if f.endswith(".event.json"):
            shutil.copy(os.path.join(t, "narrative", "examples", f), nar)
    for f in ("events.csv", "tag.csv", "tutorial.csv"):
        shutil.copy(os.path.join(t, "narrative", "examples", "strings", f), os.path.join(repo, "content", "loc", f))
    write_review()
    run_gate("GREEN*", "3 example events + their strings + a fresh other-vendor review -> lint_event and check_strings pass (incomplete: planned)",
             tl, 3, "incomplete",
             extra=lambda: [] if checks_by_id()["narrative.lint_event"]["status"] == "pass"
             and checks_by_id()["loc.check_strings"]["status"] == "pass" else ["a check did not pass"])
    shutil.rmtree(nar)
    for f in ("events.csv", "tag.csv", "tutorial.csv"):
        os.unlink(os.path.join(repo, "content", "loc", f))

    rg.head("Мини-DoD только из готовых проверок: зелёный")
    mini_args = ["--type", "text-loc", "--dod-dir", mini]
    run_gate("GREEN", "all checks pass -> green, exit 0", mini_args, 0, "green",
             extra=lambda: [] if os.path.isfile(os.path.join(ev(), "loc_report.json")) and os.path.isdir(os.path.join(ev(), "pseudo"))
             else ["no loc_report.json / pseudo"])
    stop("GREEN", "green manifest -> agent may stop", "allow")
    stop("GREEN", "green manifest, Codex prints {}", "allow", vendor="codex")

    sg.head("Обходы")
    write(ui, "ui.menu.extra,Main menu button,button,16,Extra,Ещё,,,,,,,ai_translated,ai_draft,review,,\n", "a")
    stop("RED", "file edited after the gate run", "block", code="stale_tree")
    run_gate("GREEN", "rerun after the edit", mini_args, 0, "green")
    write(os.path.join(ev(), "loc_report.json"), '{"status": "pass"}')
    stop("RED", "evidence file rewritten by hand", "block", code="evidence_changed")
    run_gate("GREEN", "rerun restores evidence", mini_args, 0, "green")
    mini_path = os.path.join(mini, "text-loc.json")
    d = json.load(open(mini_path))
    d["checks"][0]["title"] += " (weakened)"
    write(mini_path, json.dumps(d, ensure_ascii=False, indent=2))
    stop("RED", "DoD file changed after the run", "block", code="stale_dod")
    run_gate("GREEN", "rerun with the changed DoD", mini_args, 0, "green")
    write(os.path.join(repo, ".task.json"), json.dumps({"task": "101", "type": "design-data"}))
    stop("RED", ".task.json (from claim.py) says design-data, manifest is text-loc", "block", code="wrong_type")
    run_gate("RED", "gate refuses a type that contradicts .task.json (usage error)", mini_args, 2)
    os.unlink(os.path.join(repo, ".task.json"))
    write(os.path.join(ev(), "manifest.json"), '{"overall": "green"}')
    stop("RED", "hand-written manifest", "block", code="bad_manifest")
    run_gate("GREEN", "rerun", mini_args, 0, "green")
    run_gate("RED", "--only gives a partial manifest (exit 3)", mini_args + ["--only", "loc.check_strings"], 3)
    stop("RED", "partial manifest blocks", "block", code="partial")
    run_gate("GREEN", "rerun without --only", mini_args, 0, "green")

    sg.head("Тип задачи обязателен: .task.json или метка issue")
    stop("RED", "--require-task-json, no .task.json -> no_task_json", "block", flags=["--require-task-json"], code="no_task_json")
    write(os.path.join(repo, ".task.json"), json.dumps({"task": "101", "type": "text-loc"}))
    run_gate("GREEN", ".task.json written (as claim.py would); rerun", mini_args, 0, "green")
    stop("GREEN", "--require-task-json with .task.json type text-loc -> allow", "allow", flags=["--require-task-json"])
    lab_env = dict(fake_env, FAKE_GH_LABELS="type:legal,prio:high")
    stop("RED", "fake gh: issue label type:legal contradicts .task.json -> label_mismatch", "block",
         flags=["--require-task-json", "--check-issue-label"], code="label_mismatch", env=lab_env)
    stop("RED", "fake gh fails (no login) -> label_unavailable, fail closed", "block",
         flags=["--require-task-json", "--check-issue-label"], code="label_unavailable", env=dict(fake_env, FAKE_GH_MODE="fail"))
    stop("GREEN", "fake gh: label type:text-loc agrees -> allow", "allow",
         flags=["--require-task-json", "--check-issue-label"], env=dict(fake_env, FAKE_GH_LABELS="type:text-loc"))
    os.unlink(os.path.join(repo, ".task.json"))
    run_gate("GREEN", "rerun without .task.json", mini_args, 0, "green")
    stop("GREEN", "no .task.json but issue label type:text-loc -> the label is the type, allow", "allow",
         flags=["--require-task-json", "--check-issue-label"], env=dict(fake_env, FAKE_GH_LABELS="type:text-loc"))
    stop("RED", "no .task.json, label type:design-data -> wrong_type", "block",
         flags=["--require-task-json", "--check-issue-label"], code="wrong_type", env=dict(fake_env, FAKE_GH_LABELS="type:design-data"))

    # ---------- design-data and scope ----------
    rg.head("design-data: проверка через venv (jsonschema), другая ветка")
    task_branch("task/102-runt", "102")
    os.makedirs(os.path.join(repo, "content", "traits"))
    shutil.copy(os.path.join(t, "content", "examples", "red", "fat.trait.json"), os.path.join(repo, "content", "traits", "fat.trait.json"))
    run_gate("RED", "planted trait defects -> content.lint fails", ["--type", "design-data"], 1, "red")
    os.unlink(os.path.join(repo, "content", "traits", "fat.trait.json"))
    shutil.copy(os.path.join(t, "content", "examples", "green", "runt.trait.json"), os.path.join(repo, "content", "traits", "runt.trait.json"))
    write_review()
    run_gate("GREEN*", "trait fixed + review.json: content.lint passes, planned checks remain -> incomplete",
             ["--type", "design-data", "--agent-vendor", "claude"], 3, "incomplete",
             extra=lambda: [] if checks_by_id()["content.lint"]["status"] == "pass" else ["content.lint did not pass"])

    rg.head("Нет «покупки гейта»: изменённые файлы должны входить в applies_to выбранного типа")
    write(os.path.join(repo, "content", "art", "new_pig.json"), '{"id": "pig.new"}\n')
    run_gate("RED", "art file in a design-data task -> gate.scope red", ["--type", "design-data"], 1, "red",
             extra=lambda: [] if "gate.scope" in manifest()["red"] else ["gate.scope not red"])
    run_gate("RED", "critic's case: art change gated as legal (0 ready checks) -> gate.scope red, not incomplete",
             ["--type", "legal"], 1, "red",
             extra=lambda: [] if checks_by_id()["gate.scope"]["detail"]["outside"] == ["content/art/new_pig.json", "content/traits/runt.trait.json"]
             else ["outside list wrong: %s" % checks_by_id()["gate.scope"]["detail"]["outside"]])
    stop("RED", "shipped hook flags (--accept-incomplete --require-task-json) still block the legal-type manifest", "block",
         flags=["--accept-incomplete"], code="red")
    os.unlink(os.path.join(repo, "content", "art", "new_pig.json"))
    os.rmdir(os.path.join(repo, "content", "art"))
    tr = os.path.join(repo, "content", "loc", "traits.csv")
    write(tr, "traits.runt.flavor,Trait flavor,flavor,80,Always first at the trough.,Всегда первый у кормушки.,,,,,,,ai_translated,ai_draft,draft,,\n", "a")
    run_gate("RED", "trait + its string row, --type design-data only -> gate.scope red (content/loc is text-loc)",
             ["--type", "design-data"], 1, "red", extra=lambda: [] if "gate.scope" in manifest()["red"] else ["gate.scope not red"])
    write(os.path.join(repo, ".task.json"), json.dumps({"task": "102", "type": "design-data,text-loc", "agent_vendor": "claude"}))
    write_review()
    run_gate("GREEN*", "--type text-loc,design-data (order differs from .task.json): scope passes, checks of both DoDs run",
             ["--type", "text-loc,design-data"], 3, "incomplete",
             extra=lambda: [] if {"content.lint", "loc.check_strings", "gate.scope"} <= {i for i, c in checks_by_id().items()
                                                                                         if c["status"] == "pass"}
             and manifest()["types"] == ["text-loc", "design-data"] else ["multi-type manifest wrong"])
    stop("GREEN", "two types, .task.json agrees, --accept-incomplete -> allow", "allow", flags=["--accept-incomplete", "--require-task-json"])
    os.unlink(os.path.join(repo, ".task.json"))

    rg.head("Хозяева файлов (owns): спеку модели, пороги и бюджеты нельзя провести чужим типом")
    task_branch("task/105-art-shop", "105")
    spec = "tools/assets/data/breeds/yorkshire.json"
    write(os.path.join(repo, spec), '{"id": "yorkshire", "body": {"leg_ratio": 0.30}}\n')
    write(os.path.join(repo, "progress.md"), "- 105: legs\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "105: breed spec")
    run_gate("RED", "verify-tools case 3c: breed spec gated as code -> gate.scope red (outside code, owned by asset-3d)",
             ["--type", "code"], 1, "red", extra=want_owned(spec, "asset-3d"))
    run_gate("RED", "breed spec gated as tooling (tooling covers tools/**) -> owned by asset-3d, red",
             ["--type", "tooling", "--only", "gate.scope"], 1, "red", extra=want_owned(spec, "asset-3d"))
    task_branch("task/106-loosen", "106")
    th = "tools/anim/anim-thresholds.json"
    write(os.path.join(repo, th), '{"foot_slide_cm_max": 20.0}\n')
    run_gate("RED", "verify-tools case 4: thresholds loosened in an animation task -> owned by tooling, red",
             ["--type", "animation"], 1, "red", extra=want_owned(th, "tooling"))
    os.unlink(os.path.join(repo, th))
    bud = "tools/assets/data/budgets.json"
    write(os.path.join(repo, bud), '{"pig.adult": {"tris_max": 99999}}\n')
    run_gate("RED", "tri budget raised in an asset-3d task -> budgets.json owned by tooling, red",
             ["--type", "asset-3d"], 1, "red", extra=want_owned(bud, "tooling"))
    run_gate("RED", "the same with --type asset-3d,tooling: scope passes (C must accept the tooling part); other checks decide",
             ["--type", "asset-3d,tooling", "--only", "gate.scope"], 1, "red",
             extra=lambda: [] if checks_by_id()["gate.scope"]["status"] == "pass" else ["scope not pass: %s" % scope_detail()])

    rg.head("code: встроенная проверка progress.md")
    task_branch("task/103-sim-fix", "103")
    write(os.path.join(repo, "sim", "Core", "Clock.cs"), "// fix\n")
    run_gate("RED", "code task without a progress.md entry", ["--type", "code"], 1, "red",
             extra=lambda: [] if "repo.progress_updated" in manifest()["red"] else ["progress check not red"])
    write(os.path.join(repo, "progress.md"), "- 103: clock fix\n")
    run_gate("RED", "progress.md written: builtin passes, attachments still missing", ["--type", "code"], 1, "red",
             extra=lambda: [] if "repo.progress_updated" not in manifest()["red"] else ["progress check still red"])
    run_gate("RED", "unknown task type -> usage error", ["--type", "marketing"], 2)

    # ---------- Unity CLI error policy with a fake unity ----------
    rg.head("Политика ошибок Unity CLI (AGENTS.md): фальшивый unity в PATH, настоящий Unity не запускается")
    task_branch("task/104-unity", "104")
    write(os.path.join(repo, "game", "Assets", "Scripts", "Pig.cs"), "// change\n")
    sc = os.path.join(tmp, "unity-scenario.json")
    uargs = ["--type", "code", "--dod-dir", dod_unity]

    def unity_case(kind, title, scenario, want_exit, want_overall, want_calls, want_status, needle=None):
        write(sc, json.dumps(scenario))
        uenv = dict(fake_env, FAKE_UNITY_SCENARIO=sc)

        def extra():
            calls = json.load(open(sc)).get("calls", [])
            c = checks_by_id()["unity.recompile_strict"]
            pr = []
            if calls != want_calls:
                pr.append("calls %s, expected %s" % (calls, want_calls))
            if c["status"] != want_status:
                pr.append("check status %s, expected %s" % (c["status"], want_status))
            if needle and needle not in (c.get("reason") or ""):
                pr.append("reason lacks %r" % needle)
            return pr
        run_gate(kind, title, uargs, want_exit, want_overall, extra=extra, env=uenv,
                 note=lambda: "fake unity calls: %s" % json.load(open(sc)).get("calls", []))

    R, S = "recompile --strict", "status --until-ready"
    unity_case("RED", "exit 18 (modal dialog) -> needs_human, exit 4, command NOT repeated",
               {"recompile": [{"exit": 18, "code": "COMMAND_BLOCKED_BY_DIALOG"}]}, 4, "needs_human", [R], "needs_human", "Do not rerun")
    stop("RED", "needs_human manifest -> continue:false at once (no rerun request), even on a fresh turn", "give_up", code="needs_human")
    stop("RED", "codex: same answer", "give_up", vendor="codex", code="needs_human")
    st = json.load(open(os.path.join(ev(), "stop_gate_state.json")))
    if not st.get("needs_human") or st.get("consecutive_blocks") != 0:
        sg.bad += 1
        sg.lines.append("RESULT: UNEXPECTED - state %s" % st)
    unity_case("RED", "exit 6 with errors[0].code OPEN_BLOCKED_BY_DIALOG_SAFE_MODE -> needs_human (string prefix rule)",
               {"recompile": [{"exit": 6, "code": "OPEN_BLOCKED_BY_DIALOG_SAFE_MODE"}]}, 4, "needs_human", [R], "needs_human")
    unity_case("RED", "exit 3 (not signed in) -> needs_human", {"recompile": [{"exit": 3, "code": "NOT_SIGNED_IN"}]}, 4,
               "needs_human", [R], "needs_human", "not signed in")
    unity_case("GREEN", "exit 12 once -> unity status --until-ready, then one retry passes -> green",
               {"recompile": [{"exit": 12, "code": "NO_INSTANCES"}, {"exit": 0}], "status": [{"exit": 0}]}, 0, "green",
               [R, S, R], "pass")
    stop("GREEN", "green after a retried Unity call -> allow", "allow")
    unity_case("RED", "exit 17 every time -> 2 retries (3 calls, 2 until-ready), then red",
               {"recompile": [{"exit": 17, "code": "EDITOR_BUSY"}] * 5, "status": [{"exit": 0}] * 5}, 1, "red",
               [R, S, R, S, R], "fail", "after 2 retries")
    unity_case("RED", "exit 12, then until-ready itself hits a dialog (6 + OPEN_BLOCKED_BY_DIALOG) -> needs_human, no rerun",
               {"recompile": [{"exit": 12}], "status": [{"exit": 6, "code": "OPEN_BLOCKED_BY_DIALOG"}]}, 4, "needs_human",
               [R, S], "needs_human")
    unity_case("RED", "exit 8 (tests or compile failed) -> red at once, no retry",
               {"recompile": [{"exit": 8, "code": "COMPILE_FAILED"}]}, 1, "red", [R], "fail")

    # ---------- real hook commands ----------
    sg.head("Настоящие команды хуков из .claude/settings.json и tools/harness/codex-hooks.json")
    task_branch("task/101-tag-strings-2", "101")

    def real_hook(kind, title, cfg, cwd, want, extra_env=None):
        cmd = json.load(open(os.path.join(repo, cfg)))["hooks"]["Stop"][0]["hooks"][0]["command"]
        payload = json.dumps({"session_id": "t", "cwd": cwd, "hook_event_name": "Stop", "stop_hook_active": False})
        p = sh(["/bin/sh", "-c", cmd], cwd, stdin=payload, env=dict(os.environ, **(extra_env or {})))
        out = p.stdout.strip()
        got = "block" if '"decision": "block"' in out else "allow"
        problems = [] if (got == want and p.returncode == 0) else ["got %s exit %d, expected %s" % (got, p.returncode, want)]
        sg.step(kind, title, "sh -c '<command from %s>'" % cfg, p, not problems, problems, ["stdout: " + (out[:300] or "(empty)")])

    write(ui, "ui.menu.more,Main menu button,button,16,More,Ещё раз,,,,,,,ai_translated,ai_draft,review,,\n", "a")
    real_hook("RED", "Claude command blocks: changes, no .task.json", ".claude/settings.json", repo, "block", {"CLAUDE_PROJECT_DIR": repo})
    write(os.path.join(repo, ".task.json"), json.dumps({"task": "101", "type": "text-loc"}))
    real_hook("RED", "Claude command blocks: .task.json, manifest stale or missing", ".claude/settings.json", repo, "block", {"CLAUDE_PROJECT_DIR": repo})
    real_hook("RED", "Codex command ($(git rev-parse --show-toplevel)) blocks the same task", "tools/harness/codex-hooks.json", repo, "block")
    real_hook("GREEN", "Codex command outside any repo prints {} and exits 0", "tools/harness/codex-hooks.json", nongit, "allow")
    run_gate("GREEN", "final run with the mini DoD", mini_args, 0, "green")
    real_hook("GREEN", "Claude command allows after a green run", ".claude/settings.json", repo, "allow", {"CLAUDE_PROJECT_DIR": repo})
    real_hook("GREEN", "Codex command allows after a green run", "tools/harness/codex-hooks.json", repo, "allow")

    stamp = "# date_utc %s, host %s, system python3 %s for the gate (%s), tools venv %s\n# repo: %s\n# temp repo %s (%s)" % (
        dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), platform.node(),
        sh([SYS_PY, "--version"], tmp).stdout.strip(), SYS_PY, sys.executable, how, repo, "kept" if a.keep else "deleted")
    os.makedirs(a.logs, exist_ok=True)
    for lg in (rg, sg):
        with open(os.path.join(a.logs, lg.name + ".log"), "w", encoding="utf-8") as f:
            f.write("# red/green scenario of %s (tools/tests/test_harness.py)\n%s\n" % (lg.name, stamp))
            f.write("\n".join(lg.lines).replace(repo + "/", "<repo>/").replace(repo, "<repo>").replace(tmp, "<tmp>") + "\n")
            f.write("\n# %s: %d steps, %d unexpected\n" % (lg.name, lg.n, lg.bad))
    if not a.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({"tool": "test_harness", "status": "pass" if not (rg.bad or sg.bad) else "fail",
                      "run_gate": {"steps": rg.n, "unexpected": rg.bad}, "stop_gate": {"steps": sg.n, "unexpected": sg.bad}}))
    return 1 if rg.bad or sg.bad else 0


if __name__ == "__main__":
    sys.exit(main())
