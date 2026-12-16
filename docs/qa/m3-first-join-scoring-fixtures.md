# M3: фикстуры пересчёта первого подключения (критерий 5)

Дата: 13 декабря 2026. Задача: `M3-JOIN-SCORING-FIXTURES`, issue [#427](https://github.com/cl4uneck/pig-game-development/issues/427). Статус: **синтетические примеры и независимый пересчёт, не результаты внешнего теста и не закрытие M3**. Все слоты вымышлены, адреса и коды подключения не раскрываются.

## Источники и границы

Снимок `pig-game-base`: `e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9`:

- [Роадмапа M3: протокол, критерий 5 и ЗР-17](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/production/roadmap/README.md).
- [ЗР-03: сеть и раздача](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/production/roadmap/decision-tasks.md#зр-03-сеть-и-раздача-kill-теста-без-steam).
- [ADR-008: поля событий и сопоставление](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/decisions/adr/ADR-008-test-hooks-and-bots.md).
- [Сетевой контракт v1](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/architecture/netcode-contract-v1.md) и [свидетельства пробы M2](m2-network-probe-evidence.md).

Способ подключения ЗР-03 и связанная формулировка критерия 5 в источнике ещё имеют статус предложения: раунд 2 `COUNTER`, правка принята автором, ожидается подтверждение `ACCEPT`. Фикстуры проверяют именно записанную формулировку и не утверждают её вместо команды. Контракт v1 принят агентом, оспорим по Р34. Зелёный пересчёт не доказывает две 15-минутные сессии, отсутствие исключений или зелёный шлюз A: это отдельные части критерия 5.

## Правила ручного пересчёта

1. До запуска ведущий фиксирует `testSessionId` и всех запланированных клиентов `testerSlot`; хост `H` также сдаёт журнал. `attemptId` возникает у клиента до нажатия и добавляется к таблице при сверке. Первичный ключ попытки — тройка (`testSessionId`, `testerSlot`, `attemptId`), а не код, адрес или Relay ID.
2. Отсчёт — от `tPressUtc` первого нажатия до `tUtc` клиентского `net_play_started` той же попытки. Вычитать часы хоста из часов клиента нельзя. Хост обязан подтвердить `net_play_started` с общим `testSessionId`; у хоста свой слот `H`, его событие не выдаётся за клиентскую попытку. `players_joined` и `connect_result: ok` сами по себе недостаточны.
3. Автоповтор SDK/транспорта без действия игрока сохраняет `attemptId` и исходный таймер. Новое нажатие создаёт новую попытку, которая не исправляет исход первой. Помощь команды делает результат неуспешным даже при быстром входе.
4. Успех сессии = успех **всех** запланированных клиентов с первой попытки за ≤ 30000 мс, без помощи, при наличии журналов хоста и каждого участника. Любая потеря журнала или неудача оставляет назначенную сессию в знаменателе с исходом 0. Не исключать клиента или сессию задним числом.
5. Доля = успешные назначенные сессии / все назначенные сессии раунда. Сравнивать целые числа `100 * success >= 90 * assigned`, без округления. При 1 ≤ N < 10 требуется N/N.

## Назначения и ожидаемые исходы

Основной демонстрационный раунд — только S1–S5 (пять внешних клиентских слотов T1–T5 представлены). D1 — отдельный диагностический пример, не добавляемый к этому раунду. S5 включает хоста и трёх клиентов (максимум 4 игрока); S4 и D1 — хоста и двух клиентов. План задан до получения событий.

| Сессия | План клиентов до старта | Попытки при сверке | Ожидается | Причина |
|---|---|---|---|---|
| S1 | T1 | T1/a1 | 1 | Ровно 30000 мс до начала игры, граница включена |
| S2 | T2 | T2/a1 | 1 | SDK повторяет доставку автоматически; 25000 мс от первого нажатия |
| S3 | T3 | T3/a1 | 1 | Прямое соединение по выданному адресу, кода нет, 12000 мс |
| S4 | T4, T5 | T4/a1, T5/a1 | 1 | Оба клиента: 15000 и 20000 мс |
| S5 | T1, T2, T3 | T1/a1, T2/a1, T2/a2, T3/a1 | 0 | Лобби без начала; повторное нажатие; помощь команды |
| D1 | T4, T5 | T4/a1; T5/неизвестно | 0 | Журнал T5 отсутствует; не выдумывать его attemptId |

Ниже JSON — таблица назначений плюс отдельные записи протокола **после** сбора: `receivedLogs` — инвентарь полученных файлов, `teamAssistedAttempts` и `sdkAutoRetries` — записи ведущего по звонку. Эти поля не расширяют контракт игровых событий. Два одинаковых `a1` в разных слотах/сессиях — разные ключи. Для D1/T5 ведущий сохраняет строку с неизвестной попыткой по записи звонка и хосту, не удаляет её.

```json
{
  "mainCohort": [
    "S1",
    "S2",
    "S3",
    "S4",
    "S5"
  ],
  "sessions": [
    {
      "testSessionId": "S1",
      "testerSlots": [
        "T1"
      ]
    },
    {
      "testSessionId": "S2",
      "testerSlots": [
        "T2"
      ]
    },
    {
      "testSessionId": "S3",
      "testerSlots": [
        "T3"
      ]
    },
    {
      "testSessionId": "S4",
      "testerSlots": [
        "T4",
        "T5"
      ]
    },
    {
      "testSessionId": "S5",
      "testerSlots": [
        "T1",
        "T2",
        "T3"
      ]
    },
    {
      "testSessionId": "D1",
      "testerSlots": [
        "T4",
        "T5"
      ]
    }
  ],
  "receivedLogs": {
    "S1": [
      "H",
      "T1"
    ],
    "S2": [
      "H",
      "T2"
    ],
    "S3": [
      "H",
      "T3"
    ],
    "S4": [
      "H",
      "T4",
      "T5"
    ],
    "S5": [
      "H",
      "T1",
      "T2",
      "T3"
    ],
    "D1": [
      "H",
      "T4"
    ]
  },
  "teamAssistedAttempts": [
    [
      "S5",
      "T3",
      "a1"
    ]
  ],
  "sdkAutoRetries": [
    [
      "S2",
      "T2",
      "a1"
    ]
  ],
  "evidenceNotes": {
    "S5/T3/a1": "Команда меняет настройку сети на 5 с, таймкод звонка 00:05.",
    "D1/T5": "Журнал не получен; запись звонка и журнал H показывают вход. Успех не засчитывать."
  }
}
```

## Сырые события (JSONL)

Каждая строка — самостоятельный JSON-объект. В целях компактности журналы объединены; `testerSlot = H` обозначает файл хоста, остальные слоты — соответствующий клиентский файл, принадлежность задаёт пара (`testSessionId`, `testerSlot`). Файла D1/T5 нет. Значения `reason` иллюстративные, не новые обязательные коды API. `codeHash` — первые 8 символов SHA-256 синтетического кода; при прямом входе он `null`, `sessionId` — синтетический хэш `lobby-key`. Исходные коды/адреса для подсчёта не нужны. В S2 внутренний автоповтор подтверждён протоколом; нового `connect_attempt` нет. В S5/T1 `ok` означает только транспорт/лобби; записи `net_play_started` клиента нет.

```jsonl
{"event":"session_created","testSessionId":"S1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"S1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":2}
{"event":"net_play_started","testSessionId":"S1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"S1","testerSlot":"T1","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S1","testerSlot":"T1","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":10000}
{"event":"net_play_started","testSessionId":"S1","testerSlot":"T1","joinMode":"relay","joinMethod":"code","sessionId":"relay-S1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:30.000Z","attemptId":"a1","tick":1}
{"event":"session_created","testSessionId":"S2","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"S2","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":2}
{"event":"net_play_started","testSessionId":"S2","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"S2","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S2","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:24.000Z","attemptId":"a1","outcome":"ok","reason":"sdk_retry_recovered","connectMs":24000}
{"event":"net_play_started","testSessionId":"S2","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S2","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:25.000Z","attemptId":"a1","tick":1}
{"event":"session_created","testSessionId":"S3","testerSlot":"H","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"S3","testerSlot":"H","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":2}
{"event":"net_play_started","testSessionId":"S3","testerSlot":"H","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"S3","testerSlot":"T3","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S3","testerSlot":"T3","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:08.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":8000}
{"event":"net_play_started","testSessionId":"S3","testerSlot":"T3","joinMode":"direct","joinMethod":"IP","sessionId":"abc00003","codeHash":null,"gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:12.000Z","attemptId":"a1","tick":1}
{"event":"session_created","testSessionId":"S4","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"S4","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":3}
{"event":"net_play_started","testSessionId":"S4","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"S4","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S4","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:08.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":8000}
{"event":"net_play_started","testSessionId":"S4","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:15.000Z","attemptId":"a1","tick":1}
{"event":"connect_attempt","testSessionId":"S4","testerSlot":"T5","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:02.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:02.000Z"}
{"event":"connect_result","testSessionId":"S4","testerSlot":"T5","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":8000}
{"event":"net_play_started","testSessionId":"S4","testerSlot":"T5","joinMode":"relay","joinMethod":"code","sessionId":"relay-S4","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:22.000Z","attemptId":"a1","tick":1}
{"event":"session_created","testSessionId":"S5","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"S5","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":3}
{"event":"net_play_started","testSessionId":"S5","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"S5","testerSlot":"T1","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S5","testerSlot":"T1","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:08.000Z","attemptId":"a1","outcome":"ok","reason":"lobby_only","connectMs":8000}
{"event":"connect_attempt","testSessionId":"S5","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S5","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:07.000Z","attemptId":"a1","outcome":"fail","reason":"service_unavailable","connectMs":7000}
{"event":"connect_attempt","testSessionId":"S5","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","attemptId":"a2","tPressUtc":"2026-12-13T00:00:10.000Z"}
{"event":"connect_result","testSessionId":"S5","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:15.000Z","attemptId":"a2","outcome":"ok","reason":"none","connectMs":5000}
{"event":"net_play_started","testSessionId":"S5","testerSlot":"T2","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:22.000Z","attemptId":"a2","tick":1}
{"event":"connect_attempt","testSessionId":"S5","testerSlot":"T3","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"S5","testerSlot":"T3","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:12.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":12000}
{"event":"net_play_started","testSessionId":"S5","testerSlot":"T3","joinMode":"relay","joinMethod":"code","sessionId":"relay-S5","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:24.000Z","attemptId":"a1","tick":1}
{"event":"session_created","testSessionId":"D1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z"}
{"event":"players_joined","testSessionId":"D1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:10.000Z","playerCount":3}
{"event":"net_play_started","testSessionId":"D1","testerSlot":"H","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:20.000Z","tick":1}
{"event":"connect_attempt","testSessionId":"D1","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:00.000Z","attemptId":"a1","tPressUtc":"2026-12-13T00:00:00.000Z"}
{"event":"connect_result","testSessionId":"D1","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:09.000Z","attemptId":"a1","outcome":"ok","reason":"none","connectMs":9000}
{"event":"net_play_started","testSessionId":"D1","testerSlot":"T4","joinMode":"relay","joinMethod":"code","sessionId":"relay-D1","codeHash":"ff78cf04","gameVersion":"fixture-only","tUtc":"2026-12-13T00:00:18.000Z","attemptId":"a1","tick":1}
```

## Ручной результат

| Ключ клиента / попытка | Первая попытка: результат транспорта | Начало игры клиента | Δ от первого нажатия | Помощь | Исход клиента для критерия 5 |
|---|---|---|---|---|---|
| S1/T1/a1 | ok | 00:00:30.000 | 30000 мс | нет | 1 |
| S2/T2/a1 | ok после автоповтора SDK | 00:00:25.000 | 25000 мс | нет | 1 |
| S3/T3/a1 | ok, direct, codeHash=null | 00:00:12.000 | 12000 мс | нет | 1 |
| S4/T4/a1 | ok | 00:00:15.000 | 15000 мс | нет | 1 |
| S4/T5/a1 | ok | 00:00:22.000 | 20000 мс (нажатие в 00:00:02.000) | нет | 1 |
| S5/T1/a1 | ok, только лобби | отсутствует | — | нет | 0 |
| S5/T2/a1 | fail | отсутствует | — | нет | 0 |
| S5/T2/a2 | ok | 00:00:22.000 | 12000 мс от **второго** нажатия | нет | Не заменяет a1; клиент остаётся 0 |
| S5/T3/a1 | ok | 00:00:24.000 | 24000 мс | да | 0 |
| D1/T4/a1 | ok | 00:00:18.000 | 18000 мс | нет | 1 |
| D1/T5/неизвестно | нет журнала | нет клиентского доказательства | неизвестно | неизвестно | 0 |

У S5 три клиентских исхода `[0, 0, 0]`; сессионный результат `all(...) = 0`, независимо от успешного позднего входа T2 и факта начала игры на хосте. У D1 исходы `[1, 0]`, поэтому сессия также 0: число `players_joined = 3` и запись звонка не заменяют отсутствующий журнал T5. Если бы в многоклиентской сессии провалился только один клиент, правило `all(...)` дало бы тот же 0.

Основной раунд: S1–S5 → `[1, 1, 1, 1, 0]`. **4/5 = 80%, ниже 90% на 10 процентных пунктов; критерий доли провален.** Нужно `ceil(0.9 × 5) = 5` успехов, то есть 5/5. Нельзя исключить S5 и получить 4/4, посчитать позднюю a2 вместо a1 или заменить долю сессий долей клиентов (в этом наборе 5/8 = 62.5%, другая единица подсчёта). D1 не входит в основной раунд; если бы он был заранее назначенной шестой сессией того же раунда, результат был бы 4/6, а не 4/5.

## Воспроизводимая валидация JSON/JSONL и арифметики

Из корня worktree выполнить команду ниже. Она читает единственные блоки `json`, `jsonl`, затем исполняет блок `python`. Отдельных файлов или зависимостей не требуется. Это проверка синтетических данных, не реализация игрового сборщика; в будущем сверять исходные файлы и запись звонка, а не принимать эти числа за измерение M3.

```bash
python3.12 -B - <<'PY'
import re
from pathlib import Path
text = Path('docs/qa/m3-first-join-scoring-fixtures.md').read_text()
blocks = re.findall(r'^```python\n(.*?)^```$', text, re.M | re.S)
assert len(blocks) == 1
exec(compile(blocks[0], '<fixture-validator>', 'exec'))
PY
```

```python
import copy
import json
from datetime import datetime, timedelta
from fractions import Fraction

def block(kind):
    found = re.findall(r'^```' + kind + r'\n(.*?)^```$', text, re.M | re.S)
    assert len(found) == 1, kind
    return found[0]

protocol = json.loads(block('json'))
events = [json.loads(line) for line in block('jsonl').splitlines() if line.strip()]
plans = {s['testSessionId']: s['testerSlots'] for s in protocol['sessions']}
assert len(plans) == len(protocol['sessions']) == 6
assert len(set(protocol['mainCohort'])) == 5
assert set(protocol['mainCohort']) <= plans.keys()
assert set(protocol['receivedLogs']) == plans.keys()

def instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))

def elapsed(start, end):
    return (instant(end) - instant(start)) // timedelta(milliseconds=1)

required = {'event', 'testSessionId', 'testerSlot', 'joinMode', 'joinMethod',
            'sessionId', 'codeHash', 'gameVersion', 'tUtc'}
for e in events:
    assert required <= e.keys()
    s, slot = e['testSessionId'], e['testerSlot']
    assert slot in ['H', *plans[s]]
    assert slot in protocol['receivedLogs'][s]
    instant(e['tUtc'])
    assert e['joinMode'] in ('relay', 'direct')
    assert e['event'] in ('session_created', 'players_joined', 'connect_attempt',
                          'connect_result', 'net_play_started')
    if slot != 'H':
        assert e['attemptId']
    if e['event'] == 'connect_attempt':
        assert e['tPressUtc'] == e['tUtc']
    if e['event'] == 'connect_result':
        assert e['outcome'] in ('ok', 'fail', 'timeout', 'cancel')
        assert isinstance(e['connectMs'], int) and e['connectMs'] >= 0
        assert e['reason']
    if e['event'] == 'net_play_started':
        assert e['tick'] >= 1
    assert e['codeHash'] is None if e['joinMode'] == 'direct' else bool(
        re.fullmatch('[0-9a-f]{8}', e['codeHash']))

presses = [e for e in events if e['event'] == 'connect_attempt']
keys = [(e['testSessionId'], e['testerSlot'], e['attemptId']) for e in presses]
assert len(keys) == len(set(keys)) == 10
assert len([k for k in keys if k[:2] == ('S2', 'T2')]) == 1
assert len([k for k in keys if k[:2] == ('S5', 'T2')]) == 2
for press in presses:
    key = tuple(press[f] for f in ('testSessionId', 'testerSlot', 'attemptId'))
    result = [e for e in events if e['event'] == 'connect_result'
              and tuple(e.get(f) for f in ('testSessionId', 'testerSlot', 'attemptId')) == key]
    assert len(result) == 1
    assert result[0]['connectMs'] == elapsed(press['tPressUtc'], result[0]['tUtc'])
assert ('S3', 'T3', 'a1') in keys  # Нет кода, но первичный ключ существует.

def score(rows, manifest):
    clients, sessions = {}, {}
    assisted = {tuple(k) for k in manifest['teamAssistedAttempts']}
    for s, slots in plans.items():
        host_started = 'H' in manifest['receivedLogs'][s] and any(
            e['event'] == 'net_play_started' and e['testerSlot'] == 'H'
            and e['testSessionId'] == s for e in rows)
        for slot in slots:
            own = [e for e in rows if e['testSessionId'] == s and e['testerSlot'] == slot]
            attempts = sorted((e for e in own if e['event'] == 'connect_attempt'),
                              key=lambda e: instant(e['tPressUtc']))
            passed, delta = False, None
            if slot in manifest['receivedLogs'][s] and attempts:
                first = attempts[0]
                key = (s, slot, first['attemptId'])
                starts = [e for e in own if e['event'] == 'net_play_started'
                          and e['attemptId'] == first['attemptId']]
                if starts:
                    delta = min(elapsed(first['tPressUtc'], e['tUtc']) for e in starts)
                    passed = host_started and 0 <= delta <= 30000 and key not in assisted
            clients[(s, slot)] = (int(passed), delta)
        sessions[s] = int(all(clients[(s, slot)][0] for slot in slots))
    return clients, sessions

clients, sessions = score(events, protocol)
assert sessions == {'S1': 1, 'S2': 1, 'S3': 1, 'S4': 1, 'S5': 0, 'D1': 0}
assert clients == {
    ('S1', 'T1'): (1, 30000), ('S2', 'T2'): (1, 25000),
    ('S3', 'T3'): (1, 12000), ('S4', 'T4'): (1, 15000),
    ('S4', 'T5'): (1, 20000), ('S5', 'T1'): (0, None),
    ('S5', 'T2'): (0, None), ('S5', 'T3'): (0, 24000),
    ('D1', 'T4'): (1, 18000), ('D1', 'T5'): (0, None)}
cohort = protocol['mainCohort']
success = sum(sessions[s] for s in cohort)
assigned = len(cohort)
assert Fraction(success, assigned) == Fraction(4, 5)
assert 100 * success < 90 * assigned
assert sum(v[0] for (s, slot), v in clients.items() if s in cohort) == 5
assert sum(len(plans[s]) for s in cohort) == 8
for n in range(1, 10):
    assert 100 * (n - 1) < 90 * n <= 100 * n

# Контроль чувствительности: превышение границы, журнал хоста и чужая сессия.
late = copy.deepcopy(events)
next(e for e in late if e['testSessionId'] == 'S1' and e['testerSlot'] == 'T1'
     and e['event'] == 'net_play_started')['tUtc'] = '2026-12-13T00:00:30.001Z'
assert score(late, protocol)[1]['S1'] == 0
without_host = [e for e in events if not (
    e['testSessionId'] == 'S1' and e['testerSlot'] == 'H' and e['event'] == 'net_play_started')]
assert score(without_host, protocol)[1]['S1'] == 0
wrong_session = copy.deepcopy(events)
next(e for e in wrong_session if e['testSessionId'] == 'S1' and e['testerSlot'] == 'H'
     and e['event'] == 'net_play_started')['testSessionId'] = 'unassigned'
assert score(wrong_session, protocol)[1]['S1'] == 0
missing_host = copy.deepcopy(protocol)
missing_host['receivedLogs']['S1'].remove('H')
assert score(events, missing_host)[1]['S1'] == 0

print(f'JSON/JSONL OK: {len(plans)} assignments, {len(events)} events, {len(keys)} attempts')
print('Clients:', clients)
print('Sessions:', sessions)
print(f'Main cohort: {success}/{assigned} = 80%; threshold 90%: FAIL (expected)')
print('Boundary 30001 ms, missing host log/start and wrong testSessionId: OK')
```

Ожидаемый код выхода команды — 0: `FAIL (expected)` относится к намеренно провальному результату **синтетического раунда**, а не к валидности фикстуры. Проверка выводит 6 назначений, 46 событий, 10 попыток; сессии `{S1: 1, S2: 1, S3: 1, S4: 1, S5: 0, D1: 0}`.
