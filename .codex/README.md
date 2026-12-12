# Codex Stop hook

Copy `hooks-stop.json` to `$CODEX_HOME/hooks.json` (merge its Stop entry if the file already contains other hooks), then open `/hooks` in Codex and trust the hook. The project-level `.codex/hooks.json` is ignored in Git worktrees. The hook activates only when `.task.json` or `.evidence` exists at the repository root and requires Python 3.8 or newer.

ADR-017 removed `tools/merge`; DoD verification uses `tools/harness/run_gate.py` and the Stop hook (`stop_gate.py`). The current `--check-install` still compares against the older `tools/harness/codex-hooks.json` template and reports drift for this updated hook; the checker and old template need a coordinated update.
