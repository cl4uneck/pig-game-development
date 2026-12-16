# К-журнал сессии v0: схема и валидатор экспорта

Задача 2.17.2 (`#535`). Класс K2, метка `contract-change`: список полей оспорим по Р34.

- Схема: `content/schemas/session-event.schema.json` (одна JSONL-строка готового экспорта, JSON Schema 2020-12, ключи `x-*` не используются).
- Валидатор: `tools/telemetry/validate_session_log.py`, только стандартная библиотека (небольшой интерпретатор поднабора схемы, неизвестное ключевое слово схемы даёт ошибку, а не молчаливый пропуск).
- Тесты: `python3 -B -m unittest discover -s tools/telemetry` (pytest в окружении не нужен, тесты на `unittest`). Фикстуры A–D читаются прямо из `docs/qa/m3-export-redaction-fixtures.md`.

```sh
python3 tools/telemetry/validate_session_log.py fixture-export.jsonl            # готовый экспорт
python3 tools/telemetry/validate_session_log.py --raw internal.jsonl            # внутренний источник: сначала проекция
```

Код возврата: 0 нет ошибок, 1 есть, 2 ошибка использования. Отчёт в stdout (JSON) содержит номер строки, указатель JSON, класс и текст без значений полей; в указателе остаются только ключи схемы и известные запрещённые поля, остальные ключи заменяются на `<key>`; записи разделяются только LF и CRLF (U+2028 и неразрывный пробел не разделители, строка из мусора - `parse_error`, пустая пропускается). Несколько файлов (хост и клиенты одной сессии) проверяются вместе, ключ попытки общий.

Классы ошибок: `parse_error`, `unknown_event`, `unknown_field`, `invalid_type`, `invalid_value` (вне enum, формата, диапазона), `missing_field`, `key_too_long` (ключ длиннее 32), `duplicate_attempt`, `orphan_attempt`. Первые четыре совпадают с классами блокировки E1–E5 из фикстур.

## Запись в игре

`game/Assets/Telemetry/SessionJournal.cs` (2.17.4, 2.17) пишет пять сетевых событий для одной стороны сессии. Слот `host` — `session_created`, `players_joined`, свой `net_play_started`. Слот `tester-NN` — `connect_attempt`, `connect_result`, `net_play_started`. Недопустимые значения и нарушения ключа попытки (новое нажатие со старым `attemptId`, результат или старт без попытки, повторный результат или старт) отклоняются до записи, текст ошибки не содержит значений. Тесты: `dotnet test tests/telemetry/Journal.Tests/SessionJournal.Tests.csproj`.

### Вход в T1 с журналом

В Editor и Development Build работает локальная проба #60 с двумя процессами на одной машине. Ведущий заранее назначает общий псевдоним сессии и отдельный случайный GUID для допуска. В примерах замените `<GUID>` одним и тем же значением, `<порт>` — числом с экрана хоста.

1. Запустите хост с `--test-session qa-01 --role host --lobby-key <GUID> --port 0`. Нажмите «Создать сессию T1».
2. Запустите клиент с `--test-session qa-01 --role client --tester-slot tester-01 --lobby-key <GUID> --connect 127.0.0.1:<порт>`. Нажмите «Подключиться к T1».

Надписи внутренней пробы берутся из [таблицы T1](../../game/Assets/Telemetry/Resources/t1_journal.csv) по языку системы (русский или английский). Она использует только простые поля без запятых, кавычек и переносов внутри значений.

На обеих сторонах перед нажатием можно разрешить локальную запись. По умолчанию она выключена. «Остановить запись» закрывает файл, соединение сохраняется. Файл лежит в `Application.persistentDataPath/SessionJournals/<testSessionId>-<testerSlot>.jsonl`. Новые попытки дописываются в конец. Перед передачей нужен очищенный экспорт по правилам [обработки данных](../../docs/legal/data-handling.md). Аргументы запуска и Player.log передавать нельзя.

Хост отмечает первый тик отправки гостю. После подключения NGO клиент записывает тик и время UTC при приёме первого валидного K-снимка с тиком ≥ 1. Если до одного `Update` приняты тики 4 и 5, в `LatestSnapshot` остаётся 5, а в `net_play_started` — 4. При новом нажатии после отключения отсчёт начинается заново. Отказ в допуске оставляет попытку без старта и результата, пока справочник `reason` не содержит причины отказа. Только тайм-аут или исчерпание попыток транспорта дают `timeout` / `transport_timeout`. Это проверка на localhost с FakeSimSnapshot, без Relay.

## Что фиксирует схема

- Разрешающий список полей по `event` (раздел 3.3 контракта `architecture/m2-telemetry-crash-schema.md`); `additionalProperties: false` в каждой ветке.
- `session_created`, `players_joined`: только слот `host`, без `attemptId`. `connect_attempt`, `connect_result`: слот `tester-NN`. `net_play_started`: `host` или `tester-NN`, с `attemptId` и `tick >= 1`.
- Закрытые enum: `joinMode` (`direct`, `relay`), `joinMethod` (`code`, `ip`, `overlay`), `outcome` (`ok`, `fail`, `timeout`, `cancel`), `reason`.
- `sessionId`, `codeHash`, `diagnostics` в экспорте запрещены. В режиме `--raw` валидатор удаляет ровно эти три ключа (как адаптер экспорта) и проверяет остальное; любое другое лишнее поле блокирует.

## Игровые события §9 kill-теста (2.17.5, `#1054`)

Источник: раздел 9 `design/killtest-spec.md` (pig-game-base). Имена событий и полей кроме сетевых — «принято агентом» (§9), уточняются в К-отчёте 2.0a.

В задаче 2.17.14 (#1335) [SessionJournal.Gameplay.cs](../../game/Assets/Telemetry/SessionJournal.Gameplay.cs) добавляет методы `RecordRunStarted`, `RecordControlGranted`, `RecordPigDied`, `RecordRunScoreTag`, `RecordForkBranchChosen`, `RecordCountermeasureApplied` и `RecordMemoryObserved`. Хост и клиенты могут писать в тот же UTF-8 JSONL в порядке вызовов. Первый аргумент каждого метода — `DateTimeOffset`, время приводится к UTC с точностью до миллисекунд. Сетевые поля `joinMode`, `joinMethod` и `attemptId` в эти строки не входят. Игровые события не создают и не закрывают попыток подключения.

Данные передаёт вызывающий код. Для проверки расхождений передавайте фактический результат забега и показанную бирку `RunScoreTag` отдельно. Журнал не пересчитывает очки и не подписывается на игровые события. Для контрмеры передайте списки `CountermeasureSlot` и `CountermeasureCondition`. Нужны 1–64 слота и до 8 условий. Для развилки передайте 1–16 маршрутов и до 32 кодов ошибок. Вместо отсутствующих условий и ошибок передавайте пустые массивы.

Ошибки формата, диапазона, неизвестные значения enum, NaN и бесконечности отклоняются до записи строки без вывода входных значений. Передавайте только технические идентификаторы. Проверка формата не выявляет совпадений с частными метками. Перед передачей журнала обязателен `export_session_log.py` с локальным списком меток. [GameplayJournalTests](../../tests/telemetry/Journal.Tests/GameplayJournalTests.cs) проверяет смешанный поток через валидатор и экспорт, включая блокировку метки во вложенном условии.

Общие поля всех игровых событий (все обязательны, `additionalProperties: false`): `testSessionId`, `testerSlot` (`host` или `tester-NN`), `gameVersion`, `tUtc`. Поля внутри массивов и вложенных объектов тоже закрыты.

| Событие (§9) | Имя | Поля сверх общих | Вход пересчёта |
| :--- | :--- | :--- | :--- |
| Выбор ветки развилки | `fork_branch_chosen` | `seed`, `layoutId`, `profileId`, `farmMemoryId`, `contentVersion`, `branchId` (`service`, `yard`), `routeIds[]`, `distanceMeters`, `guardExposureSeconds`, `outcome` (`pass`, `fail`, `timeout`, `error`), `errors[]` | `m3_fork.py` (`runs[]`) |
| Применённая контрмера | `countermeasure_applied` | `runSeed`, `contentVersion`, `stageId`, `slots[]` `{slotId, variationId}`, `conditions[]` `{id, params: {slotId}}` | `m3_countermeasure.py` (`descriptors[]`) |
| Наблюдение памяти | `memory_observed` | `escape_tag`, `runNumber` | `m3_countermeasure.py` (`memory`) |
| Смерть | `pig_died` | `runNumber`, `deathReason`, `stage`, `deathScore` | R34, B11 |
| Бирка забега | `run_score_tag` | `seed`, `breed`, `outcome` (`escape`, `death`), `stage`, `raw_score`, `tag{stage, outcome, base_escape_score, stage_mult, outcome_factor, breed_mult, generation_mult, trait_mult, total_player_mult, stage_clear_bonus, full_path_bonus, raw_score}` | `m3_score_tag.py` (`runs[]`) |
| Начало забега | `run_started` | `runNumber` | `m3_r33.py` (`run3_started`, см. ниже) |
| Получение управления | `control_granted` | `runNumber` | `m3_r33.py` (`started_at`, `run3_control_at`, `run3_control_granted`, см. ниже) |

Соответствие событий полям протокола `m3_r33.py` для одного слота (`testerSlot`) и одной сессии (`testSessionId`). Окно 90 минут отсчитывается от первого получения управления (ЗР-17), а не от `run_started`:

| Событие журнала | Поле протокола |
| :--- | :--- |
| первое `control_granted` при `runNumber=1`, `tUtc` | `started_at` (начало окна) |
| `control_granted` при `runNumber=3`, `tUtc` | `run3_control_at`; факт события = `run3_control_granted` |
| `run_started` при `runNumber=3` | `run3_started` |

Третий забег идёт на зачёт, если `run3_control_at - started_at` не больше 90 минут (5400 с). Имена полей журнала не менялись. Сверка имён с остальными пересчётами выполнена тестом `test_field_names_match_recount_inputs` (имя поля должно встречаться в исходнике соответствующего скрипта); для `m3_r33.py` проверяется пример с задержкой выдачи управления (`test_r33_window_starts_at_first_control`). Поля не содержат PII: только идентификаторы формата `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, числа и перечни; сквозной тест прогоняет синтетический журнал через `tools/privacy/pii_scan.py` (код 0).

Решения по формату (источники не определяют, значения не выдуманы):

1. `deathReason`, `breed`, `layoutId` и прочие идентификаторы: закрытого справочника нет, проверяется только формат идентификатора. Перечень `DeathReason` нужен от сима.
2. `seed`, `runSeed`: целое `>= 0`. `m3_score_tag.py` допускает и непустую строку: не перенесено (в интерпретаторе схемы нет объединения типов).
3. `playerEvidence[]` из `m3_fork.py` и `null` в нём (ненаблюдаемый ввод) в §9 не перечислены и в событие не входят. Поля `errors[]` — идентификаторы ошибок, без текста.
4. `escape_tag`: формат `tag.<сегмент>[.<сегмент>...]`, до 4 сегментов (`tag.passage.narrow_gap`).
5. `runNumber >= 1`; `stage >= 1`; числа `distanceMeters`, `guardExposureSeconds`, `deathScore`, `raw_score` и множители бирки: конечные, `>= 0`.
6. Для массивов и дробных чисел интерпретатор валидатора получил `type: array` и `number` (конечное число, bool, NaN и бесконечность отклоняются), `items`, `minItems`, `maxItems`. Указатель элемента массива в отчёте — `<key>`.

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
