#!/usr/bin/env python3
"""tools/install-agent-guards [--check | --uninstall] [--global-claude] [--repo PATH ...]

Idempotent per-machine install of the agent guards (ADR-007) for both repos of
the workspace: this one (pig-game-development) and the sibling pig-game-base
(found next to the main checkout of this repo, or next to ../worktrees when run
from a worktree; --repo PATH, repeatable, replaces the autodetection). Run it
once per machine and again after the guard files change. For each repo:
1. `git config core.hooksPath .githooks` in the repo. A different earlier value
   is kept in `git config pig.prevHooksPath` and restored by --uninstall;
2. copies .codex/rules/guards.rules to $CODEX_HOME/rules/ (pig-guards.rules, or
   pig-guards-base.rules for pig-game-base; the name follows the repository,
   not the name of the worktree directory; CODEX_HOME defaults to ~/.codex):
   Codex loads project rules only for trusted projects, user rules always;
3. if the repo has .claude/hooks/guard.sh: registers it as a Codex PreToolUse
   hook in $CODEX_HOME/hooks.json (Codex has no project hooks), same backup and
   diff. The registered path is the MAIN checkout of the repo (parent of the
   git common dir), never a worktree, so removing a worktree does not break it
   and a second install from another worktree adds nothing. guard_bash.py does
   nothing outside cl4uneck/pig-game-development and cl4uneck/pig-game-base.
   Codex runs a new hook only after a human trusts it once with /hooks;
4. if the repo uses LFS (.gitattributes has filter=lfs): `git lfs install
   --local --skip-repo` (core.hooksPath=.githooks already calls git lfs).

Claude Code loads the project .claude/settings.json by itself, so the user
settings $CLAUDE_CONFIG_DIR/settings.json (default ~/.claude/settings.json)
are NOT touched, unless --global-claude is given: then permissions.deny of
the repo is merged into them (backup and diff).

--check changes nothing and prints the state as JSON (exit 0 when everything
is installed in every repo, 1 otherwise).
--uninstall puts everything back: hooksPath (to pig.prevHooksPath or unset),
the Codex rules file, the hook groups of this repo in hooks.json, and with
--global-claude the deny rules this repo contributed.
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import difflib
import json
import os
import shutil
import subprocess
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


def main_checkout(repo):
    """The main working tree of the repo: parent of the git common dir.

    A worktree is a temporary checkout, so guard paths must point at the main one.
    """
    code, common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if code == 0 and common:
        cand = Path(common).resolve().parent
        if (cand / ".claude/hooks/guard.sh").exists() or not (repo / ".claude/hooks/guard.sh").exists():
            return cand
    return repo


def repo_identity(repo):
    """pig-game-development | pig-game-base | the main checkout's directory name."""
    code, url = git(repo, "remote", "get-url", "origin")
    name = url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1] if code == 0 and url else ""
    if name.endswith(".git"):
        name = name[:-4]
    return name if name.startswith("pig-game-") else main_checkout(repo).name


def rules_dst(repo):
    name = "pig-guards-base.rules" if repo_identity(repo) == "pig-game-base" else "pig-guards.rules"
    return codex_home() / "rules" / name


def has_hook(repo):
    return (main_checkout(repo) / ".claude/hooks/guard.sh").exists()


def sibling_repos(repo):
    """The workspace's pig-game-base next to this repo (or next to ../worktrees)."""
    main = main_checkout(repo)
    candidates = [main.parent / "pig-game-base", repo.parent / "pig-game-base"]
    if repo.parent.name == "worktrees":
        candidates.append(repo.parent.parent / "pig-game-base")
    for cand in candidates:
        if cand != repo and cand != main and (cand / ".githooks/pre-push").exists() \
                and (cand / ".git").exists():
            return [cand.resolve()]
    return []


def guard_command(repo):
    return f'sh "{(main_checkout(repo) / ".claude/hooks/guard.sh").as_posix()}"'


def codex_hook_groups(repo):
    hook = {"type": "command", "command": guard_command(repo), "timeout": 15}
    return [{"matcher": "^Bash$", "hooks": [hook]},
            {"matcher": "^(apply_patch|Edit|Write)$", "hooks": [dict(hook)]}]


def codex_hooks_present(data, repo):
    groups = ((data.get("hooks") or {}).get("PreToolUse") or [])
    return [g for g in codex_hook_groups(repo) if g in groups]


def codex_hooks_missing(data, repo):
    groups = ((data.get("hooks") or {}).get("PreToolUse") or [])
    return [g for g in codex_hook_groups(repo) if g not in groups]


def launcher_ok(repo):
    """Run the hook launcher the way the agents do: it must start and allow `git status`."""
    try:
        out = subprocess.run(["sh", (main_checkout(repo) / ".claude/hooks/guard.sh").as_posix()],
                             timeout=30, env=dict(os.environ, PIG_GUARD_FORCE="1"),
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


def prev_hooks_path(repo):
    code, value = git(repo, "config", "--local", "--get", "pig.prevHooksPath")
    return value if code == 0 else None


def state(repo, global_claude=False):
    _, hooks = git(repo, "config", "--local", "--get", "core.hooksPath")
    rules_src = repo / ".codex/rules/guards.rules"
    rules_path = rules_dst(repo)
    settings = claude_home() / "settings.json"
    missing, settings_error = [], None
    if global_claude:
        try:
            user, _ = read_user_settings(settings)
            user_deny = set((user.get("permissions") or {}).get("deny") or [])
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
        "main_checkout": str(main_checkout(repo)),
        "hooks_path": {"expected": HOOKS_PATH, "actual": hooks or None, "ok": hooks == HOOKS_PATH},
        "codex_rules": {
            "path": str(rules_path),
            "ok": rules_path.exists() and rules_path.read_bytes() == rules_src.read_bytes(),
        },
        "claude_deny": {"path": str(settings), "checked": global_claude, "missing": missing,
                        "error": settings_error, "ok": not missing and not settings_error,
                        "note": "без --global-claude пользовательские настройки Claude не "
                                "проверяются и не меняются (проектный .claude/settings.json "
                                "Claude загружает сам)"},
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


def install(repo, global_claude=False):
    changed = []
    code, hooks = git(repo, "config", "--local", "--get", "core.hooksPath")
    if hooks != HOOKS_PATH:
        if code == 0 and hooks and prev_hooks_path(repo) is None:
            git(repo, "config", "--local", "pig.prevHooksPath", hooks)
            changed.append(f"прежний core.hooksPath ({hooks}) сохранён в pig.prevHooksPath")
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

    if global_claude:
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


def uninstall(repo, global_claude=False):
    """Undo install(): hooksPath, rules file, Codex hook groups (and deny rules)."""
    changed = []
    _, hooks = git(repo, "config", "--local", "--get", "core.hooksPath")
    if hooks == HOOKS_PATH:
        prev = prev_hooks_path(repo)
        if prev is not None:
            git(repo, "config", "--local", "core.hooksPath", prev)
            changed.append(f"core.hooksPath возвращён к {prev}")
        else:
            git(repo, "config", "--local", "--unset", "core.hooksPath")
            changed.append("core.hooksPath удалён")
    if prev_hooks_path(repo) is not None:
        git(repo, "config", "--local", "--unset", "pig.prevHooksPath")

    dst = rules_dst(repo)
    if dst.exists():
        dst.unlink()
        changed.append(f"удалены правила Codex {dst}")

    hooks_file = codex_home() / "hooks.json"
    if hooks_file.exists():
        data, old_text = read_user_settings(hooks_file)
        present = codex_hooks_present(data, repo) if has_hook(repo) else []
        if present:
            groups = data["hooks"]["PreToolUse"]
            data["hooks"]["PreToolUse"] = [g for g in groups if g not in present]
            write_with_backup(hooks_file, old_text, data, changed)
            changed.append(f"из {hooks_file} убраны хуки Codex: {len(present)}")

    if global_claude:
        path = claude_home() / "settings.json"
        if path.exists():
            data, old_text = read_user_settings(path)
            deny = (data.get("permissions") or {}).get("deny") or []
            mine = set(repo_deny(repo))
            kept = [d for d in deny if d not in mine]
            if len(kept) != len(deny):
                data["permissions"]["deny"] = kept
                write_with_backup(path, old_text, data, changed)
                changed.append(f"из {path} убрано правил deny: {len(deny) - len(kept)}")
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
    ap.add_argument("--uninstall", action="store_true",
                    help="вернуть всё назад: core.hooksPath, правила и хуки Codex")
    ap.add_argument("--global-claude", action="store_true",
                    help="также вливать permissions.deny в ~/.claude/settings.json "
                         "(по умолчанию настройки пользователя Claude не трогаются)")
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
        states = [state(r, args.global_claude) for r in repos]
        ok = all(s["ok"] for s in states)
        print(json.dumps({"ok": ok, "repos": states}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    code = 0
    for repo in repos:
        try:
            changed = (uninstall if args.uninstall else install)(repo, args.global_claude)
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"install-agent-guards [{repo.name}]: {exc}. Ничего не перезаписано.",
                  file=sys.stderr)
            return 2
        print(f"install-agent-guards [{repo.name}]: "
              + ("; ".join(changed) if changed else
                 "нечего убирать" if args.uninstall else "всё уже установлено"))
        if not args.uninstall and has_hook(repo):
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
