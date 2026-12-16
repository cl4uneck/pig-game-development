#!/usr/bin/env python3
"""Claude Code status line: saves the subscription usage limits to a file.

Claude Code passes the session JSON to the status line command on stdin.
For subscribers it contains rate_limits.five_hour / seven_day with
used_percentage (0-100) and resets_at (Unix seconds). The model itself never
sees these numbers, so this script stores them in
~/.claude/state/rate-limits.json for scripts/limits.py to read.

Install (user settings, ~/.claude/settings.json):
  "statusLine": {"type": "command",
                 "command": "python3 <workspace>/pig-game-development/.agents/skills/heavy-research/scripts/statusline_rate_limits.py"}
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import json
import os
import tempfile
import time

STATE = os.path.expanduser(os.environ.get("CLAUDE_RATE_LIMITS_FILE", "~/.claude/state/rate-limits.json"))


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        print("")
        return
    rl = data.get("rate_limits") or {}
    if rl:
        snap = {"captured_at": int(time.time()), "session_id": data.get("session_id"), "rate_limits": rl}
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(STATE), prefix=".rate-limits.")
            with os.fdopen(fd, "w") as f:
                json.dump(snap, f)
            os.replace(tmp, STATE)
        except Exception:
            pass
    parts = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        w = rl.get(key) or {}
        if isinstance(w.get("used_percentage"), (int, float)):
            parts.append(f"{label} {w['used_percentage']:.0f}%")
    ctx = (data.get("context_window") or {}).get("used_percentage")
    if isinstance(ctx, (int, float)):
        parts.append(f"ctx {ctx:.0f}%")
    model = (data.get("model") or {}).get("display_name")
    if model:
        parts.insert(0, model)
    print(" · ".join(parts))


if __name__ == "__main__":
    main()
