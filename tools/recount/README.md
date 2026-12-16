# Пересчёт К-отчёта v1

Из корня репозитория запустите следующие команды с Python 3.12.

```sh
recount_env=$(mktemp -d)
python3.12 -m venv "$recount_env"
"$recount_env/bin/python" -m pip install -r tools/recount/requirements.txt
dotnet run -c Release --project sim/Sim.Runner -- --bench --seeds 1..4 --jobs 2 --repeat 1 --report /tmp/b1-report.json
"$recount_env/bin/python" tools/recount/recount.py /tmp/b1-report.json
"$recount_env/bin/python" -B -m unittest discover -s tools/recount
```

`--bench` измеряет 900 тиков стада из 100 свиней для каждой пары «сид, повтор».
Без флага раннер выполняет короткий прогон на 30 тиков. Сиды можно передать
числом, списком через запятые или включительным диапазоном. В одном вызове
допускается до 10 000 прогонов. Порядок отчёта следует входному списку сидов.
Тайминги меняются от запуска к запуску, а хэши состояния воспроизводятся для
той же сборки, рантайма и сида.

Пересчёт проверяет схему, полноту выборок и соответствие итоговых метрик сырым
замерам. Процентили используют ближайший ранг `ceil(p × n)`. Для итоговых
процентилей скрипт объединяет выборки всех тиков. Скорость равна числу тиков,
делённому на сумму длительностей измеренных циклов. Время подготовки и
прогрева исключено. Коэффициент реального времени равен скорости, делённой на 30.

T0 записывает запрошенный `--port` и SHA-256 ключа `--lobby-key`. Сетевые
метрики в отчёте T0 имеют значение `null`.

## Пересчёт Р33 (kill-критерий M3)

`m3_r33.py` пересчитывает самостоятельные старты третьего забега по правилам
[Р33](https://github.com/cl4uneck/pig-game-base/blob/main/design/game-direction/README.md)
и [ЗР-17](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md#зр-17-правила-подсчёта-kill-теста).
Только стандартная библиотека Python 3.12+ — внешние пакеты не нужны.

```sh
python3 tools/recount/m3_r33.py protocol.json            # сводка и SHA-256 отчёта
python3 tools/recount/m3_r33.py protocol.json --json     # полный детерминированный отчёт
python3 -B -m unittest tools/recount/test_m3_r33.py      # точечные тесты
```

Скрипт пересчитывает **размеченные признаки** протокола. Запись звонков,
определение инициативы по видео и итоговый вердикт плейтеста остаются за ведущим.

### Что засчитывается

Засчитывается только подтверждённая личная инициатива в третьем забеге: тестер сам
выбрал новый забег или явно попросил его запустить, подтвердил готовность в коопе и
фактически получил управление в забеге 3 **не позже 90:00** от первого получения
управления в первом забеге. Не считаются: автопереход и загрузка сейва, переход к
сиблингу, ответ «да» на предложение ведущего (и любая подсказка ведущего), общий
старт в коопе. Завершать третий забег не требуется.

Недоигравший, отказавшийся, вышедший раньше или не успевший в окно остаётся в
знаменателе **5** с результатом 0 и записанной причиной. Критерий — **≥ 3 из 5**;
2/5 и меньше — провал, шестого тестера не добирают и 2/5 не округляют.

Технический срыв (падение клиента или хоста, зависание > 60 с, разрыв сети без
восстановления > 60 с, софтлок из-за бага, сорванная запись или потеря протокола)
делает весь раунд непригодным: зачётов и нулей он не даёт, повторяется весь раунд
из пяти **новых** тестеров. Краткий разрыв с переподключением срывом не считается.
Технические критерии 1–7 проверяются отдельно: при их непрохождении вердиктов Р33 нет.

### Формат протокола

Полный протокол — `{"schema_version": 1, "rounds": [раунд, ...]}`; одиночный
раунд можно подать сразу объектом с `roster`. Время — целые секунды от начала
окна или строки `MM:SS` / `HH:MM:SS` (`41:10` = 41 мин 10 с, `90:00` = ровно
граница). Дубли ключей JSON, `NaN`, `true` вместо чисел и прочий невалидный вход
отклоняются с кодом возврата 1 и одной строкой `FAIL: ...` в `stderr`.

```json
{
  "schema_version": 1,
  "rounds": [{
    "build_sha": "0123456789abcdef0123456789abcdef01234567",
    "frozen_before_start": true,
    "neutral_lead_script": true,
    "criteria_frozen_before_start": true,
    "decisions_recorded_before_count": true,
    "roster": ["slot-1", "slot-2", "slot-3", "slot-4", "slot-5"],
    "technical": {"client_crash": false, "hang_seconds": 0,
                  "network_loss_seconds": 25, "progress_softlock": false,
                  "recording_lost": false, "recorded_before_count": true},
    "criteria": {
      "c1_valid_layouts": true, "c2_bot_routes": true,
      "c3_headless_speed": true, "c4_save_roundtrip": true,
      "c5_b5": {"designated_sessions": 12, "successful_sessions": 11},
      "c6_host_frame_ms": 16.7,
      "c7_no_hardcoded_strings": true, "c7_locale_en_ru_complete": true
    },
    "slots": [{
      "slot": "slot-1", "started_at": "00:00", "run1_completed": true,
      "run2_completed": true,
      "personal_initiative": true, "run3_requested_by_tester": true,
      "run3_not_solicited": true, "run3_not_save_loaded": true,
      "run3_not_sibling": true, "ready_confirmed": true,
      "coop_independent": true,
      "requested_by_tester": true, "lead_declined_to_solicit": true,
      "initiative_at": "41:10",
      "run3_started": true, "run3_control_granted": true,
      "run3_control_at": "41:40"
    }]
  }]
}
```

Поля слота, которые на зачёт не влияют, но пишутся в отчёт отдельным блоком
`ignored_fields`: `run3_completed`, `run3_exited_before_end`,
`sibling_transfer_within_run1`, `run1_died_before_end`. Причина незачёта пишется
в поле `reason` слота и попадает в строку отчёта.

Пороги считаются точно: критерий 5 требует N/N при N < 10 и ≥ 90% от 10 сессий
(сравнение `Fraction`), кадр хоста сравнивается с точным `167/10`, окно — с
ровно 5400 с, «> 60 с» — строго. Детерминированный отчёт повторяется байт в байт,
SHA-256 печатается для сверки двух независимых подсчётов.
