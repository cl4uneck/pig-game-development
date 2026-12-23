"""Offline validation of backlog cards and their dependency graph."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import json
import re
from pathlib import Path
from typing import Any

import team_data as lib

TYPES = ("task", "decision", "human")
MILESTONES = ("M0", "M1a", "M1b", "M2", "M3", "M4", "M5", "M6")
TRACKS = ("A", "B", "C", "D", "meta")
REPOS = ("development", "base")
SIZES = ("S", "M", "L")
FORS = ("O", "S", "C")
HUMAN_KINDS = ("auth", "license", "modal", "secret", "payment", "style", "playtest", "physical")
PRIORITIES = (1, 2, 3)

MAX_TITLE = 200


class SeedError(Exception):
    """Ошибка данных (код 1)."""


def load_seed(path: str | Path) -> tuple[list[dict], dict]:
    """Вернуть (объекты, метаданные). Поддерживает массив и `{"tasks": [...]}`."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SeedError(f"не прочитан seed {path}: {exc}") from exc
    meta: dict = {}
    if isinstance(data, dict):
        tasks = data.get("tasks")
        meta = {k: v for k, v in data.items() if k != "tasks"}
    else:
        tasks = data
    if not isinstance(tasks, list):
        raise SeedError("seed должен быть массивом объектов или объектом с массивом `tasks`")
    return tasks, meta


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def normalize(objs: list[dict]) -> list[dict]:
    """Привести объекты к полной схеме; у `human` вычислить `blocks`, если не заданы."""
    result: list[dict] = []
    for raw in objs:
        o = {
            "id": _str(raw.get("id")).strip(), "title": _str(raw.get("title")).strip(),
            "type": raw.get("type"), "milestone": raw.get("milestone"), "track": raw.get("track") or None,
            "repo": raw.get("repo"), "source": _str(raw.get("source")).strip(),
            "depends_on": list(raw.get("depends_on") or []), "files": list(raw.get("files") or []),
            "unity_editor": raw.get("unity_editor", False), "role": _str(raw.get("role")).strip(),
            "size": raw.get("size"), "for": lib.normalize_letter(raw.get("for")) or None,
            "needs_human": bool(raw.get("needs_human", False)),
            "human_reason": _str(raw.get("human_reason")).strip(),
            "human_kind": raw.get("human_kind") or None, "tried": _str(raw.get("tried")).strip(),
            "priority": raw.get("priority"), "goal": _str(raw.get("goal")).strip(),
            "acceptance": list(raw.get("acceptance") or []), "evidence": list(raw.get("evidence") or []),
            "notes": _str(raw.get("notes")).strip(),
            "blocks": list(raw["blocks"]) if isinstance(raw.get("blocks"), list) else None,
        }
        result.append(o)
    for o in result:
        if o["blocks"] is None:
            o["blocks"] = [d["id"] for d in result if o["id"] in d["depends_on"]] if o["type"] == "human" else []
    return result


def derived_labels(obj: dict) -> list[str]:
    """Метки, выводимые из объекта (без статуса)."""
    labels = [f"type:{obj['type']}", obj["milestone"]]
    if obj.get("track"):
        labels.append(f"track:{obj['track']}")
    labels.append(f"repo:{obj['repo']}")
    if obj.get("for"):
        labels.append(f"for:{obj['for']}")
    labels.append(f"prio:{obj['priority']}")
    if obj.get("unity_editor") is True:
        labels.append("unity-editor")
    if obj["type"] == "human":
        labels.append("needs-human")
    return labels


def render_title(obj: dict) -> str:
    return f"[{obj['id']}] {obj['title']}"


def _find_cycle(objs: list[dict]) -> list[str] | None:
    graph = {o["id"]: [d for d in o["depends_on"] if isinstance(d, str)] for o in objs}
    color: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if nxt not in graph:
                continue
            if color.get(nxt, 0) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if color.get(nxt, 0) == 0:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        color[node] = 2
        return None

    for node in graph:
        if color.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return None


def validate_seed(raw_objs: list, known_ids: set[str] | None = None, allow_missing: bool = False,
                  label_set: set[str] | None = None) -> dict:
    """Проверки без сети. `known_ids` — ID уже существующих issues (пусто — только seed)."""
    errors: list[str] = []
    warnings: list[str] = []
    known_ids = known_ids or set()
    if label_set is None:
        label_set = load_label_set()
    dicts = [o for o in raw_objs if isinstance(o, dict)]
    if len(dicts) != len(raw_objs):
        errors.append("в seed есть элементы, не являющиеся объектами")
    objs = normalize(dicts)
    counts = {"total": len(objs), "task": 0, "decision": 0, "human": 0}
    seen: dict[str, int] = {}
    for o in objs:
        if o["type"] in counts:
            counts[o["type"]] += 1
    for raw, o in zip(dicts, objs):
        oid = o["id"] or "<без id>"
        pre = f"{oid}: "

        def err(msg: str) -> None:
            errors.append(pre + msg)

        if not o["id"]:
            err("пустой id")
        elif re.search(r"[\s\[\]]", o["id"]):
            err("id не должен содержать пробелов и скобок")
        else:
            seen[o["id"]] = seen.get(o["id"], 0) + 1
        for key in ("title", "source") + (() if o["type"] == "human" else ("role",)):
            if not o[key]:
                err(f"нет поля `{key}`")
        if o["title"] and len(render_title(o)) > MAX_TITLE:
            err(f"заголовок длиннее {MAX_TITLE} символов ({len(render_title(o))})")
        if o["type"] not in TYPES:
            err(f"type={o['type']!r}, допустимо: {'|'.join(TYPES)}")
        if o["milestone"] not in MILESTONES:
            err(f"milestone={o['milestone']!r}, допустимо: {'|'.join(MILESTONES)}")
        if o["track"] is not None and o["track"] not in TRACKS:
            err(f"track={o['track']!r}, допустимо: {'|'.join(TRACKS)}|null")
        if o["repo"] not in REPOS:
            err(f"repo={o['repo']!r}, допустимо: {'|'.join(REPOS)}")
        if o["size"] not in SIZES and not (o["type"] == "human" and o["size"] is None):
            err(f"size={o['size']!r}, допустимо: {'|'.join(SIZES)}")
        if o["for"] is not None and o["for"] not in FORS:
            err(f"for={o['for']!r}, допустимо: {'|'.join(FORS)}|null")
        if o["priority"] not in PRIORITIES or isinstance(o["priority"], bool):
            err(f"priority={o['priority']!r}, допустимо: 1|2|3")
        if not isinstance(o["unity_editor"], bool):
            err("unity_editor должен быть bool")
        if "deps" in raw:
            err("поле `deps` не поддерживается, перенесите все зависимости в `depends_on`")
        for key in ("depends_on", "files", "acceptance", "evidence"):
            val = raw.get(key)
            if val is not None and not (isinstance(val, list) and all(isinstance(i, str) for i in val)):
                err(f"`{key}` должен быть массивом строк")
        for key in ("depends_on", "files"):
            if key not in raw:
                err(f"нет поля `{key}`")
        for path in o["files"] if isinstance(o["files"], list) else []:
            if isinstance(path, str) and too_wide_zone(path):
                err(f"зона `{path}` слишком широкая: `**` и `<каталог>/**` верхнего уровня запрещены, "
                    "перечисли каталоги глубже или файлы (несливаемые файлы Unity — явно)")
        if o["human_kind"] is not None and o["human_kind"] not in HUMAN_KINDS:
            err(f"human_kind={o['human_kind']!r}, допустимо: {'|'.join(HUMAN_KINDS)}")
        if o["type"] in ("task", "decision"):
            if not o["goal"]:
                err("пустая `goal`")
            if not o["acceptance"]:
                if re.search(r"критери\w*[^.]{0,60}не\s+задан", o["notes"], re.I):
                    warnings.append(pre + "пустые acceptance (в notes сказано, что критерии в источнике не заданы)")
                else:
                    err("пустые `acceptance` (если критерии в источнике не заданы — скажите это в notes)")
            if o["needs_human"]:
                warnings.append(pre + "needs_human=true у задачи: метка needs-human ставится только у type=human")
        elif o["type"] == "human":
            if not o["goal"]:
                err("пустая `goal` (что нужно от человека)")
            if not o["human_reason"]:
                err("у human нет `human_reason`")
            if not o["tried"]:
                err("у human нет `tried` (что попробовал агент и почему не может сам)")
        if o["id"] and o["id"] in o["depends_on"]:
            err("зависит сама от себя")
        if o["type"] in TYPES and o["milestone"] in MILESTONES and o["repo"] in REPOS and o["priority"] in PRIORITIES:
            for label in derived_labels(o):
                if label not in label_set:
                    err(f"метка {label} отсутствует в card vocabulary")
    for oid, n in seen.items():
        if n > 1:
            errors.append(f"{oid}: ID повторяется {n} раза")
    ids = set(seen)
    missing: dict[str, list[str]] = {}
    for o in objs:
        for dep in o["depends_on"]:
            if isinstance(dep, str) and dep not in ids and dep not in known_ids:
                missing.setdefault(dep, []).append(o["id"])
    for dep, users in missing.items():
        msg = f"зависимость {dep} не найдена ни в seed, ни в очереди (нужна задачам: {', '.join(users)})"
        (warnings if allow_missing else errors).append(msg)
    cycle = _find_cycle(objs)
    if cycle:
        errors.append("цикл зависимостей: " + " -> ".join(cycle))
    counts.update({"errors": len(errors), "warnings": len(warnings)})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "counts": counts}


def topo_order(objs: list[dict]) -> list[dict]:
    """Зависимости раньше зависимых; внутри — порядок seed."""
    by_id = {o["id"]: o for o in objs}
    out: list[dict] = []
    state: dict[str, int] = {}

    def visit(o: dict) -> None:
        if state.get(o["id"]):
            return
        state[o["id"]] = 1
        for dep in o["depends_on"]:
            if dep in by_id:
                visit(by_id[dep])
        out.append(o)

    for o in objs:
        visit(o)
    return out


def _glob_norm(g: str) -> str:
    """без `./`, ведущих `/`; каталог — это `<dir>/**`."""
    g = str(g).strip().replace("\\", "/")
    if g.startswith("ext:"):
        return g
    while g.startswith("./"):
        g = g[2:]
    g = g.lstrip("/")
    return g + "**" if g.endswith("/") else g


def too_wide_zone(path: str) -> bool:
    """`**` или `<каталог>/**` из одного сегмента (кроме `ext:`): такая зона — не план, а весь репозиторий."""
    g = _glob_norm(path)
    if not g or g.startswith(lib.EXT_PREFIX):
        return False
    if g in ("**", "*", "**/*"):
        return True
    _, sep, tail = g.partition("/")
    return bool(sep) and tail in ("**", "**/*")


def load_label_set() -> set[str]:
    """Keep the offline vocabulary independent from repository label administration."""
    return (set(MILESTONES) | {"unity-editor", "needs-human"} |
            {f"{key}:{value}" for key, choices in (
                ("type", TYPES), ("track", TRACKS), ("repo", REPOS),
                ("for", FORS), ("prio", PRIORITIES)) for value in choices})
