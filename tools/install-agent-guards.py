#!/usr/bin/env python3
"""tools/install-agent-guards [--check] [--repo PATH ...]

Idempotent per-machine install of the agent guards (ADR-007) for both repos of
the workspace: this one (pig-game-development) and the sibling pig-game-base
(found next to this repo, or next to ../worktrees when run from a worktree;
--repo PATH, repeatable, replaces the autodetection). Run it once per machine
and again after the guard files change. For each repo:
1. `git config core.hooksPath .githooks` in the repo;
2. copies .codex/rules/guards.rules to $CODEX_HOME/rules/pig-guards.rules
   (pig-guards-<repo>.rules for the base repo; CODEX_HOME defaults to ~/.codex):
   Codex loads project rules only for trusted projects, user rules always;
3. merges permissions.deny from the repo's .claude/settings.json into
   $CLAUDE_CONFIG_DIR/settings.json (default ~/.claude/settings.json) without
   touching other keys. The old file is backed up and a diff is printed;
4. if the repo has .claude/hooks/guard.sh: registers it as a Codex PreToolUse
   hook in $CODEX_HOME/hooks.json, same backup and diff. Codex runs a new hook
   only after a human trusts it once with /hooks;
5. if the repo uses LFS (.gitattributes has filter=lfs): `git lfs install
   --local --skip-repo` (core.hooksPath=.githooks already calls git lfs).

--check changes nothing and prints the state as JSON (exit 0 when everything
is installed in every repo, 1 otherwise).
"""
import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOOKS_PATH = ".githooks"


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def git(repo, *args):
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return out.returncode, out.stdout.strip()


def uses_lfs(repo):
    attrs = repo / ".gitattributes"
    return attrs.exists() and "filter=lfs" in attrs.read_text(encoding="utf-8", errors="replace")


def rules_dst(repo):
    name = "pig-guards.rules" if repo.name != "pig-game-base" else "pig-guards-base.rules"
    return codex_home() / "rules" / name


def has_hook(repo):
    return (repo / ".claude/hooks/guard.sh").exists()


def sibling_repos(repo):
    """The workspace's pig-game-base next to this repo (or next to ../worktrees)."""
    candidates = [repo.parent / "pig-game-base"]
    if repo.parent.name == "worktrees":
        candidates.append(repo.parent.parent / "pig-game-base")
    for cand in candidates:
        if cand != repo and (cand / ".githooks/pre-push").exists() and (cand / ".git").exists():
            return [cand.resolve()]
    return []


def guard_command(repo):
    return f'sh "{(repo / ".claude/hooks/guard.sh").as_posix()}"'


def codex_hook_groups(repo):
    hook = {"type": "command", "command": guard_command(repo), "timeout": 15}
    return [{"matcher": "^Bash$", "hooks": [hook]},
            {"matcher": "^(apply_patch|Edit|Write)$", "hooks": [dict(hook)]}]


def codex_hooks_missing(data, repo):
    groups = ((data.get("hooks") or {}).get("PreToolUse") or [])
    return [g for g in codex_hook_groups(repo) if g not in groups]


def launcher_ok(repo):
    """Run the hook launcher the way the agents do: it must start and allow `git status`."""
    try:
        out = subprocess.run(["sh", str(repo / ".claude/hooks/guard.sh")], timeout=30,
                             input='{"tool_name":"Bash","tool_input":{"command":"git status"}}',
                             capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return out.returncode == 0, out.stderr.strip() or None


def repo_deny(repo):
    data = json.loads((repo / ".claude/settings.json").read_text(encoding="utf-8"))
    return data["permissions"]["deny"]


def read_user_settings(path):
    if not path.exists():
        return {}, ""
    text = path.read_text(encoding="utf-8")
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: ожидался JSON-объект")
    return data, text


def write_with_backup(path, old_text, data, changed):
    new_text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copyfile(path, backup)
        changed.append(f"резервная копия {backup}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    sys.stdout.writelines(difflib.unified_diff(
        old_text.splitlines(True), new_text.splitlines(True),
        fromfile=f"{path} (было)", tofile=f"{path} (стало)"))


def state(repo):
    _, hooks = git(repo, "config", "--local", "--get", "core.hooksPath")
    rules_src = repo / ".codex/rules/guards.rules"
    rules_path = rules_dst(repo)
    settings = claude_home() / "settings.json"
    try:
        user, _ = read_user_settings(settings)
        user_deny = set((user.get("permissions") or {}).get("deny") or [])
        settings_error = None
    except ValueError as exc:
        user_deny, settings_error = set(), str(exc)
    missing = [d for d in repo_deny(repo) if d not in user_deny]
    hooks_file = codex_home() / "hooks.json"
    try:
        codex_missing = len(codex_hooks_missing(read_user_settings(hooks_file)[0], repo)) \
            if has_hook(repo) else 0
        hooks_error = None
    except ValueError as exc:
        codex_missing, hooks_error = None, str(exc)
    _, lfs = git(repo, "config", "--local", "--get", "filter.lfs.process")
    launcher, launcher_err = launcher_ok(repo) if has_hook(repo) else (True, None)
    result = {
        "repo": str(repo),
        "hooks_path": {"expected": HOOKS_PATH, "actual": hooks or None, "ok": hooks == HOOKS_PATH},
        "codex_rules": {
            "path": str(rules_path),
            "ok": rules_path.exists() and rules_path.read_bytes() == rules_src.read_bytes(),
        },
        "claude_deny": {"path": str(settings), "missing": missing,
                        "error": settings_error, "ok": not missing and not settings_error},
        "codex_hooks": {"path": str(hooks_file), "missing_groups": codex_missing,
                        "error": hooks_error, "ok": codex_missing == 0,
                        "note": "Codex запустит хук только после /hooks -> trust (человек)"},
        "lfs_filters": {"filter.lfs.process": lfs or None,
                        "ok": bool(lfs) or not uses_lfs(repo)},
        "hook_launcher": {"command": guard_command(repo), "ok": launcher,
                          "error": launcher_err},
    }
    result["ok"] = all(v["ok"] for v in result.values() if isinstance(v, dict))
    return result


def install(repo):
    changed = []
    code, hooks = git(repo, "config", "--local", "--get", "core.hooksPath")
    if hooks != HOOKS_PATH:
        code, _ = git(repo, "config", "--local", "core.hooksPath", HOOKS_PATH)
        if code:
            raise RuntimeError("git config core.hooksPath не удался")
        changed.append(f"core.hooksPath = {HOOKS_PATH}")

    src = repo / ".codex/rules/guards.rules"
    dst = rules_dst(repo)
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        changed.append(f"скопированы правила Codex в {dst}")

    path = claude_home() / "settings.json"
    data, old_text = read_user_settings(path)
    perms = data.setdefault("permissions", {})
    deny = perms.setdefault("deny", [])
    added = [d for d in repo_deny(repo) if d not in deny]
    if added:
        deny.extend(added)
        write_with_backup(path, old_text, data, changed)
        changed.append(f"в {path} добавлено правил deny: {len(added)}")

    hooks_file = codex_home() / "hooks.json"
    data, old_text = read_user_settings(hooks_file)
    missing = codex_hooks_missing(data, repo) if has_hook(repo) else []
    if missing:
        data.setdefault("hooks", {}).setdefault("PreToolUse", []).extend(missing)
        write_with_backup(hooks_file, old_text, data, changed)
        changed.append(f"в {hooks_file} добавлены хуки Codex: {len(missing)} "
                       "(человек один раз подтверждает их в Codex через /hooks)")

    _, lfs = git(repo, "config", "--local", "--get", "filter.lfs.process")
    if not lfs and uses_lfs(repo):
        code, _ = git(repo, "lfs", "install", "--local", "--skip-repo")
        if code:
            raise RuntimeError("git lfs install --local --skip-repo не удался: установлен ли git-lfs?")
        changed.append("git lfs install --local --skip-repo")
    return changed


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="tools/install-agent-guards")
    ap.add_argument("--check", action="store_true",
                    help="только показать состояние (JSON; код 1, если что-то не установлено)")
    ap.add_argument("--repo", action="append", metavar="PATH",
                    help="корень репозитория, можно несколько; по умолчанию этот репозиторий "
                         "и соседний pig-game-base")
    args = ap.parse_args(argv)
    if args.repo:
        repos = [Path(r).resolve() for r in args.repo]
    else:
        here = Path(__file__).resolve().parent.parent
        repos = [here, *sibling_repos(here)]
    if args.check:
        states = [state(r) for r in repos]
        ok = all(s["ok"] for s in states)
        print(json.dumps({"ok": ok, "repos": states}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    code = 0
    for repo in repos:
        try:
            changed = install(repo)
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"install-agent-guards [{repo.name}]: {exc}. Ничего не перезаписано.",
                  file=sys.stderr)
            return 2
        print(f"install-agent-guards [{repo.name}]: "
              + ("; ".join(changed) if changed else "всё уже установлено"))
        if has_hook(repo):
            ok, err = launcher_ok(repo)
            if not ok:
                print("install-agent-guards: хук .claude/hooks/guard.sh не запускается "
                      f"({err}). Пока это так, агенты не смогут выполнять команды: нужен sh "
                      "(Git Bash на Windows) и Python 3 (python3, python или py -3).",
                      file=sys.stderr)
                code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
