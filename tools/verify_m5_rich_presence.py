#!/usr/bin/env python3
"""Двусторонний валидатор M5 Rich Presence (testing/m5-rich-presence-event-replay.md).

Проверяет два независимых звена из раздела 2 протокола:

1. Каталог статусов (сторона публикации):
   - уникальность achievementId — FAIL_DUPLICATE_ID (S3/N1);
   - наличие непустых переводов en и ru для каждого ключа —
     FAIL_MISSING_LOCALE с указанием недостающего языка (S2/N2),
     отдельная строка на каждый недостающий язык.
2. Трасса игры T0 -> T1 -> T2 (сторона игры, машинный отчёт):
   - после T1 состояние равно B (eventKey);
   - при повторной доставке того же eventId (T2) состояние остаётся B,
     число применений не растёт и lastAppliedEventId не меняется (S1/S4).

Смешанный исход (игра B, каталог с ошибкой) — FAIL с указанием звена:
зелёные шаги игры не делают прогон зелёным (раздел 8.3).

Exit codes:
    0: все проверки прошли (PASS).
    1: провал проверки каталога или трассы (FAIL_*).
    2: ошибка CLI или I/O при чтении путей.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import json
from pathlib import Path
from typing import Any

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE_OR_IO = 2

DEFAULT_LANGUAGES = ("en", "ru")
VERDICT_PASS = "PASS"
VERDICT_FAIL_DUPLICATE_ID = "FAIL_DUPLICATE_ID"
VERDICT_FAIL_MISSING_LOCALE = "FAIL_MISSING_LOCALE"
VERDICT_FAIL_REPLAY = "FAIL_REPLAY"
VERDICT_FAIL = "FAIL"

CATALOG_FAILURE_CODES = frozenset({VERDICT_FAIL_DUPLICATE_ID, VERDICT_FAIL_MISSING_LOCALE})


def as_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Разобрать JSON-объект, отвергая дублирующиеся ключи."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"дублирующийся JSON-ключ {key!r}")
        result[key] = value
    return result


def reject_nonfinite_constant(text: str) -> Any:
    """Отвергнуть нестандартные константы JSON (NaN, Infinity)."""
    raise ValueError(f"не-числовая константа JSON {text!r}")


def loads_strict(text: str) -> Any:
    """Строгий разбор JSON без дублирующихся ключей и NaN/Infinity."""
    return json.loads(text, object_pairs_hook=as_object, parse_constant=reject_nonfinite_constant)


def load_json_file(path: Path) -> Any:
    """Прочитать UTF-8 JSON-файл со строгим разбором."""
    return loads_strict(path.read_text(encoding="utf-8"))


def is_strict_int(value: Any) -> bool:
    """True только для int, не bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def validate_catalog(
    raw_catalog: Any,
    required_languages: tuple[str, ...] = DEFAULT_LANGUAGES,
) -> dict[str, Any]:
    """Проверить каталог статусов: уникальность ID и полнота en/ru."""
    errors: list[str] = []
    duplicate_ids: list[str] = []
    missing_locale: list[dict[str, str]] = []
    entry_count = 0

    if isinstance(raw_catalog, dict):
        entries = raw_catalog.get("entries")
        if not isinstance(entries, list):
            return {
                "entryCount": 0,
                "duplicateIds": [],
                "missingLocale": [],
                "checkedLanguages": list(required_languages),
                "errors": ["/catalog/entries: ожидается список записей"],
            }
    elif isinstance(raw_catalog, list):
        entries = raw_catalog
    else:
        return {
            "entryCount": 0,
            "duplicateIds": [],
            "missingLocale": [],
            "checkedLanguages": list(required_languages),
            "errors": ["/catalog: ожидается JSON-объект с 'entries' или JSON-массив"],
        }

    seen_ids: dict[str, str] = {}
    for index, entry in enumerate(entries):
        where = f"/catalog/entries/{index}"
        if not isinstance(entry, dict):
            errors.append(f"{where}: ожидается JSON-объект")
            continue
        entry_count += 1

        achievement_id = entry.get("achievementId")
        key = entry.get("key")
        if not _is_non_empty_str(achievement_id):
            errors.append(f"{where}/achievementId: ожидается непустая строка")
            continue
        if not _is_non_empty_str(key):
            errors.append(f"{where}/key: ожидается непустая строка")
            continue
        assert isinstance(achievement_id, str) and isinstance(key, str)

        if achievement_id in seen_ids:
            if achievement_id not in duplicate_ids:
                duplicate_ids.append(achievement_id)
            errors.append(
                f"{where}: дубликат achievementId {achievement_id!r} "
                f"(ключи {seen_ids[achievement_id]!r} и {key!r})"
            )
        else:
            seen_ids[achievement_id] = key

        for language in required_languages:
            if not _is_non_empty_str(entry.get(language)):
                missing_locale.append(
                    {
                        "achievementId": achievement_id,
                        "key": key,
                        "language": language,
                    }
                )
                errors.append(
                    f"{where}: отсутствует непустой перевод {language!r} для ключа {key!r}"
                )

    return {
        "entryCount": entry_count,
        "duplicateIds": sorted(duplicate_ids),
        "missingLocale": missing_locale,
        "checkedLanguages": list(required_languages),
        "errors": errors,
    }


def validate_replay(raw_report: Any) -> dict[str, Any]:
    """Проверить трассу игры T0 -> T1 -> T2 по машинному отчёту."""
    errors: list[str] = []
    if not isinstance(raw_report, dict):
        return {"checked": False, "errors": ["/report: ожидается JSON-объект"]}

    schema_version = raw_report.get("resultSchemaVersion")
    if schema_version is not None and schema_version != 1:
        errors.append(f"/report/resultSchemaVersion: поддерживается только 1, получено {schema_version!r}")

    replay = raw_report.get("replay")
    if not isinstance(replay, dict):
        return {"checked": False, "errors": ["/report/replay: ожидается JSON-объект"]}

    initial_key = replay.get("initialKey")
    event_key = replay.get("eventKey")
    event_id = replay.get("eventId")
    observed_after_first = replay.get("observedAfterFirst")
    observed_after_repeat = replay.get("observedAfterRepeat")
    side_effects = replay.get("sideEffectsAfterRepeat")
    last_applied = replay.get("lastAppliedEventId")

    for name, value in (
        ("initialKey", initial_key),
        ("eventKey", event_key),
        ("eventId", event_id),
    ):
        if not _is_non_empty_str(value):
            errors.append(f"/report/replay/{name}: ожидается непустая строка")
    if not (_is_non_empty_str(initial_key) and _is_non_empty_str(event_key)
            and _is_non_empty_str(event_id)):
        return {"checked": False, "errors": errors}
    assert isinstance(initial_key, str) and isinstance(event_key, str) and isinstance(event_id, str)

    if initial_key == event_key:
        errors.append(
            "/report/replay/initialKey: начальное состояние A не должно совпадать с B (eventKey)"
        )

    # observedAfterFirst == null допустимо (S4: повтор пришёл раньше первого
    # прочтения состояния); но если измерено — обязано равняться B.
    if observed_after_first is not None:
        if not _is_non_empty_str(observed_after_first):
            errors.append(
                "/report/replay/observedAfterFirst: ожидается непустая строка или null"
            )
        elif observed_after_first != event_key:
            errors.append(
                f"/report/replay/observedAfterFirst: ожидалось {event_key!r} (B), "
                f"наблюдалось {observed_after_first!r}"
            )

    if not _is_non_empty_str(observed_after_repeat):
        errors.append(
            "/report/replay/observedAfterRepeat: состояние после T2 не измерялось (null)"
        )
    elif observed_after_repeat != event_key:
        errors.append(
            f"/report/replay/observedAfterRepeat: при повторной доставке ожидалось {event_key!r} (B), "
            f"наблюдалось {observed_after_repeat!r}"
        )

    if not is_strict_int(side_effects):
        errors.append(
            "/report/replay/sideEffectsAfterRepeat: число применений после T2 не считалось "
            "(ожидалось целое число)"
        )
    elif side_effects != 1:
        errors.append(
            f"/report/replay/sideEffectsAfterRepeat: ожидался ровно один побочный эффект, "
            f"получено {side_effects}"
        )

    if last_applied is not None:
        if not _is_non_empty_str(last_applied):
            errors.append("/report/replay/lastAppliedEventId: ожидается непустая строка или null")
        elif last_applied != event_id:
            errors.append(
                f"/report/replay/lastAppliedEventId: при повторе ожидалось {event_id!r}, "
                f"получено {last_applied!r}"
            )

    return {"checked": True, "errors": errors}


def verify(
    raw_catalog: Any,
    raw_report: Any | None,
    required_languages: tuple[str, ...] = DEFAULT_LANGUAGES,
) -> dict[str, Any]:
    """Свести проверки обоих звеньев в один вердикт."""
    catalog = validate_catalog(raw_catalog, required_languages)
    catalog_failures = {
        VERDICT_FAIL_DUPLICATE_ID: bool(catalog["duplicateIds"]),
        VERDICT_FAIL_MISSING_LOCALE: bool(catalog["missingLocale"]),
    }
    if catalog["errors"] and not any(catalog_failures.values()):
        catalog_failures[VERDICT_FAIL] = True

    replay = {"checked": False, "errors": []}
    replay_failed = False
    if raw_report is not None:
        replay = validate_replay(raw_report)
        replay_failed = bool(replay["errors"])

    active_codes = [code for code, hit in catalog_failures.items() if hit]
    if replay_failed:
        active_codes.append(VERDICT_FAIL_REPLAY)

    if not active_codes:
        verdict = VERDICT_PASS
    elif len(active_codes) == 1:
        verdict = active_codes[0]
    else:
        verdict = VERDICT_FAIL

    return {
        "verdict": verdict,
        "catalog": catalog,
        "replay": replay,
        "failures": sorted(set(active_codes)),
    }


def format_report_json(report: dict[str, Any]) -> str:
    """Детерминированный UTF-8 JSON-отчёт."""
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)


def _format_text_summary(report: dict[str, Any]) -> str:
    lines = [f"{report['verdict']}: catalog_entries={report['catalog']['entryCount']} "
             f"duplicate_ids={len(report['catalog']['duplicateIds'])} "
             f"missing_locale={len(report['catalog']['missingLocale'])} "
             f"replay_checked={report['replay']['checked']}"]
    for err in report["catalog"]["errors"]:
        lines.append(f"  - каталог: {err}")
    for err in report["replay"]["errors"]:
        lines.append(f"  - трасса: {err}")
    return "\n".join(lines)


def _fail_report(errors: list[str]) -> dict[str, Any]:
    return {
        "verdict": VERDICT_FAIL,
        "catalog": {
            "entryCount": 0,
            "duplicateIds": [],
            "missingLocale": [],
            "checkedLanguages": list(DEFAULT_LANGUAGES),
            "errors": list(errors),
        },
        "replay": {"checked": False, "errors": []},
        "failures": [VERDICT_FAIL],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Двусторонний валидатор M5 Rich Presence: каталог статусов (уникальность "
                    "achievementId, полнота en/ru) и трасса повтора события в отчёте игры."
    )
    parser.add_argument("--catalog", type=Path, required=True,
                        help="Путь к JSON-каталогу статусов.")
    parser.add_argument("--report", type=Path, default=None,
                        help="Путь к машинному отчёту игры с блоком replay (необязательно).")
    parser.add_argument("--json", action="store_true",
                        help="Печатать детерминированный JSON-отчёт в stdout.")
    parser.add_argument("--output", type=Path, default=None,
                        help="Записать JSON-отчёт в файл.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        raw_catalog = load_json_file(args.catalog)
    except OSError as exc:
        print(f"ERROR: не удалось прочитать каталог {args.catalog}: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_IO
    except (UnicodeDecodeError, ValueError) as exc:
        report = _fail_report([f"/catalog: некорректный JSON: {exc}"])
        return _emit_and_exit(report, args)

    raw_report: Any | None = None
    if args.report is not None:
        try:
            raw_report = load_json_file(args.report)
        except OSError as exc:
            print(f"ERROR: не удалось прочитать отчёт {args.report}: {exc}", file=sys.stderr)
            return EXIT_USAGE_OR_IO
        except (UnicodeDecodeError, ValueError) as exc:
            report = _fail_report([f"/report: некорректный JSON: {exc}"])
            return _emit_and_exit(report, args)

    report = verify(raw_catalog, raw_report)
    return _emit_and_exit(report, args)


def _emit_and_exit(report: dict[str, Any], args: argparse.Namespace) -> int:
    json_text = format_report_json(report)
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json_text + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: не удалось записать {args.output}: {exc}", file=sys.stderr)
            return EXIT_USAGE_OR_IO

    if args.json:
        print(json_text)
    else:
        print(_format_text_summary(report))

    return EXIT_PASS if report["verdict"] == VERDICT_PASS else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
