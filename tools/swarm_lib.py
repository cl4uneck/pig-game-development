#!/usr/bin/env python3
"""Общая библиотека тулзов роя агентов (см. раздел 5 спецификации роя).

Только stdlib, Python 3.10+. Весь ввод-вывод GitHub идёт через `gh` (subprocess),
который можно подменить параметром `runner` (для тестов).
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

import swarm_rules as _rules
from swarm_rules import glob_re

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "swarm_config.json"
SESSION_LOG_ENV = "PIG_SESSION_LOG"

EVENT_TYPES = (
    "claim", "heartbeat", "release", "takeover", "reap", "checkpoint", "pr_open",
    "review", "return", "merge", "slice", "unblock", "needs_human", "proposal", "stop",
    "friction",
)


# --------------------------------------------------------------------------- время

def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def parse_iso(value: str) -> datetime:
    """Разобрать ISO-8601 (в том числе с суффиксом Z) в aware-datetime (UTC)."""
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- конфиг

def load_config(path: str | os.PathLike | None = None) -> dict:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with cfg_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


# Буква участника: первая буква имени/хэндла (O, C, S). Старая `L` (от удалённой роли) на входе
# принимается как синоним `O`, пишется только `O`. Переопределяется `letter_aliases` в swarm_config.json.
DEFAULT_LETTER_ALIASES = {"L": "O"}


def normalize_letter(value: Any, cfg: dict | None = None) -> Any:
    """Привести букву участника к актуальной (`L` → `O`); не-строки и пустое возвращает как есть."""
    if not isinstance(value, str) or not value:
        return value
    aliases = (cfg or {}).get("letter_aliases", DEFAULT_LETTER_ALIASES)
    return aliases.get(value, value)


def slicing_frozen(cfg: dict | None) -> tuple[bool, str | None]:
    """Прочитать флаг заморозки нарезки `slicing` из конфига: `(frozen, reason)`."""
    if not cfg:
        return False, None
    slicing = cfg.get("slicing")
    if slicing is None:
        return False, None
    if not isinstance(slicing, dict):
        raise ValueError("slicing в конфиге должен быть объектом")
    frozen = slicing.get("frozen", False)
    if not isinstance(frozen, bool):
        raise ValueError(f"slicing.frozen в конфиге должен быть bool, получено {frozen!r}")
    raw_reason = slicing.get("reason")
    if raw_reason is not None and not isinstance(raw_reason, str):
        raise ValueError(f"slicing.reason в конфиге должен быть строкой или null, получено {raw_reason!r}")
    reason = raw_reason.strip() or None if isinstance(raw_reason, str) else None
    return frozen, reason


def glob_dir(pattern: str) -> str:
    """Каталожный префикс глоба: всё до последнего `/` перед первым спецсимволом."""
    cut = len(pattern)
    for i, ch in enumerate(pattern):
        if ch in "*?[":
            cut = i
            break
    head = pattern[:cut]
    return head if cut == len(pattern) else head[:head.rfind("/") + 1]


EXT_PREFIX = "ext:"


def _norm_glob(g: str) -> str:
    g = str(g).strip().replace("\\", "/")
    if g.startswith(EXT_PREFIX):
        return g
    while g.startswith("./"):
        g = g[2:]
    g = g.lstrip("/")
    if g.endswith("/"):
        g += "**"
    return g


def _has_glob(g: str) -> bool:
    return any(c in g for c in "*?[")


def _literal_prefix(g: str) -> str:
    """Часть глоба до первого спецсимвола `*?[`."""
    cut = next((i for i, ch in enumerate(g) if ch in "*?["), len(g))
    return g[:cut]


@lru_cache(maxsize=512)
def _zone_glob_re(pattern: str) -> re.Pattern[str]:
    """Синтаксис fnmatch, где `**/` включает случай без каталогов."""
    parts = []
    start = 0
    # Класс символов целиком принадлежит fnmatch, даже если содержит "*".
    for token in re.finditer(r"(\*\*/)|\[!?\]?[^\]]*\]", pattern):
        if token.group(1):
            parts.append(pattern[start:token.start()])
            start = token.end()
    parts.append(pattern[start:])
    # translate оборачивает выражение в (?s:...) и добавляет конечный якорь.
    bodies = [fnmatch.translate(part)[4:].rsplit(")", 1)[0] for part in parts]
    return re.compile(r"(?s:" + r"(?:.*/)?".join(bodies) + ")")


def _matches_zone_path(path: str, pattern: str) -> bool:
    return _zone_glob_re(pattern).fullmatch(path) is not None


def _literal_vs_glob(lit: str, g: str) -> bool:
    if _matches_zone_path(lit, g):
        return True
    gd = glob_dir(g)
    if not gd:
        return g.startswith("**")
    return (gd.rstrip("/") + "/").startswith(lit + "/")


def globs_overlap(a: str, b: str) -> bool:
    a, b = _norm_glob(a), _norm_glob(b)
    if not a or not b:
        return False
    if a.startswith(EXT_PREFIX) or b.startswith(EXT_PREFIX):
        return a == b  # зоны вне репозитория пересекаются только при точном равенстве
    ga, gb = _has_glob(a), _has_glob(b)
    if not ga and not gb:
        return a == b or b.startswith(a + "/") or a.startswith(b + "/")
    if not ga:
        return _literal_vs_glob(a, b)
    if not gb:
        return _literal_vs_glob(b, a)
    if _matches_zone_path(a, b) or _matches_zone_path(b, a):
        return True
    # Любое совпадение глоба начинается с его литерального префикса (до первого `*?[`).
    # Если ни один префикс не продолжает другой, глобы описывают разные пути:
    # `tools/unity-slot*` не пересекается с `tools/tests/**`. Сравнение каталогов (`glob_dir`)
    # здесь давало ложные конфликты зон.
    pa, pb = _literal_prefix(a), _literal_prefix(b)
    return pa.startswith(pb) or pb.startswith(pa)


def zones_overlap(zone_a: list[str], zone_b: list[str]) -> bool:
    """Пустая зона никого не блокирует; иначе пересечение любой пары глобов (геометрия, не замок)."""
    if not zone_a or not zone_b:
        return False
    return any(globs_overlap(x, y) for x in zone_a for y in zone_b)


# --------------------------------------------------------------------------- несливаемые файлы

# Решение 14.12.2026 (SW-ZONES): параллельную работу блокируют только несливаемые файлы Unity.
# Остальные зоны — план и подсказка для нарезки; текстовый конфликт разрешает автор при слиянии.
DEFAULT_EXCLUSIVE_GLOBS = ("**/*.unity", "**/*.prefab", "**/*.asset", "**/ProjectSettings/**")
DEFAULT_IN_REVIEW_GRACE_MINUTES = 60
_SUFFIX_GLOB_RE = re.compile(r"^(?:\*\*/)?\*(\.[^*?\[/]+)$")
_DIR_GLOB_RE = re.compile(r"^(?:\*\*/)?([^*?\[/]+)/\*\*$")


def exclusive_globs(cfg: dict | None) -> list[str]:
    """`zones.exclusive_globs` из конфига; без блока `zones` — маски по умолчанию."""
    zones = (cfg or {}).get("zones")
    globs = zones.get("exclusive_globs") if isinstance(zones, dict) else None
    if not isinstance(globs, list):
        globs = list(DEFAULT_EXCLUSIVE_GLOBS)
    return [_norm_glob(g) for g in globs if isinstance(g, str) and g.strip()]


def in_review_grace_minutes(cfg: dict | None) -> int:
    zones = (cfg or {}).get("zones")
    value = zones.get("in_review_grace_minutes") if isinstance(zones, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return DEFAULT_IN_REVIEW_GRACE_MINUTES
    return value


def _exclusive_kinds(globs: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Расширения (`.unity`) и имена каталогов (`projectsettings`) из масок вида `**/*.ext`, `**/Dir/**`."""
    suffixes, dirs = [], []
    for g in globs:
        m = _SUFFIX_GLOB_RE.match(g)
        if m:
            suffixes.append(m.group(1).casefold())
            continue
        m = _DIR_GLOB_RE.match(g)
        if m:
            dirs.append(m.group(1).casefold())
    return tuple(suffixes), tuple(dirs)


def _exclusive_suffix(path: str, suffixes: tuple[str, ...]) -> str | None:
    last = path.rsplit("/", 1)[-1].casefold()
    if last.endswith("*"):
        return None
    return next((s for s in suffixes if last.endswith(s)), None)


def exclusive_path(path: str, globs: list[str] | tuple[str, ...]) -> bool:
    """Путь зоны явно нацелен на несливаемые файлы.

    Литерал — совпадает с маской `exclusive_globs` или лежит в несливаемом каталоге
    (`…/ProjectSettings`). Маска — сама ограничена несливаемыми файлами: последний сегмент
    оканчивается на несливаемое расширение (`Assets/**/*.prefab`) или один из литеральных
    сегментов — несливаемый каталог (`game/ProjectSettings/**`, `**/ProjectSettings/**`).
    Широкая маска (`game/**`) — нет: сцены, префабы, `.asset` и `ProjectSettings/` задача
    перечисляет в зоне явно."""
    p = _norm_glob(path)
    if not p or p.startswith(EXT_PREFIX):
        return False
    globs = tuple(globs)
    suffixes, dirs = _exclusive_kinds(globs)
    if _exclusive_suffix(p, suffixes):
        return True
    if not _has_glob(p):
        if any(_matches_zone_path(p, g) for g in globs):
            return True
        return any(seg.casefold() in dirs for seg in p.split("/"))
    return any(seg.casefold() in dirs for seg in p.split("/") if not _has_glob(seg))


def _literal_file(path: str, suffixes: tuple[str, ...]) -> bool:
    """Литерал зоны — файл: несливаемое расширение или расширение в последнем сегменте (`.txt`).
    Иначе литерал — каталог (`game/ProjectSettings`), он покрывает всё под собой."""
    if _has_glob(path):
        return False
    last = path.rsplit("/", 1)[-1]
    return bool(_exclusive_suffix(path, suffixes)) or "." in last[1:]


def exclusive_overlap(a: str, b: str, globs: list[str] | tuple[str, ...]) -> bool:
    """Пара путей зон блокирует параллельную работу.

    `ext:` — логический замок: только точное равенство. Иначе пути должны пересекаться и оба
    явно указывать на несливаемые файлы; маски разных расширений (`*.unity` и `*.prefab`)
    общих файлов не имеют."""
    na, nb = _norm_glob(a), _norm_glob(b)
    if na.startswith(EXT_PREFIX) or nb.startswith(EXT_PREFIX):
        return globs_overlap(na, nb)
    if not (exclusive_path(na, globs) and exclusive_path(nb, globs)):
        return False
    suffixes, _ = _exclusive_kinds(tuple(globs))
    # Литерал-файл и маска: только полный путь файла по маске. Запасная ветка `globs_overlap`
    # (литерал — каталог, под которым маска может что-то найти) давала `Beach.unity` против `**/Net/*.unity`.
    if _literal_file(na, suffixes) and _has_glob(nb):
        return _matches_zone_path(na, nb)
    if _literal_file(nb, suffixes) and _has_glob(na):
        return _matches_zone_path(nb, na)
    if not globs_overlap(na, nb):
        return False
    sa, sb = _exclusive_suffix(na, suffixes), _exclusive_suffix(nb, suffixes)
    return not (sa and sb and sa != sb)


def zones_conflict(zone_a: list[str], zone_b: list[str], cfg: dict | None = None) -> bool:
    """Зоны блокируют друг друга (правило несливаемых файлов); пустая зона никого не блокирует."""
    if not zone_a or not zone_b:
        return False
    globs = exclusive_globs(cfg)
    return any(exclusive_overlap(x, y, globs) for x in zone_a for y in zone_b)


def _index_append_keys(additions: object, path: str) -> set[str]:
    """`swarm:task.index_appends`: {нормализованный путь: [ключи только новых записей]}."""
    keys = additions.get(path) if isinstance(additions, dict) else None
    if not isinstance(keys, list) or any(not isinstance(key, str) or not key.strip() for key in keys):
        return set()
    return {key.strip().casefold() for key in keys}


def _append_only_overlap(a: str, b: str, indexes: list[str], additions_a: object, additions_b: object) -> bool:
    """Исключение только для явно объявленных добавлений в конкретный общий файл."""
    path, other = _norm_glob(a), _norm_glob(b)
    if _has_glob(path):
        path, other = other, path
    if not indexes or _has_glob(path) or path.startswith(EXT_PREFIX):
        return False
    if path.lower().endswith((".unity", ".prefab", ".asset")) or "projectsettings" in path.lower().split("/"):
        return False
    keys_a = _index_append_keys(additions_a, path)
    keys_b = _index_append_keys(additions_b, path)
    return (bool(keys_a and keys_b) and keys_a.isdisjoint(keys_b)
            and _matches_zone_path(path, other)
            and any(glob_re(_norm_glob(pattern)).fullmatch(path) for pattern in indexes))


def task_files(meta: dict) -> list[str]:
    return [str(path) for path in (meta.get("files") or []) if str(path).strip()]


def target_repo(meta: dict, labels: list[str]) -> str:
    if meta.get("repo"):
        return str(meta["repo"])
    return next((label[5:] for label in labels if label.startswith("repo:")), "development")


def normalize_repo(repo: str, cfg: dict) -> str:
    key = repo.strip().rstrip("/").casefold()
    for alias, name in cfg.get("repos", {}).items():
        if alias.casefold() == key:
            return name.strip().rstrip("/").casefold()
    return key


def file_zone_overlap(cfg: dict, candidate: dict, candidate_labels: list[str],
                      active: dict, active_labels: list[str]) -> dict | None:
    repo = normalize_repo(target_repo(candidate, candidate_labels), cfg)
    if normalize_repo(target_repo(active, active_labels), cfg) != repo:
        return None
    indexes = cfg.get("append_only_index_paths", {}).get(repo, [])
    additions = candidate.get("index_appends")
    active_additions = active.get("index_appends")
    zone = task_files(candidate)
    globs = exclusive_globs(cfg)
    for active_path in task_files(active):
        for candidate_path in zone:
            if (exclusive_overlap(candidate_path, active_path, globs)
                    and not _append_only_overlap(candidate_path, active_path, indexes,
                                                 additions, active_additions)):
                return {"candidate_path": candidate_path, "active_path": active_path}
    return None


# --------------------------------------------------------------------------- PR задачи и активная зона

# Одна логика для `swarm_queue.py next` и `swarm_claim.py claim` (SW-ZONES, возврат ревью #867).
REFS_RE = re.compile(r"^[ \t]{0,3}refs[ \t]*:?[ \t]+(?:([\w.-]+/[\w.-]+))?#(\d+)\b",
                     re.IGNORECASE | re.MULTILINE)
NEXT_ISSUE_REF_RE = re.compile(r"[ \t]*,[ \t]*(?:([\w.-]+/[\w.-]+))?#(\d+)\b")
PARTIAL_LABEL = "partial-delivery"


def listed_refs(pattern: re.Pattern[str], text: str, repo: str, queue_repo: str, out: list[int]) -> None:
    """Дописать в `out` issue очереди из ссылок `pattern` и следующих за ними списков `, #N`."""
    for first in pattern.finditer(text):
        match = first
        while match:
            target, number = match.group(1) or repo, int(match.group(2))
            if target.lower() == queue_repo.lower() and number not in out:
                out.append(number)
            match = NEXT_ISSUE_REF_RE.match(text, match.end())


def linked_issues(body: str | None, repo: str, queue_repo: str, *, include_refs: bool = False) -> list[int]:
    """Issue очереди из `Closes`, маркера `swarm:pr` и (с `include_refs`) `Refs` и списков ссылок."""
    out = _rules.closes_refs(body, repo, queue_repo)
    marked = (parse_marker(body, "pr") or {}).get("issue")
    if isinstance(marked, int) and not isinstance(marked, bool) and marked > 0 and marked not in out:
        out.append(marked)
    if include_refs:
        for pattern, text in ((_rules.CLOSES_RE, _rules.unquoted(body)), (REFS_RE, body or "")):
            listed_refs(pattern, text, repo, queue_repo, out)
    return out


def refs_only(body: str | None, repo: str, queue_repo: str, n: int) -> bool:
    """PR ссылается на issue `n` строкой `Refs` и не закрывает её (`Closes`): частичная поставка."""
    refs: list[int] = []
    listed_refs(REFS_RE, body or "", repo, queue_repo, refs)
    closes: list[int] = []
    listed_refs(_rules.CLOSES_RE, _rules.unquoted(body), repo, queue_repo, closes)
    return n in refs and n not in closes


def latest_merged_pr(timeline: list, n: int, queue_repo: str) -> dict | None:
    """Последний слитый PR из перекрёстных ссылок ленты issue, который связан с ней (`Closes`, `Refs`, маркер)."""
    best = None
    for event in timeline:
        if not isinstance(event, dict) or event.get("event") != "cross-referenced":
            continue
        source = (event.get("source") or {}).get("issue")
        if not isinstance(source, dict):
            continue
        merged_at = (source.get("pull_request") or {}).get("merged_at")
        repo = (source.get("repository") or {}).get("full_name")
        if not merged_at or not isinstance(repo, str) or not isinstance(source.get("number"), int):
            continue
        body = source.get("body") or ""
        if n not in linked_issues(body, repo, queue_repo, include_refs=True):
            continue
        user = source.get("user")
        row = {"repo": repo, "number": source["number"], "author": user.get("login") if isinstance(user, dict) else None,
               "merged_at": merged_at, "body": body, "url": source.get("html_url")}
        if best is None or merged_at > best["merged_at"]:
            best = row
    return best


def revision_reserve(labels: list[str], merged_pr: dict | None, n: int, queue_repo: str,
                     now: datetime, hours: float) -> str | None:
    """Автор частичной поставки, за которым задача `status:ready` + `partial-delivery` закреплена
    `hours` после слияния его PR с `Refs` без `Closes`; иначе None."""
    if PARTIAL_LABEL not in labels or "status:ready" not in labels or not isinstance(merged_pr, dict):
        return None
    if not isinstance(merged_pr.get("number"), int):
        return None
    if not refs_only(merged_pr.get("body"), str(merged_pr.get("repo", "")), queue_repo, n):
        return None
    author, merged = merged_pr.get("author"), merged_pr.get("merged_at")
    if not author or not merged:
        return None
    return author if (now - parse_iso(merged)).total_seconds() / 3600.0 < hours else None


def zone_can_block(zone: list[str], cfg: dict | None) -> bool:
    """В зоне есть путь, который вообще может заблокировать (несливаемый файл или `ext:`)."""
    globs = exclusive_globs(cfg)
    return any(_norm_glob(f).startswith(EXT_PREFIX) or exclusive_path(f, globs) for f in zone)


def active_zones(meta: dict, prs: list[dict] | None, complete: bool = True) -> list[tuple[dict, int | None]]:
    """Активная зона задачи в работе: `[(meta с files и repo, номер PR или None)]`.

    `prs` — открытые PR задачи (`Closes`, маркер `swarm:pr`, `Refs`) в обоих репозиториях с полями
    `repo`, `number`, `files`. Задача с открытым PR меняет только файлы PR (в репозитории PR): они и
    есть её зона. Без PR — объявленная зона. Данные неполные (`complete=False`: список PR не прочитан;
    у PR нет списка файлов) — объявленная зона плюс всё, что известно (консервативно)."""
    zones: list[tuple[dict, int | None]] = []
    known = complete
    for pr in prs or []:
        files = pr.get("files") if isinstance(pr, dict) else None
        if not isinstance(files, list):
            known = False
            continue
        zones.append(({**meta, "files": [str(f) for f in files], "repo": pr.get("repo")}, pr.get("number")))
    if not known or not zones:
        zones.insert(0, (meta, None))
    return zones


def active_zone_conflict(cfg: dict, candidate: dict, candidate_labels: list[str], active: dict,
                         active_labels: list[str], prs: list[dict] | None,
                         complete: bool = True) -> dict | None:
    """Первое пересечение зоны кандидата с активной зоной задачи (`active_zones`); `pr` — если зона из PR."""
    for meta, number in active_zones(active, prs, complete):
        conflict = file_zone_overlap(cfg, candidate, candidate_labels, meta, active_labels)
        if conflict:
            return {**conflict, **({"pr": number} if number else {})}
    return None


def open_pulls(gh: Any, repos: list[str] | tuple[str, ...]) -> tuple[list[dict], bool]:
    """Открытые PR репозиториев (строки API с полем `repo`) и признак полноты списка во всех репозиториях."""
    out: list[dict] = []
    complete = True
    for repo in dict.fromkeys(repos):
        try:
            status, data, headers = gh.api("GET", f"repos/{repo}/pulls", {"state": "open"}, paginate=True)
        except GitHubError:
            complete = False
            continue
        if status != 200 or not isinstance(data, list) or 'rel="next"' in (headers or {}).get("link", ""):
            complete = False
            continue
        out.extend({**pr, "repo": repo} for pr in data
                   if isinstance(pr, dict) and pr.get("state", "open") == "open")
    return out, complete


def pull_files(gh: Any, repo: str, number: int) -> list[str] | None:
    """Пути файлов PR (с прежними именами при переименовании) или None, если список не прочитан."""
    try:
        status, data, _ = gh.api("GET", f"repos/{repo}/pulls/{number}/files", None, paginate=True)
    except GitHubError:
        return None
    if status != 200 or not isinstance(data, list):
        return None
    out: list[str] = []
    for f in data:
        for key in ("filename", "previous_filename"):
            if isinstance(f, dict) and f.get(key) and f[key] not in out:
                out.append(f[key])
    return out


def issue_open_prs(gh: Any, repos: list[str] | tuple[str, ...], queue_repo: str,
                   issues: set[int]) -> tuple[dict[int, list[dict]], bool]:
    """Открытые PR обоих репозиториев, связанные с `issues`: `{issue: [{repo, number, files}]}` и полнота.

    Файлы читаются только у связанных PR; не прочитаны — `files: None` (`active_zones` добавит объявленную зону)."""
    pulls, complete = open_pulls(gh, repos)
    out: dict[int, list[dict]] = {}
    for pr in pulls:
        number = pr.get("number")
        if not isinstance(number, int):
            continue
        linked = [n for n in linked_issues(pr.get("body"), pr["repo"], queue_repo, include_refs=True) if n in issues]
        if not linked:
            continue
        row = {"repo": pr["repo"], "number": number, "files": pull_files(gh, pr["repo"], number)}
        for n in linked:
            out.setdefault(n, []).append(row)
    return out, complete


# --------------------------------------------------------------------------- маркеры

_MARKER_CACHE: dict[str, re.Pattern[str]] = {}


def _marker_re(name: str) -> re.Pattern[str]:
    pat = _MARKER_CACHE.get(name)
    if pat is None:
        pat = re.compile(r"<!--\s*swarm:" + re.escape(name) + r"\s+(\{.*?\})\s*-->", re.DOTALL)
        _MARKER_CACHE[name] = pat
    return pat


def render_marker(name: str, payload: dict) -> str:
    """`<!-- swarm:<name> {json} -->`; кириллица остаётся читаемой, `<`/`>` экранируются."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    body = body.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- swarm:{name} {body} -->"


# Где искать маркер: `task`/`human` — только в первой строке тела, `seed` — в последней
# непустой, `pr` — в любой строке, целиком состоящей из маркера (берётся последняя; не в цитате
# `>` и не в блоке кода: шаблон PR и скилл ставят его в конец, после него идёт подпись).
MARKER_LINE_RULES = {"task": "first", "pr": "own-line", "human": "first", "seed": "last"}
_FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)")


def _own_line_markers(text: str, name: str) -> list[dict]:
    """Маркеры `swarm:<name>` из строк, целиком состоящих из маркера, вне цитат и блоков кода."""
    pat = re.compile(r"^\s*<!--\s*swarm:" + re.escape(name) + r"\s+(\{.*\})\s*-->\s*$")
    out: list[dict] = []
    fence = None
    for raw in text.replace("\r\n", "\n").split("\n"):
        m = _FENCE_RE.match(raw)
        if m:
            fence = None if fence == m.group(1) else (fence or m.group(1))
            continue
        if fence or raw.startswith(("    ", "\t")) or raw.lstrip().startswith(">"):
            continue
        hit = pat.match(raw)
        if hit:
            try:
                data = json.loads(hit.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                out.append(data)
    return out


def _marker_line(text: str, line: str) -> str:
    lines = [l for l in text.replace("\r\n", "\n").split("\n") if l.strip()]
    if not lines:
        return ""
    return lines[0] if line == "first" else lines[-1]


def parse_marker(text: str | None, name: str, which: str = "first", line: str | None = "auto") -> dict | None:
    """Найти маркер `swarm:<name>`; `which` — `first` или `last`. Битый JSON пропускается.

    `line`: `first`/`last` — искать только в первой/последней непустой строке; `own-line` — в любой
    строке, целиком состоящей из маркера, вне цитат и блоков кода (берётся последний); `None` — во
    всём тексте; `auto` (по умолчанию) — по `MARKER_LINE_RULES`, для прочих имён — во всём тексте.
    """
    if not text:
        return None
    if line == "auto":
        line = MARKER_LINE_RULES.get(name)
    if line == "own-line":
        found = _own_line_markers(text, name)  # `which` не учитывается: всегда последний
        return found[-1] if found else None
    if line in ("first", "last"):
        text = _marker_line(text, line)
    found: list[dict] = []
    for match in _marker_re(name).finditer(text):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            found.append(data)
    if not found:
        return None
    return found[-1] if which == "last" else found[0]


def parse_task_meta(body: str | None) -> dict | None:
    return parse_marker(body, "task")


# --------------------------------------------------------------------------- события

def _iso_ok(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


FRICTION_KINDS = ("rule", "tool", "skill", "template", "doc", "env")


def validate_friction_details(details: Any) -> None:
    """`friction`: обязательны kind/where/what; cost_min, fix, issue — по желанию.

    Событие-привязка (`link: true`) связывает группу трений с задачей:
    обязательны kind, where, issue; `what` необязателен.
    """
    if not isinstance(details, dict):
        raise ValueError("событие 'friction': нужен 'details' с kind, where, what")
    link = details.get("link")
    if link is not None and not isinstance(link, bool):
        raise ValueError("событие 'friction': details.link должно быть булевым")
    if details.get("kind") not in FRICTION_KINDS:
        raise ValueError(f"событие 'friction': details.kind — одно из {', '.join(FRICTION_KINDS)}, "
                         f"получено {details.get('kind')!r}")
    required = ("where",) if link else ("where", "what")
    for key in required:
        val = details.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"событие 'friction': details.{key} должно быть непустой строкой")
    what = details.get("what")
    if what is not None and (not isinstance(what, str) or "\n" in what.strip()):
        raise ValueError("событие 'friction': details.what — одна строка")
    cost = details.get("cost_min")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float))):
        raise ValueError("событие 'friction': details.cost_min должно быть числом")
    if details.get("fix") is not None and not isinstance(details["fix"], str):
        raise ValueError("событие 'friction': details.fix должно быть строкой")
    issue = details.get("issue")
    if issue is not None and (isinstance(issue, bool) or not isinstance(issue, int)):
        raise ValueError("событие 'friction': details.issue должно быть целым")
    if link and issue is None:
        raise ValueError("событие 'friction': у привязки (link: true) обязателен details.issue")


def validate_event(event: Any) -> dict:
    """Те же правила, что у `log_session.validate_event`; бросает ValueError."""
    if not isinstance(event, dict):
        raise ValueError(f"событие роя должно быть объектом, получено {type(event).__name__}")
    etype = event.get("type")
    if etype not in EVENT_TYPES:
        raise ValueError(f"неизвестный тип события {etype!r}; допустимо: {', '.join(EVENT_TYPES)}")
    if not _iso_ok(event.get("at")):
        raise ValueError(f"событие {etype!r}: неверное или пустое 'at': {event.get('at')!r}")
    if "details" in event and not isinstance(event["details"], dict):
        raise ValueError(f"событие {etype!r}: 'details' должно быть объектом")
    for key in ("issue", "pr"):
        val = event.get(key)
        if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
            raise ValueError(f"событие {etype!r}: {key!r} должно быть целым или null")
    if etype == "friction":
        validate_friction_details(event.get("details"))
    return event


@contextmanager
def file_lock(target: str | os.PathLike, timeout: float = 30.0):
    """Межпроцессная блокировка по файлу-замку во временном каталоге (рядом с логом ничего не оставляем).

    POSIX — `fcntl.flock`; Windows — `msvcrt.locking` с повтором. Таймаут не фатален:
    по истечении идём дальше без замка (потеря события хуже, чем гонка редких записей).
    """
    digest = hashlib.sha1(str(Path(target).resolve()).encode("utf-8")).hexdigest()[:16]
    lock_path = Path(tempfile.gettempdir()) / f"pig-swarm-{digest}.lock"
    fh = open(lock_path, "a+b")
    locked = False
    try:
        deadline = time.monotonic() + timeout
        if os.name == "nt":
            import msvcrt  # type: ignore[import-not-found]
            fh.seek(0)
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.05)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt  # type: ignore[import-not-found]
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _atomic_write(log_path: Path, data: dict) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=log_path.name + ".", suffix=".tmp", dir=str(log_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        for attempt in range(10):  # на Windows replace может упасть, пока файл открыт читателем
            try:
                os.replace(tmp_name, log_path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def emit_event(event: dict, path: str | os.PathLike | None = None) -> bool:
    """Дописать событие роя в `swarm_events` лога сессии.

    Путь: параметр `path` (флаг `--session-log`), иначе `PIG_SESSION_LOG`. Без пути пропускает событие.
    При ошибке записи сообщает о потере события в stderr и возвращает False. Запись — под
    блокировкой файла, атомарная (tmp + replace); лог поднимается до schema_version 2.
    """
    target = str(path) if path else os.environ.get(SESSION_LOG_ENV)
    if not target:
        try:
            from dev_analytics.hooks import load_active_session_pointer, ensure_active_session
            root = Path(__file__).resolve().parent.parent
            pointer = load_active_session_pointer(root)
            if not pointer and os.environ.get("DEV_ANALYTICS_AUTO_SESSION") == "1":
                pointer = ensure_active_session(root, contributor=event.get("actor"))
            target = pointer.get("session_path") if pointer else None
        except Exception:
            pass
    if not target:
        return False
    try:
        log_path = Path(target)
        if not log_path.is_file():
            print(f"swarm: лог сессии не найден: {target}", file=sys.stderr)
            return False
        item = dict(event)
        item.setdefault("at", iso(utc_now()))
        validate_event(item)
        with file_lock(log_path):
            data = json.loads(log_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected session object")
            data["schema_version"] = max(2, int(data.get("schema_version", 1)))
            events = data.setdefault("swarm_events", [])
            if not isinstance(events, list):
                raise ValueError("invalid swarm_events")
            events.append(item)
            data["swarm_events"] = events
            _atomic_write(log_path, data)
        try:
            root = Path(__file__).resolve().parent.parent
            if os.environ.get("DEV_ANALYTICS_LOCAL_DIR") or (log_path.resolve().is_relative_to(root) and (root / ".git").exists()):
                from dev_analytics.hooks import emit_hook_event, load_active_session_pointer
                pointer = load_active_session_pointer(root) or {}
                fields = {**(item.get("details") or {}), "action": item["type"]}
                if item["type"] == "friction":
                    fields["category"] = fields["kind"]
                emit_hook_event(root, "friction" if item["type"] == "friction" else "swarm_event", fields,
                                source_id="session_logs", occurred_at=item["at"],
                                unique_key=f"{data['session_id']}:swarm:{len(events)-1}",
                                contributor=data.get("contributor"), machine=data.get("machine"), session_id=data.get("session_id"), parent_run_id=pointer.get("parent_run_id"), task_id=item.get("task_id"), issue_id=item.get("issue"), pr_id=item.get("pr"))
        except Exception:
            pass
        return True
    except Exception as exc:  # лог событий не должен ронять тулзу
        print(f"swarm: emit_event пропущен: событие не записано в {target}: {exc}", file=sys.stderr)
        return False


def make_event(type_: str, repo: str, issue: int | None, task_id: str | None, actor: str,
               machine: str | None, details: dict | None = None, pr: int | None = None,
               at: str | None = None) -> dict:
    return {
        "type": type_, "at": at or iso(utc_now()), "repo": repo, "issue": issue, "pr": pr,
        "task_id": task_id, "actor": actor, "machine": machine, "details": details or {},
    }


# --------------------------------------------------------------------------- GitHub

class GitHubError(RuntimeError):
    """Сбой вызова gh (нет gh, сеть, неразобранный ответ)."""


Runner = Callable[[list, "str | None"], "tuple[int, str, str]"]


def local_git_github_token(timeout: float = 10.0) -> str | None:
    """Read the GitHub HTTPS password without prompting or changing the environment."""
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="")
    try:
        proc = subprocess.run(["git", "credential", "fill"],
                              input="protocol=https\nhost=github.com\n\n",
                              env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode:
        return None
    for line in (proc.stdout or "").splitlines():
        if line.startswith("password=") and line[len("password="):]:
            return line[len("password="):]
    return None


def is_gh_auth_error(text: str) -> bool:
    text = text.lower()
    return any(marker in text for marker in (
        "gh auth login", "not logged into any github hosts", "to get started with github cli",
    ))


def run_gh(args: list[str], input_text: str | None = None,
           timeout: float | None = None) -> tuple[int, str, str]:
    """Run gh and retry once with local Git credentials if authentication is missing."""
    kwargs = dict(input=input_text, capture_output=True, text=True, encoding="utf-8")
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        proc = subprocess.run(["gh", *args], **kwargs)
        stdout, stderr = proc.stdout or "", proc.stderr or ""
        if (proc.returncode and not os.environ.get("GH_TOKEN") and
                not os.environ.get("GITHUB_TOKEN") and
                (proc.returncode == 4 or is_gh_auth_error(stderr + "\n" + stdout))):
            token = local_git_github_token()
            if token:
                env = os.environ.copy()
                env["GH_TOKEN"] = token
                proc = subprocess.run(["gh", *args], env=env, **kwargs)
                stdout = (proc.stdout or "").replace(token, "[REDACTED]")
                stderr = (proc.stderr or "").replace(token, "[REDACTED]")
        return proc.returncode, stdout, stderr
    except FileNotFoundError as exc:
        raise GitHubError("gh не найден в PATH") from exc


def _default_runner(args: list, input_text: str | None) -> tuple[int, str, str]:
    return run_gh(args, input_text)


def _parse_http_response(raw: str) -> tuple[int, Any, dict, bool]:
    """Разобрать вывод `gh api -i`: статус-строка, заголовки, тело, признак валидного JSON."""
    text = raw.lstrip("\r\n")
    while True:
        if not text.startswith("HTTP/"):
            raise GitHubError("ответ gh не содержит HTTP-заголовков: " + text[:200])
        m = re.search(r"\r?\n\r?\n", text)
        head, body = (text[:m.start()], text[m.end():]) if m else (text, "")
        if body.startswith("HTTP/"):  # промежуточный ответ (100 Continue, редирект)
            text = body
            continue
        break
    lines = head.splitlines()
    parts = lines[0].split()
    try:
        status = int(parts[1])
    except (IndexError, ValueError) as exc:
        raise GitHubError("не разобрана статус-строка: " + lines[0]) from exc
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
    body = body.strip()
    data: Any = None
    json_ok = True
    if body:
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {"raw": body}
            json_ok = False
    return status, data, headers, json_ok


def parse_http_response(raw: str) -> tuple[int, Any, dict]:
    """Разобрать вывод `gh api -i`: статус-строка, заголовки, тело."""
    status, data, headers, _ = _parse_http_response(raw)
    return status, data, headers


HTTP_CACHE_ENV = "PIG_SWARM_HTTP_CACHE"  # путь к файлу кэша; `off` выключает кэш
HTTP_CACHE_VERSION = 2
MAX_PAGES = 50
# Неизменяемые ответы: объект Git адресуется своим SHA, повторный запрос не нужен.
IMMUTABLE_GET_RE = re.compile(r"repos/[^/?]+/[^/?]+/git/commits/[0-9a-f]{40}")


def default_http_cache_path() -> Path:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        root = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(root) / "pig-game" / "swarm-http-cache.json"


class HttpCache:
    """Кэш условных GET-запросов GitHub REST (ETag → `If-None-Match`) и неизменяемых объектов.

    Свежесть подтверждает сервер: тело из кэша отдаётся только на ответ `304 Not Modified`
    к тому же URL. Ответ 304 не расходует основной лимит REST. Неизменяемые записи
    (коммит Git по SHA, список коммитов PR по паре голова SHA / ветка и SHA базы) не устаревают.
    Сетевой сбой, неполный ответ или 304 без сохранённого тела кэшем не подменяются.
    """

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else None
        self.etags: dict[str, dict] = {}
        self.immutable: dict[str, Any] = {}
        self.used: set[str] = set()
        self.dirty = False
        if self.path is not None:
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if (not isinstance(data, dict) or type(data.get("version")) is not int
                or data.get("version") != HTTP_CACHE_VERSION
                or not isinstance(data.get("etags"), dict) or not isinstance(data.get("immutable"), dict)):
            return
        self.etags = {k: v for k, v in data["etags"].items()
                      if isinstance(v, dict) and isinstance(v.get("etag"), str) and "data" in v}
        self.immutable = dict(data["immutable"])

    def conditional(self, key: str) -> dict | None:
        entry = self.etags.get(key)
        return entry if entry and entry.get("etag") else None

    def store(self, key: str, etag: str | None, data: Any, headers: dict) -> None:
        self.used.add(key)
        if not etag:
            if self.etags.pop(key, None) is not None:
                self.dirty = True
            return
        self.etags[key] = {"etag": etag, "data": data, "link": headers.get("link", "")}
        self.dirty = True

    def touch(self, key: str) -> None:
        self.used.add(key)

    def get_immutable(self, key: str) -> Any:
        if key in self.immutable:
            self.used.add(key)
        return self.immutable.get(key)

    def put_immutable(self, key: str, value: Any) -> None:
        self.used.add(key)
        self.immutable[key] = value
        self.dirty = True

    def save(self, prune: bool = False) -> None:
        """Записать кэш атомарно. `prune` оставляет только записи, нужные в этом сборе."""
        if self.path is None:
            return
        if prune:
            etags = {k: v for k, v in self.etags.items() if k in self.used}
            immutable = {k: v for k, v in self.immutable.items() if k in self.used}
            self.dirty = self.dirty or len(etags) != len(self.etags) or len(immutable) != len(self.immutable)
            self.etags, self.immutable = etags, immutable
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": HTTP_CACHE_VERSION, "etags": self.etags, "immutable": self.immutable},
                          fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.dirty = False


def http_cache_from_env(path: str | os.PathLike | None = None, enabled: bool = True) -> HttpCache | None:
    """Кэш для живого сбора: явный путь, иначе `PIG_SWARM_HTTP_CACHE`, иначе путь по умолчанию."""
    value = str(path) if path else os.environ.get(HTTP_CACHE_ENV, "")
    if not enabled or value.strip().lower() in ("off", "0", "no", "false"):
        return None
    return HttpCache(value or default_http_cache_path())


def new_api_stats() -> dict[str, int]:
    """Счётчики обращений: `rest` — отправленные REST-запросы, из них `rest_not_modified` — ответы 304
    (основной лимит не расходуют); `rest_cache_hits` — неизменяемые ответы из кэша без запроса;
    `graphql` — запросы GraphQL (`gh pr view`, `gh api graphql`); `cli` — прочие команды `gh`."""
    return {"rest": 0, "rest_not_modified": 0, "rest_cache_hits": 0, "graphql": 0, "cli": 0}


def api_budget(stats: dict) -> dict[str, int]:
    """Сводка для отчёта: сколько REST-запросов расходуют лимит."""
    out = dict(stats)
    out["rest_billable"] = stats.get("rest", 0) - stats.get("rest_not_modified", 0)
    return out


class GitHub:
    """Тонкая обёртка над `gh`. `runner(args, input_text) -> (rc, stdout, stderr)`.

    `http_cache` (необязательно) включает условные GET-запросы и неизменяемые ответы; `stats` считает
    обращения REST и GraphQL."""

    def __init__(self, repo: str | None = None, runner: Runner | None = None,
                 http_cache: HttpCache | None = None) -> None:
        self.repo = repo
        self._runner: Runner = runner or _default_runner
        self.last_date: datetime | None = None
        self.http_cache = http_cache
        self.stats = new_api_stats()

    # -- время сервера
    def now(self) -> datetime:
        """Время по заголовку `Date` последнего ответа GitHub, иначе локальное UTC."""
        return self.last_date or utc_now()

    def _remember_date(self, headers: dict) -> None:
        value = headers.get("date")
        if value:
            try:
                self.last_date = parsedate_to_datetime(value).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass

    # -- REST
    def _api_once(self, method: str, path: str, fields: dict | None) -> tuple[int, Any, dict]:
        method = method.upper()
        path = path.lstrip("/")
        args = ["api", "-i", "-X", method]
        stdin: str | None = None
        if fields:
            if method == "GET":
                path += ("&" if "?" in path else "?") + urlencode(fields)
            else:
                stdin = json.dumps(fields, ensure_ascii=False)
                args += ["--input", "-"]
        cache = self.http_cache if method == "GET" else None
        if cache is not None and IMMUTABLE_GET_RE.fullmatch(path):
            hit = cache.get_immutable("GET " + path)
            if hit is not None:
                self.stats["rest_cache_hits"] += 1
                return 200, json.loads(json.dumps(hit)), {}
        cached = cache.conditional("GET " + path) if cache is not None else None
        if cached is not None:
            args += ["-H", "If-None-Match: " + cached["etag"]]
        args.append(path)
        self.stats["rest"] += 1
        rc, out, err = self._runner(args, stdin)
        if "HTTP/" not in out[:10]:
            raise GitHubError(f"gh api {method} {path}: rc={rc}: {(err or out).strip()[:300]}")
        status, data, headers, json_ok = _parse_http_response(out)
        self._remember_date(headers)
        if status < 300 and rc != 0:
            raise GitHubError(f"gh api {method} {path}: rc={rc} при HTTP {status}: {(err or out).strip()[:300]}")
        if status == 200 and not json_ok:
            raise GitHubError(f"gh api {method} {path}: неполный или не-JSON ответ HTTP 200")
        if status == 304:
            self.stats["rest_not_modified"] += 1
            if cached is None:  # 304 без нашего If-None-Match: тела нет, данные не подменяем
                raise GitHubError(f"gh api {method} {path}: HTTP 304 без сохранённого ответа")
            cache.touch("GET " + path)
            merged = {"link": cached.get("link", "")}
            merged.update({k: v for k, v in headers.items() if k != "link" or v})
            return 200, json.loads(json.dumps(cached["data"])), merged
        if cache is not None and status == 200:
            if IMMUTABLE_GET_RE.fullmatch(path):
                cache.put_immutable("GET " + path, data)
            else:
                cache.store("GET " + path, headers.get("etag"), data, headers)
        return status, data, headers

    def api(self, method: str, path: str, fields: dict | None = None,
            paginate: bool = False) -> tuple[int, Any, dict]:
        """Вернуть `(status, json, headers)`; HTTP-ошибки не бросают исключение.

        С `paginate` страницы идут, пока страница полная или в `Link` есть `rel="next"`.
        Больше `MAX_PAGES` страниц — `GitHubError`: обрезанный список не выдаётся за полный."""
        if not paginate:
            return self._api_once(method, path, fields)
        merged: list = []
        page = 1
        while True:
            query = dict(fields or {})
            query.update({"per_page": 100, "page": page})
            status, data, headers = self._api_once("GET", path, query)
            if status != 200:
                return status, data, headers
            if not isinstance(data, list):
                return status, data, headers
            merged.extend(data)
            # Полная страница без `next` тоже листается дальше: заголовок `Link` из ответа 304
            # мог устареть, если новые записи начали следующую страницу.
            if len(data) < 100 and 'rel="next"' not in (headers.get("link") or ""):
                return status, merged, headers
            if page >= MAX_PAGES:
                raise GitHubError(f"GET {path}: больше {MAX_PAGES} страниц, ответ неполный")
            page += 1

    # -- CLI (`gh issue`, `gh pr`, ...)
    def cli(self, *args: str, input_text: str | None = None) -> str:
        graphql = args[:2] in (("pr", "view"), ("pr", "list"), ("issue", "view"), ("issue", "list"),
                               ("api", "graphql"))
        self.stats["graphql" if graphql else "cli"] += 1
        rc, out, err = self._runner(list(args), input_text)
        if rc != 0:
            raise GitHubError(f"gh {' '.join(args)}: rc={rc}: {(err or out).strip()[:300]}")
        return out


# --------------------------------------------------------------------------- помощники для данных GitHub

def label_names(issue: dict) -> list[str]:
    return [(l["name"] if isinstance(l, dict) else str(l)) for l in issue.get("labels") or []]


def assignee_logins(issue: dict) -> list[str]:
    return [(a["login"] if isinstance(a, dict) else str(a)) for a in issue.get("assignees") or []]


def is_slice_lock_issue(issue: dict, meta: dict | None = None) -> bool:
    """Проверить, что issue — служебный замок нарезки (`lock` + `SW-SLICE`)."""
    if "lock" not in label_names(issue):
        return False
    if meta is None:
        meta = parse_task_meta(issue.get("body"))
    title = str(issue.get("title") or "")
    return (meta or {}).get("id") == "SW-SLICE" or title.startswith("[SW-SLICE]")


# --------------------------------------------------------------------------- клеймы (общий разбор)

CLAIM_MESSAGE_PREFIX = "swarm-claim "
KIND_RELEASED = "released"  # надгробие: клейм снят, ref остаётся до `reap`


def render_claim_message(data: dict) -> str:
    return CLAIM_MESSAGE_PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parse_claim_message(message: str | None) -> dict | None:
    if not message or not message.startswith(CLAIM_MESSAGE_PREFIX):
        return None
    try:
        data = json.loads(message[len(CLAIM_MESSAGE_PREFIX):].strip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def is_tombstone(data: dict | None) -> bool:
    return bool(data) and data.get("kind") == KIND_RELEASED


def claim_refs(gh: Any, repo: str, prefix: str = "refs/heads/claim/") -> list[tuple[int, str]]:
    """`[(issue, sha)]` по `git/matching-refs` (без пагинации: эндпоинт её игнорирует)."""
    status, data, _ = gh.api("GET", f"repos/{repo}/git/matching-refs/{prefix.removeprefix('refs/')}")
    if status == 404:
        return []
    if status != 200 or not isinstance(data, list):
        raise GitHubError(f"не прочитаны клеймы: HTTP {status}")
    out = []
    for ref in data:
        m = re.fullmatch(re.escape(prefix) + r"(\d+)", ref.get("ref", ""))
        if m:
            out.append((int(m.group(1)), ref["object"]["sha"]))
    return sorted(out)


def live_claim_issues(gh: Any, repo: str, prefix: str = "refs/heads/claim/") -> set[int]:
    """Номера issues с живым клеймом; надгробия `released` клеймом не считаются."""
    live = set()
    for number, sha in claim_refs(gh, repo, prefix):
        try:
            status, commit, _ = gh.api("GET", f"repos/{repo}/git/commits/{sha}")
        except GitHubError:
            status, commit = 0, None
        data = parse_claim_message((commit or {}).get("message")) if status == 200 else None
        if not is_tombstone(data):  # нечитаемый коммит считаем клеймом (консервативно)
            live.add(number)
    return live
