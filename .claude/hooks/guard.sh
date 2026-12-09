#!/bin/sh
# Канон — pig-game-development/.claude/hooks/; копии в других репозиториях совпадают с ним байт в байт.
# Launcher for guard_bash.py (Claude Code and Codex PreToolUse hooks).
# Works in sh on macOS/Linux and in Git Bash on Windows, where python3 is often
# missing or is the Microsoft Store stub: each candidate is probed first.
# No Python 3 at all -> exit 2, so the tool call is blocked, not let through.
here=${0%/*}
[ "$here" = "$0" ] && here=.
for py in python3 python "py -3"; do
    if $py -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1; then
        exec $py "$here/guard_bash.py" "$@"
    fi
done
echo "guard: Python 3 не найден (пробовал python3, python, py -3). Вызов заблокирован: установите Python 3 и запустите tools/install-agent-guards --check." >&2
exit 2
