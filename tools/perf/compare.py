#!/usr/bin/env python3
"""Пересчёт p95 кадров хоста из perf.json, бюджет и разброс трёх повторов (roadmap 2.16, ЗР-17).

Использование: compare.py perf.json [--baseline other.json] [--budget-ms 16.7] [--max-spread 0.05]

Коды возврата: 0 PASS, 1 FAIL (бюджет или разброс), 2 ошибка данных/использования.
Арифметика точная (fractions.Fraction, JSON-числа читаются без float). Только стандартная библиотека.
Схема: content/schemas/perf.schema.json.
"""
import argparse
import json
import re
import sys
from fractions import Fraction

EXIT_PASS, EXIT_FAIL, EXIT_DATA = 0, 1, 2
SHA_RE = re.compile(r"[0-9a-f]{7,64}")  # как pattern в perf.schema.json


class DataError(Exception):
    pass


def _num(v):
    return isinstance(v, (int, Fraction)) and not isinstance(v, bool)


def _bad_const(name):
    raise DataError(f"недопустимая константа JSON: {name}")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f, parse_float=Fraction, parse_constant=_bad_const)
    except OSError as e:
        raise DataError(f"{path}: {e}")
    except ValueError as e:
        raise DataError(f"{path}: не JSON: {e}")


def _need(d, key, kind, where):
    if not isinstance(d, dict) or key not in d:
        raise DataError(f"{where}: нет поля {key}")
    v = d[key]
    ok = {"str": lambda x: isinstance(x, str) and x.strip() != "",
          "int": lambda x: isinstance(x, int) and not isinstance(x, bool),
          "num": _num, "dict": lambda x: isinstance(x, dict),
          "list": lambda x: isinstance(x, list)}[kind](v)
    if not ok:
        raise DataError(f"{where}.{key}: неверный тип или пусто")
    return v


def p95_nearest_rank(values):
    """Nearest rank: k = ceil(95*n/100) без float, ранги с 1."""
    n = len(values)
    k = (95 * n + 99) // 100
    return sorted(values)[k - 1]


def window_frames(frames, start_s, end_s):
    """Кадры, целиком лежащие в окне [start_s, end_s] (мс считаются точно)."""
    lo = Fraction(start_s) * 1000
    hi = None if end_s is None else Fraction(end_s) * 1000
    out, t = [], Fraction(0)
    for d in frames:
        s, e = t, t + d
        t = e
        if s >= lo and (hi is None or e <= hi):
            out.append(d)
    return out


def analyze(data, budget=Fraction("16.7"), max_spread=Fraction("0.05")):
    """Возвращает dict с p95 повторов и вердиктом; ошибки данных -> DataError."""
    if _need(data, "schema_version", "int", "perf") != 1:
        raise DataError("perf.schema_version: поддерживается только 1")
    scenario = _need(data, "scenario", "str", "perf")
    seed = _need(data, "seed", "int", "perf")
    device = _need(data, "device", "str", "perf")
    res = _need(data, "resolution", "dict", "perf")
    for k in ("width", "height"):
        if _need(res, k, "int", "perf.resolution") < 1:
            raise DataError(f"perf.resolution.{k}: должно быть >= 1")
    pct = _need(data, "percentile", "dict", "perf")
    if pct.get("method") != "nearest_rank" or pct.get("q_percent") != 95:
        raise DataError("perf.percentile: поддерживается только nearest_rank, q_percent=95")
    win = _need(data, "window", "dict", "perf")
    if "start_s" not in win or "end_s" not in win:
        raise DataError("perf.window: нужны start_s и end_s")
    start_s, end_s = win["start_s"], win["end_s"]
    if not _num(start_s) or start_s < 0:
        raise DataError("perf.window.start_s: число >= 0")
    if end_s is not None and (not _num(end_s) or end_s <= start_s):
        raise DataError("perf.window.end_s: null или число > start_s")
    runs = _need(data, "runs", "list", "perf")
    if len(runs) != 3:
        raise DataError(f"perf.runs: нужно ровно 3 повтора, есть {len(runs)}")
    shas, p95s = [], []
    for i, run in enumerate(runs, 1):
        w = f"perf.runs[{i}]"
        sha = _need(run, "build_sha", "str", w)
        if not SHA_RE.fullmatch(sha):
            raise DataError(f"{w}.build_sha: ожидается hex-SHA из 7-64 символов [0-9a-f], получено {sha!r}")
        shas.append(sha)
        frames = _need(run, "frames_ms", "list", w)
        if not frames:
            raise DataError(f"{w}.frames_ms: пустой ряд")
        for j, d in enumerate(frames):
            if not _num(d) or d <= 0:
                raise DataError(f"{w}.frames_ms[{j}]: длительность должна быть числом > 0")
        if end_s is not None and sum(frames) < Fraction(end_s) * 1000:
            raise DataError(f"{w}: захват обрывается раньше конца окна ({float(sum(frames))} мс < {float(Fraction(end_s) * 1000)} мс)")
        used = window_frames(frames, start_s, end_s)
        if not used:
            raise DataError(f"{w}: в окне измерения нет кадров")
        p95 = p95_nearest_rank(used)
        if "summary" in run:
            summ = run["summary"]
            sp = _need(summ, "p95_ms", "num", f"{w}.summary")
            if sp != p95:
                raise DataError(f"{w}.summary.p95_ms={float(sp)} не совпадает с пересчётом {float(p95)}")
        p95s.append(p95)
    if len(set(shas)) != 1:
        raise DataError("повторы разных сборок: " + ", ".join(shas))
    lo, hi = min(p95s), max(p95s)
    spread = Fraction(hi - lo) / lo  # int / int дал бы float и ложный PASS на границе
    budget_ok = [p <= budget for p in p95s]
    repeat_ok = spread < max_spread
    return {"scenario": scenario, "seed": seed, "device": device, "resolution": (res["width"], res["height"]),
            "build_sha": shas[0], "window": (start_s, end_s), "p95": p95s, "spread": spread, "budget_ok": budget_ok,
            "repeatability_ok": repeat_ok, "passed": all(budget_ok) and repeat_ok}


def _frac(x):
    return str(x)


def report(r, budget, name=""):
    lines = [f"{name}build {r['build_sha']} scenario={r['scenario']} seed={r['seed']}"]
    for i, (p, ok) in enumerate(zip(r["p95"], r["budget_ok"]), 1):
        lines.append(f"  run {i}: p95={float(p):.4f} ms ({_frac(p)}) budget<={float(budget)}: {'ok' if ok else 'OVER'}")
    lines.append(f"  spread={_frac(r['spread'])} (~{float(r['spread']) * 100:.4f}%) repeatability: "
                 f"{'ok' if r['repeatability_ok'] else 'FAIL'}")
    lines.append("  verdict: " + ("PASS" if r["passed"] else "FAIL"))
    return "\n".join(lines)


def comparable(a, b):
    """Сборки сопоставимы, если условия замера совпадают (кроме SHA сборки)."""
    diffs = [k for k in ("scenario", "seed", "device", "resolution", "window") if a[k] != b[k]]
    if diffs:
        raise DataError("несопоставимые условия замера: " + ", ".join(diffs))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("perf")
    ap.add_argument("--baseline", help="perf.json базовой сборки для сравнения (условия обязаны совпасть)")
    ap.add_argument("--budget-ms", default="16.7")
    ap.add_argument("--max-spread", default="0.05")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_DATA if e.code else EXIT_PASS
    try:
        budget, max_spread = Fraction(args.budget_ms), Fraction(args.max_spread)
        r = analyze(load(args.perf), budget, max_spread)
        print(report(r, budget))
        if args.baseline:
            b = analyze(load(args.baseline), budget, max_spread)
            comparable(r, b)
            print(report(b, budget, "baseline: "))
            d = max(r["p95"]) - max(b["p95"])
            print(f"worst p95 delta vs baseline: {float(d):+.4f} ms ({_frac(d)})")
    except (DataError, ValueError, ZeroDivisionError) as e:
        print(f"DATA ERROR: {e}", file=sys.stderr)
        return EXIT_DATA
    return EXIT_PASS if r["passed"] else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
