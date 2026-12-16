#!/usr/bin/env python3
"""migrate_toolkit.py - copy the research toolkit into the game repo layout (ADR-007) and check every path.

  python3 toolkit/tools/migrate/migrate_toolkit.py --target <dir> [--check] [--report out.json] [--overwrite]
  python3 toolkit/tools/migrate/migrate_toolkit.py --target <dir> --check-only     # check an existing target
  python3 tools/migrate/migrate_toolkit.py --target . --check-only                  # same, inside the game repo
  python3 toolkit/tools/migrate/migrate_toolkit.py --plan                           # print the file map, copy nothing

The map is tools/migrate/path-map.json (rules tried in order, first match wins; null = not migrated).
Copy step: every toolkit file goes to its game-repo path. Shipped text files (rewrite.shipped globs: Markdown,
DoD JSON, hook configs) get toolkit paths rewritten to game-repo paths ("toolkit/skills/death-clip/lint_deathclip.py"
-> "tools/anim/deathclip/lint_deathclip.py"; toolkit/evidence/... -> a citation of the research repo). Code is
copied byte for byte. mode merge-json deep-merges hook configs into an existing .claude/settings.json.
(The Codex Stop hook is not migrated into the repo: tools/harness/codex-hooks.json is a template for $CODEX_HOME/hooks.json.)
A file that already exists in the target with other content is a conflict (exit 1) unless --overwrite.
Check step (--check): in every shipped file of the target,
  - each path under check.roots (tools/, content/schemas/, docs/cards/, .claude/skills/, ...) must exist,
    unless listed in check.planned (reported as planned);
  - DoD commands: {tools}/x and {repo}/x are resolved the same way;
  - no toolkit/ path may remain outside a line containing citation_prefix from the path map;
  - relative Markdown links must resolve.
Run it only into a scratch dir or a fresh branch worktree of the game repo (bootstrap card), never over a
working copy with unsaved work.
Exit codes: 0 copied and (with --check) every path resolves; 1 misses, conflicts or unmapped toolkit files;
2 usage error. Stdlib only.
"""
import argparse
import fnmatch
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLKIT = os.path.dirname(os.path.dirname(HERE))  # toolkit/tools/migrate -> toolkit
PATH_CHARS = r"[A-Za-z0-9_.\-/]"


def glob_to_regex(glob):
    """** = any path (also empty, swallowing one '/'), * = one segment; every wildcard is a capture group."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out += "(?:(.*)/)?"
            i += 3
        elif glob.startswith("**", i):
            out += "(.*)"
            i += 2
        elif glob[i] == "*":
            out += "([^/]*)"
            i += 1
        else:
            out += re.escape(glob[i])
            i += 1
    return re.compile("^" + out + "$")


def fill(template, groups):
    return re.sub(r"\{(\d+)\}", lambda m: groups[int(m.group(1)) - 1] or "", template).replace("//", "/").rstrip("/")


def source_path(toolkit, rel, pm):
    """Real file of a toolkit-relative path: normally toolkit/<rel>, or the "external" entry of the path map."""
    ext = pm.get("external", {}).get(rel)
    if ext and os.path.isabs(ext):
        raise SystemExit("external must be relative: %s" % rel)
    return os.path.normpath(os.path.join(toolkit, ext)) if ext else os.path.join(toolkit, rel)


def plan(pm, toolkit):
    """Return (entries, unmapped): entries = [(src_rel, [dst_rel...], mode, rule_index)]."""
    rules = [(glob_to_regex(r["from"]), r) for r in pm["rules"]]
    entries, unmapped = [], []
    rels = []
    for root, dirs, files in os.walk(toolkit):
        dirs.sort()
        for n in sorted(files):
            rels.append(os.path.relpath(os.path.join(root, n), toolkit).replace(os.sep, "/"))
    # Files that live outside toolkit/ (trusted tools/toolkit/ of the research repo, SI-05): path-map "external".
    ext = pm.get("external", {})
    for r in sorted(ext):
        if os.path.isfile(source_path(toolkit, r, pm)):
            rels.append(r)
        else:
            print("WARN external %s -> %s: file not found, skipped" % (r, ext[r]), file=sys.stderr)
    for rel in rels:
        for idx, (rx, r) in enumerate(rules):
            m = rx.match(rel)
            if not m:
                continue
            to = r["to"]
            if to is None:
                break
            tos = to if isinstance(to, list) else [to]
            entries.append((rel, [fill(t, m.groups()) for t in tos], r.get("mode", "copy"), idx))
            break
        else:
            unmapped.append(rel)
    return entries, unmapped


def is_shipped(dst, pm):
    return any(fnmatch.fnmatch(dst, g) or (g.startswith("**/") and fnmatch.fnmatch(dst, g[3:]))
               for g in pm["rewrite"]["shipped"])


def build_lookup(entries):
    """File and directory lookup: toolkit path -> first game path. Directories only when unambiguous."""
    files = {src: dsts[0] for src, dsts, _m, _i in entries}
    dirs, bad = {}, set()
    for src, dst in files.items():
        parts = src.split("/")
        for k in range(1, len(parts)):
            d, rest = "/".join(parts[:k]), "/".join(parts[k:])
            cand = dst[: -len(rest) - 1] if dst.endswith("/" + rest) else None
            if cand is None or (d in dirs and dirs[d] != cand):
                bad.add(d)
            else:
                dirs.setdefault(d, cand)
    for d in bad:
        dirs.pop(d, None)
    return files, dirs


def rewrite_text(text, files, dirs, pm):
    """Rewrite toolkit paths in one shipped file. Returns (text, [(old, new)])."""
    cite = pm["citation_prefix"]
    bare = pm["rewrite"]["bare_roots"]
    changes = []

    def resolve(path):
        p = path.rstrip("/.,:;)")
        tail = path[len(p):]
        if p.startswith("evidence/") or p == "evidence":
            return cite + "toolkit/" + p + tail
        if p in files:
            return files[p] + tail
        if p in dirs:
            return dirs[p] + tail
        return None

    def sub_toolkit(m):
        old = m.group(0)
        new = resolve(m.group(1))
        if new is None:
            return old
        changes.append((old, new))
        return new

    # toolkit/<path>, except inside a citation that already names the research repo
    out_lines = []
    for line in text.split("\n"):
        if cite in line and "toolkit/" in line:
            out_lines.append(line)
            continue
        line = re.sub(r"(?<![A-Za-z0-9_\-/.])toolkit/(%s+)" % PATH_CHARS, sub_toolkit, line)

        def sub_bare(m):
            old = m.group(1)
            new = resolve(old)
            if new is None or new == old:
                return m.group(0)
            changes.append((old, new))
            return m.group(0)[: m.start(1) - m.start(0)] + new

        line = re.sub(r"(?:^|(?<=[\s`'\"(\[]))((?:%s)%s*)" % ("|".join(re.escape(b) for b in bare), PATH_CHARS),
                      sub_bare, line)
        out_lines.append(line)
    return "\n".join(out_lines), changes


def deep_merge(base, extra):
    for k, v in extra.items():
        if k in base and isinstance(base[k], dict) and isinstance(v, dict):
            deep_merge(base[k], v)
        elif k in base and isinstance(base[k], list) and isinstance(v, list):
            for item in v:
                if item not in base[k]:
                    base[k].append(item)
        else:
            base[k] = v
    return base


def copy_all(entries, toolkit, target, pm, overwrite, files, dirs):
    log, conflicts, rewrites = [], [], {}
    for src, dsts, mode, _idx in entries:
        sp = source_path(toolkit, src, pm)
        for dst in dsts:
            dp = os.path.join(target, dst)
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            if mode == "merge-json":
                new = json.load(open(sp, encoding="utf-8"))
                if os.path.isfile(dp):
                    try:
                        cur = json.load(open(dp, encoding="utf-8"))
                    except ValueError:
                        conflicts.append({"dst": dst, "why": "existing file is not JSON; cannot merge"})
                        continue
                    new = deep_merge(cur, new)
                    action = "merged"
                else:
                    action = "created"
                data = (json.dumps(new, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            else:
                data = open(sp, "rb").read()
                action = "copied"
                if is_shipped(dst, pm):
                    try:
                        txt, ch = rewrite_text(data.decode("utf-8"), files, dirs, pm)
                    except UnicodeDecodeError:
                        ch = []
                    if ch:
                        data = txt.encode("utf-8")
                        rewrites[dst] = ch
                        action = "copied+rewritten(%d)" % len(ch)
                if os.path.isfile(dp) and open(dp, "rb").read() != data:
                    if not overwrite:
                        conflicts.append({"dst": dst, "why": "exists with other content (use --overwrite)"})
                        continue
                    action += "+overwrote"
            with open(dp, "wb") as f:
                f.write(data)
            if os.access(sp, os.X_OK):
                os.chmod(dp, 0o755)
            log.append({"src": src, "dst": dst, "action": action})
    return log, conflicts, rewrites


REF_RE = None


def check_target(target, pm):
    roots = pm["check"]["roots"]
    planned = pm["check"]["planned"]
    setup = pm["check"].get("setup", {})
    global REF_RE
    REF_RE = re.compile(r"(?<![A-Za-z0-9_\-/.{}])((?:%s)%s*)" % ("|".join(re.escape(r) for r in roots), PATH_CHARS))
    misses, planned_hits, checked = [], [], 0
    shipped = []
    for root, dirs, names in os.walk(target):
        dirs[:] = [d for d in dirs if d not in (".git", ".evidence", "__pycache__", ".venv", "node_modules")]
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), target).replace(os.sep, "/")
            if is_shipped(rel, pm):
                shipped.append(rel)
    for rel in sorted(shipped):
        try:
            with open(os.path.join(target, rel), encoding="utf-8") as source:
                text = source.read()
        except UnicodeDecodeError:
            continue
        if rel.endswith(".json"):
            text = text.replace("{tools}/", "tools/").replace("{repo}/", "")
        for ln, line in enumerate(text.split("\n"), 1):
            for m in re.finditer(r"(?<![A-Za-z0-9_\-/.])toolkit/%s*" % PATH_CHARS, line):
                if pm["citation_prefix"] in line:
                    continue
                misses.append({"file": rel, "line": ln, "ref": m.group(0), "why": "toolkit path in a shipped file"})
            for m in REF_RE.finditer(line):
                ref = m.group(1).rstrip("/.,:;)")
                end = m.end(1)
                if end < len(line) and line[end] in "<{*$":  # placeholder: tools/dod/<type>.json
                    ref = ref.rsplit("/", 1)[0] if "/" in ref else ref
                if not ref or ref in roots:
                    continue
                checked += 1
                if os.path.exists(os.path.join(target, ref)):
                    continue
                if ref in setup or any(ref.startswith(p.rstrip("/") + "/") for p in setup):
                    planned_hits.append({"file": rel, "line": ln, "ref": ref, "planned": "setup: " + setup.get(ref, next(
                        (v for k, v in setup.items() if ref.startswith(k + "/")), ""))})
                    continue
                if ref in planned or any(ref.startswith(p.rstrip("/") + "/") for p in planned):
                    planned_hits.append({"file": rel, "line": ln, "ref": ref, "planned": planned.get(ref, "")})
                    continue
                misses.append({"file": rel, "line": ln, "ref": ref, "why": "path does not exist in the target"})
            if rel.endswith(".md"):
                for m in re.finditer(r"\]\(([^)\s]+)\)", line):
                    link = m.group(1).split("#")[0]
                    if not link or re.match(r"^[a-z]+:", link) or link.startswith("/") or any(c in link for c in "<{*$"):
                        continue
                    checked += 1
                    if not os.path.exists(os.path.normpath(os.path.join(target, os.path.dirname(rel), link))):
                        misses.append({"file": rel, "line": ln, "ref": link, "why": "relative Markdown link does not resolve"})
    return {"shipped_files": len(shipped), "refs_checked": checked, "misses": misses, "planned": planned_hits}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", help="scratch dir or fresh worktree of the game repo")
    ap.add_argument("--toolkit", default=TOOLKIT, help="toolkit dir (default: the toolkit this script lives in)")
    ap.add_argument("--map", default=os.path.join(HERE, "path-map.json"))
    ap.add_argument("--check", action="store_true", help="after copying, verify every path in shipped files")
    ap.add_argument("--check-only", action="store_true", help="do not copy; only check an existing target")
    ap.add_argument("--plan", action="store_true", help="print the file map and unmapped files; copy nothing")
    ap.add_argument("--overwrite", action="store_true", help="replace target files that differ")
    ap.add_argument("--report", help="write the JSON report here too")
    a = ap.parse_args()
    pm = json.load(open(a.map, encoding="utf-8"))
    toolkit = os.path.abspath(a.toolkit)
    if a.check_only and not a.plan:
        # Check an existing target only. No copy, so no toolkit walk and no 'outside the toolkit' guard: inside the
        # game repo this script lives in tools/migrate/ and its default --toolkit is the repo itself
        # (`python3 tools/migrate/migrate_toolkit.py --target . --check-only`, wf3 verify-cards must_fix 2).
        entries, unmapped = [], []
    else:
        entries, unmapped = plan(pm, toolkit)
    report = {"tool": "migrate_toolkit", "toolkit": toolkit, "map": os.path.abspath(a.map),
              "files_mapped": len(entries), "targets": sum(len(d) for _s, d, _m, _i in entries), "unmapped": unmapped}
    if a.plan:
        report["plan"] = [{"src": s, "dst": d, "mode": m} for s, d, m, _i in entries]
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1 if unmapped else 0
    if not a.target:
        print(json.dumps({"tool": "migrate_toolkit", "error": "--target is required (or --plan)"}))
        return 2
    target = os.path.abspath(a.target)
    if not a.check_only and (target == toolkit or target.startswith(toolkit + os.sep) or toolkit.startswith(target + os.sep)):
        print(json.dumps({"tool": "migrate_toolkit", "error": "target must be outside the toolkit: %s" % target}))
        return 2
    report["target"] = target
    ok = not unmapped
    if not a.check_only:
        os.makedirs(target, exist_ok=True)
        files, dirs = build_lookup(entries)
        log, conflicts, rewrites = copy_all(entries, toolkit, target, pm, a.overwrite, files, dirs)
        by_action = {}
        for x in log:
            k = x["action"].split("(")[0]
            by_action[k] = by_action.get(k, 0) + 1
        report.update(copied=len(log), by_action=by_action, conflicts=conflicts,
                      rewrites={k: [{"old": o, "new": n} for o, n in v] for k, v in rewrites.items()}, log=log)
        ok = ok and not conflicts
    if a.check or a.check_only:
        chk = check_target(target, pm)
        report["check"] = chk
        ok = ok and not chk["misses"]
    report["status"] = "pass" if ok else "fail"
    summary = {k: report.get(k) for k in ("status", "files_mapped", "targets", "copied", "by_action")}
    summary["unmapped"] = len(unmapped)
    summary["conflicts"] = len(report.get("conflicts", []))
    summary["rewritten_files"] = len(report.get("rewrites", {}))
    if "check" in report:
        summary.update(shipped_files=report["check"]["shipped_files"], refs_checked=report["check"]["refs_checked"],
                       misses=len(report["check"]["misses"]), planned=len(report["check"]["planned"]))
    report["summary"] = summary
    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))
    for u in unmapped:
        print("UNMAPPED %s" % u)
    for c in report.get("conflicts", []):
        print("CONFLICT %s: %s" % (c["dst"], c["why"]))
    for x in report.get("check", {}).get("misses", []):
        print("MISS %s:%s %s (%s)" % (x["file"], x["line"], x["ref"], x["why"]))
    for x in report.get("check", {}).get("planned", []):
        print("PLANNED %s:%s %s (%s)" % (x["file"], x["line"], x["ref"], x["planned"]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
