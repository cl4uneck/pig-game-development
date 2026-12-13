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
Weekly windows (seven_day*, weekly) stop only below 10% remaining; others at <= threshold.
Prints one JSON object. Exit code: 0 continue, 10 stop, 20 unknown.

  python3 limits.py --run pig-game-base/research/architecture/<run> [--threshold 20] [--max-age 900]
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import math
import os
import time
from datetime import datetime

SNAP = os.path.expanduser(os.environ.get("CLAUDE_RATE_LIMITS_FILE", "~/.claude/state/rate-limits.json"))
T3_CACHE = os.path.join(os.path.expanduser(os.environ.get("T3_HOME", "~/.t3")), "caches", "{}.json")


WEEKLY_STOP_PCT = 10  # недельное окно останавливает только при остатке строго ниже этого значения


def is_weekly(window_id, kind=None):
    """An explicit window kind from the T3 cache wins; the id is parsed only when there is no kind."""
    if kind in ("weekly", "session"):
        return kind == "weekly"
    wid = str(window_id).lower()
    return wid.startswith("seven_day") or "weekly" in wid


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def valid_pct(value):
    """A percentage: a real number (not bool), finite, within 0..100. Checked before any conversion."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return 0 <= value <= 100 and math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def window_map(raw, now):
    """Valid windows keyed by id; broken percentages are dropped, already reset windows skipped."""
    windows = {}
    for w in raw if isinstance(raw, list) else []:
        if not isinstance(w, dict) or not valid_pct(w.get("usedPercent")):
            continue
        resets = iso_to_unix(w.get("resetsAt"))
        if resets is not None and resets <= now:
            continue  # window already refilled; the cached percentage is outdated
        # exact remaining for decisions (rounded only against float noise); kind kept when T3 gives one
        entry = {"remaining_pct": round(100 - w["usedPercent"], 6), "resets_at": resets}
        if isinstance(w.get("kind"), str):
            entry["kind"] = w["kind"]
        windows[str(w.get("id") or w.get("label"))] = entry
    return windows


def iso_to_unix(ts):
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def t3_windows(provider, now, max_age):
    """Valid windows from the T3 Code provider cache, or ({}, None) when missing, stale or all broken."""
    data = load(T3_CACHE.format(provider))
    limits = data.get("usageLimits") if isinstance(data, dict) else None
    limits = limits if isinstance(limits, dict) else {}
    checked = iso_to_unix(limits.get("checkedAt"))
    if checked is None or now - checked > max_age:
        return {}, None
    windows = window_map(limits.get("windows"), now)
    return (windows, now - checked) if windows else ({}, None)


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
    try:
        limits = t3_limits.api_usage_limits(Path(os.path.dirname(T3_CACHE.format(provider))), 300)
    except Exception:  # a broken fallback must not stop the research run
        return {}, None
    limits = limits if isinstance(limits, dict) else {}
    checked = iso_to_unix(limits.get("checkedAt"))
    if checked is None or now - checked > max_age:
        return {}, None
    windows = window_map(limits.get("windows"), now)
    return (windows, now - checked) if windows else ({}, None)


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
    out = {"threshold_remaining_pct": threshold, "weekly_threshold_remaining_pct": WEEKLY_STOP_PCT, "checked_at": now, "windows": {}, "source": None}

    # No valid T3 window (missing, stale, or every percentage broken) means: ask the API next.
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
            if not isinstance(w, dict) or not valid_pct(w.get("used_percentage")):
                continue
            if w.get("resets_at") and int(w["resets_at"]) <= now:
                continue
            out["windows"][key] = {"remaining_pct": round(100 - w["used_percentage"], 6), "resets_at": w.get("resets_at")}
        if out["windows"]:
            out["source"] = "statusline"
            out["age_s"] = now - int(snap["captured_at"])

    if not out["windows"]:
        man = load(os.path.join(a.run, "limits-manual.json"))
        if man and valid_pct(man.get("remaining_pct")) and now - int(man.get("at", 0)) <= a.manual_max_age:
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
        stop = any(w["remaining_pct"] < WEEKLY_STOP_PCT if is_weekly(k, w.get("kind")) else w["remaining_pct"] <= threshold
                   for k, w in out["windows"].items())
        out["decision"] = "stop" if stop else "continue"
    print(json.dumps(out))
    raise SystemExit(10 if out["decision"] == "stop" else 0)


if __name__ == "__main__":
    main()
