#!/usr/bin/env python3
"""build_models.py - build, check and document agent-made models (draft, toolkit 2026-12-09).

Prototype of tools/assets/build.py from the readiness review (6a, 3D step 2-3). Python 3 stdlib only.
Game repo (ADR-007 layout, after migrate_toolkit.py), from the repo root:

  python3 tools/assets/build_models.py --jobs tools/assets/data/jobs.models.json \
      --out .evidence/<task>/models --validator tools/node_modules/gltf-validator [--only id1,id2] [--skip-red]

Relative paths inside tools/assets/data/jobs.models.json (generator, --spec, --breed, palette,
budgets) are looked up next to the jobs file, then next to tools/assets/build_models.py, then in the cwd.

Per green job: Blender generator -> GLB, Khronos glTF-Validator, glb_lint.py (tris, size, pivot,
palette dE2000, materials, morph weights, nodes, geo_hash), 4-view TOON contact sheet, a second
build for determinism (geo_hash must match), one JSON report.
Per red job: a planted defect; the named rule must fail (red_ok) or the gate is broken.
Then lineup sheets. Exit code 0 only if every green job passes and every red job is caught;
exit 2 on a usage error (unknown --only id, zero green jobs ran).

Fail-closed rules (toolkit-fix 2026-12-09, after the toolkit-critic-tools review):
- `--python-exit-code 1` goes BEFORE `--python`: Blender reads arguments in order, and after the
  script the flag is not active, so a Python exception used to exit 0.
- Every step deletes its expected output first and must leave a fresh file behind; a missing or
  stale file fails the step whatever the exit code is.
- `--only` pulls in the green jobs a selected lineup needs; the summary records the filter, and a
  filtered run writes summary.partial.json, never summary.json.

Changed-only build (wf3 fix-residual-tools, the asset-3d gate passes the task's changed files):
  --changed <file> [<file> ...]  maps files to jobs: a spec (--spec/--breed json of a job) -> those jobs; a
  generator .py -> every job it generates; the jobs file, palette, budgets or any other .py (lib, render_sheet,
  build_models, checks) -> every green job. Then it adds the lineups that contain a selected job and ALL red jobs.
  A changed .json under data/ that no job uses -> exit 2 (add the asset to jobs.models.json). Other files
  (README, notes) are listed as ignored. The run writes summary.json with "changed" and "attachments".
contact_sheet.png shows only the changed assets (all green ones without --changed), front and 3/4, at about
320 px per asset (view size 320 x n, clamped to 512..3072). summary.json "attachments" lists contact_sheet.png and
sheets/<id>.png of every changed asset; run_gate makes them required attachments (report_attachments).
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

BLENDER = shutil.which("blender") or "/opt/homebrew/bin/blender"
# helpers live next to this script: game repo tools/assets/{render_sheet.py, checks/}; toolkit blender/ + ../checks/
HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS = next((d for d in (os.path.join(HERE, "checks"), os.path.join(HERE, "..", "checks"))
               if os.path.isfile(os.path.join(d, "glb_lint.py"))), os.path.join(HERE, "checks"))
GLB_LINT = os.path.abspath(os.path.join(CHECKS, "glb_lint.py"))
GLTF_VALIDATE = os.path.abspath(os.path.join(CHECKS, "gltf_validate.js"))
RENDER_SHEET = os.path.join(HERE, "render_sheet.py")


def run(cmd, log_path, env=None):
    t = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    dt = round(time.time() - t, 2)
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("$ " + ("PG_TEST_RAISE=%s " % env["PG_TEST_RAISE"] if env and env.get("PG_TEST_RAISE") else "") + " ".join(cmd) + "\n")
        f.write(p.stdout)
        f.write(p.stderr)
        f.write(f"\n# exit={p.returncode} seconds={dt}\n")
    return p.returncode, p.stdout, dt


def blender_cmd(script, args):
    # order matters: the exit-code flag must come before --python (Blender parses argv in order)
    return [BLENDER, "--background", "--factory-startup", "--python-exit-code", "1", "--python", script, "--"] + args


def fresh(path, t_start):
    """True if the step left a file at path that was written after the step started."""
    return os.path.isfile(path) and os.path.getsize(path) > 0 and os.path.getmtime(path) >= t_start - 1.0


def clear(path):
    if os.path.isfile(path):
        os.remove(path)


def resolver(jobs_path):
    """Relative job paths: next to the jobs file, then next to this script, then the cwd."""
    bases = [os.path.dirname(os.path.abspath(jobs_path)), HERE, os.getcwd()]

    def res(p):
        if os.path.isabs(p):
            return p
        for b in bases:
            c = os.path.normpath(os.path.join(b, p))
            if os.path.exists(c):
                return c
        return p  # leave it: the step fails and its log names the path
    return res


def job_args(args, res):
    return [res(x) if x.endswith((".json", ".py")) else x for x in args]


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def last_json_line(text):
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return None


def map_changed(J, jobs_path, res, pal, bud, files):
    """Changed files -> green job ids. Returns (info, error)."""
    real = os.path.realpath
    whole = {real(jobs_path), real(pal), real(bud)}
    spec_of, gen_of = {}, {}
    for job in J["green"]:
        for x in job["args"]:
            if x.endswith(".json"):
                spec_of.setdefault(real(res(x)), set()).add(job["id"])
        gen_of.setdefault(real(res(job["gen"])), set()).add(job["id"])
    data_dir = real(os.path.join(os.path.dirname(os.path.abspath(jobs_path))))
    all_ids = [j["id"] for j in J["green"]]
    checks_dir = real(os.path.join(os.path.dirname(os.path.abspath(__file__)), "checks")) + os.sep
    ids, why, ignored, unmapped = set(), {}, [], []
    if not files:
        return {"files": [], "ids": []}, "--changed got no files"
    for f in files:
        rf = real(f)
        hit = None
        if rf in whole:
            hit, reason = set(all_ids), "jobs file, palette or budgets"
        elif rf in spec_of:
            hit, reason = spec_of[rf], "spec"
        elif rf in gen_of:
            hit, reason = gen_of[rf], "generator"
        elif rf.endswith(".py") or rf.startswith(checks_dir):
            hit, reason = set(all_ids), "shared build code"
        elif rf.endswith(".json") and rf.startswith(data_dir + os.sep):
            unmapped.append(f)
            continue
        else:
            ignored.append(f)
            continue
        ids |= hit
        why[f] = reason
    info = {"files": list(files), "ids": [i for i in all_ids if i in ids], "why": why, "ignored": ignored,
            "unmapped": unmapped}
    if unmapped:
        return info, "changed spec file(s) used by no job in %s: %s" % (os.path.basename(jobs_path), unmapped)
    if not ids:
        return info, "no changed file maps to a job (ignored: %s)" % ignored
    return info, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--validator", required=True, help="path to node_modules/gltf-validator")
    ap.add_argument("--only", default="")
    ap.add_argument("--skip-red", action="store_true")
    ap.add_argument("--skip-lineups", action="store_true")
    ap.add_argument("--min-red", type=int, default=0,
                    help="the jobs file must hold at least this many red jobs (the DoD pins it, so a task cannot delete them)")
    ap.add_argument("--changed", nargs="*", default=None,
                    help="changed files (absolute or cwd-relative): build only the jobs they affect + their lineups + all reds")
    ap.add_argument("--no-contact-sheet", action="store_true",
                    help="skip <out>/contact_sheet.png (lineup of up to 16 green GLBs of this run; DoD asset-3d attachment)")
    a = ap.parse_args()
    J = json.load(open(a.jobs, encoding="utf-8"))
    res = resolver(a.jobs)
    pal, bud = res(J["palette"]), res(J["budgets"])
    out = os.path.abspath(a.out)
    a.validator = os.path.abspath(a.validator)
    only = set(filter(None, a.only.split(",")))
    known = {j["id"] for j in J["green"]} | {j["id"] for j in J["red"]} | {ln["id"] for ln in J["lineups"]}
    unknown = sorted(only - known)
    if unknown:
        print(json.dumps({"tool": "build_models", "status": "error", "error": "unknown --only ids: %s" % unknown}))
        sys.exit(2)
    if len(J["red"]) < a.min_red:
        print(json.dumps({"tool": "build_models", "status": "error",
                          "error": "jobs file has %d red jobs, --min-red %d (planted defects must not be removed)" % (len(J["red"]), a.min_red)}))
        sys.exit(1)
    changed_info = None
    if a.changed is not None:
        if only:
            print(json.dumps({"tool": "build_models", "status": "error", "error": "--only and --changed exclude each other"}))
            sys.exit(2)
        changed_info, err = map_changed(J, a.jobs, res, pal, bud, a.changed)
        if err:
            print(json.dumps({"tool": "build_models", "status": "error", "error": err, "changed": changed_info}, ensure_ascii=False))
            sys.exit(2)
        only = set(changed_info["ids"]) | {j["id"] for j in J["red"]}
        if not a.skip_lineups:
            only |= {ln["id"] for ln in J["lineups"] if set(ln["glb"]) & set(changed_info["ids"])}
    for d in ("glb", "sheets", "reports", "logs", "red", "lineups"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    if only:  # a lineup needs its GLBs built in this run
        for ln in J["lineups"]:
            if ln["id"] in only and not a.skip_lineups:
                only |= set(ln["glb"])
    tmp = tempfile.mkdtemp(prefix="pg_build_")
    try:
        summary = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "blender": BLENDER,
                   "only": sorted(only) if changed_info is None else [], "skip_red": a.skip_red, "skip_lineups": a.skip_lineups,
                   "changed": changed_info, "green": [], "red": [], "lineups": [], "attachments": []}

        def gen_lint(job, glb, tag):
            clear(glb)
            t_start = time.time()
            rc, so, t_gen = run(blender_cmd(res(job["gen"]), job_args(job["args"], res) + ["--palette", pal, "--out", glb]),
                                os.path.join(out, "logs", f"{job['id']}.{tag}.gen.log"))
            if rc == 0 and not fresh(glb, t_start):
                rc = 97  # exit 0 but no fresh output: treat as a crash
            return rc, t_gen

        def sheet_step(glb_args, png, extra, log_name, raise_step=None):
            clear(png)
            t_start = time.time()
            env = dict(os.environ, PG_TEST_RAISE=raise_step) if raise_step else None
            rc, so, dt = run(blender_cmd(RENDER_SHEET, glb_args + ["--palette", pal, "--out", png] + extra),
                             os.path.join(out, "logs", log_name), env)
            if rc == 0 and not fresh(png, t_start):
                rc = 97
            return rc, dt

        def lint(job, glb, tag, out_json=None):
            cmd = [sys.executable, GLB_LINT, glb, "--class", job["class"], "--budgets", bud, "--palette", pal]
            if out_json:
                clear(out_json)
                cmd += ["--out", out_json]
            t_start = time.time()
            rc, so, dt = run(cmd, os.path.join(out, "logs", f"{job['id']}.{tag}.lint.log"))
            report = None
            if out_json and fresh(out_json, t_start):
                try:
                    with open(out_json, encoding="utf-8") as f:
                        report = json.load(f)
                    if not isinstance(report, dict):
                        report = None
                except (OSError, ValueError):
                    pass
            if out_json and report is None and rc == 0:
                rc = 97  # no fresh, readable lint report
            return rc, last_json_line(so), dt, report

        def validate(job, glb, tag):
            rc, so, dt = run(["node", GLTF_VALIDATE, glb, a.validator],
                             os.path.join(out, "logs", f"{job['id']}.{tag}.validator.log"))
            return rc, last_json_line(so), dt

        ok_all = True
        # ------------------------------------------------------------ green
        for job in J["green"]:
            if only and job["id"] not in only:
                continue
            jid = job["id"]
            glb = os.path.join(out, "glb", jid + ".glb")
            rep = {"id": jid, "class": job["class"], "generator": job["gen"], "args": job["args"], "glb": os.path.relpath(glb, out)}
            rc, rep["gen_seconds"] = gen_lint(job, glb, "green")
            rep["gen_exit"] = rc
            if rc != 0 or not os.path.exists(glb):
                rep["pass"] = False
                ok_all = False
                summary["green"].append(rep)
                print("FAIL gen", jid)
                continue
            rep["bytes"] = os.path.getsize(glb)
            rep["sha256"] = sha256(glb)
            vrc, vj, rep["validator_seconds"] = validate(job, glb, "green")
            rep["validator"] = {"exit": vrc, **(vj or {})}
            lint_json = os.path.join(out, "reports", jid + ".lint.json")
            lrc, lj, rep["lint_seconds"], full = lint(job, glb, "green", lint_json)
            full = full or {}
            rep["lint"] = {"exit": lrc, "failed": (lj or {}).get("failed"), "tris": full.get("tris"), "size_m_xyz": full.get("size_m"),
                           "palette_max_dE2000": full.get("palette", {}).get("max_dE2000"),
                           "palette_used": sorted(full.get("palette", {}).get("usage_verts", {}).keys()),
                           "morph_targets": full.get("morph_targets"), "nodes": full.get("nodes"), "geo_hash": full.get("geo_hash")}
            sheet = os.path.join(out, "sheets", jid + ".png")
            src, rep["sheet_seconds"] = sheet_step(["--glb", glb], sheet, ["--engine", "TOON", "--title", jid, "--step-name", "sheet"], f"{jid}.sheet.log")
            rep["sheet_exit"] = src
            rep["sheet"] = os.path.relpath(sheet, out) if src == 0 else None
            # determinism: second build, same geo_hash
            glb2 = os.path.join(tmp, jid + ".rebuild.glb")
            grc2, gen_seconds2 = gen_lint(job, glb2, "rebuild")
            lint_json2 = os.path.join(out, "reports", jid + ".rebuild.lint.json")
            clear(lint_json2)
            lrc2, lj2, lint_seconds2, full2 = (lint(job, glb2, "rebuild", lint_json2)
                                                 if grc2 == 0 else (None, None, None, None))
            hash1, hash2 = full.get("geo_hash"), (full2 or {}).get("geo_hash")
            valid_hash = lambda h: isinstance(h, str) and len(h) == 64 and all(c in "0123456789abcdef" for c in h)
            rep["determinism"] = {"gen_exit": grc2, "gen_seconds": gen_seconds2,
                                  "lint_exit": lrc2, "lint_seconds": lint_seconds2,
                                  "lint_failed": (lj2 or {}).get("failed"),
                                  "lint_report_fresh": full2 is not None,
                                  "geo_hash": hash2,
                                  "geo_hash_equal": valid_hash(hash1) and valid_hash(hash2) and hash1 == hash2,
                                  "bytes_equal": os.path.exists(glb2) and sha256(glb2) == rep["sha256"]}
            rep["pass"] = (rc == 0 and vrc == 0 and (vj or {}).get("errors", 1) == 0 and (vj or {}).get("warnings", 1) == 0
                           and lrc == 0 and src == 0 and grc2 == 0 and lrc2 == 0 and rep["determinism"]["geo_hash_equal"])
            ok_all &= rep["pass"]
            with open(os.path.join(out, "reports", jid + ".report.json"), "w", encoding="utf-8") as f:
                json.dump(rep, f, indent=2, ensure_ascii=False)
            summary["green"].append({k: rep[k] for k in ("id", "class", "pass", "gen_seconds", "validator_seconds", "lint_seconds", "sheet_seconds", "sheet_exit")}
                                    | {"tris": rep["lint"]["tris"], "size_m_xyz": rep["lint"]["size_m_xyz"],
                                       "dE2000_max": rep["lint"]["palette_max_dE2000"], "validator": rep["validator"],
                                       "determinism": rep["determinism"], "lint_failed": rep["lint"]["failed"]})
            print(("PASS " if rep["pass"] else "FAIL ") + jid, rep["lint"]["tris"], rep["lint"]["size_m_xyz"])

        # ------------------------------------------------------------ contact sheet (DoD asset-3d attachment)
        if not a.no_contact_sheet:
            want = changed_info["ids"] if changed_info else None
            built = [g for g in summary["green"] if g.get("pass") and (want is None or g["id"] in want)]
            png = os.path.join(out, "contact_sheet.png")
            if built:
                args = []
                for g in built:
                    args += ["--glb", os.path.join(out, "glb", g["id"] + ".glb")]
                view_px = max(512, min(3072, 320 * len(built)))
                rc, dt = sheet_step(args, png, ["--lineup", "--views", "front,persp", "--view-px", str(view_px), "--engine", "TOON",
                                                "--title", "contact sheet: %s %d assets" % ("changed" if want else "all", len(built)),
                                                "--step-name", "contact_sheet"], "contact_sheet.log")
                summary["contact_sheet"] = {"png": "contact_sheet.png" if rc == 0 else None, "exit": rc, "seconds": dt,
                                            "ids": [g["id"] for g in built], "view_px": view_px,
                                            "px_per_asset_approx": view_px // len(built)}
                ok_all &= rc == 0
            else:
                clear(png)
            summary["attachments"].append("contact_sheet.png")
        if changed_info:  # the human looks at the readable per-asset sheets of what changed
            summary["attachments"] += ["sheets/%s.png" % i for i in changed_info["ids"]]

        # ------------------------------------------------------------ red
        if not a.skip_red:
            for job in J["red"]:
                if only and job["id"] not in only:
                    continue
                jid = job["id"]
                glb = os.path.join(out, "red", jid + ".glb")
                rc, t_gen = gen_lint(job, glb, "red")
                r = {"id": jid, "expect_rule": job["expect_rule"], "gen_exit": rc}
                if job["expect_rule"] == "gen_exit":  # the generator raises: the step must fail, no GLB left
                    r["red_ok"] = rc != 0 and not os.path.exists(glb)
                elif job["expect_rule"] in ("sheet_exit", "lineup_exit", "contact_sheet_exit"):
                    # the render step raises a Python exception late (PG_TEST_RAISE hook, after rendering):
                    # the step must fail AND the stale PNG planted from "an earlier run" must be gone
                    step = job["expect_rule"][:-5]
                    png = os.path.join(out, "red", jid + ".png")
                    with open(png, "wb") as f:
                        f.write(b"stale sheet from an earlier run")
                    extra = ["--engine", "TOON", "--step-name", step]
                    glbs = ["--glb", glb]
                    if step != "sheet":
                        extra = ["--lineup", "--views", "front,persp", "--view-px", "256"] + extra
                        glbs = glbs * 2
                    src, _ = sheet_step(glbs, png, extra, f"{jid}.{step}.log", raise_step=step)
                    r["step"] = step
                    r[job["expect_rule"]] = src
                    r["red_ok"] = rc == 0 and src != 0 and not os.path.exists(png)
                else:
                    existed = rc == 0 and os.path.exists(glb)
                    r["glb_existed"] = existed
                    if job.get("corrupt") and existed:
                        data = open(glb, "rb").read()
                        open(glb, "wb").write(data[: len(data) // 2])  # truncated download / bad LFS pointer
                    vrc, vj, _ = validate(job, glb, "red")
                    lrc, lj, _, _ = lint(job, glb, "red")
                    r["validator"] = {"exit": vrc, **(vj or {})}
                    r["lint"] = {"exit": lrc, "failed": (lj or {}).get("failed"), "error": (lj or {}).get("error")}
                    if job["expect_rule"] == "validator":  # only a real, truncated file counts: a crash is not a catch
                        r["red_ok"] = existed and vrc != 0 and lrc != 0
                    else:
                        r["red_ok"] = existed and lrc == 1 and job["expect_rule"] in ((lj or {}).get("failed") or [])
                ok_all &= r["red_ok"]
                if os.path.exists(glb):
                    os.remove(glb)  # keep evidence small: the log and this JSON are the proof
                summary["red"].append(r)
                print(("RED_OK " if r["red_ok"] else "RED_MISSED ") + jid, (r.get("lint") or {}).get("failed"),
                      (r.get("validator") or {}).get("exit"), "gen_exit", r["gen_exit"], r.get("step", ""), r.get(job["expect_rule"]) if job["expect_rule"].endswith("_exit") else "")

        # ------------------------------------------------------------ lineups
        if not a.skip_lineups:
            for ln in J["lineups"]:
                if only and ln["id"] not in only:
                    continue
                args = []
                for g in ln["glb"]:
                    args += ["--glb", os.path.join(out, "glb", g + ".glb")]
                png = os.path.join(out, "lineups", ln["id"] + ".png")
                missing_glb = [g for g in ln["glb"] if not os.path.isfile(os.path.join(out, "glb", g + ".glb"))]
                if missing_glb:
                    clear(png)
                    summary["lineups"].append({"id": ln["id"], "png": None, "exit": 98, "missing_glb": missing_glb})
                    ok_all = False
                    print("FAIL lineup", ln["id"], "missing GLB", missing_glb)
                    continue
                rc, dt = sheet_step(args, png, ["--lineup", "--views", ln["views"], "--view-px", "640", "--engine", "TOON",
                                                "--title", ln["title"], "--step-name", "lineup"], f"{ln['id']}.lineup.log")
                summary["lineups"].append({"id": ln["id"], "png": os.path.relpath(png, out) if rc == 0 else None, "exit": rc, "seconds": dt})
                ok_all &= rc == 0
        summary["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not summary["green"]:  # passing on nothing is not a pass
            print(json.dumps({"tool": "build_models", "status": "error", "error": "zero green jobs ran"}))
            ok_all = False
            summary["error"] = "zero green jobs ran"
        summary["all_ok"] = ok_all
        summary_name = "summary.partial.json" if (only and changed_info is None) else "summary.json"
        with open(os.path.join(out, summary_name), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL_OK" if ok_all else "NOT_OK")
    sys.exit(2 if summary.get("error") else (0 if ok_all else 1))


if __name__ == "__main__":
    main()
