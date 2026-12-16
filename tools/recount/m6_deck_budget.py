"""Standalone stdlib CLI checker for Steam Deck M6 frame and font budgets (1280x800)."""

import sys

sys.dont_write_bytecode = True

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
from pathlib import Path
from typing import Any

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNCONFIRMED = 2
EXIT_ERROR = 3

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_UNCONFIRMED = "UNCONFIRMED"

TARGET_WIDTH = 1280
TARGET_HEIGHT = 800
VALID_DECK_MODELS = frozenset({"LCD", "OLED"})
VALID_RUNTIMES = frozenset({"native-linux", "proton"})
VALID_LOCALES = frozenset({"en", "ru"})

FRAME_BUDGET_MS = Decimal("33.3")
MIN_FPS = Decimal("30")
MAX_P95_SPREAD = Decimal("0.05")
MIN_FONT_PX = Decimal("9.0")
VALVE_RECOMMENDED_FONT_PX = Decimal("12.0")


def _as_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(text: str) -> Any:
    raise ValueError(f"non-finite JSON constant {text!r}")


def load_json_exact(path: Path) -> Any:
    """Load JSON using Decimal for all numeric values to avoid float rounding."""
    with path.open(encoding="utf-8-sig") as handle:
        return json.load(
            handle,
            object_pairs_hook=_as_object,
            parse_float=Decimal,
            parse_int=Decimal,
            parse_constant=_reject_constant,
        )


def _to_decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field}: expected number, got bool")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, str)):
        try:
            result = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"{field}: invalid decimal {value!r}") from exc
    else:
        raise ValueError(f"{field}: expected number, got {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"{field}: non-finite number {value!r}")
    return result


def _to_positive_decimal(value: Any, field: str) -> Decimal:
    result = _to_decimal(value, field)
    if result <= Decimal("0"):
        raise ValueError(f"{field}: must be > 0, got {result}")
    return result


def _to_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: must be a non-empty string")
    return value.strip()


def _to_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field}: must be a boolean")
    return value


def _parse_resolution(value: Any, field: str) -> tuple[int, int]:
    if isinstance(value, str):
        normalized = value.strip().lower().replace("×", "x")
        parts = normalized.split("x")
        if len(parts) != 2:
            raise ValueError(f"{field}: invalid resolution {value!r}")
        try:
            width = int(parts[0].strip())
            height = int(parts[1].strip())
        except ValueError as exc:
            raise ValueError(f"{field}: invalid resolution {value!r}") from exc
    elif isinstance(value, dict):
        if "width" not in value or "height" not in value:
            raise ValueError(f"{field}: resolution object requires width and height")
        w_dec = _to_positive_decimal(value["width"], f"{field}.width")
        h_dec = _to_positive_decimal(value["height"], f"{field}.height")
        if w_dec != int(w_dec) or h_dec != int(h_dec):
            raise ValueError(f"{field}: resolution dimensions must be integers")
        width, height = int(w_dec), int(h_dec)
    else:
        raise ValueError(f"{field}: invalid resolution type {type(value).__name__}")

    if width <= 0 or height <= 0:
        raise ValueError(f"{field}: resolution dimensions must be > 0")
    return width, height


def nearest_rank_percentile(ordered: list[Decimal], percent: Fraction) -> Decimal:
    """Compute exact nearest-rank percentile using ceil(p * N) (1-indexed)."""
    if not ordered:
        raise ValueError("cannot compute percentile of empty trace")
    n = len(ordered)
    rank = (percent.numerator * n + percent.denominator - 1) // percent.denominator
    return ordered[rank - 1]


@dataclass(frozen=True)
class RepeatMetrics:
    repeat_index: int
    frame_count: int
    total_ms: Decimal
    avg_ms: Decimal
    avg_fps: Decimal
    p50_ms: Decimal
    p95_ms: Decimal
    p99_ms: Decimal
    one_percent_low_ms: Decimal
    one_percent_low_fps: Decimal
    over_budget_count: int
    over_budget_ratio: Decimal
    max_ms: Decimal
    passed: bool
    failures: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "repeatIndex": self.repeat_index,
            "frameCount": self.frame_count,
            "totalMs": str(self.total_ms),
            "avgMs": str(self.avg_ms),
            "avgFps": str(self.avg_fps),
            "p50Ms": str(self.p50_ms),
            "p95Ms": str(self.p95_ms),
            "p99Ms": str(self.p99_ms),
            "onePercentLowMs": str(self.one_percent_low_ms),
            "onePercentLowFps": str(self.one_percent_low_fps),
            "overBudgetCount": self.over_budget_count,
            "overBudgetPct": str(self.over_budget_ratio * Decimal("100")),
            "maxMs": str(self.max_ms),
            "passed": self.passed,
            "failures": list(self.failures),
        }


def compute_repeat_metrics(frame_times: list[Decimal], repeat_index: int) -> RepeatMetrics:
    """Compute exact frame-time metrics for a single post-warmup trace."""
    if not frame_times:
        raise ValueError(f"repeat {repeat_index}: frameTimesMs must not be empty")

    n = len(frame_times)
    ordered = sorted(frame_times)
    total_ms = sum(frame_times, Decimal("0"))
    avg_ms = total_ms / Decimal(n)
    avg_fps = (Decimal(n) * Decimal("1000")) / total_ms

    p50_ms = nearest_rank_percentile(ordered, Fraction(50, 100))
    p95_ms = nearest_rank_percentile(ordered, Fraction(95, 100))
    p99_ms = nearest_rank_percentile(ordered, Fraction(99, 100))

    tail_count = (n + 99) // 100
    slowest_tail = ordered[-tail_count:]
    tail_total_ms = sum(slowest_tail, Decimal("0"))
    one_percent_low_ms = tail_total_ms / Decimal(tail_count)
    one_percent_low_fps = (Decimal(tail_count) * Decimal("1000")) / tail_total_ms

    over_budget_count = sum(1 for ft in frame_times if ft > FRAME_BUDGET_MS)
    over_budget_ratio = Decimal(over_budget_count) / Decimal(n)
    max_ms = ordered[-1]

    failures: list[str] = []
    if avg_fps < MIN_FPS:
        failures.append(f"avg_fps {avg_fps:.4f} < {MIN_FPS}")
    if p95_ms > FRAME_BUDGET_MS:
        failures.append(f"p95_ms {p95_ms} > {FRAME_BUDGET_MS}")
    if one_percent_low_fps < MIN_FPS:
        failures.append(f"1%_low_fps {one_percent_low_fps:.4f} < {MIN_FPS}")
    if over_budget_count > 0:
        failures.append(f"frames_over_{FRAME_BUDGET_MS}ms={over_budget_count}/{n}")

    return RepeatMetrics(
        repeat_index=repeat_index,
        frame_count=n,
        total_ms=total_ms,
        avg_ms=avg_ms,
        avg_fps=avg_fps,
        p50_ms=p50_ms,
        p95_ms=p95_ms,
        p99_ms=p99_ms,
        one_percent_low_ms=one_percent_low_ms,
        one_percent_low_fps=one_percent_low_fps,
        over_budget_count=over_budget_count,
        over_budget_ratio=over_budget_ratio,
        max_ms=max_ms,
        passed=not failures,
        failures=tuple(failures),
    )


def evaluate_frames(data: Any) -> dict[str, Any]:
    """Validate run card and evaluate frame traces against M6 Steam Deck criteria."""
    if not isinstance(data, dict):
        raise ValueError("root JSON value must be an object")

    card = data.get("card")
    if not isinstance(card, dict):
        raise ValueError("card object is required")

    code_sha = _to_nonempty_str(card.get("codeSha"), "card.codeSha")
    deck_model = _to_nonempty_str(card.get("deckModel"), "card.deckModel")
    if deck_model not in VALID_DECK_MODELS:
        raise ValueError(f"card.deckModel: expected one of {sorted(VALID_DECK_MODELS)}, got {deck_model!r}")

    runtime = _to_nonempty_str(card.get("runtime"), "card.runtime")
    if runtime not in VALID_RUNTIMES:
        raise ValueError(f"card.runtime: expected one of {sorted(VALID_RUNTIMES)}, got {runtime!r}")

    if "resolution" not in card:
        raise ValueError("card.resolution is required")
    resolution = _parse_resolution(card["resolution"], "card.resolution")

    if "frameLimitActive" not in card:
        raise ValueError("card.frameLimitActive is required")
    frame_limit_active = _to_bool(card["frameLimitActive"], "card.frameLimitActive")

    repeats_raw = data.get("repeats")
    if not isinstance(repeats_raw, list) or not repeats_raw:
        raise ValueError("repeats must be a non-empty list")

    unconfirmed_reasons: list[str] = []
    if frame_limit_active:
        unconfirmed_reasons.append("frameLimitActive=true on card")
    if resolution != (TARGET_WIDTH, TARGET_HEIGHT):
        unconfirmed_reasons.append(f"card resolution {resolution[0]}x{resolution[1]} != {TARGET_WIDTH}x{TARGET_HEIGHT}")

    repeat_metrics: list[RepeatMetrics] = []
    seen_runtimes = {runtime}
    seen_models = {deck_model}

    for idx, rep in enumerate(repeats_raw, start=1):
        if not isinstance(rep, dict):
            raise ValueError(f"repeats[{idx - 1}]: must be an object")
        rep_index_raw = rep.get("repeatIndex", idx)
        rep_index_dec = _to_positive_decimal(rep_index_raw, f"repeats[{idx - 1}].repeatIndex")
        if rep_index_dec != int(rep_index_dec):
            raise ValueError(f"repeats[{idx - 1}].repeatIndex must be an integer")
        rep_index = int(rep_index_dec)

        if "runtime" in rep:
            rep_runtime = _to_nonempty_str(rep["runtime"], f"repeats[{idx - 1}].runtime")
            if rep_runtime not in VALID_RUNTIMES:
                raise ValueError(
                    f"repeats[{idx - 1}].runtime: expected one of {sorted(VALID_RUNTIMES)}, got {rep_runtime!r}"
                )
            seen_runtimes.add(rep_runtime)

        if "deckModel" in rep:
            rep_model = _to_nonempty_str(rep["deckModel"], f"repeats[{idx - 1}].deckModel")
            if rep_model not in VALID_DECK_MODELS:
                raise ValueError(
                    f"repeats[{idx - 1}].deckModel: expected one of {sorted(VALID_DECK_MODELS)}, got {rep_model!r}"
                )
            seen_models.add(rep_model)

        if "resolution" in rep:
            rep_res = _parse_resolution(rep["resolution"], f"repeats[{idx - 1}].resolution")
            if rep_res != (TARGET_WIDTH, TARGET_HEIGHT):
                unconfirmed_reasons.append(
                    f"repeat {rep_index} resolution {rep_res[0]}x{rep_res[1]} != {TARGET_WIDTH}x{TARGET_HEIGHT}"
                )

        if "frameLimitActive" in rep:
            if _to_bool(rep["frameLimitActive"], f"repeats[{idx - 1}].frameLimitActive"):
                unconfirmed_reasons.append(f"frameLimitActive=true on repeat {rep_index}")

        raw_times = rep.get("frameTimesMs")
        if not isinstance(raw_times, list) or not raw_times:
            raise ValueError(f"repeats[{idx - 1}].frameTimesMs must be a non-empty list")
        frame_times = [
            _to_positive_decimal(item, f"repeats[{idx - 1}].frameTimesMs[{j}]")
            for j, item in enumerate(raw_times)
        ]
        repeat_metrics.append(compute_repeat_metrics(frame_times, rep_index))

    if len(seen_runtimes) > 1:
        unconfirmed_reasons.append(f"mixed runtimes across repeats: {sorted(seen_runtimes)}")
    if len(seen_models) > 1:
        unconfirmed_reasons.append(f"mixed deck models across repeats: {sorted(seen_models)}")

    p95_values = [r.p95_ms for r in repeat_metrics]
    p95_spread: Decimal | None = None
    spread_passed: bool | None = None
    if len(p95_values) < 3:
        unconfirmed_reasons.append(f"at least 3 repeats required, got {len(p95_values)}")
    else:
        p95_min = min(p95_values)
        p95_max = max(p95_values)
        p95_spread = (p95_max - p95_min) / p95_min
        spread_passed = p95_spread < MAX_P95_SPREAD

    budget_failures = [
        f"repeat {r.repeat_index}: {', '.join(r.failures)}"
        for r in repeat_metrics
        if not r.passed
    ]
    if not spread_passed and p95_spread is not None:
        budget_failures.append(f"p95 spread {p95_spread:.6f} >= {MAX_P95_SPREAD}")

    if unconfirmed_reasons:
        status = STATUS_UNCONFIRMED
        exit_code = EXIT_UNCONFIRMED
    elif budget_failures:
        status = STATUS_FAIL
        exit_code = EXIT_FAIL
    else:
        status = STATUS_PASS
        exit_code = EXIT_PASS

    return {
        "command": "frames",
        "status": status,
        "exitCode": exit_code,
        "card": {
            "codeSha": code_sha,
            "deckModel": deck_model,
            "runtime": runtime,
            "resolution": f"{resolution[0]}x{resolution[1]}",
            "frameLimitActive": frame_limit_active,
        },
        "unconfirmedReasons": unconfirmed_reasons,
        "p95Spread": str(p95_spread) if p95_spread is not None else None,
        "spreadPassed": spread_passed,
        "budgetFailures": budget_failures,
        "repeats": [r.to_dict() for r in repeat_metrics],
    }


def evaluate_fonts(data: Any) -> dict[str, Any]:
    """Evaluate exact font size formula S = base_px * ui_scale * element_scale * output_scale."""
    if not isinstance(data, dict):
        raise ValueError("root JSON value must be an object")

    if "resolution" not in data:
        raise ValueError("resolution is required")
    resolution = _parse_resolution(data["resolution"], "resolution")

    elements_raw = data.get("elements")
    if not isinstance(elements_raw, list) or not elements_raw:
        raise ValueError("elements must be a non-empty list")

    unconfirmed_reasons: list[str] = []
    if resolution != (TARGET_WIDTH, TARGET_HEIGHT):
        unconfirmed_reasons.append(f"resolution {resolution[0]}x{resolution[1]} != {TARGET_WIDTH}x{TARGET_HEIGHT}")

    results: list[dict[str, Any]] = []
    failures: list[str] = []
    warnings: list[str] = []

    for idx, elem in enumerate(elements_raw):
        if not isinstance(elem, dict):
            raise ValueError(f"elements[{idx}]: must be an object")
        elem_id = _to_nonempty_str(elem.get("id", f"element-{idx + 1}"), f"elements[{idx}].id")
        locale = _to_nonempty_str(elem.get("locale"), f"elements[{idx}].locale").lower()
        if locale not in VALID_LOCALES:
            raise ValueError(f"elements[{idx}].locale: expected one of {sorted(VALID_LOCALES)}, got {locale!r}")

        screen = elem.get("screen")
        if screen is not None:
            screen = _to_nonempty_str(screen, f"elements[{idx}].screen")

        base_px = _to_positive_decimal(elem.get("base_px"), f"elements[{idx}].base_px")
        ui_scale = _to_positive_decimal(elem.get("ui_scale"), f"elements[{idx}].ui_scale")
        element_scale = _to_positive_decimal(elem.get("element_scale"), f"elements[{idx}].element_scale")
        output_scale = _to_positive_decimal(elem.get("output_scale", Decimal("1")), f"elements[{idx}].output_scale")

        size_px = base_px * ui_scale * element_scale * output_scale
        passed = size_px >= MIN_FONT_PX
        below_valve_rec = size_px < VALVE_RECOMMENDED_FONT_PX

        warning_msg: str | None = None
        if below_valve_rec:
            warning_msg = f"ниже рекомендации Valve (< {VALVE_RECOMMENDED_FONT_PX} px)"
            warnings.append(f"{elem_id} ({locale}): {size_px} px — {warning_msg}")

        if not passed:
            failures.append(f"{elem_id} ({locale}): {size_px} px < {MIN_FONT_PX} px")

        results.append({
            "id": elem_id,
            "screen": screen,
            "locale": locale,
            "basePx": str(base_px),
            "uiScale": str(ui_scale),
            "elementScale": str(element_scale),
            "outputScale": str(output_scale),
            "sizePx": str(size_px),
            "passed": passed,
            "belowValveRecommendation": below_valve_rec,
            "warning": warning_msg,
        })

    if unconfirmed_reasons:
        status = STATUS_UNCONFIRMED
        exit_code = EXIT_UNCONFIRMED
    elif failures:
        status = STATUS_FAIL
        exit_code = EXIT_FAIL
    else:
        status = STATUS_PASS
        exit_code = EXIT_PASS

    return {
        "command": "fonts",
        "status": status,
        "exitCode": exit_code,
        "resolution": f"{resolution[0]}x{resolution[1]}",
        "unconfirmedReasons": unconfirmed_reasons,
        "failures": failures,
        "warnings": warnings,
        "elements": results,
    }


def format_frames_report(report: dict[str, Any]) -> str:
    card = report["card"]
    lines = [
        f"STATUS: {report['status']} (code={report['exitCode']})",
        f"Card: sha={card['codeSha']} model={card['deckModel']} runtime={card['runtime']} "
        f"res={card['resolution']} frameLimitActive={card['frameLimitActive']}",
    ]
    for reason in report["unconfirmedReasons"]:
        lines.append(f"  UNCONFIRMED: {reason}")
    for rep in report["repeats"]:
        lines.append(
            f"  Repeat {rep['repeatIndex']}: n={rep['frameCount']} avg_fps={Decimal(rep['avgFps']):.2f} "
            f"p50={rep['p50Ms']}ms p95={rep['p95Ms']}ms p99={rep['p99Ms']}ms "
            f"1%_low={Decimal(rep['onePercentLowFps']):.2f}fps "
            f"over_33.3ms={rep['overBudgetCount']}/{rep['frameCount']} ({Decimal(rep['overBudgetPct']):.2f}%) "
            f"[{'PASS' if rep['passed'] else 'FAIL'}]"
        )
        for fail in rep["failures"]:
            lines.append(f"    - {fail}")
    if report["p95Spread"] is not None:
        spread_pct = Decimal(report["p95Spread"]) * Decimal("100")
        lines.append(
            f"  p95 spread: {spread_pct:.4f}% (< 5%: {'PASS' if report['spreadPassed'] else 'FAIL'})"
        )
    return "\n".join(lines)


def format_fonts_report(report: dict[str, Any]) -> str:
    lines = [
        f"STATUS: {report['status']} (code={report['exitCode']})",
        f"Resolution: {report['resolution']}",
    ]
    for reason in report["unconfirmedReasons"]:
        lines.append(f"  UNCONFIRMED: {reason}")
    for elem in report["elements"]:
        status_label = "PASS" if elem["passed"] else "FAIL"
        warn_suffix = f" [WARNING: {elem['warning']}]" if elem["warning"] else ""
        screen_part = f" screen={elem['screen']}" if elem["screen"] else ""
        lines.append(
            f"  {elem['id']} ({elem['locale']}{screen_part}): S={elem['sizePx']} px "
            f"[{status_label}]{warn_suffix}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name in ("frames", "fonts"):
        sub = subparsers.add_parser(name)
        sub.add_argument("input", type=Path, help="Path to JSON input file")
        sub.add_argument("--json", action="store_true", help="Print machine-readable JSON output")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = load_json_exact(args.input)
        if args.command == "frames":
            report = evaluate_frames(payload)
            formatted = json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_frames_report(report)
        else:
            report = evaluate_fonts(payload)
            formatted = json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_fonts_report(report)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR

    print(formatted)
    return int(report["exitCode"])


if __name__ == "__main__":
    sys.exit(main())
