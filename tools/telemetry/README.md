# К-журнал сессии v0: схема и валидатор экспорта

Задача 2.17.2 (`#535`). Класс K2, метка `contract-change`: список полей оспорим по Р34.

- Схема: `content/schemas/session-event.schema.json` (одна JSONL-строка готового экспорта, JSON Schema 2020-12, ключи `x-*` не используются).
- Валидатор: `tools/telemetry/validate_session_log.py`, только стандартная библиотека (небольшой интерпретатор поднабора схемы, неизвестное ключевое слово схемы даёт ошибку, а не молчаливый пропуск).
- Тесты: `python3 -B -m unittest discover -s tools/telemetry`. Фикстуры A–D читаются прямо из `docs/qa/m3-export-redaction-fixtures.md`.

```sh
python3 tools/telemetry/validate_session_log.py fixture-export.jsonl            # готовый экспорт
python3 tools/telemetry/validate_session_log.py --raw internal.jsonl            # внутренний источник: сначала проекция
```

Код возврата: 0 нет ошибок, 1 есть, 2 ошибка использования. Отчёт в stdout (JSON) содержит номер строки, указатель JSON, класс и текст без значений полей; в указателе остаются только ключи схемы и известные запрещённые поля, остальные ключи заменяются на `<key>`; записи разделяются только LF и CRLF (U+2028 и неразрывный пробел не разделители, строка из мусора - `parse_error`, пустая пропускается). Несколько файлов (хост и клиенты одной сессии) проверяются вместе, ключ попытки общий.

Классы ошибок: `parse_error`, `unknown_event`, `unknown_field`, `invalid_type`, `invalid_value` (вне enum, формата, диапазона), `missing_field`, `key_too_long` (ключ длиннее 32), `duplicate_attempt`, `orphan_attempt`. Первые четыре совпадают с классами блокировки E1–E5 из фикстур.

## Запись в игре

`game/Assets/Telemetry/SessionJournal.cs` (2.17.4, 2.17) пишет все пять событий схемы для одной стороны сессии: слот `host` — `session_created`, `players_joined`, свой `net_play_started`; слот `tester-NN` — `connect_attempt`, `connect_result`, `net_play_started`. Недопустимые значения и нарушения ключа попытки (новое нажатие со старым `attemptId`, результат или старт без попытки, повторный результат или старт) отклоняются до записи, текст ошибки не содержит значений. Тесты: `dotnet test tests/telemetry/Journal.Tests/SessionJournal.Tests.csproj`.

## Что фиксирует схема

- Разрешающий список полей по `event` (раздел 3.3 контракта `architecture/m2-telemetry-crash-schema.md`); `additionalProperties: false` в каждой ветке.
- `session_created`, `players_joined`: только слот `host`, без `attemptId`. `connect_attempt`, `connect_result`: слот `tester-NN`. `net_play_started`: `host` или `tester-NN`, с `attemptId` и `tick >= 1`.
- Закрытые enum: `joinMode` (`direct`, `relay`), `joinMethod` (`code`, `ip`, `overlay`), `outcome` (`ok`, `fail`, `timeout`, `cancel`), `reason`.
- `sessionId`, `codeHash`, `diagnostics` в экспорте запрещены. В режиме `--raw` валидатор удаляет ровно эти три ключа (как адаптер экспорта) и проверяет остальное; любое другое лишнее поле блокирует.

## Первичный ключ попытки

`testSessionId` + `testerSlot` + `attemptId`, для клиентских событий:

- повтор `connect_attempt` с тем же ключом и тем же `tPressUtc` считается повтором транспорта, новой попыткой не является и ошибки не даёт;
- тот же ключ с другим `tPressUtc` (новое нажатие без нового `attemptId`) даёт `duplicate_attempt`;
- второй `connect_result` или второй `net_play_started` с тем же ключом даёт `duplicate_attempt`;
- `connect_result` или клиентский `net_play_started` без `connect_attempt` того же ключа в проверенных файлах даёт `orphan_attempt`. Хостовый `net_play_started` со своим `attemptId` исключён.

## Открытые вопросы (источники не определяют, значения не выдуманы)

1. `reason`: закрытый справочник не опубликован; в схеме только `connected` и `transport_timeout` из QA-профиля. Причины для `fail` и `cancel` и точные имена нужны от ADR-008 или контракта.
2. `joinMethod`: контракт даёт `code`, `ip`, `overlay`, QA-профиль 2.17 только `code`, `ip`. Взят широкий перечень контракта.
3. Форматы: `testerSlot` (`host` или `tester-NN`, NN из 2–3 цифр), `attemptId` (до 64 символов `[A-Za-z0-9_-]`), `gameVersion` (до 64 символов, SHA или версия), предел ключа 32 символа. Контракт требует «ограниченный формат», числа выбраны здесь.
4. Правило `orphan_attempt` и трактовка «повтор транспорта» (тот же `tPressUtc`) выведены из раздела 3.1, прямого текста о повторных строках `connect_attempt` в источниках нет.
5. Порядок и согласованность `tUtc` между событиями, критерий «не более 30 с» и суммарная успешность сессии здесь не считаются (это подсчёт критерия 5, отдельная задача).
6. `lint_content.py` проверяет схему через `jsonschema` (tools venv); примеров контента этого типа в `content/` нет, поэтому сам журнал им не линтуется.
