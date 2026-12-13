#!/usr/bin/env python3
"""Lint DeathClipSpec v1 files (stdlib only, draft).

python3 tools/anim/deathclip/lint_deathclip.py content/deathclips --causes-file content/sim/death_causes.json [--report out.json]

--causes-file is required (exit 2 without it): the DeathCause list is game data generated from the Sim.Core
enum, never a default inside the tool (wf3 fix-tools-b removed the comma-list --causes option).

Checks per file (mirrors deathclip.schema.json, so it runs without the jsonschema package):
required keys, id = <cause>.<gore_level>, duration 2..4 s, skippable, camera preset,
victim mode with its reference, step types, every step ends inside the clip,
vfx gore rule (a 'cartoon' vfx never appears in a 'none' clip), caption key 'death.*',
at least one caption and one sfx (the cause must read without sound and with sound).
Cross-file: cause is in --causes, every cause has every required gore level, ids unique.
Required levels: optional "gore_levels" list in --causes-file (default none+cartoon; RA-5 content uses ["none"]).
Exit 0 = green, 1 = rule broken, 2 = tool error.
"""
import argparse
import json
import os
import re
import sys

STEP_TYPES = {"freeze", "squash", "vfx", "caption", "sfx", "shake", "cut", "fade"}
PRESETS = {"third_person", "top_down", "closeup"}
VIS = {"victim_fullscreen_others_inworld", "everyone_fullscreen", "inworld_only"}
REQ = ["schema", "id", "cause", "gore_level", "duration_s", "skippable", "camera", "victim", "steps", "coop_visibility"]


def lint_file(path, spec):
    err = []
    for k in REQ:
        if k not in spec:
            err.append(f"missing key '{k}'")
    if err:
        return err
    if spec["schema"] != "deathclip.v1":
        err.append("schema must be deathclip.v1")
    if spec["gore_level"] not in ("none", "cartoon"):
        err.append("gore_level must be none or cartoon")
    if spec["id"] != f"{spec['cause']}.{spec['gore_level']}":
        err.append(f"id must be '{spec['cause']}.{spec['gore_level']}'")
    d = spec["duration_s"]
    if not (isinstance(d, (int, float)) and 2.0 <= d <= 4.0):
        err.append(f"duration_s {d} outside 2..4 s (ADR-005 s.5)")
        d = 4.0
    if spec["skippable"] is not True:
        err.append("skippable must be true (ADR-005 s.5)")
    if spec["camera"].get("preset") not in PRESETS:
        err.append(f"camera.preset must be one of {sorted(PRESETS)}")
    v = spec["victim"]
    need = {"clip": "clip", "baked_ragdoll": "ragdoll", "pose": "pose"}.get(v.get("mode"))
    if need is None:
        err.append("victim.mode must be clip, baked_ragdoll or pose")
    elif not v.get(need):
        err.append(f"victim.mode={v['mode']} needs victim.{need}")
    if v.get("mode") == "baked_ragdoll" and "seed" not in spec:
        err.append("baked_ragdoll needs a top-level seed (deterministic bake)")
    if spec["coop_visibility"] not in VIS:
        err.append(f"coop_visibility must be one of {sorted(VIS)}")
    captions = sfx = 0
    for i, s in enumerate(spec["steps"]):
        t = s.get("type")
        if t not in STEP_TYPES:
            err.append(f"step {i}: unknown type {t}")
            continue
        end = s.get("t", 0) + s.get("dur", 0)
        if s.get("t", -1) < 0 or end > d + 1e-6:
            err.append(f"step {i} ({t}) ends at {end:.2f} s, after the clip ({d} s)")
        if t == "vfx":
            if s.get("gore") not in ("none", "cartoon"):
                err.append(f"step {i}: vfx needs gore none|cartoon")
            elif spec["gore_level"] == "none" and s["gore"] == "cartoon":
                err.append(f"step {i}: cartoon vfx '{s.get('set')}' in a gore_level=none clip")
        if t == "caption":
            captions += 1
            if not re.match(r"^death\.[a-z0-9_.]+$", s.get("key", "")):
                err.append(f"step {i}: caption key must match death.* (string key, not text)")
        if t == "sfx":
            sfx += 1
            if not s.get("id"):
                err.append(f"step {i}: sfx needs an id from the provenance registry")
    if captions == 0:
        err.append("no caption step: the cause must be readable (R3 title with the cause)")
    if sfx == 0:
        err.append("no sfx step (ADR-005 s.5: CC0 sound)")
    return err


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("dir")
    ap.add_argument("--causes-file", help="JSON list of DeathCause ids, or {\"causes\": [...]}, generated from Sim.Core "
                    "(game repo: content/sim/death_causes.json). Required.")
    ap.add_argument("--report")
    a = ap.parse_args()
    if a.causes_file:
        try:
            data = json.load(open(a.causes_file, encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"DEATHCLIP_LINT ERROR cannot read --causes-file: {e}")
            sys.exit(2)
        causes = data["causes"] if isinstance(data, dict) else data
        if not isinstance(causes, list) or not causes or not all(isinstance(c, str) and c for c in causes):
            print("DEATHCLIP_LINT ERROR --causes-file must hold a non-empty list of cause ids")
            sys.exit(2)
        causes = set(causes)
        levels = data.get("gore_levels", ["none", "cartoon"]) if isinstance(data, dict) else ["none", "cartoon"]
        if (not isinstance(levels, list) or not levels
                or not all(l in ("none", "cartoon") for l in levels)):
            print("DEATHCLIP_LINT ERROR gore_levels must be a non-empty list of none|cartoon")
            sys.exit(2)
        levels = set(levels)
    else:  # the cause list is game data, not a default in the tool
        print("DEATHCLIP_LINT ERROR --causes-file is required (content/sim/death_causes.json, generated from Sim.Core DeathCause)")
        sys.exit(2)
    if not os.path.isdir(a.dir):
        print(f"DEATHCLIP_LINT ERROR not a directory: {a.dir}")
        sys.exit(2)
    files = sorted(f for f in os.listdir(a.dir) if f.endswith(".json"))
    report = {"dir": a.dir, "files": {}, "cross": []}
    seen, pairs = set(), {}
    for f in files:
        p = os.path.join(a.dir, f)
        try:
            spec = json.load(open(p, encoding="utf-8"))
        except Exception as e:  # broken JSON is a red result, not a tool error
            report["files"][f] = [f"invalid JSON: {e}"]
            continue
        errs = lint_file(p, spec)
        if spec.get("cause") not in causes:
            errs.append(f"cause '{spec.get('cause')}' is not in the DeathCause list {sorted(causes)}")
        if spec.get("id") in seen:
            errs.append(f"duplicate id {spec.get('id')}")
        seen.add(spec.get("id"))
        pairs.setdefault(spec.get("cause"), set()).add(spec.get("gore_level"))
        report["files"][f] = errs
    for c in sorted(causes):
        missing = levels - pairs.get(c, set())
        if missing:
            report["cross"].append(f"cause {c}: missing gore_level {sorted(missing)}")
    bad = sum(len(v) for v in report["files"].values()) + len(report["cross"])
    report["pass"] = bad == 0
    for f, errs in report["files"].items():
        print(f"{'OK  ' if not errs else 'FAIL'} {f}" + ("" if not errs else ": " + "; ".join(errs)))
    for c in report["cross"]:
        print(f"FAIL cross: {c}")
    print("DEATHCLIP_LINT " + ("PASS" if bad == 0 else f"FAIL ({bad} problems)"))
    if a.report:
        json.dump(report, open(a.report, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    sys.exit(0 if bad == 0 else 1)


try:
    main()
except SystemExit:
    raise
except Exception as e:
    print(f"DEATHCLIP_LINT ERROR {e}")
    sys.exit(2)
