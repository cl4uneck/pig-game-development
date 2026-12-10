#!/usr/bin/env python3
"""Decide whether a heavy research run may start its next stage.

Sources, in order:
  1. T3 Code provider cache ~/.t3/caches/claudeAgent.json (block usageLimits),
     refreshed by T3 every few minutes. Same logic as
     pig-game-development/tools/t3_limits.py.
  2. Anthropic usage endpoint via t3_limits.py (Claude Code OAuth token, no
     model call, cached and throttled there). T3 refreshes its cache only while
     a T3 window is in front, so this is the usual source in autonomous runs.
  3. ~/.claude/state/rate-limits.json, written by statusline_rate_limits.py
     (terminal Claude Code sessions only; T3 does not run the status line).
  4. <run>/limits-manual.json, written by the orchestrator when the user reports
     a number: {"remaining_pct": 35, "window": "five_hour", "at": <unix seconds>}.
Prints one JSON object. Exit code: 0 continue, 10 stop, 20 unknown.

  python3 limits.py --run pig-game-base/research/architecture/<run> [--threshold 20] [--max-age 900]
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
import time
from datetime import datetime

SNAP = os.path.expanduser(os.environ.get("CLAUDE_RATE_LIMITS_FILE", "~/.claude/state/rate-limits.json"))
T3_CACHE = os.path.join(os.path.expanduser(os.environ.get("T3_HOME", "~/.t3")), "caches", "{}.json")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def iso_to_unix(ts):
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
    except (AttributeError, ValueError):
        return None


def t3_windows(provider, now, max_age):
    """Windows from the T3 Code provider cache, or ({}, None) when missing or stale."""
    limits = (load(T3_CACHE.format(provider)) or {}).get("usageLimits") or {}
    checked = iso_to_unix(limits.get("checkedAt"))
    if checked is None or now - checked > max_age:
        return {}, None
    windows = {}
    for w in limits.get("windows") or []:
        used = w.get("usedPercent")
        if not isinstance(used, (int, float)):
            continue
        resets = iso_to_unix(w.get("resetsAt"))
        if resets is not None and resets <= now:
            continue  # window already refilled; the cached percentage is outdated
        windows[w.get("id") or w.get("label")] = {"remaining_pct": round(100 - used, 1), "resets_at": resets}
    return windows, now - checked


def api_windows(provider, now, max_age):
    """Windows from the Anthropic usage endpoint (through tools/t3_limits.py), or ({}, None)."""
    if provider != "claudeAgent":
        return {}, None
    tools = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "..", "tools")
    try:
        sys.path.insert(0, os.path.abspath(tools))
        import t3_limits  # noqa: E402  (pig-game-development/tools)
    except Exception:
        return {}, None
    finally:
        sys.path.pop(0)
    from pathlib import Path
    from datetime import timezone
    try:
        stamp = datetime.fromtimestamp(now, timezone.utc)
        limits = t3_limits.api_usage_limits(Path(os.path.dirname(T3_CACHE.format(provider))), stamp, 300)
    except Exception:  # a broken fallback must not stop the research run
        return {}, None
    checked = iso_to_unix((limits or {}).get("checkedAt"))
    if checked is None or now - checked > max_age:
        return {}, None
    windows = {}
    for w in limits.get("windows") or []:
        used = w.get("usedPercent")
        if not isinstance(used, (int, float)):
            continue
        resets = iso_to_unix(w.get("resetsAt"))
        if resets is not None and resets <= now:
            continue
        windows[w.get("id") or w.get("label")] = {"remaining_pct": round(100 - used, 1), "resets_at": resets}
    return windows, now - checked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=".")
    ap.add_argument("--threshold", type=float, default=None, help="stop when remaining %% <= this (default: run policy or 20)")
    ap.add_argument("--max-age", type=int, default=900, help="seconds a T3 cache or status-line snapshot stays fresh")
    ap.add_argument("--t3-provider", default="claudeAgent", help="T3 Code provider instance whose cache to read")
    ap.add_argument("--no-api", action="store_true", help="do not ask the Anthropic usage endpoint when the T3 cache is stale")
    ap.add_argument("--manual-max-age", type=int, default=1800, help="seconds a user-reported number stays fresh")
    a = ap.parse_args()
    now = int(time.time())

    policy = load(os.path.join(a.run, "policy.json")) or {}
    threshold = a.threshold if a.threshold is not None else float(policy.get("stop_at_remaining_pct", 20))
    out = {"threshold_remaining_pct": threshold, "checked_at": now, "windows": {}, "source": None}

    windows, age = t3_windows(a.t3_provider, now, a.max_age)
    if windows:
        out["windows"], out["source"], out["age_s"] = windows, "t3-cache", age
    elif not a.no_api:
        windows, age = api_windows(a.t3_provider, now, a.max_age)
        if windows:
            out["windows"], out["source"], out["age_s"] = windows, "anthropic-api", age

    snap = None if out["windows"] else load(SNAP)
    if snap and now - int(snap.get("captured_at", 0)) <= a.max_age:
        for key, w in (snap.get("rate_limits") or {}).items():
            if not isinstance(w, dict) or not isinstance(w.get("used_percentage"), (int, float)):
                continue
            if w.get("resets_at") and int(w["resets_at"]) <= now:
                continue
            out["windows"][key] = {"remaining_pct": round(100 - w["used_percentage"], 1), "resets_at": w.get("resets_at")}
        if out["windows"]:
            out["source"] = "statusline"
            out["age_s"] = now - int(snap["captured_at"])

    if not out["windows"]:
        man = load(os.path.join(a.run, "limits-manual.json"))
        if man and now - int(man.get("at", 0)) <= a.manual_max_age:
            out["windows"][man.get("window", "five_hour")] = {"remaining_pct": float(man["remaining_pct"])}
            out["source"] = "user"
            out["age_s"] = now - int(man["at"])

    if not out["windows"]:
        out["decision"] = "unknown"
        out["note"] = "no fresh limit data: ask the user for the remaining % or keep stages small"
        print(json.dumps(out))
        raise SystemExit(20)

    lowest = min(w["remaining_pct"] for w in out["windows"].values())
    out["lowest_remaining_pct"] = lowest
    if int(policy.get("override_until", 0)) > now:
        out["decision"] = "continue"
        out["note"] = "user override in policy.json"
    else:
        out["decision"] = "stop" if lowest <= threshold else "continue"
    print(json.dumps(out))
    raise SystemExit(10 if out["decision"] == "stop" else 0)


if __name__ == "__main__":
    main()
