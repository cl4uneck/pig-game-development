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
4. Обновлён `origin/main` (при `--apply`); HEAD слит (предок `origin/main` либо равен голове слитого PR),
   нет открытого PR, issue `N` закрыта, задача `N` завершена в Flow (`status == "done"`).

Проверки 1-3 повторяются перед самим удалением вместе с обновлением `origin/main`.
Каталоги `*-evidence`, `dev-logs-*` и любые не-worktree каталоги никогда не удаляются.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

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
# Явные признаки пользовательских данных имеют приоритет над типом ресурса UPM.
SENSITIVE_RE = re.compile(
    r"^(?:\.env(?:\.|$)|config\.vdf$|id_(?:rsa|ed25519|ecdsa)$|\.ssh$|\.aws$|\.npmrc$|\.netrc$)"
    r"|(?:^|[^a-z])(?:secrets?|credentials?|passwords?|tokens?|user[-_ ]?(?:data|settings)|saves?|savegames?)(?:[^a-z]|$)"
    r"|\.(?:ulf|alf|key|pem|pfx|p12|keystore|bak|sav|swp|user)$"
    r"|backup|checkpoint|screenshot|evidence|^(?:personal|notes)(?:\.|$)"
)
# Расширения с ротацией и самостоятельные имена каталогов и файлов.
OUTPUT_RE = re.compile(r"(?:^|\.)(?:logs?|logfiles?|reports?|results?|testresults)(?:\d+)?(?:\.|$)")
# Составные имена журналов. Catalog, Dialog и Logic не журналы.
LOG_RE = re.compile(
    r"(?:^|[^a-z]|build|debug|editor|error|player|sys|unity|session|crash|access|audit|server|client|console|output|test)"
    r"(?:logs?|logfiles?|logging|logcat|logoutput|logbook)(?:\d+)?(?:[^a-z0-9]|$)")
# Для файлов данных учитываем и произвольный префикс без границы CamelCase.
DATA_LOG_RE = re.compile(r"(?<!cata)(?<!dia)(?<!change)logs?\d*\.(?:txt|jsonl?|csv|xml|gz|zip|out)(?:\.|$)")
CAMEL_LOG_RE = re.compile(r"(?<=[a-z0-9])Log(?:s|File)?(?:[^a-z]|$)")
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


class FlowClient:
    """Обёртка над `tools/flow.py list`; `None` в ответе = «проверка недоступна»."""

    def __init__(self, flow_script: Path | None = None):
        self.flow_script = flow_script or Path(__file__).resolve().with_name("flow.py")

    def tasks(self) -> list[dict] | None:
        rc, out, _ = run([sys.executable, str(self.flow_script), "list"], timeout=60)
        if rc != 0:
            return None
        try:
            data = json.loads(out)
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("tasks"), list):
            return None
        return data["tasks"]


# ---------------------------------------------------------------- процессы

def _is_windows() -> bool:
    return os.name == "nt"


def _is_case_insensitive() -> bool:
    return os.name == "nt" or sys.platform == "darwin"


def _is_foreign_process(proc: dict) -> bool:
    uid = proc.get("uid")
    if isinstance(uid, bool) or not isinstance(uid, int) or uid < 0:
        return False
    if not hasattr(os, "getuid"):
        return False
    return uid != os.getuid()


def _process_output(args: list[str]) -> list[str] | None:
    try:
        rc, out, err = run(args, timeout=60)
    except UnicodeError:
        return None
    if rc != 0 or err or not out.endswith("\n"):
        return None
    return out[:-1].split("\n")


def _valid_cwd(cwd: str) -> bool:
    # lsof может экранировать спецсимволы. Не сравниваем неоднозначный путь с worktree.
    return (cwd.startswith("/") and not cwd.startswith("//") and posixpath.normpath(cwd) == cwd
            and "\\" not in cwd and cwd.isprintable())


def _parse_pid(raw: str) -> int | None:
    if not re.fullmatch(r"[0-9]{1,10}", raw):
        return None
    pid = int(raw)
    return pid if pid <= 2**31 - 1 else None


def process_snapshot() -> list[dict] | None:
    """Список процессов `{pid, cmd, cwd|None[, uid]}`; `None`, если надёжно перечислить нельзя."""
    procs: list[dict] = []
    if _is_windows():
        # Win32_Process не предоставляет рабочий каталог (cwd) процессов; без проверки cwd
        # возможен пропуск терминалов и утилит внутри worktree — безопасный отказ (fail-closed).
        return None
    lines = _process_output(["ps", "-axww", "-o", "pid=,uid=,stat=,command="])
    if not lines:
        return None
    # Сам очиститель должен быть в полном списке. -ww исключает обрезку по ширине терминала.
    own_pid = os.getpid()
    commands: dict[int, tuple[int | None, str]] = {}
    has_uid: bool | None = None
    stat_re = re.compile(r"[A-Z][+<NslLWEV>AX-]*")
    uid_re = re.compile(r"[0-9]{1,10}")
    for line in lines:
        parts4 = line.split(None, 3)
        if (len(parts4) == 4 and uid_re.fullmatch(parts4[1])
                and stat_re.fullmatch(parts4[2]) and parts4[3].strip()):
            pid = _parse_pid(parts4[0])
            uid: int | None = int(parts4[1])
            cmd = parts4[3]
            line_has_uid = True
        else:
            parts3 = line.split(None, 2)
            if len(parts3) != 3 or not stat_re.fullmatch(parts3[1]) or not parts3[2].strip():
                return None
            pid = _parse_pid(parts3[0])
            uid = None
            cmd = parts3[2]
            line_has_uid = False
        if has_uid is None:
            has_uid = line_has_uid
        elif has_uid != line_has_uid:
            return None
        if pid is None or pid in commands:
            return None
        commands[pid] = (uid, cmd)
    if own_pid not in commands or len(commands) < 2:
        return None
    del commands[own_pid]
    procfs = Path("/proc/self/cwd").exists()
    cwds = {} if procfs else lsof_cwds()
    if cwds is None:
        return None
    for pid, (uid, cmd) in commands.items():
        cwd = cwds.get(pid)
        if procfs:
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                cwd = None
        if not cwd or not _valid_cwd(cwd):
            # Между ps и чтением cwd процесс мог завершиться (включая сам ps).
            # Сигнал 0 только проверяет PID: ESRCH = завершился. EPERM не доказывает чужой UID.
            cwd = None
            if pid > 0:  # PID 0 у kill означает всю группу процессов.
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    continue
                except OSError:
                    pass
        entry: dict[str, Any] = {"pid": pid, "cmd": cmd, "cwd": cwd}
        if uid is not None:
            entry["uid"] = uid
        procs.append(entry)
    return procs or None


def lsof_cwds() -> dict[int, str] | None:
    """Рабочие каталоги процессов через `lsof`; `None` — снимок недостоверен."""
    lines = _process_output(["lsof", "-a", "-d", "cwd", "-Fpn"])
    if not lines:
        return None
    cwds: dict[int, str] = {}
    records = iter(lines)
    for header in records:
        pid = _parse_pid(header[1:]) if header.startswith("p") else None
        if pid is None or pid in cwds:
            return None
        field = next(records, "")
        if field == "fcwd":  # некоторые версии lsof включают дескриптор и без -Ff
            field = next(records, "")
        if not field.startswith("n") or not _valid_cwd(field[1:]):
            return None
        cwds[pid] = field[1:]
    return cwds


def _norm_path_key(path: str | os.PathLike, *, case_insensitive: bool | None = None) -> str:
    """Нормализует путь для сравнений: единые `/`, без хвостового `/`, на Windows/macOS без учёта регистра."""
    if case_insensitive is None:
        case_insensitive = _is_case_insensitive()
    raw = str(path).replace("\\", "/")
    if len(raw) > 1:
        # Сохраняем `/` и `C:/` для корней дисков.
        if not (len(raw) == 3 and raw[1:3] == ":/"):
            raw = raw.rstrip("/")
    return raw.casefold() if case_insensitive else raw


def _same_path(a: str | os.PathLike, b: str | os.PathLike, *, case_insensitive: bool | None = None) -> bool:
    return _norm_path_key(a, case_insensitive=case_insensitive) == _norm_path_key(b, case_insensitive=case_insensitive)


def _is_same_or_parent(parent: str | os.PathLike, child: str | os.PathLike, *,
                       case_insensitive: bool | None = None) -> bool:
    np = _norm_path_key(parent, case_insensitive=case_insensitive)
    nc = _norm_path_key(child, case_insensitive=case_insensitive)
    if nc == np:
        return True
    prefix = np if np.endswith("/") else np + "/"
    return nc.startswith(prefix)


def _cmdline_pattern(variant: str, *, case_insensitive: bool | None = None) -> re.Pattern[str]:
    if case_insensitive is None:
        case_insensitive = _is_case_insensitive()
    v_norm = variant.replace("\\", "/").rstrip("/")
    parts = [re.escape(p) for p in v_norm.split("/")]
    expr = r"[/\\]".join(parts) + r"(?![\w.\-])"
    flags = re.IGNORECASE if case_insensitive else 0
    return re.compile(expr, flags)


def processes_using(path: Path, snapshot: list[dict] | None = None, *,
                    case_insensitive: bool | None = None) -> list[str] | None:
    """Процессы, использующие путь; `None` — проверка невозможна."""
    if case_insensitive is None:
        case_insensitive = _is_case_insensitive()
    procs = snapshot if snapshot is not None else process_snapshot()
    if procs is None:
        return None
    variants = {str(path), str(path.resolve())}
    patterns = [_cmdline_pattern(v, case_insensitive=case_insensitive) for v in variants]
    found = []
    incomplete = False
    seen = set()
    for p in procs:
        if p["pid"] == os.getpid():
            continue
        cwd = p.get("cwd")
        cmd = p.get("cmd") or ""
        foreign_missing_cwd = not cwd and _is_foreign_process(p)
        if (p["pid"] in seen or not cmd.strip()
                or (not foreign_missing_cwd and (
                    not cwd or not (_valid_cwd(cwd) or (case_insensitive and ntpath.isabs(cwd)))))):
            incomplete = True
        seen.add(p["pid"])
        in_cwd = bool(cwd) and any(_is_same_or_parent(v, cwd, case_insensitive=case_insensitive) for v in variants)
        if in_cwd or any(pt.search(cmd) for pt in patterns):
            # Аргументы процесса не выводим: в них могут быть токены. Только PID и тип совпадения.
            found.append(f"pid {p['pid']} ({'cwd' if in_cwd else 'командная строка'})")
    if not found and (incomplete or not seen):
        return None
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
    raw = url.strip()
    if not raw:
        return None
    host = ""
    path = ""
    if "://" in raw:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower()
        path = parsed.path
    else:
        # SCP-подобный SSH-формат: [user@]github.com:owner/repo.git
        m = re.match(r"^(?:[^/@\s]+@)?([^:/\s]+):(.+)$", raw)
        if not m:
            return None
        host = m.group(1).lower()
        path = m.group(2)
    if host != "github.com":
        return None
    clean = path.strip("/")
    if clean.endswith(".git"):
        clean = clean[:-4]
    clean = clean.strip("/")
    parts = [p for p in clean.split("/") if p]
    if len(parts) != 2:
        return None
    return f"{parts[0]}/{parts[1]}"


def _rmtree_onerror(func: Callable, path: str, _exc: Any) -> None:
    os.chmod(path, stat.S_IWRITE)  # Windows: read-only файлы в кеше
    func(path)


def _parts(rel: str) -> tuple[str, ...]:
    return tuple(x for x in rel.replace("\\", "/").split("/") if x)


def _known_package_files() -> frozenset[str]:
    """Штатные файлы с неоднозначными именами в версиях из game/Packages/packages-lock.json.

    Сверять при обновлении зависимостей. Исключения только для полных путей, без
    масок на каталог, расширение или версию. Соседние файлы проверяются как обычно.
    """
    files: set[str] = set()

    def add(package: str, *paths: str, meta: bool = True) -> None:
        for path in paths:
            files.add(f"{package}/{path}")
            if meta:
                files.add(f"{package}/{path}.meta")

    add("com.unity.pipeline@5d81101b7228", "Runtime/Common/RotatingFileBackup.cs")
    add("com.rlabrecque.steamworks.net@f995a13a7c90", "Runtime/autogen/isteamscreenshots.cs",
        "Runtime/types/SteamScreenshots/ScreenshotHandle.cs")
    add("com.rlabrecque.steamworks.net@f995a13a7c90", "Runtime/types/SteamScreenshots.meta", meta=False)
    add("com.unity.shadergraph@d526115bb944", "Documentation~/images/sg-save-icon.png", meta=False)
    add("com.unity.localization@5ae578344e19",
        *(f"Documentation~/images/GoogleAuth_Credentials{i}.png" for i in (1, 2, 3)), meta=False)

    inputs = "com.unity.inputsystem@9d7289d89f9f"
    theme = "InputSystem/Editor/AssetEditor/PackageResources/personal"
    add(inputs, "Documentation~/save-load-rebinds.md", theme + ".meta", meta=False)
    add(inputs, *(f"{theme}/{name}.png" for name in (
        "actionTreeBackground", "actionTreeBackgroundWithoutBorder", "foldoutBackground", "propertiesBackground")))

    scripting = "com.unity.visualscripting@f7fc8a0b602c"
    add(scripting, "Documentation~/snippets/vs-save-script.md", "Documentation~/vs-create-restore-backups.md",
        "Editor/VisualScripting.Core/Windows/BackupWindow.meta", meta=False)
    add(scripting, "Editor/SettingsProvider/ProjectSettings/BackupSettings.cs",
        "Editor/VisualScripting.Core/Utilities/BackupUtility.cs",
        "Editor/VisualScripting.Core/Utilities/VSBackupUtility.cs",
        "Editor/VisualScripting.Core/Windows/BackupWindow/BackupPage.cs",
        "Editor/VisualScripting.Core/Windows/UpdateWizard/UpdateBackupPage.cs")

    pipeline = "com.unity.render-pipelines.core@cdeabe1348fc"
    add(pipeline, "Tests/Editor/ShaderStripping/Results.meta", meta=False)
    add(pipeline, *(f"Tests/Editor/ShaderStripping/Results/{name}.json" for name in (
        "UI_Default_0_0", "UI_Default_Sprites_Default_5_0", "UI_Default_Sprites_Default_5_0.5")))
    add(pipeline, *(f"Tests/Editor/RenderPipeline/SettingsStrippingResults/{name}.json" for name in (
        "KeepAStripper_RemoveAStripper_A_B_C", "PrivateCtorAStripper_A_B_C", "RemoveAStripper_A_B_C",
        "WrongStripper_A_B_C", "no_strippers_active_A_B_C", "no_strippers_active_no_settings")))

    framework = "com.unity.test-framework@bd7f943e9647"
    for suffix, index in (("", "5"), ("_Solution", "5s")):
        sample = f"Samples~/5_AssertingLogs{suffix}"
        add(framework, f"{sample}/.sample.json", meta=False)
        for folder, source in (("MyExercise_", "MyLoggingClass"), ("Tests_", "MyLoggingClassTests")):
            name = folder + index
            add(framework, f"{sample}/{name}.meta", meta=False)
            add(framework, f"{sample}/{name}/{name}.asmdef", f"{sample}/{name}/{source}.cs")
    return frozenset(files)


KNOWN_PACKAGE_FILES = _known_package_files()


def _package_resource(parts: tuple[str, ...]) -> bool:
    """Типовые исходники, UI и иллюстрации внутри пакета, включая их .meta."""
    if len(parts) < 6 or parts[:3] != ("game", "Library", "PackageCache"):
        return False
    name = parts[-1].lower().removesuffix(".meta")
    if parts[-1].endswith(".meta") and "." not in name:  # метаданные каталога
        return True
    if parts[4] == "Documentation~":
        return name.endswith((".md", ".png", ".svg"))
    return name.endswith((".cs", ".asmdef", ".uxml", ".uss", ".shader")) or (
        parts[4] == "Editor" and name.endswith(".png") and "Icons" in parts
    )


def _protected_part(parts: tuple[str, ...]) -> bool:
    if parts[:3] == ("game", "Library", "PackageCache") and "/".join(parts[3:]) in KNOWN_PACKAGE_FILES:
        return False
    resource = _package_resource(parts)
    for i, raw in enumerate(parts):
        name = raw.lower().removesuffix(".meta")
        if SENSITIVE_RE.search(name) or OUTPUT_RE.search(name) or DATA_LOG_RE.search(name):
            return True
        # Классы BuildLog, AnalyzeResultData и UI BuildReportVisualizer сами по себе
        # не результаты выполнения. Явные логи и защищённые каталоги проверены выше.
        if resource and i >= 4 and (i == len(parts) - 1 or name == "logging"):
            continue
        if LOG_RE.search(name) or CAMEL_LOG_RE.search(raw):
            return True
        if "report" in name or "result" in name:
            if not resource or i < 4 or name.endswith(("reports", "results")):
                return True
    return False


def _is_ignorable_analytics_local(root: Path, fparts: tuple[str, ...]) -> bool:
    """Allow stale .analytics.lock and empty outbox.jsonl inside pre-fix worktrees."""
    if len(fparts) != 2 or fparts[0] != ".analytics-local":
        return False
    name = fparts[1]
    if name == ".analytics.lock":
        target = root / Path(*fparts)
        return not target.is_symlink()
    if name == "outbox.jsonl":
        target = root / Path(*fparts)
        try:
            return (
                target.is_file()
                and not target.is_symlink()
                and not target.read_text(encoding="utf-8", errors="ignore").strip()
            )
        except OSError:
            return False
    return False


def ignored_blockers(root: Path, entries: list[str]) -> list[str]:
    """Игнорируемые записи, которые нельзя терять. Неизвестное блокирует удаление."""
    blockers: list[str] = []

    def _walk_error(exc: OSError) -> None:
        raise exc

    def _check_file(fparts: tuple[str, ...]) -> None:
        rel = "/".join(fparts)
        if _protected_part(fparts):
            blockers.append(rel)
        elif any(fparts[:len(c)] == c for c in CACHE_ROOTS):
            return
        elif _is_ignorable_analytics_local(root, fparts):
            return
        elif fparts[-2:-1] == ("__pycache__",) and fparts[-1].endswith(".pyc"):
            return
        else:
            blockers.append(rel)

    for entry in entries:
        parts = _parts(entry)
        if not parts:
            continue
        target = root / Path(*parts)
        is_dir = entry.endswith("/") or (target.is_dir() and not target.is_symlink())
        if is_dir:
            outside_cache = 0
            for dp, _dirs, names in os.walk(target, followlinks=False, onerror=_walk_error):
                rel_dir = _parts(os.path.relpath(dp, root))
                for name in names:
                    _check_file(rel_dir + (name,))
                # git ls-files --directory может свернуть game/Library/ до game/.
                # Проверяем все имена, но лимит относится только к файлам вне кешей.
                if not any(rel_dir[:len(c)] == c for c in CACHE_ROOTS):
                    outside_cache += len(names)
                if outside_cache > IGNORED_WALK_LIMIT:
                    blockers.append(entry + " (слишком много файлов для проверки)")
                    break
        else:
            _check_file(parts)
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
                 base: Path | None = None, flow: FlowClient | None = None):
        self.gh = gh or GhClient()
        self.flow = flow or FlowClient()
        self.queue_repo = getattr(self.gh, "queue_repo", DEFAULT_QUEUE_REPO)
        self.base = Path(base).resolve() if base else None
        self.library_only = library_only
        self.snapshot = snapshot
        self.slug_of = slug_of or self._origin_slug
        self.cwd = (cwd or Path.cwd()).resolve()
        self._fetched: dict[str, str | None] = {}  # common_dir -> ошибка | None
        self._slugs: dict[str, str | None] = {}
        self._flow_tasks: list[dict] | None = None
        self._flow_loaded: bool = False

    # --- git-факты
    @staticmethod
    def _origin_slug(common_dir: str) -> str | None:
        rc, out, _ = git(common_dir, "config", "--get", "remote.origin.url")
        return slug_from_url(out) if rc == 0 else None

    def _fetch_main(self, common_dir: str, fresh: bool) -> str | None:
        if not fresh:
            return None  # в dry-run fetch не выполняется
        rc, _, err = git(common_dir, "fetch", "--quiet", "origin", "main", timeout=300)
        self._fetched[common_dir] = None if rc == 0 else f"не удалось обновить origin/main: {err.strip()[:120]}"
        return self._fetched[common_dir]

    def _get_flow_tasks(self, fresh: bool) -> list[dict] | None:
        if fresh or not self._flow_loaded:
            self._flow_tasks = self.flow.tasks()
            self._flow_loaded = True
        return self._flow_tasks

    @staticmethod
    def _registered(common_dir: str, path: Path) -> dict | None:
        rc, out, _ = git(common_dir, "worktree", "list", "--porcelain")
        if rc != 0:
            return None
        try:
            target = path.resolve()
        except OSError:
            return None
        matches: list[dict] = []
        blocks = [b for b in out.split("\n\n") if b.strip()]
        for b in blocks:
            lines = b.splitlines()
            if not lines or not lines[0].startswith("worktree "):
                continue
            try:
                entry_path = Path(lines[0][9:]).resolve()
                same = os.path.samefile(entry_path, target)
            except OSError:
                return None
            if same:
                matches.append({"locked": any(l.startswith("locked") for l in lines),
                                "prunable": any(l.startswith("prunable") for l in lines)})
        if len(matches) > 1:
            return None
        return matches[0] if matches else {}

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
        if _is_same_or_parent(resolved, self.cwd):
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
        if _is_windows() and (path / LOCKFILE_REL).exists():
            v.block("есть game/Temp/UnityLockfile (на Windows рабочие каталоги процессов недоступны)")
        return common

    def _remote_checks(self, v: Verdict, path: Path, common: str, fresh: bool) -> None:
        branch, head, issue = v.branch, v.head, v.issue
        slug = self.slug_of(common)
        if not slug:
            v.block("не удалось определить GitHub-репозиторий из origin")
            return
        if slug.lower() != self.queue_repo.lower():
            v.block(f"origin {slug} не репозиторий очереди {self.queue_repo}: issue и статус задачи по номеру ветки неоднозначны")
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
        tasks = self._get_flow_tasks(fresh)
        if tasks is None:
            v.block(f"не удалось проверить статус задачи #{issue} в Flow")
        else:
            matches = [
                t for t in tasks
                if isinstance(t, dict) and (
                    (t.get("number") == issue and not isinstance(t.get("number"), bool))
                    or (branch and t.get("branch") == branch)
                )
            ]
            if not matches:
                v.block(f"задача #{issue} не найдена в Flow")
            elif len(matches) > 1:
                v.block(f"неоднозначное сопоставление задачи #{issue} в Flow (найдено {len(matches)})")
            else:
                task = matches[0]
                t_num = task.get("number")
                t_branch = task.get("branch")
                if (t_num is not None and (isinstance(t_num, bool) or t_num != issue)) or (
                        t_branch and branch and t_branch != branch):
                    v.block(f"неоднозначное сопоставление задачи #{issue} в Flow")
                elif task.get("status") != "done":
                    st = task.get("status") or "unknown"
                    v.block(f"задача #{issue} не завершена в Flow ({st})")

    def _redirect_checks(self, v: Verdict, path: Path) -> None:
        """Перенаправленные пути (символические ссылки) не удаляются."""
        if path.is_symlink():
            v.block("каталог — символическая ссылка: не удаляется")
            return
        try:
            real = path.resolve()
        except OSError as exc:
            v.block(f"не удалось раскрыть путь worktree: {exc}")
            return
        if real.name != path.name and PROTECTED_NAME_RE.search(real.name):
            v.block("путь ведёт в защищённый каталог (`*-evidence`/`dev-logs-*`)")
        if self.base is not None:
            try:
                same_base = os.path.samefile(real.parent, self.base)
            except OSError:
                same_base = False
            if not same_base:
                v.block("путь вне каталога worktree после раскрытия ссылок")
        if self.library_only:
            game, lib = path / "game", path / LIBRARY_REL
            if game.is_symlink() or lib.is_symlink():
                v.block("game или game/Library — символическая ссылка: не удаляется")
            elif lib.exists():
                try:
                    same_lib = os.path.samefile(lib.resolve(), real / LIBRARY_REL)
                except OSError:
                    same_lib = False
                if not same_lib:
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
    ap.add_argument("--queue-repo", default=DEFAULT_QUEUE_REPO, help="Репозиторий очереди (issues и PR).")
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
