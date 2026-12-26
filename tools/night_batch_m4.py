#!/usr/bin/env python3
"""Ночной драйвер прогона 5 000 сидов M4 (M4-TOOLS-NIGHT-BATCH-DRIVER).

Шаги: манифест (`balance_corpus.py --plan-manifest`) -> шарды
`Sim.Runner --mode corpus` параллельно -> сборка единого JSONL и хэша корпуса ->
`balance_corpus.py --analyze` -> машиночитаемый отчёт и `verify_m4_seed_report.py`.

Возобновление: готовый шард помечается `shards/shard-NNNN.done.json` (SHA-256
его JSONL, хэш манифеста, версии раннера). Перезапуск с теми же параметрами
пропускает проверенные шарды; итоговый `corpusSha256` (SHA-256 склейки JSONL в
порядке шардов) не зависит от того, был ли прогон прерван.

Использование:
    python3 tools/night_batch_m4.py --out-dir <каталог> [--seeds 5000] [--dry-run]
Код возврата: 0 — готово, 1 — ошибка параметров/окружения, 2 — шард упал,
3 — отчёт 5 000 сидов не прошёл verify_m4_seed_report.py, 4 — есть
технические отказы сидов, 130 — прервано (готовые шарды сохранены).
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import concurrent.futures
import csv
import hashlib
import json
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
REPO_DIR = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import balance_corpus  # noqa: E402
import verify_m4_seed_report  # noqa: E402

REPORT_SCHEMA_VERSION = verify_m4_seed_report.REPORT_SCHEMA_VERSION
MAIN_SEEDS = balance_corpus.MAIN_CAMPAIGN_SEEDS
DEFAULT_SHARD_SIZE = 250
ANALYSIS_PRINT_LINES = 14
DEFAULT_SECONDS_PER_SEED = 0.05  # консервативное допущение для плана; реальный замер — в отчёте
SHARD_PREFIX = "shard-"
RUNNER_DLL_REL = Path("sim/.artifacts/bin/Sim.Runner/release/Sim.Runner.dll")
RUNNER_CSPROJ_REL = Path("sim/Sim.Runner/Sim.Runner.csproj")
RUNNER_STAMP_NAME = "Sim.Runner.build-stamp.json"
RUNNER_STAMPED_DLLS = ("Sim.Runner.dll", "Sim.Core.dll")
GENERATOR_VERSION_FILE = Path("sim/Sim.Core/LevelGen/LayoutDescriptor.cs")
SHA1_RE = re.compile(r"[0-9a-f]{40}")

EXIT_OK, EXIT_ENV, EXIT_SHARD, EXIT_VERIFY, EXIT_TECH_FAIL, EXIT_INTERRUPT = 0, 1, 2, 3, 4, 130


class DriverError(Exception):
    """Ошибка параметров или окружения: драйвер печатает её и завершается кодом 1."""


# --------------------------------------------------------------------------- утилиты

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_atomic(path: Path, data: str | bytes) -> None:
    """Запись через временный файл и rename: оборванный прогон не оставляет полуфайла под настоящим именем."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if isinstance(data, str):
        data = data.encode("utf-8")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _resolve(path: str | Path) -> Path:
    # resolve() раскрывает симлинки: на macOS /var -> /private/var, иначе пути раннера и драйвера расходятся.
    return Path(path).expanduser().resolve()


def rel_to(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name  # без абсолютных и личных путей в отчёте


# --------------------------------------------------------------------------- план шардов

def plan_shards(start_seed: int, seeds: int, shard_size: int) -> list[dict[str, int]]:
    """Непрерывные диапазоны сидов; манифест планируется на start..start+seeds-1, поэтому шарды покрывают его без пропусков."""
    if seeds < 1:
        raise DriverError("--seeds должен быть >= 1")
    if shard_size < 1:
        raise DriverError("--shard-size должен быть >= 1")
    shards = []
    for index, first in enumerate(range(start_seed, start_seed + seeds, shard_size)):
        last = min(first + shard_size, start_seed + seeds) - 1
        shards.append({"index": index, "first": first, "last": last, "count": last - first + 1})
    return shards


def shard_name(index: int) -> str:
    return f"{SHARD_PREFIX}{index:04d}"


def estimate_wall_seconds(seeds: int, workers: int, jobs: int, seconds_per_seed: float) -> float:
    return seeds * seconds_per_seed / max(1, workers * jobs)


def format_duration(seconds: float) -> str:
    seconds = int(math.ceil(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} ч {minutes:02d} мин {secs:02d} с" if hours else f"{minutes} мин {secs:02d} с"


def format_plan(args: argparse.Namespace, shards: list[dict[str, int]], done: set[int]) -> str:
    wall = estimate_wall_seconds(args.seeds, args.workers, args.jobs, args.seconds_per_seed)
    todo = [s for s in shards if s["index"] not in done]
    lines = [
        f"План ночного прогона M4 (dry-run, симуляция не запускается): campaign={args.campaign_id}",
        f"  сидов: {args.seeds} ({args.start_seed}..{args.start_seed + args.seeds - 1}), plannerSeed={args.planner_seed}",
        f"  шардов: {len(shards)} по <= {args.shard_size} сидов; готовых: {len(done)}, к запуску: {len(todo)}",
        f"  параллельность: {args.workers} шард(а) одновременно x --jobs {args.jobs}",
        f"  ожидаемая длительность: {format_duration(wall)} "
        f"(допущение {args.seconds_per_seed} с на сид на одно ядро; уточняется замером)",
        "  шард    сиды",
    ]
    for shard in shards:
        mark = "готов" if shard["index"] in done else "запустить"
        lines.append(f"  {shard_name(shard['index'])}  {shard['first']}..{shard['last']}  ({shard['count']})  {mark}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- git и окружение

def _git(repo: Path, *cmd: str) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *cmd], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DriverError(f"git {' '.join(cmd)} в {repo.name}: {exc}") from exc
    if proc.returncode != 0:
        raise DriverError(f"git {' '.join(cmd)} в {repo.name} завершился кодом {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def out_dir_exclusion(repo: Path, out_dir: Path) -> str | None:
    """Pathspec-исключение для каталога прогона, если он лежит внутри репозитория; иначе None.

    Выходные файлы драйвера (шарды, отчёт, runner.log) не должны делать дерево «грязным» и ломать повторный запуск.
    Каталог, совпадающий с корнем репозитория, содержащий репозиторий или отслеживаемые файлы, отклоняется: иначе
    исключение скрыло бы настоящие правки проекта.
    """
    top = Path(_git(repo, "rev-parse", "--show-toplevel")).resolve()
    out = out_dir.resolve()
    if out == top or top.is_relative_to(out):
        raise DriverError(f"--out-dir ({out.name}) совпадает с репозиторием {repo.name} или содержит его; выберите отдельный каталог")
    if not out.is_relative_to(top):
        return None
    rel = out.relative_to(top).as_posix()
    if _git(repo, "ls-files", "--", f":(top,literal){rel}"):
        raise DriverError(f"--out-dir ({rel}) содержит отслеживаемые файлы {repo.name}; выберите каталог без них")
    return f":(top,exclude,literal){rel}"


def repo_state(repo: Path, name: str, out_dir: Path | None = None) -> dict[str, Any]:
    """SHA, ветка и чистота дерева; грязное дерево отражается честно (verify такой отчёт не примет).

    Каталог прогона (`out_dir`), если он внутри репозитория, из проверки чистоты исключается.
    """
    sha = _git(repo, "rev-parse", "HEAD").lower()
    if not SHA1_RE.fullmatch(sha):
        raise DriverError(f"{name}: HEAD не похож на полный SHA: {sha!r}")
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    status = ["status", "--porcelain"]
    exclusion = out_dir_exclusion(repo, out_dir) if out_dir is not None else None
    if exclusion:
        status += ["--", ":(top)", exclusion]
    dirty = bool(_git(repo, *status))
    return {"name": name, "commitSha": sha, "branch": branch, "treeDirty": dirty}


def find_base_repo(explicit: str | None, dev_repo: Path) -> Path:
    candidates = [explicit, os.environ.get("PIG_BASE_REPO")]
    candidates.append(str(dev_repo.parent / "pig-game-base"))
    for candidate in candidates:
        if candidate and (_resolve(candidate) / ".git").exists():
            return _resolve(candidate)
    raise DriverError("не найден репозиторий pig-game-base: укажите --base-repo или PIG_BASE_REPO")


def generator_version(dev_repo: Path) -> str:
    try:
        text = (dev_repo / GENERATOR_VERSION_FILE).read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    match = re.search(r'GeneratorVersion\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else "unknown"


def split_command(text: str, posix: bool | None = None) -> list[str]:
    """Разбор --runner-cmd: POSIX-кавычки на Unix, на Windows обратные слэши пути остаются нетронутыми."""
    if posix is None:
        posix = os.name != "nt"
    parts = shlex.split(text, posix=posix)
    if not posix:  # shlex в не-POSIX режиме оставляет кавычки внутри токена
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]
    return parts


def sim_tree(dev_repo: Path) -> str:
    """Git-объект дерева sim/ на HEAD: идентифицирует исходники, из которых должен быть собран раннер."""
    return _git(dev_repo, "rev-parse", "HEAD:sim").lower()


def runner_files(dll: Path) -> dict[str, str]:
    return {name: sha256_file(dll.with_name(name)) for name in RUNNER_STAMPED_DLLS if dll.with_name(name).is_file()}


def write_runner_stamp(dll: Path, dev_repo: Path, out_dir: Path | None = None,
                       tree_dirty: bool | None = None) -> dict[str, Any]:
    """Штамп сборки рядом с DLL: дерево sim/, чистота дерева и хэши раннера после build."""
    post_dirty = repo_state(dev_repo, "pig-game-development", out_dir)["treeDirty"]
    dirty = bool(tree_dirty) or post_dirty
    stamp = {
        "devCommitSha": _git(dev_repo, "rev-parse", "HEAD").lower(),
        "simTree": sim_tree(dev_repo),
        "treeDirty": dirty,
        "files": runner_files(dll),
    }
    write_json(dll.with_name(RUNNER_STAMP_NAME), stamp)
    return stamp


def verify_runner_stamp(dll: Path, dev_repo: Path) -> dict[str, Any]:
    """Бинарник можно запускать, только если он собран из чистого дерева текущего sim/ и не изменён после сборки."""
    hint = "соберите раннер без --no-build"
    try:
        stamp = json.loads(dll.with_name(RUNNER_STAMP_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise DriverError(f"у {RUNNER_DLL_REL.as_posix()} нет штампа сборки: происхождение неизвестно, {hint}") from None
    if not isinstance(stamp, dict):
        raise DriverError(f"штамп сборки {RUNNER_DLL_REL.as_posix()} повреждён: {hint}")
    if stamp.get("treeDirty") is not False:
        raise DriverError(f"раннер собран при грязном дереве (или без отметки чистоты): для --no-build не годится, {hint}")
    if stamp.get("simTree") != sim_tree(dev_repo):
        raise DriverError(f"раннер собран из другого sim/ (устарел относительно HEAD): {hint}")
    files = runner_files(dll)
    if not files or stamp.get("files") != files:
        raise DriverError(f"DLL раннера изменены после сборки, штамп не совпадает: {hint}")
    return stamp


def runner_command(args: argparse.Namespace, dev_repo: Path,
                   dev_dirty: bool | None = None) -> tuple[list[str], dict[str, Any]]:
    """Команда раннера и сведения о его происхождении.

    `--runner-cmd`: нужен `--runner-commit` (полный SHA dev HEAD, из которого собран раннер); хэши исполняемых
    файлов команды фиксируются. Иначе `dotnet <Sim.Runner.dll>`: сборка (если не --no-build) оставляет штамп,
    а запуск проверяет штамп против текущего HEAD, поэтому устаревший бинарник не принимается.
    """
    head = _git(dev_repo, "rev-parse", "HEAD").lower()
    if args.runner_cmd:
        declared = (args.runner_commit or "").strip().lower()
        if declared != head:
            raise DriverError("--runner-cmd требует --runner-commit, равный полному SHA HEAD pig-game-development "
                              f"({head[:12]}…): раннер должен быть собран из проверяемого коммита")
        cmd = split_command(args.runner_cmd)
        if not cmd:
            raise DriverError("--runner-cmd пуст")
        files: dict[str, str] = {}
        for index, token in enumerate(cmd):
            path = Path(shutil.which(token) or token) if index == 0 else Path(token)
            if path.is_file():
                files[path.name if path.name not in files else f"{index}:{path.name}"] = sha256_file(path)
        return cmd, {"mode": "runner-cmd", "runnerCommit": declared, "files": files}
    dotnet = os.environ.get("DOTNET_HOST_PATH") or "dotnet"
    dll = dev_repo / RUNNER_DLL_REL
    built = False
    if not args.no_build:
        dll.with_name(RUNNER_STAMP_NAME).unlink(missing_ok=True)
        proc = subprocess.run(
            [dotnet, "build", str(dev_repo / RUNNER_CSPROJ_REL), "-c", "Release", "--nologo", "-v", "q"],
            cwd=str(dev_repo), capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise DriverError(f"dotnet build завершился кодом {proc.returncode}:\n{proc.stdout}\n{proc.stderr}")
        built = True
    if not dll.is_file():
        raise DriverError(f"не найден {RUNNER_DLL_REL.as_posix()}: соберите раннер или уберите --no-build")
    stamp = (write_runner_stamp(dll, dev_repo, out_dir=_resolve(args.out_dir), tree_dirty=dev_dirty)
             if built else verify_runner_stamp(dll, dev_repo))
    return [dotnet, str(dll)], {"mode": "dotnet-build" if built else "dotnet-no-build",
                                "simTree": stamp["simTree"], "files": stamp["files"]}


# --------------------------------------------------------------------------- манифест

def build_manifest(args: argparse.Namespace) -> dict[str, Any]:
    return balance_corpus.plan_manifest(
        total_seeds=args.seeds, planner_seed=args.planner_seed, start_seed=args.start_seed,
        campaign_id=args.campaign_id, include_assignments=True)


def build_identity(base_state: dict[str, Any], dev_state: dict[str, Any],
                   runner_info: dict[str, Any] | None = None) -> dict[str, Any]:
    """Происхождение сборки: SHA и чистота деревьев обоих репозиториев и хэши раннера на момент первого шарда."""
    identity: dict[str, Any] = {k: {"commitSha": st["commitSha"], "treeDirty": st["treeDirty"]}
                                for k, st in (("repoBase", base_state), ("repoDevelopment", dev_state))}
    if runner_info is not None:
        identity["runner"] = runner_info
    return identity


def check_identity(path: Path, identity: dict[str, Any], out_dir: Path) -> None:
    """Возобновление (в том числе полностью готового каталога) только на той же сборке, что начала прогон."""
    if path.is_file():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            previous = None
        if previous != identity:
            raise DriverError(
                f"{out_dir.name}: SHA или чистота деревьев отличаются от сборки, начавшей прогон "
                "(build-identity.json); возобновление невозможно, возьмите новый --out-dir")
    elif any((out_dir / "shards").glob(f"{SHARD_PREFIX}*.done.json")):
        raise DriverError(f"{out_dir.name}: есть готовые шарды без build-identity.json; происхождение неизвестно, "
                          "возьмите новый --out-dir")


def config_fingerprint(args: argparse.Namespace, manifest: dict[str, Any]) -> dict[str, Any]:
    """Всё, от чего зависят результаты шардов; при смене параметров старые шарды не переиспользуются."""
    return {
        "campaignId": args.campaign_id,
        "seeds": args.seeds,
        "startSeed": args.start_seed,
        "plannerSeed": args.planner_seed,
        "shardSize": args.shard_size,
        "manifestHash": manifest["manifestHash"],
        "botPolicy": manifest["botPolicy"],
        "breeds": manifest["breeds"],
    }


# --------------------------------------------------------------------------- шарды

def sanitize_log(text: str, out_dir: Path) -> str:
    """Без абсолютных и личных путей в публикуемом runner.log: пути внутри out_dir -> относительные, домашний каталог -> ~."""
    out_variants = {str(out_dir), str(out_dir.resolve()), out_dir.as_posix()}
    for variant in sorted(out_variants, key=len, reverse=True):
        text = text.replace(variant + os.sep, "").replace(variant + "/", "").replace(variant, ".")
    home_variants = {str(Path.home()), str(Path.home().resolve())}
    for variant in sorted(home_variants, key=len, reverse=True):
        text = text.replace(variant, "~")
    return text


def merged_duration(intervals: list[tuple[float, float]]) -> float:
    """Длина объединения интервалов [старт, конец]: перекрытие параллельных шардов считается один раз."""
    total, current_end = 0.0, None
    for start, end in sorted(intervals):
        if current_end is None or start > current_end:
            total += end - start
            current_end = end
        elif end > current_end:
            total += end - current_end
            current_end = end
    return total


def count_lines(path: Path) -> int:
    with path.open("rb") as handle:
        return sum(1 for line in handle if line.strip())


def read_done(out_dir: Path, shard: dict[str, int], manifest_hash: str) -> dict[str, Any] | None:
    """Метка готового шарда, если она подтверждена: тот же манифест и диапазон, JSONL на месте с тем же SHA-256 и числом строк."""
    base = out_dir / "shards" / shard_name(shard["index"])
    marker, jsonl, report = base.with_suffix(".done.json"), base.with_suffix(".jsonl"), base.with_suffix(".report.json")
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if (data.get("manifestHash") != manifest_hash or data.get("first") != shard["first"]
                or data.get("last") != shard["last"] or data.get("count") != shard["count"]):
            return None
        if count_lines(jsonl) != shard["count"] or sha256_file(jsonl) != data.get("jsonlSha256"):
            return None
        # Сырой отчёт раннера нужен для независимой проверки замеров (ADR-008): без него шард не готов.
        if not report.is_file() or sha256_file(report) != data.get("reportSha256"):
            return None
        return data
    except (OSError, ValueError, AttributeError):
        return None


def run_shard(runner: list[str], out_dir: Path, manifest_path: Path, manifest_hash: str,
              shard: dict[str, int], jobs: int, timeout: int) -> dict[str, Any]:
    """Один шард: раннер пишет JSONL и отчёт v1 во временные имена; метка done появляется последней."""
    shards_dir = out_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    base = shards_dir / shard_name(shard["index"])
    jsonl, report, marker = base.with_suffix(".jsonl"), base.with_suffix(".report.json"), base.with_suffix(".done.json")
    for stale in (marker, jsonl, report):
        stale.unlink(missing_ok=True)  # метку сначала: шард без метки не считается готовым
    tmp_jsonl = shards_dir / f".{base.name}.jsonl.tmp.jsonl"
    tmp_report = shards_dir / f".{base.name}.report.tmp.json"
    cmd = [*runner, "--mode", "corpus", "--manifest", str(manifest_path),
           "--seeds", f"{shard['first']}..{shard['last']}", "--jobs", str(jobs),
           "--jsonl", str(tmp_jsonl), "--report", str(tmp_report)]
    started = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        tmp_jsonl.unlink(missing_ok=True)
        tmp_report.unlink(missing_ok=True)
        return {"ok": False, "shard": shard, "returncode": None,
                "log": sanitize_log(f"таймаут {timeout} с: {exc}", out_dir)}
    ended = time.time()
    log = sanitize_log((proc.stdout or "") + (proc.stderr or ""), out_dir)
    # Раннер возвращает 4 при technical_failure у части сидов, но JSONL при этом записан полностью:
    # такой шард готов, отказы считаются в итоговом отчёте, а не повторяются (сид не переигрывается).
    produced = tmp_jsonl.is_file() and tmp_report.is_file() and count_lines(tmp_jsonl) == shard["count"]
    if proc.returncode not in (0, 4) or not produced:
        tmp_jsonl.unlink(missing_ok=True)
        tmp_report.unlink(missing_ok=True)
        return {"ok": False, "shard": shard, "returncode": proc.returncode, "log": log}
    os.replace(tmp_jsonl, jsonl)
    os.replace(tmp_report, report)
    run_info = json.loads(report.read_text(encoding="utf-8")).get("run", {})
    freq = run_info.get("clock_frequency_hz") or 1
    seed_secs = sorted(r.get("elapsed_clock_ticks", 0) / freq for r in run_info.get("runs", []))
    done = {
        "shard": shard["index"], "first": shard["first"], "last": shard["last"], "count": shard["count"],
        "manifestHash": manifest_hash, "jsonlSha256": sha256_file(jsonl), "reportSha256": sha256_file(report),
        "runnerExitCode": proc.returncode,
        "contentVersion": run_info.get("contentVersion"), "gameVersion": run_info.get("gameVersion"),
        "wallTimeSec": round(ended - started, 3), "startedAtEpoch": round(started, 3),
        "endedAtEpoch": round(ended, 3), "seedTimeSecs": seed_secs,
    }
    write_json(marker, done)
    return {"ok": True, "shard": shard, "returncode": proc.returncode, "log": log, "done": done}


def execute_shards(args: argparse.Namespace, runner: list[str], out_dir: Path, manifest_path: Path,
                   manifest_hash: str, todo: list[dict[str, int]], log_path: Path) -> list[dict[str, Any]]:
    """Параллельный запуск шардов. Ctrl+C и первая ошибка останавливают постановку новых шардов; готовые остаются."""
    results: list[dict[str, Any]] = []
    if not todo:
        return results
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=args.workers)
    futures = {pool.submit(run_shard, runner, out_dir, manifest_path, manifest_hash, shard, args.jobs,
                           args.shard_timeout): shard for shard in todo}
    try:
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            results.append(result)
            shard = result["shard"]
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"== {shard_name(shard['index'])} seeds {shard['first']}..{shard['last']} "
                          f"exit={result['returncode']}\n{result['log'].rstrip()}\n")
            status = "ok" if result["ok"] else f"ОШИБКА (код {result['returncode']})"
            print(f"  {shard_name(shard['index'])} {shard['first']}..{shard['last']}: {status}", flush=True)
            if not result["ok"]:
                break
    except KeyboardInterrupt:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return results


# --------------------------------------------------------------------------- сборка и отчёт

def assemble_corpus(out_dir: Path, shards: list[dict[str, int]]) -> tuple[Path, str]:
    """Склейка JSONL шардов в порядке шардов; SHA-256 склейки — итоговый хэш корпуса."""
    combined = out_dir / "corpus.jsonl"
    digest = hashlib.sha256()
    tmp = out_dir / ".corpus.jsonl.tmp"
    with tmp.open("wb") as out:
        for shard in shards:
            data = (out_dir / "shards" / f"{shard_name(shard['index'])}.jsonl").read_bytes()
            digest.update(data)
            out.write(data)
    os.replace(tmp, combined)
    return combined, digest.hexdigest()


def load_records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_summary_csv(path: Path, records: list[dict[str, Any]]) -> None:
    """Порода x число игроков: прогоны, победы, доля побед, средние очки (по прогонам с очками)."""
    cells: dict[tuple[str, int], dict[str, Any]] = {}
    for rec in records:
        cell = cells.setdefault((rec["breedId"], rec["players"]), {"runs": 0, "escapes": 0, "scores": []})
        cell["runs"] += 1
        cell["escapes"] += rec.get("outcome") == "escape"
        if rec.get("score") is not None:
            cell["scores"].append(rec["score"])
    lines = [["breedId", "players", "runs", "escapes", "winrate", "meanScore"]]
    for (breed, players), cell in sorted(cells.items()):
        scores = cell["scores"]
        lines.append([breed, players, cell["runs"], cell["escapes"], f"{cell['escapes'] / cell['runs']:.4f}",
                      f"{sum(scores) / len(scores):.2f}" if scores else ""])
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(lines)


def percentile(values: list[float], num: int, den: int) -> float | None:
    return balance_corpus.nearest_rank_percentile(values, num, den)


def run_analysis(out_dir: Path, corpus: Path, manifest_path: Path) -> tuple[int, Path, str]:
    analysis = out_dir / "analysis.json"
    proc = subprocess.run(
        [sys.executable, "-B", str(TOOLS_DIR / "balance_corpus.py"), "--analyze", str(corpus),
         "--manifest", str(manifest_path), "--json-out", str(analysis), "--format", "summary"],
        capture_output=True, text=True, encoding="utf-8", timeout=3600)
    return proc.returncode, analysis, proc.stdout + proc.stderr


def build_report(args: argparse.Namespace, out_dir: Path, manifest: dict[str, Any], records: list[dict[str, Any]],
                 corpus_hash: str, dones: list[dict[str, Any]], analysis: dict[str, Any],
                 base_state: dict[str, Any], dev_state: dict[str, Any], dev_repo: Path,
                 config_sha: str, machine_load: bool) -> dict[str, Any]:
    failed = sum(1 for r in records if r.get("outcome") == "technical_failure")
    anomalous = sum(1 for r in records if r.get("outcome") != "technical_failure" and (
        r.get("invalidLayout") or r.get("stuck") or r.get("hashMismatch") or r.get("forbiddenAction") or r.get("errors")))
    blockers = bool(analysis.get("alertsSummary", {}).get("hasCorrectnessBlockers"))
    by_players: dict[str, int] = {}
    by_breed: dict[str, int] = {}
    for rec in records:
        by_players[str(rec["players"])] = by_players.get(str(rec["players"]), 0) + 1
        by_breed[rec["breedId"]] = by_breed.get(rec["breedId"], 0) + 1
    reasons = []
    if len(records) != args.seeds:
        reasons.append(f"получено {len(records)} записей вместо {args.seeds}")
    if args.seeds != MAIN_SEEDS:
        reasons.append(f"корпус из {args.seeds} сидов, а не {MAIN_SEEDS}: пробный прогон, не приёмочный")
    if failed:
        reasons.append(f"технических отказов: {failed}")
    if anomalous:
        reasons.append(f"аномальных сидов: {anomalous}")
    if blockers:
        reasons.append("анализ нашёл блокирующие тревоги корректности")
    if base_state["treeDirty"] or dev_state["treeDirty"]:
        reasons.append("грязное дерево хотя бы одного репозитория")
    if not str(args.recount_by).strip():
        reasons.append("независимый пересчёт не выполнен (--recount-by)")
    verdict = {
        "status": "FAIL" if reasons else "PASS",
        "reason": "; ".join(reasons) if reasons else
        "все сиды отработали без отказов и аномалий, блокирующих тревог нет",
        "recountBy": args.recount_by,
    }
    seed_secs = sorted(s for d in dones for s in d.get("seedTimeSecs", []))
    versions = {(d.get("contentVersion"), d.get("gameVersion")) for d in dones}
    content_version, game_version = sorted(versions, key=str)[0] if versions else ("", "")
    cpu = platform.processor() or platform.machine()
    return {
        "reportSchemaVersion": REPORT_SCHEMA_VERSION,
        "runId": f"m4-seed-run-{args.campaign_id}-{corpus_hash[:12]}",
        "task": "M4-TOOLS-NIGHT-BATCH-DRIVER",
        "milestone": "M4",
        "reproducibility": {
            "repoBase": base_state,
            "repoDevelopment": dev_state,
            "runnerVersion": f"Sim.Runner --mode corpus {game_version}".strip(),
            "simulatorVersion": {"contentVersion": content_version or "unknown", "gameVersion": game_version or "unknown",
                                 "generatorVersion": generator_version(dev_repo)},
            "machine": {"model": platform.node() and "local", "os": f"{platform.system()} {platform.release()}",
                        "cpu": cpu, "ramGb": None, "cpuCount": os.cpu_count(), "parallelLoad": machine_load},
        },
        "config": {"configFile": "night-config.json", "configSha256": config_sha,
                   "scenarioId": "stage.farm_1", "botPolicy": manifest["botPolicy"],
                   "ticksLimit": None, "timeoutPerSeedSec": None, "shardSize": args.shard_size,
                   "manifestHash": manifest["manifestHash"]},
        "seeds": {"count": args.seeds, "specType": "range",
                  "range": {"start": args.start_seed, "end": args.start_seed + args.seeds - 1},
                  "listFile": None, "listSha256": None, "replaced": []},
        "distribution": {"byPlayers": by_players, "byBreed": by_breed},
        "performance": {
            # Интервал от старта первого шарда до конца последнего с учётом перекрытия (шаблон M4 §6), а не сумма шардов.
            "wallTimeSec": round(merged_duration([(d["startedAtEpoch"], d["endedAtEpoch"]) for d in dones
                                                  if "startedAtEpoch" in d and "endedAtEpoch" in d]), 3),
            "seedTimeSecP50": percentile(seed_secs, 1, 2), "seedTimeSecP95": percentile(seed_secs, 19, 20),
            "generationTimeSecP95": None, "simulationTimeSecP95": None,
        },
        "results": {"total": len(records), "passed": len(records) - failed, "failed": failed,
                    "anomalous": anomalous, "failedSeedsFile": "failed-seeds.csv"},
        "artifacts": {"perSeedReportsDir": "shards", "summaryCsv": "summary.csv", "runnerLog": "runner.log"},
        "corpus": {"corpusSha256": corpus_hash, "analysisFile": "analysis.json", "shards": len(dones)},
        "verdict": verdict,
    }


def write_failed_seeds(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["runSeed", "outcome", "reason"])
        for rec in records:
            if rec.get("outcome") == "technical_failure":
                writer.writerow([rec["runSeed"], rec["outcome"], ";".join(rec.get("errors") or [])])
            elif rec.get("invalidLayout") or rec.get("stuck") or rec.get("hashMismatch") or rec.get("forbiddenAction"):
                writer.writerow([rec["runSeed"], rec.get("outcome"), "anomaly"])


# --------------------------------------------------------------------------- main

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ночной драйвер прогона 5 000 сидов M4: шарды, возобновление, сводный отчёт.")
    parser.add_argument("--out-dir", required=True, help="каталог прогона (манифест, шарды, отчёт); повторный запуск возобновляет")
    parser.add_argument("--seeds", type=int, default=MAIN_SEEDS, help="число сидов (по умолчанию 5000)")
    parser.add_argument("--start-seed", type=int, default=0)
    parser.add_argument("--planner-seed", type=int, default=balance_corpus.PLANNER_SEED)
    parser.add_argument("--campaign-id", default="m4-breed-balance-5000")
    parser.add_argument("--shard-size", type=int, default=DEFAULT_SHARD_SIZE, help="сидов в шарде (по умолчанию 250)")
    parser.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)), help="шардов одновременно")
    parser.add_argument("--jobs", type=int, default=2, help="--jobs каждого раннера")
    parser.add_argument("--shard-timeout", type=int, default=3600, help="таймаут одного шарда, с")
    parser.add_argument("--seconds-per-seed", type=float, default=DEFAULT_SECONDS_PER_SEED, help="допущение для оценки длительности")
    parser.add_argument("--runner-cmd", help="команда раннера вместо `dotnet Sim.Runner.dll` (shlex; на Windows без POSIX-экранирования)")
    parser.add_argument("--runner-commit", help="полный SHA pig-game-development, из которого собран --runner-cmd (обязателен вместе с ним)")
    parser.add_argument("--no-build", action="store_true", help="не вызывать dotnet build (нужен штамп сборки от этого драйвера, совпадающий с HEAD)")
    parser.add_argument("--dev-repo", default=str(REPO_DIR), help="репозиторий pig-game-development (по умолчанию — этот)")
    parser.add_argument("--base-repo", help="репозиторий pig-game-base (иначе PIG_BASE_REPO или соседний каталог)")
    parser.add_argument("--recount-by", default="", help="кто и чем независимо пересчитал сводные числа (нужно для PASS в verify)")
    parser.add_argument("--allow-dirty", action="store_true", help="разрешить грязные деревья (отчёт такой не примет verify)")
    parser.add_argument("--stop-after-shards", type=int, help="остановиться после N новых шардов (проверка возобновления)")
    parser.add_argument("--dry-run", action="store_true", help="напечатать план шардов и длительность, ничего не запуская")
    args = parser.parse_args(argv)
    for name in ("workers", "jobs", "shard_timeout"):
        if getattr(args, name) < 1:
            parser.error(f"--{name.replace('_', '-')} должен быть >= 1")
    if args.seconds_per_seed <= 0:
        parser.error("--seconds-per-seed должен быть > 0")
    return args


def drive(args: argparse.Namespace) -> int:
    out_dir = _resolve(args.out_dir)
    dev_repo = _resolve(args.dev_repo)
    shards = plan_shards(args.start_seed, args.seeds, args.shard_size)
    manifest = build_manifest(args)
    manifest_hash = manifest["manifestHash"]
    fingerprint = config_fingerprint(args, manifest)

    config_path = out_dir / "night-config.json"
    if config_path.is_file():
        try:
            previous = json.loads(config_path.read_text(encoding="utf-8"))
        except ValueError:
            previous = None
        if previous != fingerprint and not args.dry_run:
            raise DriverError(
                f"{out_dir.name}: каталог прогона создан с другими параметрами (night-config.json); "
                "возобновление невозможно, возьмите новый --out-dir")

    done_map = {s["index"]: read_done(out_dir, s, manifest_hash) for s in shards} if previous_ok(config_path, fingerprint) else {}
    done_ix = {i for i, d in done_map.items() if d}

    if args.dry_run:
        print(format_plan(args, shards, done_ix))
        return EXIT_OK

    # Версии раннера/контента — одна на весь прогон (ADR-003): шарды из разных сборок смешивать нельзя.
    base_repo = find_base_repo(args.base_repo, dev_repo)
    base_state = repo_state(base_repo, "pig-game-base", out_dir)
    dev_state = repo_state(dev_repo, "pig-game-development", out_dir)
    if (base_state["treeDirty"] or dev_state["treeDirty"]) and not args.allow_dirty:
        raise DriverError("грязное дерево: доказательство с него не принимается; закоммитьте или укажите --allow-dirty")

    runner, runner_info = runner_command(args, dev_repo, dev_dirty=dev_state["treeDirty"])
    identity = build_identity(base_state, dev_state, runner_info)
    identity_path = out_dir / "build-identity.json"
    check_identity(identity_path, identity, out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not identity_path.is_file():
        write_json(identity_path, identity)
    manifest_path = out_dir / "manifest.json"
    write_json(manifest_path, manifest)
    write_json(config_path, fingerprint)
    config_sha = sha256_file(config_path)
    log_path = out_dir / "runner.log"
    log_path.touch()

    todo = [s for s in shards if s["index"] not in done_ix]
    print(f"Шардов всего {len(shards)}, готовых {len(done_ix)}, к запуску {len(todo)}", flush=True)
    if args.stop_after_shards is not None:
        todo = todo[: args.stop_after_shards]
    started = time.monotonic()
    try:
        results = execute_shards(args, runner, out_dir, manifest_path, manifest_hash, todo, log_path)
    except KeyboardInterrupt:
        print("Прервано: готовые шарды сохранены, повторный запуск продолжит с них.", file=sys.stderr)
        return EXIT_INTERRUPT
    broken = [r for r in results if not r["ok"]]
    if broken:
        for result in broken:
            shard = result["shard"]
            print(f"Шард {shard_name(shard['index'])} ({shard['first']}..{shard['last']}) упал, код "
                  f"{result['returncode']}:\n{result['log'][-2000:]}", file=sys.stderr)
        return EXIT_SHARD
    if args.stop_after_shards is not None and len(todo) < len(shards) - len(done_ix):
        print(f"Остановлено после {len(todo)} шардов по --stop-after-shards.", file=sys.stderr)
        return EXIT_INTERRUPT

    dones = [read_done(out_dir, s, manifest_hash) for s in shards]
    if not all(dones):
        raise DriverError("не все шарды подтверждены после прогона")
    dones = [d for d in dones if d]
    if len({(d["contentVersion"], d["gameVersion"]) for d in dones}) != 1:
        raise DriverError("шарды получены разными сборками раннера/контента; начните прогон заново в новом --out-dir")

    corpus, corpus_hash = assemble_corpus(out_dir, shards)
    records = load_records(corpus)
    write_summary_csv(out_dir / "summary.csv", records)
    write_failed_seeds(out_dir / "failed-seeds.csv", records)
    code, analysis_path, analysis_out = run_analysis(out_dir, corpus, manifest_path)
    analysis_lines = analysis_out.rstrip().splitlines()
    print("\n".join(analysis_lines[:ANALYSIS_PRINT_LINES]))
    if len(analysis_lines) > ANALYSIS_PRINT_LINES:
        print(f"  ... ещё {len(analysis_lines) - ANALYSIS_PRINT_LINES} строк в analysis.json")
    if code != 0 or not analysis_path.is_file():
        raise DriverError(f"balance_corpus.py --analyze завершился кодом {code}")
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))

    report = build_report(args, out_dir, manifest, records, corpus_hash, dones, analysis, base_state, dev_state,
                          dev_repo, config_sha, machine_load=False)
    report_path = out_dir / "report.json"
    write_json(report_path, report)
    errors = verify_m4_seed_report.verify_report(report)
    print(f"corpusSha256: {corpus_hash}")
    print(f"report: {report_path.name}, verdict {report['verdict']['status']}: {report['verdict']['reason']}")
    print(f"Прогон занял {time.monotonic() - started:.1f} с (этот запуск)")
    verify_proc = subprocess.run([sys.executable, "-B", str(TOOLS_DIR / "verify_m4_seed_report.py"), str(report_path)],
                                 capture_output=True, text=True, encoding="utf-8")
    sys.stdout.write(verify_proc.stdout)
    sys.stderr.write(verify_proc.stderr)
    print(f"verify_m4_seed_report.py: код {verify_proc.returncode} ({len(errors)} ошибок)")
    if args.seeds == MAIN_SEEDS and verify_proc.returncode != 0:
        return EXIT_VERIFY
    if report["results"]["failed"]:
        return EXIT_TECH_FAIL
    return EXIT_OK


def previous_ok(config_path: Path, fingerprint: dict[str, Any]) -> bool:
    """Готовые шарды учитываются только при совпавшем отпечатке параметров прогона."""
    try:
        return json.loads(config_path.read_text(encoding="utf-8")) == fingerprint
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parse_args(argv)
    try:
        return drive(args)
    except DriverError as exc:
        print(f"night_batch_m4: {exc}", file=sys.stderr)
        return EXIT_ENV


if __name__ == "__main__":
    raise SystemExit(main())
