#!/usr/bin/env python3
"""Идемпотентная настройка GitHub для роя агентов: метки и проверка шаблонов.

Подкоманды: labels, templates --check, all (= labels + templates).
Вывод: один JSON-объект в stdout, диагностика в stderr.
Без --apply всё работает как --dry-run.

Коды возврата: 0 — успех, 2 — ошибка. Доски GitHub Projects нет: её заменяет закреплённая
issue-доска, которую рисует `tools/swarm_queue.py board`.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
LABELS_FILE = Path(__file__).resolve().parent / "swarm_labels.json"
DEFAULT_REPOS = ["cl4uneck/pig-game-development", "cl4uneck/pig-game-base"]

TEMPLATE_FILES = [
    ".github/ISSUE_TEMPLATE/task.yml",
    ".github/ISSUE_TEMPLATE/playtest-feedback.yml",
    ".github/ISSUE_TEMPLATE/needs-human.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/pull_request_template.md",
]
FORM_FILES = TEMPLATE_FILES[:3]

# Runner: (args, stdin) -> (returncode, stdout, stderr); args без слова `gh`.
Runner = Callable[[list, "str | None"], tuple]


class GhError(Exception):
    pass


def default_runner(args: list, stdin: "str | None" = None) -> tuple:
    try:
        proc = subprocess.run(
            ["gh", *args], input=stdin, capture_output=True, text=True, encoding="utf-8"
        )
    except FileNotFoundError:
        return 127, "", "gh not found"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def gh(runner: Runner, args: list, stdin: "str | None" = None, check: bool = True) -> str:
    rc, out, err = runner(args, stdin)
    if rc != 0 and check:
        raise GhError(f"gh {' '.join(args)}: {err.strip() or out.strip()}")
    return out


def gh_json(runner: Runner, args: list):
    out = gh(runner, args)
    return json.loads(out) if out.strip() else None


# ---------- метки ----------

def load_labels(path: Path = LABELS_FILE) -> list:
    return json.loads(path.read_text(encoding="utf-8"))["labels"]


def plan_labels(current: list, desired: list) -> list:
    """План по репозиторию: create / update / unchanged. Лишние метки не трогаем."""
    cur = {c["name"].lower(): c for c in current}
    plan = []
    for d in desired:
        c = cur.get(d["name"].lower())
        if c is None:
            action = "create"
        elif (
            c.get("name") != d["name"]
            or (c.get("color") or "").lower() != d["color"].lower()
            or (c.get("description") or "") != d["description"]
        ):
            action = "update"
        else:
            action = "unchanged"
        plan.append({"name": d["name"], "action": action})
    return plan


def cmd_labels(runner: Runner, repos: list, apply: bool, labels_path: Path = LABELS_FILE) -> dict:
    desired = load_labels(labels_path)
    result = {"command": "labels", "applied": apply, "repos": {}}
    for repo in repos:
        current = gh_json(
            runner,
            ["label", "list", "--repo", repo, "--json", "name,color,description", "--limit", "200"],
        ) or []
        plan = plan_labels(current, desired)
        by = {d["name"]: d for d in desired}
        if apply:
            for p in plan:
                if p["action"] == "unchanged":
                    continue
                d = by[p["name"]]
                gh(runner, ["label", "create", d["name"], "--repo", repo, "--color", d["color"],
                            "--description", d["description"], "--force"])
        counts = {k: sum(1 for p in plan if p["action"] == k) for k in ("create", "update", "unchanged")}
        result["repos"][repo] = {"counts": counts, "plan": plan}
    return result


# ---------- шаблоны ----------

ITEM_RE = re.compile(r"^(\s*)- ")


def check_form(text: str) -> list:
    """Минимальная проверка YAML-формы подмножества (без PyYAML). Возвращает список ошибок."""
    errors = []
    if "\t" in text:
        errors.append("табуляция в отступах")
    lines = text.splitlines()
    top = {m.group(1) for m in (re.match(r"^([A-Za-z_]+):", ln) for ln in lines) if m}
    for key in ("name", "description", "body"):
        if key not in top:
            errors.append(f"нет ключа верхнего уровня: {key}")
    if "body" not in top:
        return errors
    start = next(i for i, ln in enumerate(lines) if re.match(r"^body:\s*$", ln))
    block = []
    for ln in lines[start + 1:]:
        if ln.strip() and not ln.startswith(" "):
            break
        block.append(ln)
    items = [(i, ITEM_RE.match(ln).group(1)) for i, ln in enumerate(block) if ITEM_RE.match(ln)]
    if not items:
        errors.append("body пуст")
        return errors
    base = min(len(ind) for _, ind in items)
    starts = [i for i, ind in items if len(ind) == base]
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(block)
        chunk = block[i:end]
        head = chunk[0].strip()
        has_type = head.startswith("- type:") or any(
            re.match(r"^\s{%d}type:" % (base + 2), ln) for ln in chunk[1:]
        )
        if not has_type:
            errors.append(f"элемент body #{n + 1} без type")
        if "type: textarea" in "\n".join(chunk) or "type: dropdown" in "\n".join(chunk) or "type: input" in "\n".join(chunk):
            if "label:" not in "\n".join(chunk):
                errors.append(f"элемент body #{n + 1} без attributes.label")
    return errors


def cmd_templates(root: Path = ROOT) -> dict:
    files = {}
    ok = True
    for rel in TEMPLATE_FILES:
        p = root / rel
        entry = {"exists": p.is_file(), "errors": []}
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            if rel in FORM_FILES:
                entry["errors"] = check_form(text)
            elif rel.endswith("config.yml"):
                if "blank_issues_enabled" not in text:
                    entry["errors"].append("нет blank_issues_enabled")
            elif rel.endswith("pull_request_template.md"):
                if "<!-- swarm:pr " not in text:
                    entry["errors"].append("нет машинного блока swarm:pr")
        else:
            entry["errors"].append("файл не найден")
        if entry["errors"]:
            ok = False
        files[rel] = entry
    return {"command": "templates", "ok": ok, "files": files}


# ---------- all ----------

def cmd_all(runner: Runner, apply: bool, repos: list) -> tuple:
    out = {"command": "all", "applied": apply}
    out["labels"] = cmd_labels(runner, repos, apply)
    out["templates"] = cmd_templates()
    out["done"] = ["labels", "templates"]
    return out, (0 if out["templates"]["ok"] else 2)


# ---------- CLI ----------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def mode(sp):
        g = sp.add_mutually_exclusive_group()
        g.add_argument("--dry-run", action="store_true", help="только план (по умолчанию)")
        g.add_argument("--apply", action="store_true", help="выполнить изменения")

    sp = sub.add_parser("labels")
    sp.add_argument("--repo", action="append", help="OWNER/NAME, можно несколько")
    mode(sp)
    sp = sub.add_parser("templates")
    sp.add_argument("--check", action="store_true")
    sp = sub.add_parser("all")
    sp.add_argument("--repo", action="append", help="OWNER/NAME, можно несколько")
    mode(sp)
    return p


def main(argv: "list | None" = None, runner: Runner = default_runner, out=None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    apply = bool(getattr(args, "apply", False))
    repos = getattr(args, "repo", None) or DEFAULT_REPOS
    try:
        if args.cmd == "labels":
            res, code = cmd_labels(runner, repos, apply), 0
        elif args.cmd == "templates":
            res = cmd_templates()
            code = 0 if res["ok"] else 2
        else:
            res, code = cmd_all(runner, apply, repos)
    except (GhError, OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        res, code = {"error": str(e)}, 2
    out.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
