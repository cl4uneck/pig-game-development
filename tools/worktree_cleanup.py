#!/usr/bin/env python3
"""Безопасная очистка worktree завершённых задач и кешей Unity `game/Library` (SW-WORKTREE-CLEANUP).

По умолчанию — dry-run: ничего не удаляется, печатается таблица «путь, размер, решение,
причины пропуска». Удаление только с явным `--apply`.

Режимы:
- по умолчанию: `git worktree remove` (без `--force`) для worktree завершённых задач;
- `--library-only`: удаляется только восстанавливаемый кеш `game/Library`; worktree,
  исходники и локальные правки остаются.

Кандидат допускается, только если ВСЕ проверки дали однозначный положительный ответ
(любая недоступная проверка = пропуск):
1. Не защищён: не `*-evidence`, не `dev-logs-*`/`logs/*`, не заблокирован `git worktree lock`,
   не текущий каталог запуска, ветка `task/<N>-*` (иначе связь с issue неоднозначна).
2. `git status` чист, включая неотслеживаемые файлы; игнорируемые файлы — только
   восстанавливаемые кеши (`game/Library`, `game/Temp`, `game/obj`, `__pycache__`, ...),
   любые другие игнорируемые файлы (результаты тестов, отчёты) блокируют удаление.
3. Нет процессов, у которых путь worktree в командной строке или рабочем каталоге.
4. Обновлён `origin/main`; HEAD слит (предок `origin/main` либо равен голове слитого PR),
   нет открытого PR, issue `N` закрыта, ветки-замка `claim/N` в очереди нет.

Проверки 1-3 повторяются перед самим удалением вместе с обновлением `origin/main`.
Каталоги `*-evidence`, `dev-logs-*` и любые не-worktree каталоги никогда не удаляются.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

WORKTREES_ENV = "PIG_WORKTREES_DIR"  # как в tools/log_session.py
DEFAULT_QUEUE_REPO = "cl4uneck/pig-game-development"
MAIN_BRANCH = "main"
TASK_BRANCH_RE = re.compile(r"^task/(\d+)-")
PROTECTED_NAME_RE = re.compile(r"(-evidence$|^dev-logs-)")
LIBRARY_REL = Path("game") / "Library"
# Восстанавливаемые игнорируемые кеши (сопоставление по целым компонентам пути).
CACHE_ROOTS = (
    ("game", "Library"), ("game", "Temp"), ("game", "obj"), ("game", "Obj"),
    (".pytest_cache",), (".mypy_cache",), (".ruff_cache",),
)
# Отчёты, логи, резервные копии и результаты тестов защищены всегда, даже внутри кешей.
PROTECTED_WORDS = ("backup", "report", "result", "log", "checkpoint", "screenshot", "evidence")
IGNORED_WALK_LIMIT = 20000
LOCKFILE_REL = Path("game") / "Temp" / "UnityLockfile"


# ---------------------------------------------------------------- запуск команд

def run(args: list[str], cwd: str | os.PathLike | None = None, timeout: float = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True,
                           text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return p.returncode, p.stdout or "", p.stderr or ""


def git(cwd: str | os.PathLike, *args: str, timeout: float = 120) -> tuple[int, str, str]:
    return run(["git", *args], cwd, timeout)


class GhClient:
    """Тонкая обёртка над `gh`; `None` в ответе = «проверка недоступна»."""

    def __init__(self, queue_repo: str = DEFAULT_QUEUE_REPO):
        self.queue_repo = queue_repo

    def _json(self, args: list[str]) -> Any | None:
        rc, out, _ = run(["gh", *args])
        if rc != 0:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def issue_state(self, number: int) -> str | None:
        data = self._json(["issue", "view", str(number), "--repo", self.queue_repo, "--json", "state"])
        return data.get("state") if isinstance(data, dict) else None

    def pulls(self, slug: str, branch: str) -> list[dict] | None:
        data = self._json(["pr", "list", "--repo", slug, "--head", branch, "--state", "all",
                           "--json", "number,state,headRefName,headRefOid,mergedAt,baseRefName,isCrossRepository,mergeCommit", "--limit", "30"])
        if not isinstance(data, list):
            return None
        return [p for p in data if p.get("headRefName") == branch]

    def claim_refs(self, number: int) -> list[str] | None:
        data = self._json(["api", f"repos/{self.queue_repo}/git/matching-refs/heads/claim/{number}"])
        if not isinstance(data, list):
            return None
        want = f"refs/heads/claim/{number}"
        return [r["ref"] for r in data if r.get("ref") == want]


# ---------------------------------------------------------------- процессы

def process_snapshot() -> list[dict] | None:
    """Список процессов `{pid, cmd, cwd|None}`; `None`, если надёжно перечислить нельзя."""
    procs: list[dict] = []
    if os.name == "nt":
        cmd = ["powershell", "-NoProfile", "-Command",
               "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"]
        rc, out, _ = run(cmd, timeout=60)
        if rc != 0:
            return None
        try:
            data = json.loads(out or "[]")
        except ValueError:
            return None
        if isinstance(data, dict):
            data = [data]
        for item in data:
            procs.append({"pid": int(item.get("ProcessId") or 0), "cmd": item.get("CommandLine") or "", "cwd": None})
        return procs
    rc, out, _ = run(["ps", "-axo", "pid=,command="], timeout=60)
    if rc != 0:
        return None
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            procs.append({"pid": int(parts[0]), "cmd": parts[1] if len(parts) > 1 else "", "cwd": None})
    if Path("/proc/self/cwd").exists():
        for p in procs:
            try:
                p["cwd"] = os.readlink(f"/proc/{p['pid']}/cwd")
            except OSError:
                pass  # чужой процесс: cwd недоступен, остаётся проверка по командной строке
        return procs
    cwds = lsof_cwds()
    if cwds is None:
        return None
    for p in procs:
        p["cwd"] = cwds.get(p["pid"])
    return procs


def lsof_cwds() -> dict[int, str] | None:
    """Рабочие каталоги процессов через `lsof`; `None` — снимок недостоверен."""
    rc, out, _ = run(["lsof", "-a", "-d", "cwd", "-Fpn"], timeout=60)
    if rc not in (0, 1) or not out.strip():
        return None  # lsof нет, упал или ничего не вернул: рабочие каталоги неизвестны
    cwds: dict[int, str] = {}
    pid = 0
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid:
            cwds[pid] = line[1:]
    return cwds


def processes_using(path: Path, snapshot: list[dict] | None = None) -> list[str] | None:
    """Процессы, использующие путь; `None` — проверка невозможна."""
    procs = snapshot if snapshot is not None else process_snapshot()
    if procs is None:
        return None
    variants = {str(path), str(path.resolve())}
    patterns = [re.compile(re.escape(v) + r"(?![\w.\-])") for v in variants]
    found = []
    for p in procs:
        if p["pid"] == os.getpid():
            continue
        cwd = p.get("cwd")
        in_cwd = bool(cwd) and any(cwd == v or cwd.startswith(v + os.sep) for v in variants)
        if in_cwd or any(pt.search(p["cmd"]) for pt in patterns):
            # Аргументы процесса не выводим: в них могут быть токены. Только PID и тип совпадения.
            found.append(f"pid {p['pid']} ({'cwd' if in_cwd else 'командная строка'})")
    return found


# ---------------------------------------------------------------- вспомогательное

def dir_size(path: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def human(n: int) -> str:
    size = float(n)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if size < 1024 or unit == "ГиБ":
            return f"{int(size)} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} Б"


def slug_from_url(url: str) -> str | None:
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url.strip())
    return m.group(1) if m else None


def _rmtree_onerror(func: Callable, path: str, _exc: Any) -> None:
    os.chmod(path, stat.S_IWRITE)  # Windows: read-only файлы в кеше
    func(path)


def _parts(rel: str) -> tuple[str, ...]:
    return tuple(x for x in rel.replace("\\", "/").split("/") if x)


def _protected_part(parts: tuple[str, ...]) -> bool:
    return any(w in part.lower() for part in parts for w in PROTECTED_WORDS)


def ignored_blockers(root: Path, entries: list[str]) -> list[str]:
    """Игнорируемые записи, которые нельзя терять. Неизвестное блокирует удаление."""
    blockers: list[str] = []
    for entry in entries:
        parts = _parts(entry)
        if not parts:
            continue
        if parts[:2] == ("game", "Library"):
            continue  # крупный восстанавливаемый кеш: целиком, без обхода
        files: list[tuple[str, ...]] = []
        if entry.endswith("/"):
            n = 0
            for dp, _dirs, names in os.walk(root / Path(*parts), followlinks=False):
                rel_dir = _parts(os.path.relpath(dp, root))
                for name in names:
                    files.append(rel_dir + (name,))
                    n += 1
                if n > IGNORED_WALK_LIMIT:
                    blockers.append(entry + " (слишком много файлов для проверки)")
                    break
            if not files:
                continue  # пустой игнорируемый каталог ничего не теряет
        else:
            files = [parts]
        for fparts in files:
            rel = "/".join(fparts)
            if _protected_part(fparts):
                blockers.append(rel)
            elif any(fparts[:len(c)] == c for c in CACHE_ROOTS):
                continue
            elif fparts[-2:-1] == ("__pycache__",) and fparts[-1].endswith(".pyc"):
                continue
            else:
                blockers.append(rel)
    return blockers


@dataclass
class Verdict:
    path: str
    kind: str = "worktree"  # worktree | protected | foreign
    branch: str | None = None
    head: str | None = None
    issue: int | None = None
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    action: str = "none"      # none | remove-worktree | remove-library
    result: str = "skipped"   # skipped | dry-run | removed | failed
    size_bytes: int | None = None
    freed_bytes: int | None = None
    detail: str = ""

    @property
    def ok(self) -> bool:
        return not self.reasons

    def block(self, reason: str) -> None:
        self.reasons.append(reason)

    def to_json(self) -> dict:
        return {"path": self.path, "kind": self.kind, "branch": self.branch, "head": self.head,
                "issue": self.issue, "action": self.action, "result": self.result,
                "size_bytes": self.size_bytes, "freed_bytes": self.freed_bytes,
                "reasons": self.reasons, "notes": self.notes, "detail": self.detail}


class Cleaner:
    def __init__(self, gh: GhClient | None = None, library_only: bool = False,
                 snapshot: Callable[[], list[dict] | None] = process_snapshot,
                 slug_of: Callable[[str], str | None] | None = None, cwd: Path | None = None,
                 base: Path | None = None):
        self.gh = gh or GhClient()
        self.queue_repo = getattr(self.gh, "queue_repo", DEFAULT_QUEUE_REPO)
        self.base = Path(base).resolve() if base else None
        self.library_only = library_only
        self.snapshot = snapshot
        self.slug_of = slug_of or self._origin_slug
        self.cwd = (cwd or Path.cwd()).resolve()
        self._fetched: dict[str, str | None] = {}  # common_dir -> ошибка | None
        self._slugs: dict[str, str | None] = {}

    # --- git-факты
    @staticmethod
    def _origin_slug(common_dir: str) -> str | None:
        rc, out, _ = git(common_dir, "config", "--get", "remote.origin.url")
        return slug_from_url(out) if rc == 0 else None

    def _fetch_main(self, common_dir: str, fresh: bool) -> str | None:
        if fresh or common_dir not in self._fetched:
            rc, _, err = git(common_dir, "fetch", "--quiet", "origin", "main", timeout=300)
            self._fetched[common_dir] = None if rc == 0 else f"не удалось обновить origin/main: {err.strip()[:120]}"
        return self._fetched[common_dir]

    @staticmethod
    def _registered(common_dir: str, path: Path) -> dict | None:
        rc, out, _ = git(common_dir, "worktree", "list", "--porcelain")
        if rc != 0:
            return None
        blocks = [b for b in out.split("\n\n") if b.strip()]
        for b in blocks:
            lines = b.splitlines()
            if not lines or not lines[0].startswith("worktree "):
                continue
            if Path(lines[0][9:]).resolve() == path.resolve():
                return {"locked": any(l.startswith("locked") for l in lines),
                        "prunable": any(l.startswith("prunable") for l in lines)}
        return {}

    # --- проверки
    def _local_checks(self, v: Verdict, path: Path) -> str | None:
        """Локальные блокировки; возвращает common_dir, если он известен."""
        rc, common, _ = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if rc != 0:
            v.block("не удалось определить репозиторий worktree")
            return None
        common = common.strip()
        _, head, _ = git(path, "rev-parse", "HEAD")
        v.head = head.strip() or None
        rc, branch, _ = git(path, "symbolic-ref", "-q", "--short", "HEAD")
        v.branch = branch.strip() if rc == 0 and branch.strip() else None
        info = self._registered(common, path)
        if info is None:
            v.block("не удалось прочитать `git worktree list`")
        elif not info:
            v.block("путь не зарегистрирован как worktree")
        elif info["locked"]:
            v.block("worktree заблокирован (`git worktree lock`)")
        elif info["prunable"]:
            v.block("запись worktree помечена prunable: сначала разобраться вручную")
        resolved = path.resolve()
        if self.cwd == resolved or resolved in self.cwd.parents:
            v.block("это текущий каталог запуска")
        if v.branch is None:
            v.block("detached HEAD: связь с задачей неоднозначна")
        elif v.branch.startswith("logs/"):
            v.block("ветка логов сессии (`logs/*`) сохраняется")
        else:
            m = TASK_BRANCH_RE.match(v.branch)
            if m:
                v.issue = int(m.group(1))
            else:
                v.block(f"ветка {v.branch!r} не `task/<N>-*`: связь с issue неоднозначна")
        # Чистота: отслеживаемые и неотслеживаемые файлы, затем игнорируемые не-кеши.
        rc, out, err = git(path, "status", "--porcelain", "--untracked-files=all")
        if rc != 0:
            v.block(f"`git status` не выполнен: {err.strip()[:100]}")
        else:
            dirty = [line.strip() for line in out.splitlines() if line.strip()]
            if dirty:
                v.block(f"есть изменения/неотслеживаемые файлы ({len(dirty)}): {'; '.join(dirty[:3])}")
        rc, out, err = git(path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
        if rc != 0:
            v.block(f"список игнорируемых файлов не получен: {err.strip()[:100]}")
        else:
            try:
                ignored = ignored_blockers(path, [e for e in out.split("\0") if e])
            except OSError as exc:
                ignored = [f"не удалось обойти игнорируемые файлы: {exc}"]
            if ignored:
                v.block(f"игнорируемые файлы вне восстанавливаемых кешей, отчёты, логи или бэкапы "
                        f"({len(ignored)}): {'; '.join(ignored[:3])}; нет процедуры сохранения")
        # Процессы.
        procs = self.snapshot()
        users = processes_using(path, procs) if procs is not None else None
        if users is None:
            v.block("не удалось проверить процессы, использующие путь")
        elif users:
            v.block(f"путь используют процессы: {'; '.join(users[:3])}")
        if os.name == "nt" and (path / LOCKFILE_REL).exists():
            v.block("есть game/Temp/UnityLockfile (на Windows рабочие каталоги процессов недоступны)")
        return common

    def _remote_checks(self, v: Verdict, path: Path, common: str, fresh: bool) -> None:
        branch, head, issue = v.branch, v.head, v.issue
        slug = self.slug_of(common)
        if not slug:
            v.block("не удалось определить GitHub-репозиторий из origin")
            return
        if slug.lower() != self.queue_repo.lower():
            v.block(f"origin {slug} не репозиторий очереди {self.queue_repo}: issue и claim по номеру ветки неоднозначны")
            return
        err = self._fetch_main(common, fresh)
        if err:
            v.block(err)
            return
        rc, _, _ = git(path, "merge-base", "--is-ancestor", "HEAD", f"origin/{MAIN_BRANCH}")
        if rc not in (0, 1):
            v.block("не удалось проверить предка HEAD относительно origin/main")
            return
        in_main = rc == 0
        pulls = self.gh.pulls(slug, branch)
        if pulls is None:
            v.block("не удалось получить PR ветки (gh недоступен)")
        else:
            if any(p.get("state") == "OPEN" for p in pulls):
                v.block("у ветки есть открытый PR")
            merged = [p for p in pulls if (p.get("state") == "MERGED" or p.get("mergedAt"))
                      and p.get("baseRefName") == MAIN_BRANCH and not p.get("isCrossRepository")]
            if not merged:
                v.block("нет слитого в main PR ветки из этого репозитория")
            elif not in_main:
                ok = False
                for p in merged:
                    oid = (p.get("mergeCommit") or {}).get("oid") if isinstance(p.get("mergeCommit"), dict) else None
                    if p.get("headRefOid") != head or not oid:
                        continue
                    rc2, _, _ = git(path, "merge-base", "--is-ancestor", oid, f"origin/{MAIN_BRANCH}")
                    if rc2 == 0:
                        ok = True
                        break
                if not ok:
                    v.block("HEAD не слит: нет слитого в main PR с этой головой, чей результат входит в origin/main")
        state = self.gh.issue_state(issue)
        if state is None:
            v.block(f"не удалось прочитать issue #{issue}")
        elif state != "CLOSED":
            v.block(f"issue #{issue} не закрыта ({state})")
        claims = self.gh.claim_refs(issue)
        if claims is None:
            v.block(f"не удалось проверить claim/{issue}")
        elif claims:
            v.block(f"активный claim/{issue} в очереди")

    def _redirect_checks(self, v: Verdict, path: Path) -> None:
        """Перенаправленные пути (символические ссылки) не удаляются."""
        if path.is_symlink():
            v.block("каталог — символическая ссылка: не удаляется")
            return
        real = path.resolve()
        if real.name != path.name and PROTECTED_NAME_RE.search(real.name):
            v.block("путь ведёт в защищённый каталог (`*-evidence`/`dev-logs-*`)")
        if self.base is not None and real.parent != self.base:
            v.block("путь вне каталога worktree после раскрытия ссылок")
        if self.library_only:
            game, lib = path / "game", path / LIBRARY_REL
            if game.is_symlink() or lib.is_symlink():
                v.block("game или game/Library — символическая ссылка: не удаляется")
            elif lib.exists() and lib.resolve() != real / LIBRARY_REL:
                v.block("game/Library раскрывается вне worktree")

    def evaluate(self, path: Path, fresh: bool = False, with_size: bool = True) -> Verdict:
        path = Path(path)
        v = Verdict(path=str(path))
        self._redirect_checks(v, path)
        if v.reasons:
            v.kind = "foreign"
        elif PROTECTED_NAME_RE.search(path.name):
            v.kind = "protected"
            v.block("защищённый каталог (`*-evidence`/`dev-logs-*`): доказательства и логи не удаляются")
        elif not (path / ".git").is_file():
            v.kind = "foreign"
            v.block("не linked worktree: каталог не трогается")
        else:
            common = self._local_checks(v, path)
            if common and v.issue is not None and not v.reasons:
                self._remote_checks(v, path, common, fresh)
            elif v.reasons:
                v.notes.append("сетевые проверки не выполнялись: уже есть локальные блокировки")
        lib = path / LIBRARY_REL
        if self.library_only and v.ok:
            if not lib.is_dir():
                v.block("нет game/Library")
        if v.ok:
            v.action = "remove-library" if self.library_only else "remove-worktree"
        if with_size and path.is_dir():
            target = lib if (self.library_only and v.ok) else path
            v.size_bytes = dir_size(target)
        return v

    # --- исполнение
    def execute(self, v: Verdict) -> None:
        path = Path(v.path)
        if v.action == "remove-library":
            lib = path / LIBRARY_REL
            try:
                shutil.rmtree(lib, onerror=_rmtree_onerror)
            except OSError as exc:
                v.result, v.detail = "failed", f"не удалось удалить game/Library: {exc}"
                return
            if lib.exists():
                v.result, v.detail = "failed", "game/Library осталась после удаления"
                return
        else:
            _, common, _ = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
            rc, out, err = git(common.strip(), "worktree", "remove", str(path))  # без --force
            if rc != 0:
                v.result = "failed"
                v.detail = f"git отказал в удалении (без --force): {(err or out).strip()[:200]}"
                return
        v.result, v.freed_bytes = "removed", v.size_bytes

    def _final_recheck(self, v: Verdict, path: Path) -> list[str]:
        """Локальные проверки заново, сразу после сетевых; личность кандидата не должна измениться."""
        nv = Verdict(path=str(path))
        self._redirect_checks(nv, path)
        if not nv.reasons:
            self._local_checks(nv, path)
        if not nv.reasons and (nv.branch != v.branch or nv.head != v.head):
            nv.block("ветка или HEAD изменились после проверки")
        if not nv.reasons and self.library_only and not (path / LIBRARY_REL).is_dir():
            nv.block("нет game/Library")
        return nv.reasons

    def run(self, dirs: list[Path], apply: bool, with_size: bool = True) -> list[Verdict]:
        out: list[Verdict] = []
        for d in dirs:
            v = self.evaluate(d, with_size=with_size)
            if v.ok and apply:
                again = self.evaluate(d, fresh=True, with_size=False)  # обновление origin/main и сетевые проверки
                reasons = list(again.reasons)
                if not reasons and (again.branch != v.branch or again.head != v.head):
                    reasons.append("ветка или HEAD изменились между проверками")
                if not reasons:
                    reasons = self._final_recheck(v, Path(d))  # локальные проверки после сети, прямо перед удалением
                if reasons:
                    v.reasons = ["перепроверка перед удалением: " + r for r in reasons]
                    v.action = "none"
                else:
                    self.execute(v)
            elif v.ok:
                v.result = "dry-run"
            out.append(v)
        return out


def list_candidates(base: Path) -> list[Path]:
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if (p.is_dir() or p.is_symlink()) and not p.name.startswith("."))


def default_base() -> Path:
    return Path(os.environ.get(WORKTREES_ENV) or Path.home() / "work" / "project-pig" / "worktrees").expanduser()


def render(verdicts: list[Verdict], apply: bool, library_only: bool) -> str:
    mode = "library-only" if library_only else "worktree"
    lines = [f"Режим: {'APPLY' if apply else 'dry-run'} ({mode})"]
    total = 0
    for v in verdicts:
        size = human(v.size_bytes) if v.size_bytes is not None else "?"
        if v.result in ("dry-run", "removed", "failed"):
            verb = {"dry-run": "УДАЛИТЬ (dry-run)", "removed": "УДАЛЕНО", "failed": "ОШИБКА"}[v.result]
            what = "game/Library" if v.action == "remove-library" else "worktree"
            lines.append(f"{verb} {what}  {size}  {v.path}")
            if v.result != "failed":
                total += v.size_bytes or 0
        else:
            lines.append(f"ПРОПУСК  {size}  {v.path}")
        for r in v.reasons:
            lines.append(f"    - {r}")
        for n in v.notes:
            lines.append(f"    · {n}")
        if v.detail:
            lines.append(f"    ! {v.detail}")
    word = "освобождено" if apply else "можно освободить"
    if any(v.size_bytes is not None for v in verdicts):
        lines.append(f"Итого {word}: {human(total)} (оценка по размеру файлов; на APFS факт может отличаться)")
    else:
        lines.append("Размеры не считались (--no-size)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, description="Безопасная очистка worktree завершённых задач и кеша game/Library.")
    ap.add_argument("--worktrees-dir", help=f"Каталог worktree (иначе ${WORKTREES_ENV} или ~/work/project-pig/worktrees).")
    ap.add_argument("--library-only", action="store_true", help="Удалять только game/Library, сохранив worktree.")
    ap.add_argument("--apply", action="store_true", help="Выполнить удаление (по умолчанию dry-run).")
    ap.add_argument("--queue-repo", default=DEFAULT_QUEUE_REPO, help="Репозиторий очереди (issues и claim/*).")
    ap.add_argument("--no-size", action="store_true", help="Не считать размеры (быстрее).")
    ap.add_argument("--json", action="store_true", help="Вывод в JSON.")
    args = ap.parse_args(argv)

    base = Path(args.worktrees_dir).expanduser() if args.worktrees_dir else default_base()
    if not base.is_dir():
        print(f"Каталог worktree не найден: {base}", file=sys.stderr)
        return 2
    cleaner = Cleaner(GhClient(args.queue_repo), library_only=args.library_only, base=base)
    verdicts = cleaner.run(list_candidates(base), apply=args.apply, with_size=not args.no_size)
    if args.json:
        print(json.dumps({"mode": "apply" if args.apply else "dry-run",
                          "library_only": args.library_only,
                          "items": [v.to_json() for v in verdicts]}, ensure_ascii=False, indent=2))
    else:
        print(render(verdicts, args.apply, args.library_only))
    return 1 if any(v.result == "failed" for v in verdicts) else 0


if __name__ == "__main__":
    sys.exit(main())
