"""Team policy and read-only interpretation of historical issue metadata."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import fnmatch
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

if __package__:
    from .review_policy import glob_re
else:
    from review_policy import glob_re

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "team_config.json"


def load_config(path: str | os.PathLike | None = None) -> dict:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with cfg_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


# Буква участника: первая буква имени/хэндла (O, C, S). Старая `L` (от удалённой роли) на входе
# принимается как синоним `O`, пишется только `O`. Переопределяется `letter_aliases` в team_config.json.
DEFAULT_LETTER_ALIASES = {"L": "O"}


def normalize_letter(value: Any, cfg: dict | None = None) -> Any:
    """Привести букву участника к актуальной (`L` → `O`); не-строки и пустое возвращает как есть."""
    if not isinstance(value, str) or not value:
        return value
    aliases = (cfg or {}).get("letter_aliases", DEFAULT_LETTER_ALIASES)
    return aliases.get(value, value)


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

_SUFFIX_GLOB_RE = re.compile(r"^(?:\*\*/)?\*(\.[^*?\[/]+)$")
_DIR_GLOB_RE = re.compile(r"^(?:\*\*/)?([^*?\[/]+)/\*\*$")


def exclusive_globs(cfg: dict | None) -> list[str]:
    """`zones.exclusive_globs` из конфига; без блока `zones` — маски по умолчанию."""
    zones = (cfg or {}).get("zones")
    globs = zones.get("exclusive_globs") if isinstance(zones, dict) else None
    if not isinstance(globs, list):
        globs = list(DEFAULT_EXCLUSIVE_GLOBS)
    return [_norm_glob(g) for g in globs if isinstance(g, str) and g.strip()]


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

_MARKER_CACHE: dict[str, re.Pattern[str]] = {}


def _marker_re(name: str) -> re.Pattern[str]:
    pat = _MARKER_CACHE.get(name)
    if pat is None:
        pat = re.compile(r"<!--\s*swarm:" + re.escape(name) + r"\s+(\{.*?\})\s*-->", re.DOTALL)
        _MARKER_CACHE[name] = pat
    return pat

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


def label_names(issue: dict) -> list[str]:
    return [(l["name"] if isinstance(l, dict) else str(l)) for l in issue.get("labels") or []]


def assignee_logins(issue: dict) -> list[str]:
    return [(a["login"] if isinstance(a, dict) else str(a)) for a in issue.get("assignees") or []]
