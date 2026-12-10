#!/usr/bin/env python3
"""tools/github-bootstrap <owner/repo> [--dry-run]

One-time, idempotent setup of the game repo on GitHub (ADR-007), for when the
organisation exists. Uses the logged-in `gh`:
- labels: created or updated in place (`gh label create --force`);
- repo settings: squash merge only, auto-merge off, delete branch on merge,
  issues on, wiki off, projects on;
- GitHub Actions enabled, GitHub-owned actions only;
- project board "180 DAYS" (best effort: needs the `project` token scope).
--dry-run prints the planned gh calls as JSON and calls nothing.
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge (ЗР-01)
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from github import GhError, gh, gh_json  # noqa: E402

PROJECT_TITLE = "180 DAYS"
LABELS = [
    ("accepted", "0e8a16", "Человек принял PR: tools/merge может сливать"),
    ("blocked", "b60205", "Задача заблокирована, причина в комментарии"),
    ("needs-human", "d93f0b", "Нужен человек: лицензия, модальное окно, решение"),
    ("main-audit", "e11d21", "В main попал коммит не из слитого PR"),
    ("found-after-green", "fbca04", "Дефект найден после зелёного CI (метрика гейта 2.13)"),
    ("lfs-usage", "c5def5", "Объём LFS близок к квоте"),
    ("agent:claude", "7057ff", "Работу делает агент Claude"),
    ("agent:codex", "1d76db", "Работу делает агент Codex"),
    ("type:task", "0052cc", "Задача"),
    ("type:bug", "d73a4a", "Ошибка"),
    ("type:probe", "5319e7", "Проба или эксперимент с вердиктом"),
]
REPO_SETTINGS = {
    "allow_squash_merge": True,
    "allow_merge_commit": False,
    "allow_rebase_merge": False,
    "allow_auto_merge": False,
    "delete_branch_on_merge": True,
    "squash_merge_commit_title": "PR_TITLE",
    "squash_merge_commit_message": "PR_BODY",
    "has_issues": True,
    "has_wiki": False,
    "has_projects": True,
}


def plan(repo):
    calls = []
    for name, color, desc in LABELS:
        calls.append(("label", ["label", "create", name, "--repo", repo, "--color", color,
                                "--description", desc, "--force"]))
    settings = ["api", "-X", "PATCH", f"repos/{repo}"]
    for key, value in REPO_SETTINGS.items():
        settings += ["-F" if isinstance(value, bool) else "-f",
                     f"{key}={str(value).lower() if isinstance(value, bool) else value}"]
    calls.append(("repo-settings", settings))
    # Workflows pin GitHub-owned actions by SHA; nothing else may run.
    calls.append(("actions", ["api", "-X", "PUT", f"repos/{repo}/actions/permissions",
                              "-F", "enabled=true", "-f", "allowed_actions=selected"]))
    calls.append(("actions-selected", ["api", "-X", "PUT",
                                       f"repos/{repo}/actions/permissions/selected-actions",
                                       "-F", "github_owned_allowed=true",
                                       "-F", "verified_allowed=false"]))
    return calls


def ensure_project(owner, dry_run):
    if dry_run:
        return f"dry-run: gh project create --owner {owner} --title '{PROJECT_TITLE}' если его нет"
    try:
        listing = gh_json("project-list", ["project", "list", "--owner", owner,
                                           "--format", "json"]) or {}
        if any(p.get("title") == PROJECT_TITLE for p in listing.get("projects", [])):
            return "проект уже есть"
        gh("project-create", ["project", "create", "--owner", owner, "--title", PROJECT_TITLE],
           write=True)
        return "проект создан"
    except GhError as exc:
        return f"проект не создан (best effort): {exc}. Нужен scope: gh auth refresh -s project"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="tools/github-bootstrap")
    ap.add_argument("repo", help="owner/repo")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        print("github-bootstrap: нужен аргумент вида owner/repo", file=sys.stderr)
        return 2
    if not args.dry_run:
        print("github-bootstrap: режим применения отключён, пока скрипт не сведён с каноном роя. "
              "Он ставит allow_merge_commit=false (сломает слияние PR с меткой history-import: "
              "tools/merge сливает их merge-коммитом) и has_projects=true с проектом «180 DAYS» "
              "(доски Projects нет, решение команды 10.12.2026), а метки расходятся с "
              "tools/swarm_labels.json. Используйте tools/swarm_github_setup.py. "
              "Подробности: docs/migration/180-days-merge-map.md. "
              "Проверка плана: --dry-run.", file=sys.stderr)
        return 3
    calls = plan(args.repo)
    report = {"repo": args.repo, "dry_run": args.dry_run, "steps": []}
    failed = False
    for key, call in calls:
        step = {"step": key, "command": ["gh", *call]}
        if not args.dry_run:
            try:
                gh(key, call, write=True)
                step["ok"] = True
            except GhError as exc:
                step["ok"], step["error"], failed = False, str(exc), True
        report["steps"].append(step)
    report["project"] = ensure_project(args.repo.split("/")[0], args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
