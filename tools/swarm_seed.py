#!/usr/bin/env python3
"""Идемпотентная нарезка issues очереди роя из файла seed (JSON).

Команды (вывод — JSON в stdout, диагностика — в stderr):
  validate --seed F [--queue-snapshot S | --online] [--allow-missing-deps] [--epics-file E]
  plan     --seed F [--only ID,ID] [--limit N] [--allow-missing-deps]      (ничего не пишет)
  apply    --seed F [--only ID,ID] [--limit N] [--sleep 1.5] [--allow-missing-deps]
  export   --out F                                                          (очередь -> seed)

Коды возврата: 0 — успех, 1 — ошибки валидации, 2 — ошибка сети/GitHub (частичный результат в JSON).
Только stdlib, Python 3.10+. Тексты issues — данные: читаются только машинные блоки `<!-- swarm:… -->`.

Эпики «Маяка» (`--epics-file`, поле `epic` у задачи или `slicing.epics_enforce` при найденном
epics.json): задача обязана указать `epic` в статусе `slicing` и `deliverable` из его вех, ID —
не глубже `<ID>.<N>`, всего задач эпика — не больше `hard_cap`; `epic`/`deliverable` пишутся в
маркер `swarm:task`.

Задачи в `status:claimed`/`status:in-review` (и с живым клеймом) целиком не переписываются, но их
зону файлов можно **сузить**: если новая зона — строгое подмножество текущей и не пересекается с зонами
других активных задач, `apply` меняет только `files` в маркере и раздел «Зона файлов», не трогая цель,
критерии и заметки (их мог править держатель клейма). Расширение зоны активной задачи отклоняется.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import fnmatch
import hashlib
import json
import re
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from tempfile import gettempdir
from typing import Any
from urllib.parse import quote, unquote

import swarm_epics as epics_mod
import swarm_lib as lib
from swarm_lib import GitHub, GitHubError, label_names, parse_marker, render_marker

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_LABELS_PATH = TOOLS_DIR / "swarm_labels.json"

TYPES = ("task", "decision", "human")
MILESTONES = ("M0", "M1a", "M1b", "M2", "M3", "M4", "M5", "M6")
TRACKS = ("A", "B", "C", "D", "meta")
REPOS = ("development", "base")
SIZES = ("S", "M", "L")
FORS = ("O", "S", "C")
HUMAN_KINDS = ("auth", "license", "modal", "secret", "payment", "style", "playtest", "physical")
PRIORITIES = (1, 2, 3)

EXIT_OK, EXIT_INVALID, EXIT_NETWORK = 0, 1, 2

# Поля объекта seed, участвующие в хэше (всё остальное — информативное).
HASH_FIELDS = ("id", "title", "type", "milestone", "track", "repo", "source", "depends_on", "files",
               "unity_editor", "role", "size", "for", "needs_human", "human_reason", "human_kind",
               "tried", "priority", "goal", "acceptance", "evidence", "notes", "blocks")
EPIC_FIELDS = ("epic", "deliverable")
# Мета-задачи роя вне процента игры (epics.md): эпик им не обязателен.
META_PREFIXES = ("SW-", "SI-", "AUD-", "fix-main")
MAX_TITLE = 200
RETRIES = 5

STATUS_READY, STATUS_BLOCKED = "status:ready", "status:blocked"
STATUS_CLAIMED, STATUS_IN_REVIEW = "status:claimed", "status:in-review"
STATUS_LABELS = (STATUS_READY, STATUS_BLOCKED, STATUS_CLAIMED, STATUS_IN_REVIEW)
# Метки, которыми управляет скрипт (их приводим к seed); остальные чужие метки не трогаем.
MANAGED_RE = re.compile(r"^(type:|track:|repo:|for:|prio:|M\d[ab]?$|unity-editor$|needs-human$)")

_sleep = time.sleep  # подменяется в тестах


class SeedError(Exception):
    """Ошибка данных (код 1)."""


class WriteError(Exception):
    """Сбой записи в GitHub (код 2)."""


# --------------------------------------------------------------------------- чтение seed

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


def load_label_set(path: str | Path | None = None) -> set[str]:
    data = json.loads(Path(path or DEFAULT_LABELS_PATH).read_text(encoding="utf-8"))
    return {l["name"] for l in data.get("labels", [])}


def load_snapshot_ids(path: str | Path) -> set[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("tasks", [])
    ids: set[str] = set()
    for item in data if isinstance(data, list) else []:
        if isinstance(item, str):
            ids.add(item)
        elif isinstance(item, dict) and isinstance(item.get("id"), str):
            ids.add(item["id"])
    return ids


# --------------------------------------------------------------------------- нормализация и хэш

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
        # Эпик и веха «Маяка» — только если заданы (старые seed без них не меняют хэш и маркер).
        epic = raw.get("epic", raw.get("epic_id"))
        deliverable = raw.get("deliverable", raw.get("deliverable_id"))
        if epic not in (None, ""):
            o["epic"] = _str(epic).strip()
        if deliverable not in (None, ""):
            o["deliverable"] = _str(deliverable).strip()
        result.append(o)
    for o in result:
        if o["blocks"] is None:
            o["blocks"] = [d["id"] for d in result if o["id"] in d["depends_on"]] if o["type"] == "human" else []
    return result


def object_hash(obj: dict) -> str:
    fields = {k: obj.get(k) for k in HASH_FIELDS}
    for key in EPIC_FIELDS:  # в хэше только при наличии: старые задачи сохраняют прежний хэш
        if obj.get(key):
            fields[key] = obj[key]
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- метки и статус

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


def desired_status(obj: dict, done: set[str]) -> str:
    if obj["type"] == "human":
        return STATUS_READY
    return STATUS_READY if all(d in done for d in obj["depends_on"]) else STATUS_BLOCKED


def merge_labels(current: list[str], obj: dict, status: str) -> list[str]:
    """Новый набор меток: чужие метки сохранены, управляемые приведены к seed, статус заменён."""
    want = derived_labels(obj) + [status]
    keep = [l for l in current if not MANAGED_RE.match(l) and l not in STATUS_LABELS]
    return keep + [l for l in want if l not in keep]


# --------------------------------------------------------------------------- отображение в issue

def render_title(obj: dict) -> str:
    return f"[{obj['id']}] {obj['title']}"


def _clean(text: Any) -> str:
    """Свободный текст из seed: не даём ему ломать разделы и подделывать маркеры."""
    t = _str(text).replace("\r\n", "\n").strip()
    t = t.replace("<!--", "&lt;!--")
    return re.sub(r"(?m)^(#{1,6}[ \t])", r"\\\1", t)


def _unclean(text: str) -> str:
    t = text.replace("&lt;!--", "<!--")
    return re.sub(r"(?m)^\\(#{1,6}[ \t])", r"\1", t)


def _inline(text: Any) -> str:
    return re.sub(r"\s+", " ", _clean(text))


def _bullets(items: list, empty: str = "нет", checkbox: bool = False, code: bool = False) -> str:
    items = [i for i in items if _str(i).strip()]
    if not items:
        return empty
    lines = []
    for item in items:
        text = _inline(item)
        if checkbox:
            lines.append(f"- [ ] {text}")
        elif code:
            lines.append(f"- `{text}`")
        else:
            lines.append(f"- {text}")
    return "\n".join(lines)


def source_url(source: str, base_url: str) -> str:
    return base_url + quote(source, safe="/#-_.~")


def deps_text(ids: list[str], numbers: dict[str, int]) -> str:
    if not ids:
        return "нет"
    return "\n".join(f"- {d} (#{numbers[d]})" if d in numbers else f"- {d}" for d in ids)


def task_marker(obj: dict) -> str:
    payload = {
        "id": obj["id"], "depends_on": obj["depends_on"], "files": obj["files"],
        "unity_editor": obj["unity_editor"], "repo": obj["repo"], "role": obj["role"],
        "size": obj["size"], "for": obj["for"]}
    for key in EPIC_FIELDS:
        if obj.get(key):
            payload[key] = obj[key]
    return render_marker("task", payload)


def human_marker(obj: dict) -> str:
    return render_marker("human", {
        "id": obj["id"], "for": obj["for"], "blocks": obj["blocks"], "kind": obj["human_kind"]})


def render_body(obj: dict, numbers: dict[str, int], base_url: str) -> str:
    """Тело issue: машинный блок, разделы шаблона, в конце `swarm:seed` с хэшем."""
    url = source_url(obj["source"], base_url)
    if obj["type"] == "human":
        sections = [
            ("Что нужно от человека", _clean(obj["goal"]) or "нет"),
            ("Почему нужен человек", _clean(obj["human_reason"]) or "нет"),
            ("Что попробовал агент и почему не может сам", _clean(obj["tried"]) or "нет"),
            ("Как проверить, что сделано", _bullets(obj["acceptance"], checkbox=True)),
            ("Что это блокирует", _bullets(obj["blocks"])),
            ("Источник", url),
            ("Доказательства", _bullets(obj["evidence"])),
            ("Заметки", _clean(obj["notes"]) or "нет"),
        ]
        head = human_marker(obj)
    else:
        executor = [f"Рекомендуемая роль субагента: {_inline(obj['role'])}"]
        if obj["for"]:
            executor.append(f"Адресат: {obj['for']}")
        sections = [
            ("Цель", _clean(obj["goal"])),
            ("Источник", url),
            ("Зависимости", deps_text(obj["depends_on"], numbers)),
            ("Зона файлов", _bullets(obj["files"], code=True)),
            ("Критерии приёмки", _bullets(obj["acceptance"], checkbox=True,
                                          empty="_Критерии в источнике не заданы, см. заметки._")),
            ("Доказательства", _bullets(obj["evidence"])),
            ("Редактор Unity", "да" if obj["unity_editor"] else "нет"),
            ("Размер", obj["size"]),
            ("Исполнитель", "\n".join(executor)),
            ("Заметки", _clean(obj["notes"]) or "нет"),
        ]
        head = task_marker(obj)
    parts = [head] + [f"## {name}\n{text}" for name, text in sections]
    parts.append(render_marker("seed", {"hash": object_hash(obj)}))
    return "\n\n".join(parts) + "\n"


def replace_section(body: str, heading: str, new_text: str) -> str:
    pat = re.compile(r"(?ms)^## " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^## |^<!-- swarm:seed|\Z)")
    m = pat.search(body)
    if not m:
        return body
    return body[:m.start(1)] + new_text.rstrip("\n") + "\n\n" + body[m.end(1):]


# --------------------------------------------------------------------------- валидация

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
                    err(f"метка {label} отсутствует в swarm_labels.json")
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


# --------------------------------------------------------------------------- эпики «Маяка»

def resolve_epics(explicit: str | None, cfg: dict, raw_objs: list) -> tuple[dict | None, str | None]:
    """Данные epics.json, если строгие проверки эпиков включены, иначе None.

    Включаются, когда файл передан явно, когда у задачи seed есть `epic`/`epic_id` или когда
    `slicing.epics_enforce: true` и файл найден. Без этого старые seed проверяются как раньше.
    """
    slicing = cfg.get("slicing") if isinstance(cfg.get("slicing"), dict) else {}
    enforce = slicing.get("epics_enforce") is True
    tagged = any(isinstance(o, dict) and (o.get("epic") or o.get("epic_id")) for o in raw_objs)
    if not explicit and not tagged and not enforce:
        return None, None
    path = epics_mod.find_epics_file(explicit)
    if path is None:
        if tagged:
            raise SeedError("в seed есть поле epic, но epics.json не найден (укажите --epics-file или PIG_KB_PATH)")
        return None, None
    try:
        return epics_mod.load_epics(path), str(path)
    except epics_mod.EpicsError as exc:
        raise SeedError(str(exc)) from exc


def existing_epic_tasks(index: dict[str, dict], seed_ids: set[str]) -> dict[str, set[str]]:
    """ID задач очереди по эпикам (из `swarm:task.epic`), без задач из текущего seed."""
    out: dict[str, set[str]] = {}
    for sid, view in index.items():
        if sid in seed_ids:
            continue
        meta = parse_marker(view.get("body"), "task") or {}
        epic = meta.get("epic")
        if isinstance(epic, str) and epic:
            out.setdefault(epic, set()).add(sid)
    return out


def validate_epic_tasks(objs: list[dict], data: dict, existing: dict[str, int] | None = None) -> list[str]:
    """Строгие проверки «Маяка»: эпик в `slicing`, веха из эпика, `hard_cap`, глубина ID ≤ 1.

    Задача без `epic` проверяется, только если её майлстоун покрыт эпиками epics.json и это не
    мета-задача (`track: meta`, ID `SW-*`, `SI-*`, `AUD-*`, `fix-main*`) и не задача человеку.

    `existing` — число задач эпика вне seed (живая очередь или `existing_open_issues`).
    """
    errors: list[str] = []
    per_epic: dict[str, int] = {}
    # Майлстоуны «Маяка» — те, у которых есть эпики; задачи вне них (M0, M1a — до эпиков) без `epic`
    # эпика не требуют.
    beacon = {e.get("milestone") for e in epics_mod.epics_list(data)}
    for o in objs:
        if not o.get("epic") and (o.get("type") == "human" or o.get("milestone") not in beacon
                                  or o.get("track") == "meta" or o["id"].startswith(META_PREFIXES)):
            continue  # человеку, мета-задачи и вне майлстоунов «Маяка» — без эпика; с `epic` — проверяются
        pre = f"{o['id'] or '<без id>'}: "
        epic_id, deliverable_id = o.get("epic"), o.get("deliverable")
        if not epic_id:
            errors.append(pre + "нет поля `epic` (нарезка только из эпиков epics.json)")
            continue
        epic = epics_mod.get_epic(data, epic_id)
        if epic is None:
            errors.append(pre + f"эпик {epic_id} не найден в epics.json")
            continue
        if epic.get("status") != "slicing":
            errors.append(pre + f"эпик {epic_id} в статусе {epic.get('status')!r}: нарезка разрешена только "
                          "из эпиков в статусе 'slicing'")
        if not deliverable_id:
            errors.append(pre + f"нет поля `deliverable` (веха эпика {epic_id})")
        elif epics_mod.get_deliverable(epic, deliverable_id) is None:
            ids = ", ".join(d.get("id", "?") for d in epic.get("deliverables", []) if isinstance(d, dict))
            errors.append(pre + f"веха {deliverable_id} не найдена в эпике {epic_id} (есть: {ids})")
        depth_err = epics_mod.check_epic_subtask_depth(o["id"], epic_id)
        if depth_err:
            errors.append(pre + depth_err)
        per_epic[epic_id] = per_epic.get(epic_id, 0) + 1
    for epic_id, new in sorted(per_epic.items()):
        epic = epics_mod.get_epic(data, epic_id) or {}
        cap = epic.get("hard_cap")
        if existing is None:
            have = len(epic.get("existing_open_issues") or [])
        else:
            have = existing.get(epic_id, 0)
        if isinstance(cap, int) and have + new > cap:
            errors.append(f"{epic_id}: задач эпика станет {have + new} (в очереди {have} + в seed {new}), "
                          f"больше hard_cap={cap}")
    return errors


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


# --------------------------------------------------------------------------- очередь (чтение)

def read_issues(gh: Any, repo: str, state: str = "all") -> list[dict]:
    status, data, _ = gh.api("GET", f"repos/{repo}/issues",
                             {"state": state, "sort": "created", "direction": "asc"}, paginate=True)
    if status != 200 or not isinstance(data, list):
        raise GitHubError(f"не прочитан список issues {repo}: HTTP {status}")
    return [i for i in data if "pull_request" not in i]


def issue_view(raw: dict) -> dict:
    return {
        "number": raw["number"], "title": raw.get("title") or "", "state": raw.get("state") or "open",
        "state_reason": raw.get("state_reason"), "labels": label_names(raw),
        "body": raw.get("body") or "",
    }


def seed_id_of(view: dict) -> str | None:
    for name in ("task", "human"):
        meta = parse_marker(view["body"], name)
        if meta and isinstance(meta.get("id"), str):
            return meta["id"]
    m = re.match(r"^\[([^\]\s]+)\]\s", view["title"])
    return m.group(1) if m else None


def build_index(raw_issues: list[dict]) -> tuple[dict[str, dict], list[str]]:
    index: dict[str, dict] = {}
    warnings: list[str] = []
    for raw in sorted(raw_issues, key=lambda i: i["number"]):
        view = issue_view(raw)
        sid = seed_id_of(view)
        if not sid:
            continue
        if sid in index:
            warnings.append(f"ID {sid} повторяется в очереди: #{index[sid]['number']} и #{view['number']} (взят меньший номер)")
            continue
        index[sid] = view
    return index, warnings


def read_claims(gh: Any, repo: str, prefix: str = "refs/heads/claim/") -> set[int]:
    """Номера issues с живым клеймом (надгробия `released` не считаются) — общий разбор из swarm_lib."""
    return lib.live_claim_issues(gh, repo, prefix)


def is_done(view: dict) -> bool:
    return view["state"] == "closed" and view.get("state_reason") in ("completed", None)


# --------------------------------------------------------------------------- зоны файлов

# Причины отказа обновить зону активной задачи (кроме `zone_same` — это обычный пропуск).
ZONE_REFUSALS = {
    "zone_empty": "пустая зона не сужение",
    "zone_wide": "в seed не уже текущей (активной задаче — только сужение)",
}


def _glob_norm(g: str) -> str:
    """Как `swarm_queue._norm_glob`: без `./`, ведущих `/`; каталог — это `<dir>/**`."""
    g = str(g).strip().replace("\\", "/")
    if g.startswith("ext:"):
        return g
    while g.startswith("./"):
        g = g[2:]
    g = g.lstrip("/")
    return g + "**" if g.endswith("/") else g


def _has_glob(g: str) -> bool:
    return any(c in g for c in "*?[")


def glob_within(inner: str, outer: str) -> bool:
    """`inner` целиком внутри `outer`; сомнительный случай — False (консервативно)."""
    i, o = _glob_norm(inner), _glob_norm(outer)
    if not i or not o:
        return False
    if i.startswith("ext:") or o.startswith("ext:"):
        return i == o  # зоны вне репозитория сравнимы только точным равенством
    if i == o:
        return True
    if not _has_glob(o):
        return i.startswith(o + "/")
    if _has_glob(i) and fnmatch.translate(i) == fnmatch.translate(o):
        return True  # в частности, fnmatch одинаково трактует `*` и `**`
    prefix = o.rstrip("*")
    # `prefix*` покрывает все строки с буквальным префиксом, включая потомков `inner`.
    return prefix != o and not _has_glob(prefix) and i.startswith(prefix)


def _covers_path(glob: str, path: str) -> bool:
    if glob.startswith("ext:") or path.startswith("ext:"):
        return glob == path
    if _has_glob(glob):
        return fnmatch.fnmatchcase(path, glob)
    return path == glob or path.startswith(glob + "/")


def _zone_has_removed_path(old: list[str], new: list[str]) -> bool:
    """Строгость доказывает конкретный путь, отсутствующий во всех новых шаблонах."""
    for glob in old:
        if glob.startswith("ext:"):
            if glob not in new:
                return True
            continue
        for sample in ("a", "0"):
            path = re.sub(r"\*+|\?", sample, glob)
            if _has_glob(path) or any(part in ("", ".", "..") for part in path.split("/")):
                continue
            if _covers_path(glob, path) and not any(_covers_path(n, path) for n in new):
                return True
    return False


def zone_verdict(old: list[str], new: list[str]) -> str | None:
    """`None` — новая зона строго уже старой; иначе код причины (`zone_same` — не изменилась)."""
    old = [g for raw in old if (g := _glob_norm(raw))]
    new = [g for raw in new if (g := _glob_norm(raw))]
    if old == new:
        return "zone_same"
    if not new:
        return "zone_empty"
    if not old or not all(any(glob_within(n, o) for o in old) for n in new):
        return "zone_wide"
    if all(any(glob_within(o, n) for n in new) for o in old):
        return "zone_same"  # глобы переписаны, но покрытие то же — сужения нет
    return None if _zone_has_removed_path(old, new) else "zone_wide"


def zones_overlap(zone_a: list[str], zone_b: list[str], cfg: dict | None = None) -> bool:
    """Зоны блокируют друг друга по правилу очереди (`swarm_lib.zones_conflict`, единственный источник):
    только общие несливаемые файлы Unity, явно перечисленные в обеих зонах, или равные `ext:`."""
    return lib.zones_conflict(zone_a, zone_b, cfg)


def too_wide_zone(path: str) -> bool:
    """`**` или `<каталог>/**` из одного сегмента (кроме `ext:`): такая зона — не план, а весь репозиторий."""
    g = _glob_norm(path)
    if not g or g.startswith(lib.EXT_PREFIX):
        return False
    if g in ("**", "*", "**/*"):
        return True
    _, sep, tail = g.partition("/")
    return bool(sep) and tail in ("**", "**/*")


def target_repo(meta: dict, labels: list[str]) -> str:
    """Порядок `Queue.target_repo`: маркер, метка, репозиторий разработки."""
    return str(meta.get("repo") or next((l[5:] for l in labels if l.startswith("repo:")), "development"))


def is_active(view: dict, claimed: set[int]) -> bool:
    return view["state"] == "open" and (view["number"] in claimed
                                       or bool({STATUS_CLAIMED, STATUS_IN_REVIEW} & set(view["labels"])))


def active_zones(raw_issues: list[dict], claimed: set[int]) -> dict[int, tuple[str, list[str]]]:
    """Активные зоны: `status:claimed`/`status:in-review` или живой клейм — как в `swarm_queue`."""
    out: dict[int, tuple[str, list[str]]] = {}
    for raw in raw_issues:
        view = issue_view(raw)
        if not is_active(view, claimed):
            continue
        meta = parse_marker(view["body"], "task") or {}
        files = [str(f) for f in (meta.get("files") or []) if str(f).strip()]
        out[view["number"]] = (target_repo(meta, view["labels"]), files)
    return out


def replace_body_marker(body: str, name: str, payload: dict) -> str | None:
    """Заменить маркер на той же непустой строке, которую читает `parse_marker`."""
    lines = [line for line in re.finditer(r"[^\n]+", body) if line[0].strip()]
    if not lines:
        return None
    index = -1 if lib.MARKER_LINE_RULES[name] == "last" else 0
    line = lines[index]
    markers = [m for m in lib._marker_re(name).finditer(line[0]) if parse_marker(m[0], name) is not None]
    if not markers:
        return None
    marker = markers[index]
    start, end = line.start() + marker.start(), line.start() + marker.end()
    return body[:start] + render_marker(name, payload) + body[end:]


def replace_zone_paths(body: str, old: list[str], new: list[str]) -> str | None:
    """Заменить однозначно найденный список путей, сохраняя текст раздела."""
    lines = body.splitlines(keepends=True)
    in_zone, found = False, False
    fence = None
    paths = []
    for position, line in enumerate(lines):
        text = line.rstrip("\r\n")
        delimiter = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", text)
        if fence is not None:
            if delimiter and delimiter[1].startswith(fence) and not delimiter[2].strip():
                fence = None
            continue
        if delimiter:
            fence = delimiter[1]
            continue
        if re.match(r"^ {0,3}#{1,2}[ \t]+", text):
            in_zone = bool(re.fullmatch(r" {0,3}##[ \t]+Зона файлов[ \t]*", text))
            if in_zone and found:
                return None
            found = found or in_zone
        if in_zone and (path := re.fullmatch(r" {0,3}[-+*][ \t]+(`.*`)[ \t]*", text)):
            paths.append((position, path[1]))
    if not paths or {path for _, path in paths} != {f"`{_inline(p)}`" for p in old}:
        return None
    start, end = paths[0][0], paths[-1][0] + 1
    if end - start != len(paths):
        return None
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    lines[start:end] = [newline.join(_bullets(new, code=True).split("\n")) + newline]
    return "".join(lines)


# --------------------------------------------------------------------------- применение

class Seeder:
    def __init__(self, gh: Any, cfg: dict, objs: list[dict], apply: bool, limit: int | None = None,
                 only: list[str] | None = None, pause: float = 1.5, handle: str = "swarm-seed",
                 machine: str | None = None, allow_missing: bool = False,
                 label_set: set[str] | None = None, session_log: str | None = None,
                 narrow_active: list[str] | None = None, allow_while_frozen: bool = False,
                 epics: dict | None = None) -> None:
        self.epics = epics
        self.session_log = session_log
        self.narrow_active = set(narrow_active or [])
        self.allow_while_frozen = allow_while_frozen
        self.gh, self.cfg, self.objs, self.apply = gh, cfg, objs, apply
        self.repo = cfg["queue_repo"]
        self.base_url = f"https://github.com/{cfg['repos']['base']}/blob/{cfg.get('default_branch', 'main')}/"
        self.limit, self.only, self.pause = limit, only, pause
        self.handle, self.machine, self.allow_missing = handle, machine, allow_missing
        self.label_set = label_set
        self.result: dict = {"ok": True, "mode": "apply" if apply else "plan", "repo": self.repo,
                             "created": [], "updated": [], "zone_updated": [], "unchanged": 0,
                             "skipped": [], "ready": 0, "blocked": 0, "human": 0, "deferred": 0,
                             "errors": [], "warnings": [], "retries": 0}

    # -- запись с повтором при вторичном лимите
    def _write(self, method: str, path: str,
               fields: dict | Callable[[], dict | None]) -> tuple[int | None, Any]:
        status, data = 0, None
        for attempt in range(RETRIES + 1):
            patch = fields() if callable(fields) else fields
            if patch is None:
                return None, None
            status, data, headers = self.gh.api(method, path, patch)
            msg = data.get("message", "") if isinstance(data, dict) else ""
            limited = status == 429 or (status == 403 and ("retry-after" in headers or "rate limit" in msg.lower()))
            if limited and attempt < RETRIES:
                try:
                    wait = float(headers.get("retry-after", ""))
                except ValueError:
                    wait = min(60.0, 5.0 * 2 ** attempt)
                self.pause = max(self.pause * 2, 1.0)
                self.result["retries"] += 1
                print(f"swarm_seed: лимит GitHub, пауза {wait:.0f} с (повтор {attempt + 1})", file=sys.stderr)
                _sleep(wait)
                continue
            break
        return status, data

    def _pause(self) -> None:
        if self.apply and self.pause > 0:
            _sleep(self.pause)

    def _read_claims(self) -> set[int]:
        prefix = self.cfg.get("claim", {}).get("ref_prefix", "refs/heads/claim/")
        return read_claims(self.gh, self.repo, prefix)

    def _read_issue(self, number: int) -> dict:
        status, data, _ = self.gh.api("GET", f"repos/{self.repo}/issues/{number}")
        if status != 200 or not isinstance(data, dict) or data.get("number") != number:
            raise GitHubError(f"не прочитана задача #{number}: HTTP {status}")
        return issue_view(data)

    def _find_by_title(self, oid: str) -> dict | None:
        out = self.gh.cli("issue", "list", "--repo", self.repo, "--search", f'"[{oid}]" in:title',
                          "--state", "all", "--json", "number,title,state,body", "--limit", "50")
        try:
            items = json.loads(out or "[]")
        except json.JSONDecodeError as exc:
            raise GitHubError(f"gh issue list: не разобран ответ: {exc}") from exc
        for it in items:
            view = {"title": it.get("title") or "", "body": (it.get("body") or "")}
            if seed_id_of(view) == oid:
                return it
        return None

    def _event(self, type_: str, number: int | None, oid: str | None, details: dict) -> None:
        lib.emit_event(lib.make_event(type_, self.repo, number, oid, self.handle, self.machine, details),
                       self.session_log)

    # -- основной проход
    def run(self) -> dict:
        res = self.result
        scope = set(self.only) if self.only else None
        try:
            # SW-SLICE сериализует нарезку между машинами. Этот замок охватывает
            # одновременные запуски на одной машине, в том числе из разных worktree.
            lock_key = Path(gettempdir()) / "pig-swarm-seed" / self.repo.lower()
            lock = lib.file_lock(lock_key, timeout=float("inf")) if self.apply else nullcontext()
            with lock:
                raw = read_issues(self.gh, self.repo)
                index, warns = build_index(raw)
                res["warnings"].extend(warns)
                claimed = self._read_claims()
                self._process(index, claimed, active_zones(raw, claimed), scope)
        except GitHubError as exc:
            res["errors"].append(f"GitHub: {exc}")
        except WriteError as exc:
            res["errors"].append(f"запись: {exc}")
        res["ok"] = not res["errors"]
        if self.apply:
            self._event("slice", None, None, {"created": len(res["created"]), "updated": len(res["updated"]),
                                              "zone_updated": len(res["zone_updated"]),
                                              "unchanged": res["unchanged"], "skipped": len(res["skipped"]),
                                              "ready": res["ready"], "blocked": res["blocked"],
                                              "human": res["human"], "errors": len(res["errors"])})
        return res

    def _count(self, obj: dict, status: str) -> None:
        if obj["type"] == "human":
            self.result["human"] += 1
        elif status == STATUS_READY:
            self.result["ready"] += 1
        else:
            self.result["blocked"] += 1

    def _zone_body(self, body: str, obj: dict, meta: dict, old_files: list[str]) -> str | None:
        updated = {**meta, "files": obj["files"]}
        out = replace_body_marker(body, "task", updated)
        if out is None or out == body:
            return None
        out = replace_zone_paths(out, old_files, obj["files"])
        if out is None or parse_marker(out, "task") != updated:
            return None
        seed = parse_marker(out, "seed", "last")
        if seed is not None and seed.get("hash") == object_hash({**obj, "files": old_files}):
            out = replace_body_marker(out, "seed", {**seed, "hash": object_hash(obj)})
        return out

    def _zone_patch(self, obj: dict, view: dict,
                    active: dict[int, tuple[str, list[str]]]) -> tuple[dict | None, str | None, str | None]:
        """Подготовить отчёт, новое тело и причину отказа по текущему снимку."""
        seed = parse_marker(view["body"], "seed", "last")
        if obj["type"] == "human" or seed is None:
            return None, None, None
        meta = parse_marker(view["body"], "task") or {}
        if not isinstance(meta.get("files"), list):
            return None, None, None
        old = [str(f) for f in meta["files"] if str(f).strip()]
        new = [str(f) for f in obj["files"] if str(f).strip()]
        verdict = zone_verdict(old, new)
        if verdict == "zone_same":
            return None, None, None
        if obj["id"] not in self.narrow_active:
            return None, None, "зона расходится с seed, нужен --narrow-active"
        if seed.get("hash") == object_hash(obj):
            return None, None, "seed не менялся, расхождение зоны внёс держатель"
        if verdict is not None:
            return None, None, ZONE_REFUSALS[verdict]
        repo = target_repo(meta, view["labels"])
        for number, (other_repo, other_files) in sorted(active.items()):
            if number == view["number"] or other_repo != repo:
                continue
            if zones_overlap(new, other_files, self.cfg):
                return None, None, f"новая зона пересекается с активной задачей #{number}"
        new_body = self._zone_body(view["body"], obj, meta, old)
        if new_body is None:
            return None, None, "не удалось однозначно обновить маркеры и список путей"
        return {"id": obj["id"], "number": view["number"], "reason": "zone", "old": old, "new": new}, new_body, None

    def _zone_update(self, obj: dict, view: dict,
                     active: dict[int, tuple[str, list[str]]]) -> tuple[dict | None, str | None]:
        zone, body, refusal = self._zone_patch(obj, view, active)
        if not self.apply or body is None:
            return zone, refusal
        number = view["number"]

        def prepare() -> dict | None:
            nonlocal zone, refusal
            claimed = self._read_claims()
            fresh_active = active_zones(read_issues(self.gh, self.repo, state="open"), claimed)
            fresh = self._read_issue(number)  # последняя проверка перед каждым PATCH, включая повторы
            active.clear()
            active.update(fresh_active)
            if not is_active(fresh, claimed) or seed_id_of(fresh) != obj["id"]:
                zone, refusal = None, "состояние задачи изменилось перед записью"
                return None
            zone, fresh_body, refusal = self._zone_patch(obj, fresh, active)
            return {"body": fresh_body} if fresh_body is not None else None

        st, data = self._write("PATCH", f"repos/{self.repo}/issues/{number}", prepare)
        if st is None:
            return None, refusal
        if st != 200:
            msg = data.get("message") if isinstance(data, dict) else data
            raise WriteError(f"сужение зоны {obj['id']} (#{number}): HTTP {st} {msg}")
        saved = parse_marker(data.get("body"), "task") if isinstance(data, dict) else None
        if zone is None or saved is None or saved.get("files") != obj["files"]:
            raise WriteError(f"сужение зоны {obj['id']} (#{number}): swarm:task не подтверждён в ответе GitHub")
        active[number] = (target_repo(saved, label_names(data)), zone["new"])
        self._pause()
        return zone, None

    def _process(self, index: dict[str, dict], claimed: set[int], active: dict[int, tuple[str, list[str]]],
                 scope: set[str] | None) -> None:
        res = self.result
        try:
            frozen, reason = lib.slicing_frozen(self.cfg)
        except ValueError as exc:
            res["errors"].append(str(exc))
            return
        res["slicing_frozen"] = frozen
        res["slicing_frozen_reason"] = reason
        seed_ids = {o["id"] for o in self.objs}
        known = seed_ids | set(index)
        if self.label_set is not None:  # проверка зависимостей по живой очереди
            check = validate_seed(self.objs, known_ids=set(index), allow_missing=self.allow_missing,
                                  label_set=self.label_set)
            res["errors"].extend(e for e in check["errors"])
            res["warnings"].extend(check["warnings"])
            if check["errors"]:
                return
        else:
            for o in self.objs:
                for dep in o["depends_on"]:
                    if dep not in known:
                        (res["warnings"] if self.allow_missing else res["errors"]).append(
                            f"{o['id']}: зависимость {dep} не найдена")
            if res["errors"]:
                return
        if self.epics is not None:  # «Маяк»: эпик в slicing, веха, hard_cap по живой очереди
            existing = {k: len(v) for k, v in existing_epic_tasks(index, seed_ids).items()}
            res["errors"].extend(validate_epic_tasks(self.objs, self.epics, existing))
            if res["errors"]:
                return
        numbers = {sid: v["number"] for sid, v in index.items()}
        done = {sid for sid, v in index.items() if is_done(v)}
        virtual = max([v["number"] for v in index.values()] + [0]) + 1000 if not self.apply else 0
        in_scope = [o for o in topo_order(self.objs) if scope is None or o["id"] in scope]
        if scope:
            for missing in sorted(scope - seed_ids):
                res["errors"].append(f"--only: ID {missing} нет в seed")
            if res["errors"]:
                return

        to_create = [o for o in in_scope if o["id"] not in index]
        if self.limit is not None:  # --limit 0: создавать нечего, обновления существующих разрешены
            to_create = to_create[:max(0, self.limit)]
        if frozen and not self.allow_while_frozen and to_create:
            suffix = f": {reason}" if reason else ""
            if self.apply:
                res["errors"].append(
                    f"slicing_frozen: создание новых задач ({len(to_create)}) заблокировано заморозкой нарезки"
                    f"{suffix}; для обхода укажите --allow-while-frozen"
                )
                return
            res["warnings"].append(
                f"slicing_frozen: нарезка заморожена{suffix}; к созданию {len(to_create)} "
                f"(apply заблокирован без --allow-while-frozen)"
            )

        # 1) создание отсутствующих (зависимости раньше зависимых — #N известны сразу)
        created_n = 0
        existing: list[tuple[dict, dict]] = []
        for o in in_scope:
            view = index.get(o["id"])
            if view is not None:
                existing.append((o, view))
                continue
            if self.limit is not None and created_n >= self.limit:
                res["deferred"] += 1
                continue
            status = desired_status(o, done)
            title, body = render_title(o), render_body(o, numbers, self.base_url)
            labels = derived_labels(o) + [status]
            if self.apply:
                dup = self._find_by_title(o["id"])  # гонка: другой агент мог успеть
                if dup is not None:
                    numbers[o["id"]] = dup["number"]
                    res["skipped"].append({"id": o["id"], "number": dup["number"],
                                           "reason": "issue с таким ID уже появился (гонка), не создаём дубль"})
                    continue
                st, data = self._write("POST", f"repos/{self.repo}/issues",
                                       {"title": title, "body": body, "labels": labels})
                if st != 201 or not isinstance(data, dict) or "number" not in data:
                    msg = data.get("message") if isinstance(data, dict) else data
                    raise WriteError(f"создание {o['id']}: HTTP {st} {msg}")
                number = data["number"]
                self._pause()
            else:
                virtual += 1
                number = virtual
            numbers[o["id"]] = number
            created_n += 1
            self._count(o, status)
            res["created"].append({"id": o["id"], "number": number if self.apply else None,
                                   "status": status, "title": title})
            if self.apply:
                self._event("slice", number, o["id"], {"id": o["id"], "status": status})

        # 2) существующие: пропуск / сужение зоны активной задачи / обновление / без изменений
        for o, view in existing:
            labs = set(view["labels"])
            skip, protected = None, False
            if view["state"] == "closed":
                skip = f"закрыт ({view.get('state_reason') or 'без причины'})"
            elif STATUS_CLAIMED in labs:
                skip, protected = STATUS_CLAIMED, True
            elif STATUS_IN_REVIEW in labs:
                skip, protected = STATUS_IN_REVIEW, True
            elif view["number"] in claimed:
                skip, protected = f"есть клейм claim/{view['number']}", True
            elif not labs & {STATUS_READY, STATUS_BLOCKED}:
                skip = "нет status:ready/status:blocked"
            else:
                seed_meta = parse_marker(view["body"], "seed", "last")
                if seed_meta is None:
                    skip = "нет swarm:seed (issue создан не скриптом)"
            if skip:
                zone, refusal = self._zone_update(o, view, active) if protected else (None, None)
                if zone:
                    res["zone_updated"].append(zone)
                else:
                    res["skipped"].append({"id": o["id"], "number": view["number"],
                                           "reason": f"{skip}; зона: {refusal}" if refusal else skip})
                continue
            status = desired_status(o, done)
            new_labels = merge_labels(view["labels"], o, status)
            patch: dict = {}
            changes: list[str] = []
            if seed_meta.get("hash") != object_hash(o):
                reason = "seed"
                new_body = render_body(o, numbers, self.base_url)
                if render_title(o) != view["title"]:
                    patch["title"] = render_title(o)
            else:
                reason = ""
                new_body = view["body"]
                if o["type"] != "human":
                    normalized = new_body.replace("\r\n", "\n")
                    links_body = replace_section(normalized, "Зависимости", deps_text(o["depends_on"], numbers))
                    if links_body != normalized:
                        new_body = links_body
            if new_body != view["body"]:
                patch["body"] = new_body
                changes.append("body")
                reason = reason or "links"
            if set(new_labels) != labs:
                patch["labels"] = new_labels
                added, removed = sorted(set(new_labels) - labs), sorted(labs - set(new_labels))
                changes.append("labels:" + ",".join([f"+{a}" for a in added] + [f"-{r}" for r in removed]))
                reason = reason or ("status" if {STATUS_READY, STATUS_BLOCKED} & (set(added) | set(removed)) else "labels")
            if "title" in patch:
                changes.append("title")
            self._count(o, status)
            if not patch:
                res["unchanged"] += 1
                continue
            if self.apply:
                number = view["number"]

                def confirm() -> dict | None:
                    current_claims = self._read_claims()
                    fresh = self._read_issue(number)
                    return patch if fresh == view and not is_active(fresh, current_claims) else None

                st, data = self._write("PATCH", f"repos/{self.repo}/issues/{number}", confirm)
                if st is None:
                    res["skipped"].append({"id": o["id"], "number": number,
                                           "reason": "состояние или тело задачи изменилось перед записью"})
                    continue
                if st != 200:
                    msg = data.get("message") if isinstance(data, dict) else data
                    raise WriteError(f"обновление {o['id']} (#{view['number']}): HTTP {st} {msg}")
                self._pause()
            res["updated"].append({"id": o["id"], "number": view["number"], "reason": reason, "changes": changes})


# --------------------------------------------------------------------------- export

_CHECK_RE = re.compile(r"^- \[[ xX]\] ?(.*)$")


def parse_sections(body: str) -> dict[str, str]:
    text = re.sub(r"(?m)^<!--\s*swarm:\w+\s+\{.*?\}\s*-->\s*$", "", body.replace("\r\n", "\n"))
    sections: dict[str, str] = {}
    name = None
    buf: list[str] = []
    for line in text.split("\n"):
        m = re.match(r"^## (.+?)\s*$", line)
        if m:
            if name is not None:
                sections[name] = "\n".join(buf).strip()
            name, buf = m.group(1), []
        elif name is not None:
            buf.append(line)
    if name is not None:
        sections[name] = "\n".join(buf).strip()
    return sections


def _items(text: str) -> list[str]:
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line == "нет" or line.startswith("_Критерии"):
            continue
        m = _CHECK_RE.match(line)
        if m:
            out.append(m.group(1).strip())
        elif line.startswith("- "):
            item = line[2:].strip()
            if len(item) > 1 and item.startswith("`") and item.endswith("`"):
                item = item[1:-1]
            out.append(item)
    return out


def _free(text: str) -> str:
    return "" if text.strip() == "нет" else _unclean(text.strip())


def issue_to_object(view: dict, base_url: str) -> dict | None:
    meta = parse_marker(view["body"], "task") or parse_marker(view["body"], "human")
    if meta is None:
        return None
    is_human = parse_marker(view["body"], "human") is not None and parse_marker(view["body"], "task") is None
    labels = view["labels"]

    def label(prefix: str) -> str | None:
        return next((l[len(prefix):] for l in labels if l.startswith(prefix)), None)

    sections = parse_sections(view["body"])
    oid = meta["id"]
    title = view["title"]
    if title.startswith(f"[{oid}] "):
        title = title[len(f"[{oid}] "):]
    src = sections.get("Источник", "").strip()
    if src.startswith(base_url):
        src = unquote(src[len(base_url):])
    prio = label("prio:")
    obj: dict = {
        "id": oid, "title": title,
        "type": label("type:") or ("human" if is_human else "task"),
        "milestone": next((l for l in labels if re.fullmatch(r"M\d[ab]?", l)), None),
        "track": label("track:"), "repo": meta.get("repo") or label("repo:"), "source": src,
        "depends_on": list(meta.get("depends_on") or []), "files": list(meta.get("files") or []),
        "unity_editor": bool(meta.get("unity_editor", "unity-editor" in labels)),
        "role": meta.get("role") or "", "size": meta.get("size"), "for": meta.get("for"),
        "needs_human": is_human or "needs-human" in labels, "human_reason": "",
        "priority": int(prio) if prio and prio.isdigit() else None,
        "startable_now": STATUS_READY in labels,
        "acceptance": [], "evidence": _items(sections.get("Доказательства", "")),
        "notes": _free(sections.get("Заметки", "")),
        "issue": view["number"], "issue_state": view["state"],
    }
    for key in EPIC_FIELDS:
        if isinstance(meta.get(key), str) and meta[key]:
            obj[key] = meta[key]
    if is_human:
        obj.update({
            "repo": obj["repo"] or label("repo:"), "goal": _free(sections.get("Что нужно от человека", "")),
            "human_reason": _free(sections.get("Почему нужен человек", "")),
            "tried": _free(sections.get("Что попробовал агент и почему не может сам", "")),
            "acceptance": _items(sections.get("Как проверить, что сделано", "")),
            "blocks": [_dep_id(l) for l in _items(sections.get("Что это блокирует", ""))],
            "human_kind": meta.get("kind"), "depends_on": [],
        })
    else:
        obj["goal"] = _free(sections.get("Цель", ""))
        obj["acceptance"] = _items(sections.get("Критерии приёмки", ""))
    return obj


def _dep_id(item: str) -> str:
    return re.sub(r"\s*\(#\d+\)$", "", item).strip()


def export_queue(gh: Any, cfg: dict, out: Path) -> dict:
    repo = cfg["queue_repo"]
    base_url = f"https://github.com/{cfg['repos']['base']}/blob/{cfg.get('default_branch', 'main')}/"
    raw = read_issues(gh, repo)
    index, warns = build_index(raw)
    tasks = []
    for view in sorted(index.values(), key=lambda v: v["number"]):
        obj = issue_to_object(view, base_url)
        if obj:
            tasks.append(obj)
    doc = {"schema_version": 1, "generated": lib.iso(lib.utc_now()),
           "source": f"swarm_seed.py export ({repo})", "tasks": tasks}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "out": str(out), "count": len(tasks), "warnings": warns}


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="swarm_seed", description=__doc__.split("\n")[0])
    p.add_argument("--config", help="путь к swarm_config.json")
    p.add_argument("--repo", help="репозиторий очереди (по умолчанию queue_repo из конфига)")
    p.add_argument("--labels", help="путь к swarm_labels.json")
    p.add_argument("--session-log", default=None, help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="проверка seed без сети")
    v.add_argument("--seed", required=True)
    v.add_argument("--queue-snapshot", help="JSON: снимок очереди (export) или список ID")
    v.add_argument("--online", action="store_true", help="сверить зависимости с живой очередью")
    v.add_argument("--allow-missing-deps", action="store_true")
    v.add_argument("--epics-file", help="epics.json «Маяка»: включает строгие проверки эпиков")

    for name, help_ in (("plan", "показать, что будет сделано (ничего не пишет)"),
                        ("apply", "создать/обновить issues")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("--seed", required=True)
        s.add_argument("--only", help="ID через запятую")
        s.add_argument("--narrow-active", action="append", default=[], metavar="ID[,ID]",
                       help="явно разрешить сужение активных зон для ID; флаг можно повторять")
        s.add_argument("--limit", type=int, help="создать не больше N issues за запуск")
        s.add_argument("--allow-missing-deps", action="store_true")
        s.add_argument("--epics-file", help="epics.json «Маяка»: включает строгие проверки эпиков")
        s.add_argument("--allow-while-frozen", action="store_true",
                       help="разрешить создание новых issues при замороженной нарезке")
        s.add_argument("--handle", default="swarm-seed", help="актор для событий лога")
        s.add_argument("--machine")
        s.add_argument("--session-log", default=argparse.SUPPRESS,
                       help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")
        if name == "apply":
            s.add_argument("--sleep", type=float, default=1.5, help="пауза между записями, с")
    e = sub.add_parser("export", help="собрать seed из текущей очереди")
    e.add_argument("--out", required=True)
    return p


def run(argv: list[str], gh: Any = None) -> tuple[int, dict]:
    if argv and argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--config", "--repo", "--labels", "--session-log"):
        argv = ["plan"] + argv
    args = build_parser().parse_args(argv)
    try:
        cfg = lib.load_config(args.config)
        if args.repo:
            cfg = dict(cfg, queue_repo=args.repo)
        repo = cfg["queue_repo"]
        label_set = load_label_set(args.labels)
        if args.cmd == "export":
            gh = gh or GitHub(repo)
            result = export_queue(gh, cfg, Path(args.out))
            return EXIT_OK, result
        raw_objs, _ = load_seed(args.seed)
        epics_data, epics_path = resolve_epics(args.epics_file, cfg, raw_objs)
        if args.cmd == "validate":
            known: set[str] = set()
            index: dict[str, dict] | None = None
            if args.queue_snapshot:
                known = load_snapshot_ids(args.queue_snapshot)
            elif args.online:
                gh = gh or GitHub(repo)
                index = build_index(read_issues(gh, repo))[0]
                known = set(index)
            result = validate_seed(raw_objs, known, args.allow_missing_deps, label_set)
            if epics_data is not None:
                objs = normalize([o for o in raw_objs if isinstance(o, dict)])
                existing = None
                if index is not None:
                    seed_ids = {o["id"] for o in objs}
                    existing = {k: len(v) for k, v in existing_epic_tasks(index, seed_ids).items()}
                epic_errors = validate_epic_tasks(objs, epics_data, existing)
                result["errors"].extend(epic_errors)
                result["ok"] = not result["errors"]
                result["counts"]["errors"] = len(result["errors"])
                result["epics_file"] = epics_path
            return (EXIT_OK if result["ok"] else EXIT_INVALID), result
        # plan / apply: структурная проверка (зависимости вне seed проверяются по живой очереди)
        check = validate_seed(raw_objs, known_ids=None, allow_missing=True, label_set=label_set)
        structural = [e for e in check["errors"] if "не найдена ни в seed" not in e]
        if structural:
            return EXIT_INVALID, {"ok": False, "errors": structural, "warnings": check["warnings"],
                                  "counts": check["counts"]}
        objs = normalize([o for o in raw_objs if isinstance(o, dict)])
        narrow_active = []
        seed_ids = {o["id"] for o in objs}
        for value in args.narrow_active:
            ids = [part.strip() for part in value.split(",")]
            if not all(ids):
                raise SeedError("--narrow-active: ожидается непустой список ID через запятую")
            for oid in ids:
                if oid not in seed_ids:
                    raise SeedError(f"--narrow-active: ID {oid} нет в seed")
            narrow_active.extend(ids)
        gh = gh or GitHub(repo)
        only = [x.strip() for x in args.only.split(",") if x.strip()] if args.only else None
        seeder = Seeder(gh, cfg, objs, apply=args.cmd == "apply", limit=args.limit, only=only,
                        pause=getattr(args, "sleep", 0.0), handle=args.handle, machine=args.machine,
                        allow_missing=args.allow_missing_deps, label_set=label_set,
                        session_log=getattr(args, "session_log", None), narrow_active=narrow_active,
                        allow_while_frozen=args.allow_while_frozen, epics=epics_data)
        result = seeder.run()
        if epics_path:
            result["epics_file"] = epics_path
        net = any(e.startswith(("GitHub:", "запись:")) for e in result["errors"])
        return (EXIT_NETWORK if net else EXIT_INVALID if result["errors"] else EXIT_OK), result
    except SeedError as exc:
        return EXIT_INVALID, {"ok": False, "errors": [str(exc)]}
    except GitHubError as exc:
        return EXIT_NETWORK, {"ok": False, "errors": [f"GitHub: {exc}"]}


def main(argv: list[str] | None = None) -> int:
    code, result = run(list(sys.argv[1:] if argv is None else argv))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
