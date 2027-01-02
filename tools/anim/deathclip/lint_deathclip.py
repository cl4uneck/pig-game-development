#!/usr/bin/env python3
"""Lint DeathClipSpec v1 files (stdlib only, draft).

python3 tools/anim/deathclip/lint_deathclip.py content/deathclips --causes-file content/sim/death_causes.json [--report out.json]

--causes-file is required (exit 2 without it): the DeathCause list is game data generated from the Sim.Core
enum, never a default inside the tool (wf3 fix-tools-b removed the comma-list --causes option).

Checks per file (mirrors deathclip.schema.json, so it runs without the jsonschema package):
required keys, id = <cause>.<gore_level>, duration 2..4 s (or death_clip.card_s = 1.0 s for Q11 finale=card_only), skippable,
camera preset, victim mode with its reference (mode='none' allowed only for card_only), step types, every step ends inside the clip,
vfx gore rule (a 'cartoon' vfx never appears in a 'none' clip), caption key 'death.*',
at least one caption/tag/card and one sfx (the cause must read without sound and with sound).
Finale (optional "finale": "tag_card" or "card_only", mandatory with --require-finale):
- "tag_card": exactly one cut, tag, card and audio_cut; tag and audio_cut start at the cut, the card follows the tag,
  lasts death_clip.card_s and ends the clip, no caption steps, squash ends within death_clip.impact_max_s,
  an sfx at or after audio_cut (rubric R2/R4/R6, ADR-005 s.5).
- "card_only" (ADR-005 s.5 Q11): duration_s == death_clip.card_s (1.0 s), exactly one card and audio_cut at t=0,
  no caption/tag/squash/freeze steps, an sfx at or after audio_cut.
Cross-file: cause is in --causes, every cause has every required gore level, ids unique.
Required levels: optional "gore_levels" list in --causes-file (default none+cartoon; RA-5 content uses ["none"]).
Exit 0 = green, 1 = rule broken, 2 = tool error.
"""
import argparse
import json
import os
import re
import sys

STEP_TYPES = {"freeze", "squash", "vfx", "caption", "sfx", "shake", "cut", "fade", "tag", "card", "audio_cut"}
PRESETS = {"third_person", "top_down", "closeup"}
VIS = {"victim_fullscreen_others_inworld", "everyone_fullscreen", "inworld_only"}
REQ = ["schema", "id", "cause", "gore_level", "duration_s", "skippable", "camera", "victim", "steps", "coop_visibility"]


def _death_clip_tunable(name, default):
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "content", "tunables", "death_clip", name)
    try:
        with open(p, encoding="utf-8") as f:
            return float(json.load(f)["value"])
    except (OSError, ValueError, KeyError):
        return default


def card_seconds():
    """death_clip.card_s from content/tunables (ADR-005 s.5: card 1.0 s); 1.0 if the file is not found."""
    return _death_clip_tunable("card_s.json", 1.0)


def impact_max_seconds():
    """death_clip.impact_max_s from content/tunables (rubric R2: 0.6 s); 0.6 if the file is not found."""
    return _death_clip_tunable("impact_max_s.json", 0.6)


def lint_finale(spec, d, err):
    """Rubric R2/R4/R6, ADR-005 s.5: cut -> tag (stamp) -> separate card, previous audio stopped at the cut."""
    steps = [s for s in spec["steps"] if isinstance(s, dict)]
    by = {k: [s for s in steps if s.get("type") == k] for k in ("cut", "tag", "card", "audio_cut", "caption", "sfx", "squash")}
    eps = 1e-6
    imax = impact_max_seconds()
    for s in by["squash"]:
        end = s.get("t", 0) + s.get("dur", 0)
        if end > imax + eps:
            err.append(f"finale: squash ends at {end:.2f} s, exceeding death_clip.impact_max_s = {imax} s (rubric R2)")
    for k in ("cut", "tag", "card", "audio_cut"):
        if len(by[k]) != 1:
            err.append(f"finale: exactly one '{k}' step required, found {len(by[k])}")
    if by["caption"]:
        err.append("finale: use 'tag' and 'card' steps, not 'caption' (the same title twice is not a finale)")
    if any(len(by[k]) != 1 for k in ("cut", "tag", "card", "audio_cut")):
        return
    cut, tag, card, ac = (by[k][0] for k in ("cut", "tag", "card", "audio_cut"))
    for name, st in (("tag", tag), ("card", card)):
        if not re.match(r"^death\.[a-z0-9_.]+$", st.get("key", "")):
            err.append(f"finale: {name} key must match death.* (string key, not text)")
    if tag.get("key") == card.get("key"):
        err.append("finale: tag and card must use different keys")
    if not (abs(tag.get("t", -1) - cut.get("t", -2)) < eps and abs(ac.get("t", -1) - cut.get("t", -2)) < eps):
        err.append("finale: tag and audio_cut must start exactly at the cut (R5/R6 seam)")
    if not tag.get("dur", 0) > 0:
        err.append("finale: tag needs dur > 0")
    if tag.get("t", 0) + tag.get("dur", 0) > card.get("t", -1) + eps:
        err.append("finale: card must start after the tag ends")
    cs = card_seconds()
    if abs(card.get("dur", -1) - cs) > eps:
        err.append(f"finale: card dur must be death_clip.card_s = {cs} s")
    if card.get("t", 0) + card.get("dur", 0) < d - 1e-3:
        err.append("finale: the card must end the clip (t + dur == duration_s)")
    if not any(x.get("t", -1) >= ac["t"] - eps for x in by["sfx"]):
        err.append("finale: an sfx (stamp) must start at or after audio_cut")


def lint_card_only(spec, d, err):
    """ADR-005 s.5 Q11: card-only death clip (duration == card_s, no impact/tag/caption, audio_cut + sfx at t=0)."""
    steps = [s for s in spec["steps"] if isinstance(s, dict)]
    by = {k: [s for s in steps if s.get("type") == k] for k in ("card", "audio_cut", "sfx", "caption", "tag", "squash", "freeze")}
    for forbidden in ("caption", "tag", "squash", "freeze"):
        if by[forbidden]:
            err.append(f"card_only: '{forbidden}' step is not allowed (ADR-005 Q11: card without impact scene)")
    for req in ("card", "audio_cut"):
        if len(by[req]) != 1:
            err.append(f"card_only: exactly one '{req}' step required, found {len(by[req])}")
    if len(by["card"]) != 1 or len(by["audio_cut"]) != 1:
        return
    card, ac = by["card"][0], by["audio_cut"][0]
    eps = 1e-6
    cs = card_seconds()
    if not re.match(r"^death\.[a-z0-9_.]+$", card.get("key", "")):
        err.append("card_only: card key must match death.* (string key, not text)")
    if abs(ac.get("t", -1)) > eps:
        err.append("card_only: audio_cut must start at t = 0.0 (game -> card seam)")
    if abs(card.get("t", -1)) > eps:
        err.append("card_only: card must start at t = 0.0")
    if abs(card.get("dur", -1) - cs) > eps:
        err.append(f"card_only: card dur must be death_clip.card_s = {cs} s")
    if card.get("t", 0) + card.get("dur", 0) < d - 1e-3:
        err.append("card_only: the card must end the clip (t + dur == duration_s)")
    if not any(x.get("t", -1) >= ac["t"] - eps for x in by["sfx"]):
        err.append("card_only: an sfx (stamp) must start at or after audio_cut")


def lint_file(path, spec, require_finale=False):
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
    finale = spec.get("finale")
    d = spec["duration_s"]
    cs = card_seconds()
    is_num = isinstance(d, (int, float)) and not isinstance(d, bool)
    if finale == "card_only":
        if not (is_num and abs(d - cs) <= 1e-3):
            err.append(f"card_only: duration_s {d} must equal death_clip.card_s = {cs} s (ADR-005 Q11)")
            d = cs
    elif not (is_num and 2.0 <= d <= 4.0):
        err.append(f"duration_s {d} outside 2..4 s (ADR-005 s.5)")
        d = 4.0
    if spec["skippable"] is not True:
        err.append("skippable must be true (ADR-005 s.5)")
    if spec["camera"].get("preset") not in PRESETS:
        err.append(f"camera.preset must be one of {sorted(PRESETS)}")
    v = spec["victim"]
    mode = v.get("mode")
    if finale == "card_only" and mode == "none":
        pass
    else:
        need = {"clip": "clip", "baked_ragdoll": "ragdoll", "pose": "pose"}.get(mode)
        if need is None:
            err.append("victim.mode must be clip, baked_ragdoll or pose")
        elif not v.get(need):
            err.append(f"victim.mode={mode} needs victim.{need}")
    if mode == "baked_ragdoll" and "seed" not in spec:
        err.append("baked_ragdoll needs a top-level seed (deterministic bake)")
    if spec["coop_visibility"] not in VIS:
        err.append(f"coop_visibility must be one of {sorted(VIS)}")
    captions = sfx = 0
    if finale is not None and finale not in ("tag_card", "card_only"):
        err.append("finale must be 'tag_card' or 'card_only'")
    if require_finale and finale not in ("tag_card", "card_only"):
        err.append("finale: 'tag_card' or 'card_only' contract required (cut -> tag -> card, audio_cut at the cut)")
    if finale == "tag_card":
        lint_finale(spec, d, err)
    elif finale == "card_only":
        lint_card_only(spec, d, err)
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
        if t in ("caption", "tag", "card"):
            captions += 1
            if not re.match(r"^death\.[a-z0-9_.]+$", s.get("key", "")):
                err.append(f"step {i}: {t} key must match death.* (string key, not text)")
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
    ap.add_argument("--require-finale", action="store_true", help="every spec must carry finale=tag_card (cut -> tag -> card, audio_cut)")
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
        errs = lint_file(p, spec, a.require_finale)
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
