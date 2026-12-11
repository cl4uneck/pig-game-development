#!/usr/bin/env python3
"""Show model usage limits from the T3 Code provider cache.

T3 Code periodically probes every enabled provider and writes the result to
~/.t3/caches/<instance>.json. The `usageLimits` block there holds the same
windows the T3 UI shows (Claude: five_hour, seven_day, seven_day_<model>):
used percentage and reset time. The agent itself does not see these numbers,
so this script is the way to check the limit from inside a session.

  python3 tools/t3_limits.py                       # table for every provider
  python3 tools/t3_limits.py --provider claudeAgent --threshold 20
  python3 tools/t3_limits.py --provider claudeAgent --weekly-threshold 5 --model claude-sonnet --model claude-opus
  python3 tools/t3_limits.py --json

Exit code: 0 ok, 10 an applicable window is at or below its threshold,
20 no fresh data (cache missing, stale or provider reports no limits).
Without a threshold the exit code is 0 or 20.
Only limit fields are read; account fields (email, workspace) are never printed.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path


# Unknown identifiers may name a shared pool. Only exclude windows with a known selector.
WEEKLY_MODEL_TOKENS = {
    "seven_day_fable": {"fable"},
    "seven_day_haiku": {"haiku"},
    "seven_day_opus": {"opus"},
    "seven_day_sonnet": {"sonnet"},
    "gemini-weekly": {"gemini"},
    "3p-weekly": {"3p", "claude", "anthropic"},
}


def parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def human_delta(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d{h:02d}h"
    if h:
        return f"{h}h{m:02d}m"
    return f"{m}m"


def cache_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    home = os.environ.get("T3_HOME", "~/.t3")
    return Path(home).expanduser() / "caches"


def read_providers(directory: Path, only: list[str] | None, max_age: int, now: datetime) -> list[dict]:
    providers = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "usageLimits" not in data:
            continue
        instance = data.get("instanceId") or path.stem
        if only and instance not in only:
            continue
        if not only and not data.get("enabled", True):
            continue
        limits = data.get("usageLimits") or {}
        checked = parse_iso(limits.get("checkedAt"))
        age = (now - checked).total_seconds() if checked else None
        entry = {
            "provider": instance,
            "name": data.get("displayName") or instance,
            "plan": (data.get("auth") or {}).get("label"),
            "checked_at": limits.get("checkedAt"),
            "age_s": int(age) if age is not None else None,
            "stale": age is None or age > max_age,
            "windows": [],
        }
        unavailable = limits.get("unavailable")
        if unavailable:
            entry["unavailable"] = unavailable.get("message") or unavailable.get("reason") or "unavailable"
        for w in limits.get("windows") or []:
            used = w.get("usedPercent")
            if not isinstance(used, (int, float)):
                continue
            resets = parse_iso(w.get("resetsAt"))
            reset_passed = resets is not None and resets <= now
            entry["windows"].append({
                "id": w.get("id"),
                "label": w.get("label") or w.get("id"),
                "kind": w.get("kind"),
                "used_pct": used,
                # A window whose reset time already passed has been refilled;
                # the cached percentage is outdated until the next probe.
                "remaining_pct": 100.0 if reset_passed else round(100.0 - used, 1),
                "resets_at": w.get("resetsAt"),
                "resets_in_s": int((resets - now).total_seconds()) if resets and not reset_passed else None,
                "reset_passed": reset_passed,
            })
        providers.append(entry)
    return providers


def window_kind(window: dict) -> str:
    kind = window.get("kind")
    return kind if kind in ("session", "weekly") else "unknown"


def applies_to_models(window: dict, model_tokens: set[str]) -> bool:
    if not model_tokens or window_kind(window) != "weekly":
        return True
    selector = WEEKLY_MODEL_TOKENS.get(window["id"])
    return selector is None or bool(selector & model_tokens)


def split_limits(fresh: list[tuple[dict, dict]], session: float, weekly: float, weekly_finish_only: float) -> dict:
    lowest = {"session": None, "weekly": None}
    reasons = []
    for provider, window in fresh:
        kind = window_kind(window)
        remaining = window["remaining_pct"]
        threshold_kind = "weekly" if kind == "weekly" else "session"
        threshold = weekly if threshold_kind == "weekly" else session
        if lowest[threshold_kind] is None or remaining < lowest[threshold_kind]:
            lowest[threshold_kind] = remaining
        if remaining <= threshold:
            reasons.append({"provider": provider["provider"], "id": window["id"], "kind": kind,
                            "remaining_pct": remaining, "threshold_remaining_pct": threshold})
    minimum = min((w["remaining_pct"] for _, w in fresh), default=None)
    weekly_left = lowest["weekly"]
    finish_only = not reasons and weekly_left is not None and weekly_left < weekly_finish_only
    return {
        "session_threshold_remaining_pct": session,
        "weekly_threshold_remaining_pct": weekly,
        "lowest_session_remaining_pct": lowest["session"],
        "lowest_weekly_remaining_pct": lowest["weekly"],
        "stop_reasons": reasons,
        "finish_only": finish_only,
        "economy": not reasons and not finish_only and minimum is not None and minimum <= 50,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", action="append", help="T3 instance id (claudeAgent, opencode, ...); repeatable. Default: all enabled")
    ap.add_argument("--threshold", type=float, help="exit 10 when any fresh window has remaining %% <= this")
    ap.add_argument("--session-threshold", type=float, help="session and unknown window threshold (split default: 20)")
    ap.add_argument("--weekly-threshold", type=float, help="weekly window threshold (split default: 5)")
    ap.add_argument("--weekly-finish-only-threshold", type=float,
                    help="weekly remainder below which new claims are blocked (minimum and default: 20)")
    ap.add_argument("--model", action="append", default=[],
                    help="model used by the orchestrator or a planned subagent; repeatable")
    ap.add_argument("--max-age", type=int, default=900, help="seconds after which cached data counts as stale (default 900)")
    ap.add_argument("--cache-dir", help="override ~/.t3/caches (or $T3_HOME/caches)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()
    split = any(value is not None for value in
                (a.session_threshold, a.weekly_threshold, a.weekly_finish_only_threshold))
    if split and a.threshold is not None:
        ap.error("--threshold cannot be combined with split thresholds")

    now = datetime.now(timezone.utc)
    directory = cache_dir(a.cache_dir)
    providers = read_providers(directory, a.provider, a.max_age, now) if directory.is_dir() else []

    model_tokens = {token for model in a.model for token in re.findall(r"[a-z0-9]+", model.lower())}
    fresh = [(p, w) for p in providers if not p["stale"] for w in p["windows"]
             if applies_to_models(w, model_tokens)]
    lowest = min((w["remaining_pct"] for _, w in fresh), default=None)
    details = split_limits(
        fresh,
        20 if a.session_threshold is None else a.session_threshold,
        5 if a.weekly_threshold is None else a.weekly_threshold,
        max(20, a.weekly_finish_only_threshold or 0),
    ) if split else {}
    if not fresh:
        decision = "unknown"
    elif details.get("stop_reasons") or (a.threshold is not None and lowest <= a.threshold):
        decision = "stop"
    else:
        decision = "continue"

    if a.json:
        print(json.dumps({
            "checked_at": now.isoformat(timespec="seconds"),
            "cache_dir": str(directory),
            "threshold_remaining_pct": a.threshold,
            "lowest_remaining_pct": lowest,
            "decision": decision,
            "providers": providers,
            **details,
        }, ensure_ascii=False, indent=2))
    else:
        if not providers:
            print(f"no T3 provider caches with usageLimits in {directory}")
        for p in providers:
            age = "age ?" if p["age_s"] is None else f"age {human_delta(p['age_s'])}"
            flag = " STALE" if p["stale"] else ""
            plan = f" ({p['plan']})" if p["plan"] else ""
            print(f"{p['name']} [{p['provider']}]{plan}: {age}{flag}")
            if p.get("unavailable") and not p["windows"]:
                print(f"  limits unavailable: {p['unavailable']}")
            for w in p["windows"]:
                if w["reset_passed"]:
                    tail = "reset already passed, refreshed on next probe"
                else:
                    tail = f"resets in {human_delta(w['resets_in_s'])}" if w["resets_in_s"] is not None else "reset time unknown"
                print(f"  {w['label']:<18} used {w['used_pct']:>5.1f}%  left {w['remaining_pct']:>5.1f}%  {tail}")
        if split:
            mode = ""
            if details["finish_only"]:
                mode = " (finish only)"
            elif details["economy"]:
                mode = " (economy)"
            print(f"decision: {decision}{mode}")
        elif a.threshold is not None or decision == "unknown":
            print(f"decision: {decision}" + (f" (lowest left {lowest}%, threshold {a.threshold}%)" if lowest is not None and a.threshold is not None else ""))

    if decision == "unknown":
        return 20
    return 10 if decision == "stop" else 0


if __name__ == "__main__":
    sys.exit(main())
