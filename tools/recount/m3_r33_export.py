#!/usr/bin/env python3
"""Р33: сверка окна управления из очищенного экспорта с протоколом ведущего (M3-8-R33-RECOUNT.1).

Скрипт ничего не пересчитывает и не выносит вердикт плейтеста. Он берёт события
``control_granted`` и ``run_started`` одного слота одной сессии из проверенного
JSONL-экспорта (``tools/telemetry``) и сравнивает их с размеченным протоколом
``m3_r33.py``:

- первое ``control_granted`` при ``runNumber=1`` — начало окна (``started_at``);
- ``run_started`` при ``runNumber=3`` — ``run3_started``;
- первое ``control_granted`` при ``runNumber=3`` — ``run3_control_at`` и ``run3_control_granted``.

Длительность считается по UTC с полной точностью экспорта (миллисекунды) на целых
числах. Протокол хранит целые секунды, поэтому для совпадения длительность
экспорта усекается до секунды, а превышение 5400.000 с проверяется отдельно и по
точному значению: 5400.001 с — это выход за окно, даже если в протоколе записано
5400. Целые секунды ``m3_r33.py`` и протокол ведущего не меняются, протокол только
читается.

Статусы: ``match`` (совпадение), ``mismatch`` (расхождение с разметкой или
противоречие), ``no_evidence`` (в экспорте нет свидетельства). Коды возврата:
0 — всё совпало, 1 — ошибка входа, 2 — есть расхождение, 3 — нет свидетельства.

Только стандартная библиотека Python 3.12+.
"""

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import m3_r33  # noqa: E402
from tools.telemetry import validate_session_log as validator  # noqa: E402

WINDOW_MS = m3_r33.WINDOW_SECONDS * 1000
SCHEMA_VERSION = 1
EXIT_MATCH, EXIT_INPUT, EXIT_MISMATCH, EXIT_NO_EVIDENCE = 0, 1, 2, 3

_UTC = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{3})Z$")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class ExportError(ValueError):
    """Экспорт, протокол или аргументы непригодны для сверки."""


def parse_utc_ms(text: str) -> int:
    """``tUtc`` экспорта → целые миллисекунды от эпохи без плавающей точки."""
    match = _UTC.match(text) if isinstance(text, str) else None
    if match is None:
        raise ExportError(f"tUtc: expected UTC time with milliseconds, got {text!r}")
    year, month, day, hour, minute, second, milli = (int(part) for part in match.groups())
    try:
        stamp = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    except ValueError as error:
        raise ExportError(f"tUtc: {error}") from error
    delta = stamp - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000 + milli


def format_seconds(milliseconds: int) -> str:
    """Миллисекунды → строка секунд с тремя знаками, например ``5400.001``."""
    sign = "-" if milliseconds < 0 else ""
    whole, milli = divmod(abs(milliseconds), 1000)
    return f"{sign}{whole}.{milli:03}"


def load_export(path: Path) -> list:
    """Прочитать экспорт и убедиться, что он проходит валидатор ``tools/telemetry``."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ExportError(f"export: cannot read {path.name}: {error.__class__.__name__}") from error
    schema = validator.load_schema(validator.DEFAULT_SCHEMA)
    events, errors = validator.validate_lines(validator.split_records(text), schema)
    if errors:
        head = ", ".join(f"line {e['line']} {e['pointer']} {e['code']}" for e in errors[:5])
        raise ExportError(f"export: {len(errors)} validation error(s): {head}")
    return events


def collect_evidence(events: list, session: str, tester_slot: str) -> dict:
    """События ровно одной пары (testSessionId, testerSlot).

    Чужой слот, другой сеанс и сетевые события в расчёт не идут. Повторные
    ``control_granted`` (например, выдача сиблинга) начало забега не заменяют:
    берётся самое раннее событие каждого вида, остальные только считаются.
    """
    picked = {"control_g1": [], "start_g3": [], "control_g3": []}
    foreign = 0
    for event in events:
        kind = event.get("event")
        if kind not in ("control_granted", "run_started"):
            continue
        if event.get("testSessionId") != session or event.get("testerSlot") != tester_slot:
            foreign += 1
            continue
        run = event.get("runNumber")
        stamp = parse_utc_ms(event["tUtc"])
        if kind == "control_granted" and run == 1:
            picked["control_g1"].append(stamp)
        elif kind == "run_started" and run == 3:
            picked["start_g3"].append(stamp)
        elif kind == "control_granted" and run == 3:
            picked["control_g3"].append(stamp)
    return {
        "control_g1_ms": min(picked["control_g1"], default=None),
        "start_g3_ms": min(picked["start_g3"], default=None),
        "control_g3_ms": min(picked["control_g3"], default=None),
        "repeats": {key: max(len(value) - 1, 0) for key, value in picked.items()},
        "foreign_events": foreign,
    }


def _check(name: str, status: str, code: str | None = None, **detail) -> dict:
    return {"check": name, "status": status, "code": code, **detail}


def reconcile(evidence: dict, record: dict, roster: list, slot: str) -> list:
    """Сверить свидетельства экспорта с нормализованной записью слота протокола."""
    checks = []

    # Привязка слота: замена слота и участник вне знаменателя не сверяются молча.
    if slot not in roster:
        checks.append(_check("slot", "mismatch", "slot.not_in_roster"))
    elif record["role"] != "external" or not record["in_round"] or record["assigned_slot"] != slot:
        checks.append(_check("slot", "mismatch", "slot.replaced",
                             assigned_slot=record["assigned_slot"], role=record["role"],
                             in_round=record["in_round"]))
    else:
        checks.append(_check("slot", "match"))

    g1, g3_start, g3_control = (evidence["control_g1_ms"], evidence["start_g3_ms"],
                                evidence["control_g3_ms"])
    if g1 is None:
        proto = "protocol_has_start" if record["started_at"] is not None else "protocol_has_no_start"
        checks.append(_check("g1_control", "no_evidence", "g1_control.missing_in_export", protocol=proto))
    elif record["started_at"] is None:
        checks.append(_check("g1_control", "mismatch", "g1_control.not_marked_in_protocol"))
    else:
        checks.append(_check("g1_control", "match"))

    claims_start = record["run3_started"]
    if g3_start is not None:
        status, code = ("match", None) if claims_start else ("mismatch", "g3_start.not_marked_in_protocol")
    elif claims_start:
        status, code = "no_evidence", "g3_start.missing_in_export"
    else:
        status, code = "match", None
    checks.append(_check("g3_start", status, code))

    claims_control = record["run3_control_granted"]
    if claims_control and not claims_start:
        checks.append(_check("g3_control", "mismatch", "protocol.control_without_start"))
    elif g3_control is not None:
        status, code = ("match", None) if claims_control else ("mismatch", "g3_control.not_marked_in_protocol")
        checks.append(_check("g3_control", status, code))
    elif claims_control:
        # Старт третьего забега виден, а управления нет: пропуск, а не отсутствие журнала.
        skipped = g3_start is not None
        checks.append(_check("g3_control", "mismatch" if skipped else "no_evidence",
                             "g3_control.skipped_in_export" if skipped else "g3_control.missing_in_export"))
    else:
        checks.append(_check("g3_control", "match"))

    if g3_start is not None and g3_control is not None and g3_control < g3_start:
        checks.append(_check("g3_order", "mismatch", "g3_control.before_start"))
    if g1 is not None and g3_start is not None and g3_start < g1:
        checks.append(_check("g3_order", "mismatch", "g3_start.before_g1_control"))

    checks.append(_duration_check(g1, g3_control, record))
    return checks


def _duration_check(g1, g3_control, record: dict) -> dict:
    """Длительность окна: точное значение экспорта против целых секунд протокола."""
    protocol_s = (record["run3_control_at"] - record["started_at"]
                  if record["started_at"] is not None and record["run3_control_at"] is not None
                  else None)
    if g3_control is None and not record["run3_control_granted"]:
        # Управления в третьем забеге нет ни в протоколе, ни в экспорте: окно не применимо.
        return _check("window", "match", "window.not_applicable", protocol_seconds=protocol_s,
                      export_seconds=None)
    if g1 is None or g3_control is None:
        return _check("window", "no_evidence", "window.no_export_pair",
                      protocol_seconds=protocol_s, export_seconds=None)
    if g3_control < g1:
        return _check("window", "mismatch", "window.negative", protocol_seconds=protocol_s,
                      export_seconds=format_seconds(g3_control - g1))
    export_ms = g3_control - g1
    exceeded = export_ms > WINDOW_MS
    detail = {
        "export_seconds": format_seconds(export_ms),
        "protocol_seconds": protocol_s,
        "limit_seconds": m3_r33.WINDOW_SECONDS,
        "exceeded_exact": exceeded,
        "exceeded_by_ms": max(export_ms - WINDOW_MS, 0),
    }
    if protocol_s is None:
        return _check("window", "no_evidence", "window.no_protocol_time", **detail)
    if export_ms // 1000 != protocol_s:
        return _check("window", "mismatch", "window.duration_differs", **detail)
    if exceeded != (protocol_s > m3_r33.WINDOW_SECONDS):
        # Целые секунды протокола скрывают превышение на доли секунды.
        return _check("window", "mismatch", "window.exceeded_by_fraction", **detail)
    return _check("window", "match", None, **detail)


def overall(checks: list) -> str:
    statuses = {c["status"] for c in checks}
    if "mismatch" in statuses:
        return "mismatch"
    if "no_evidence" in statuses:
        return "no_evidence"
    return "match"


def select_round(data, index):
    """Вернуть нормализованный раунд протокола и его номер."""
    rounds = m3_r33.recount_protocol(data)["rounds"]
    if index is None:
        if len(rounds) != 1:
            raise ExportError("protocol: several rounds, pass --round N")
        index = 0
    if not 0 <= index < len(rounds):
        raise ExportError(f"protocol: no round {index}, rounds: {len(rounds)}")
    return rounds[index], index


def build_report(events: list, data, *, session: str, tester_slot: str,
                 slot: str | None = None, round_index: int | None = None) -> dict:
    slot = slot or tester_slot
    round_data, index = select_round(data, round_index)
    records = {record["slot"]: record for record in round_data["slots"]}
    if slot not in records:
        raise ExportError(f"protocol: no record for slot {slot!r}")
    evidence = collect_evidence(events, session, tester_slot)
    checks = reconcile(evidence, records[slot], list(round_data["roster"]), slot)
    row = next(r for r in round_data["result"]["rows"] if r["slot"] == slot)
    exported = {key: (None if value is None else format_seconds(value))
                for key, value in (("control_g1_s", evidence["control_g1_ms"]),
                                   ("start_g3_s", evidence["start_g3_ms"]),
                                   ("control_g3_s", evidence["control_g3_ms"]))}
    return {
        "schema_version": SCHEMA_VERSION,
        "round": index,
        "binding": {"testSessionId": session, "testerSlot": tester_slot, "protocol_slot": slot},
        "status": overall(checks),
        "checks": checks,
        "export": {
            "epoch_seconds": exported,
            "repeated_events_ignored": evidence["repeats"],
            "foreign_events_ignored": evidence["foreign_events"],
        },
        "m3_r33_row": {key: row[key] for key in ("credited", "code", "window_seconds")},
    }


def render_report(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def digest(report: dict) -> str:
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Сверить окно управления Р33 из экспорта с протоколом ведущего (протокол не меняется).")
    parser.add_argument("export", type=Path, help="готовый экспорт JSONL")
    parser.add_argument("protocol", type=Path, help="JSON-протокол для m3_r33.py")
    parser.add_argument("--session", required=True, help="testSessionId")
    parser.add_argument("--tester-slot", required=True, help="testerSlot в экспорте")
    parser.add_argument("--slot", help="слот протокола (по умолчанию = --tester-slot)")
    parser.add_argument("--round", type=int, dest="round_index", help="номер раунда протокола с 0")
    parser.add_argument("--json", action="store_true", help="вывести полный отчёт JSON")
    parser.add_argument("--allow-comments", action="store_true",
                        help="пропускать строки протокола, начинающиеся с // или #")
    args = parser.parse_args(argv)

    try:
        events = load_export(args.export)
        data = m3_r33.load_protocol(args.protocol, allow_comments=args.allow_comments)
        report = build_report(events, data, session=args.session, tester_slot=args.tester_slot,
                              slot=args.slot, round_index=args.round_index)
    except (ExportError, m3_r33.ProtocolError, ValueError, ArithmeticError, RecursionError) as error:
        print(f"FAIL: {' '.join(str(error).split())}", file=sys.stderr)
        return EXIT_INPUT

    if args.json:
        sys.stdout.write(render_report(report))
    else:
        print(f"status={report['status']}")
        for item in report["checks"]:
            print(f"{item['check']}: {item['status']}" + (f" ({item['code']})" if item["code"] else ""))
        print(f"sha256={digest(report)}")
    return {"match": EXIT_MATCH, "mismatch": EXIT_MISMATCH,
            "no_evidence": EXIT_NO_EVIDENCE}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
