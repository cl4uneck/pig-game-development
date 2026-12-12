#!/usr/bin/env python3
"""Кто я в рое: участник (gh), буква, метка машины, вендор агента (только stdlib).

  python3 whoami.py [--handle H] [--vendor V] [--repo-root DIR]
Вывод: один JSON {handle, letter, machine, vendor, vendor_source, warnings[]}.
Код 0 — участник определён и есть в swarm_config.json; 2 — не определён.
Авторизация проверяет gh и локальный Git Credential Manager до обращения к человеку.

Источники:
  handle  — `gh api user --jq .login` (или --handle);
  letter  — swarm_config.json → participants;
  machine — отметка описи (`merge_inventory.py --mark`), файл machine-inventory.json в каталоге
            состояния пользователя (XDG_STATE_HOME или ~/.local/state; Windows — LOCALAPPDATA);
  vendor  — --vendor, иначе переменная PIG_AGENT_VENDOR, иначе признаки среды: CLAUDECODE → anthropic,
            CODEX_* → openai; не определился — `unknown` (спроси у себя: какая ты модель).
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
import subprocess
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(DEFAULT_ROOT / "tools"))
from swarm_lib import GitHubError, run_gh


def marker_path(env: dict | None = None, nt: bool | None = None) -> Path:
    env = os.environ if env is None else env
    nt = (os.name == "nt") if nt is None else nt
    if nt:
        base = Path(env.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "pig-game" / "machine-inventory.json"


def machine_label(path: Path | None = None) -> str | None:
    path = path or marker_path()
    try:
        label = json.loads(path.read_text(encoding="utf-8")).get("label")
    except (OSError, ValueError, AttributeError):
        return None
    return label if isinstance(label, str) and label else None


def detect_vendor(env: dict | None = None, override: str | None = None) -> tuple[str, str]:
    env = os.environ if env is None else env
    if override:
        return override.lower(), "flag"
    if env.get("PIG_AGENT_VENDOR"):
        return env["PIG_AGENT_VENDOR"].lower(), "env:PIG_AGENT_VENDOR"
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"):
        return "anthropic", "env:CLAUDECODE"
    if any(k.startswith("CODEX_") for k in env):
        return "openai", "env:CODEX_*"
    return "unknown", "none"


def gh_login() -> str | None:
    try:
        code, stdout, _ = run_gh(["api", "user", "--jq", ".login"], timeout=30)
    except (GitHubError, OSError, subprocess.SubprocessError):
        return None
    login = stdout.strip()
    return login if code == 0 and login else None


def resolve(root: Path, handle: str | None, vendor: str | None, env: dict | None = None,
            label_path: Path | None = None) -> tuple[int, dict]:
    warnings: list[str] = []
    cfg = json.loads((root / "tools" / "swarm_config.json").read_text(encoding="utf-8"))
    handle = handle or gh_login()
    result: dict = {"handle": handle, "letter": None, "machine": machine_label(label_path)}
    result["vendor"], result["vendor_source"] = detect_vendor(env, vendor)
    if not handle:
        warnings.append("не удалось определить участника: проверь gh auth status и локальный Git Credential Manager, затем сообщи человеку")
    else:
        result["letter"] = cfg.get("participants", {}).get(handle)
        if result["letter"] is None:
            warnings.append(f"{handle} нет в swarm_config.json → participants")
    if result["machine"] is None:
        warnings.append("нет отметки описи машины: скилл machine-inventory")
    if result["vendor"] == "unknown":
        warnings.append("вендор не определён: передай --vendor anthropic|openai|google")
    result["warnings"] = warnings
    return (0 if result["letter"] else 2), result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--handle")
    ap.add_argument("--vendor")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    a = ap.parse_args(argv)
    try:
        code, result = resolve(a.repo_root, a.handle, a.vendor)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
