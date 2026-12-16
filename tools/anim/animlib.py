"""Shared helpers for the toolkit-anim prototype (rig spec, gait maths).

Pure Python plus mathutils, so build_anim.py and anim_check.py compute the
same contact windows from the same clip spec. Blender coords: Z up, forward -Y.
"""
import json
import math


def _mirror_name(name):
    if name.endswith(".L"):
        return name[:-2] + ".R"
    return name


def _mx(p):
    return [-p[0], p[1], p[2]]


def load_rig(path):
    """Read rig.v1 JSON and expand mirrored .L bones and mesh parts."""
    with open(path, encoding="utf-8") as f:
        rig = json.load(f)
    bones = []
    for b in rig["bones"]:
        bones.append(dict(b))
        if b["name"].endswith(".L"):
            m = dict(b)
            m["name"] = _mirror_name(b["name"])
            m["parent"] = _mirror_name(b["parent"]) if b.get("parent") else None
            m["head"], m["tail"] = _mx(b["head"]), _mx(b["tail"])
            bones.append(m)
    rig["bones"] = bones
    parts = []
    for p in rig.get("mesh", {}).get("parts", []):
        parts.append(dict(p))
        if p.get("mirror"):
            m = dict(p)
            for k in ("bone", "bind"):
                if k in m:
                    m[k] = _mirror_name(m[k])
            for k in ("center", "a", "b"):
                if k in m:
                    m[k] = _mx(m[k])
            parts.append(m)
    if "mesh" in rig:
        rig["mesh"]["parts"] = parts
    return rig


def load_clips(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def phase(clip, leg_id, frame):
    ph = clip["gait"]["phases"].get(leg_id, 0.0)
    return (frame / clip["frames"] + ph) % 1.0


def stance_len(clip, fps):
    """Distance the planted foot travels backwards in body space (m)."""
    g = clip["gait"]
    return clip["speed_mps"] * g["duty"] * clip["frames"] / fps


def in_contact(clip, leg_id, frame):
    duty = clip["gait"]["duty"]
    if duty >= 1.0:
        return True
    return phase(clip, leg_id, frame) < duty - 1e-9


def foot_local(clip, leg_id, frame, fps):
    """Foot offset from its rest sole point in root space.

    Returns (dy, dz, pitch_rad). dy > 0 moves the foot backwards (+Y).
    """
    g = clip["gait"]
    duty = g["duty"]
    s = stance_len(clip, fps)
    if duty >= 1.0:
        return 0.0, 0.0, 0.0
    p = phase(clip, leg_id, frame)
    if p < duty:
        u = p / duty
        return -s / 2 + s * u, 0.0, 0.0
    u = (p - duty) / (1.0 - duty)
    dy = s / 2 - s * (1 - math.cos(math.pi * u)) / 2
    dz = g["lift_m"] * math.sin(math.pi * u)
    pitch = math.radians(g.get("toe_pitch_deg", 0)) * math.sin(math.pi * u)
    return dy, dz, pitch


def contact_windows(clip, leg_id):
    """Inclusive [start, end] frame runs in 0..frames where the foot is planted."""
    wins, start = [], None
    for f in range(clip["frames"] + 1):
        c = in_contact(clip, leg_id, f)
        if c and start is None:
            start = f
        if not c and start is not None:
            wins.append([start, f - 1])
            start = None
    if start is not None:
        wins.append([start, clip["frames"]])
    return wins


def root_pos(clip, frame, fps):
    t = frame / fps
    rz = clip.get("root_z", {})
    z = rz.get("offset_m", 0.0) + rz.get("amp_m", 0.0) * math.sin(
        2 * math.pi * (rz.get("freq", 1) * frame / clip["frames"] + rz.get("phase", 0.0)))
    return (0.0, -clip["speed_mps"] * t, z)


def osc_angle(o, frame, frames):
    return math.radians(o["amp_deg"]) * math.sin(
        2 * math.pi * (o["freq"] * frame / frames + o.get("phase", 0.0)))
