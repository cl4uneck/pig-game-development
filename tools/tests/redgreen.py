#!/usr/bin/env python3
"""redgreen.py - run the red (planted violation) and green (clean fixture) cases of every validator and log them.

  <tools venv python> tools/tests/redgreen.py [--cases tools/tests/cases.json] [--logs <dir>] [--only check_strings]

Each case in cases.json: {tool, name, kind: help|red|green|calib, argv, expect_exit,
expect_codes: [codes that must appear in summary.codes], forbid_codes: [...],
expect_json: [{path: "a.b.0.c", approx: x, tol: t} | {path, equals}]}.
argv placeholders: {py} this python (tools venv), {tools}, {fx} tests/fixtures, {gen} generated binary fixtures, {tmp} scratch,
{schemas} content schemas, {narrative} event linter dir, {locex} localization examples, {deathclip} death-clip linter dir
(resolved for the research toolkit layout and for the game repo layout, so the same cases run in both).
Text tools: "output": "text" skips the JSON parse; "expect_stdout": [substrings] must appear in stdout.
Writes <logs>/<tool>.log (red cases first, then green). Exit 0 when every case met its expectation, else 1.
"""
import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ORDER = {"help": 0, "red": 1, "calib": 2, "green": 3}


def get_path(data, path):
    cur = data
    for p in path.split("."):
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    return cur


def compact(out, limit=40):
    try:
        data = json.loads(out)
    except ValueError:
        lines = out.strip().splitlines()
        return lines[:limit]
    lines = ["status=%s summary=%s" % (data.get("status"), json.dumps(data.get("summary"), ensure_ascii=False))]
    finds = data.get("findings")
    if finds is None and isinstance(data.get("files"), list):
        finds = [dict(x, file=f.get("file")) for f in data["files"] for x in f.get("findings", [])]
    for x in (finds or [])[:limit]:
        where = os.path.basename(str(x.get("file", ""))) + (":%s" % x["line"] if x.get("line") else "") + (" " + x["pointer"] if x.get("pointer") else "")
        lines.append("  %-7s %-22s %s %s %s" % (x.get("severity", ""), x.get("code", ""), where, x.get("key") or "", x.get("message", "")))
    if finds and len(finds) > limit:
        lines.append("  ... %d more" % (len(finds) - limit))
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default=os.path.join(HERE, "cases.json"))
    ap.add_argument("--logs", default=os.path.join(os.path.dirname(TOOLS), "evidence", "gates"))
    ap.add_argument("--only", action="append")
    a = ap.parse_args()
    cases = json.load(open(a.cases, encoding="utf-8"))["cases"]
    tmp = tempfile.mkdtemp(prefix="redgreen-")
    gen = os.path.join(tmp, "gen")
    root = os.path.dirname(TOOLS)
    if os.path.isdir(os.path.join(root, "skills")):  # research toolkit layout
        lay = {"schemas": os.path.join(TOOLS, "content", "schemas"), "narrative": os.path.join(root, "skills", "narrative-event"),
               "locex": os.path.join(root, "skills", "localization"), "deathclip": os.path.join(root, "skills", "death-clip")}
    else:  # game repo layout (ADR-007), after tools/migrate/migrate_toolkit.py
        lay = {"schemas": os.path.join(root, "content", "schemas"), "narrative": os.path.join(TOOLS, "narrative"),
               "locex": os.path.join(TOOLS, "loc"), "deathclip": os.path.join(TOOLS, "anim", "deathclip")}
    ctx = dict(lay, py=sys.executable, tools=TOOLS, fx=os.path.join(HERE, "fixtures"), gen=gen, tmp=tmp)
    gen_cmd = [sys.executable, os.path.join(HERE, "make_fixtures.py"), gen]
    gp = subprocess.run(gen_cmd, capture_output=True, text=True)
    os.makedirs(a.logs, exist_ok=True)
    tools = []
    for c in cases:
        if c["tool"] not in tools:
            tools.append(c["tool"])
    total_bad = 0
    summary = {}
    for tool in tools:
        if a.only and tool not in a.only:
            continue
        tc = sorted([c for c in cases if c["tool"] == tool], key=lambda c: ORDER[c["kind"]])
        log = ["# red/green run of %s" % tool,
               "# date_utc %s, host %s, python %s (%s)" % (dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                         platform.node(), platform.python_version(), sys.executable),
               "# cwd: toolkit/; fixtures: tools/tests/fixtures; generated binaries: %s (exit %d)"
               % (" ".join(gen_cmd).replace(os.path.dirname(TOOLS) + "/", ""), gp.returncode), ""]
        bad = 0
        for c in tc:
            argv = [x.format(**ctx) for x in c["argv"]]
            p = subprocess.run(argv, capture_output=True, text=True, cwd=os.path.dirname(TOOLS))
            problems = []
            if p.returncode != c["expect_exit"]:
                problems.append("exit %d, expected %d" % (p.returncode, c["expect_exit"]))
            codes = {}
            data = None
            for sub in c.get("expect_stdout", []):
                if sub not in p.stdout:
                    problems.append("stdout lacks %r" % sub)
            if c["kind"] != "help" and c.get("output") != "text":
                try:
                    data = json.loads(p.stdout)
                    codes = (data.get("summary") or {}).get("codes", {})
                except ValueError:
                    problems.append("stdout is not JSON")
            for code in c.get("expect_codes", []):
                if code not in codes:
                    problems.append("expected code %s not reported" % code)
            for code in c.get("forbid_codes", []):
                if code in codes:
                    problems.append("code %s must not appear" % code)
            for e in c.get("expect_json", []):
                try:
                    v = get_path(data, e["path"])
                    if "approx" in e and abs(v - e["approx"]) > e["tol"]:
                        problems.append("%s = %s, expected %s ± %s" % (e["path"], v, e["approx"], e["tol"]))
                    if "equals" in e and v != e["equals"]:
                        problems.append("%s = %r, expected %r" % (e["path"], v, e["equals"]))
                except (KeyError, IndexError, TypeError) as ex:
                    problems.append("%s missing (%s)" % (e["path"], ex))
            ok = not problems
            bad += 0 if ok else 1
            log.append("== %s %s: %s" % (c["kind"].upper(), c["name"], c.get("why", "")))
            log.append("$ " + " ".join(argv).replace(os.path.dirname(TOOLS) + "/", "").replace(tmp, "<tmp>"))
            log.append("exit %d (expected %d)%s" % (p.returncode, c["expect_exit"], "" if c["kind"] == "help" else ", codes %s" % json.dumps(codes, ensure_ascii=False)))
            if c["kind"] == "help":
                log.append("  " + (p.stdout.strip().splitlines() or [""])[0])
            elif c.get("output") == "text":
                log += ["  " + ln for ln in p.stdout.strip().splitlines()[:40]]
            else:
                log += compact(p.stdout)
            for e in c.get("expect_json", []):
                try:
                    log.append("  check %s = %s" % (e["path"], get_path(data, e["path"])))
                except Exception:
                    pass
            if p.stderr.strip():
                log.append("stderr: " + p.stderr.strip()[:500])
            log.append("RESULT: %s%s" % ("OK" if ok else "UNEXPECTED", "" if ok else " - " + "; ".join(problems)))
            log.append("")
        log.append("# %s: %d cases, %d unexpected" % (tool, len(tc), bad))
        with open(os.path.join(a.logs, tool + ".log"), "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
        summary[tool] = {"cases": len(tc), "unexpected": bad}
        total_bad += bad
    print(json.dumps({"tool": "redgreen", "status": "pass" if not total_bad else "fail", "summary": summary, "logs": a.logs}, indent=2))
    return 1 if total_bad else 0


if __name__ == "__main__":
    sys.exit(main())
