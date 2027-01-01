# M4: пробный прогон ночного драйвера `night_batch_m4.py` на 200 сидах

- **Дата:** 2027-01-01
- **Задача:** `M4-QA-NIGHT-BATCH-DRYRUN` ([issue #1298](https://github.com/cl4uneck/pig-game-development/issues/1298))
- **Зависимость:** `M4-TOOLS-NIGHT-BATCH-DRIVER` ([issue #1297](https://github.com/cl4uneck/pig-game-development/issues/1297))
- **Статус:** **FAIL (частично: 3 из 4 критериев PASS, 1 критерий FAIL — доля 7 из 8 маршрутов равна 0,00% < 5%)**
- **Проверенный коммит `pig-game-development`:** `8ad6f33e6dce693a54535377cb2c5bd026cb60a9` (`task/1298-m4-qa-night-batch-dryrun`, `treeDirty: false`)
- **Проверенный коммит `pig-game-base`:** `7003fc64d414b2d17ab6c405cfc19e6d77fcebd1` (`main`, `treeDirty: false`)
- **Редактор Unity:** не использовался (чистая симуляция `Sim.Runner --mode corpus`)

## 1. Условия замера

Замер выполнен эксклюзивно на машине `s-mac` (без параллельных тяжёлых воркеров).

| Параметр | Значение |
| --- | --- |
| Машина (`docs/team/machines.yaml`) | `s-mac` |
| CPU | Apple M4 Pro (12 физических ядер, 8 performance cores) |
| Архитектура | `arm64` |
| RAM | 24 ГБ (unified memory) |
| GPU | Apple M4 Pro, 16 GPU cores |
| ОС | macOS 27.0.1 (`26A434`, kernel `Darwin 27.0.0`) |
| Python | `3.12.16` |
| .NET SDK | `10.0.405` |
| Раннер | `Sim.Runner --mode corpus 1.0.0+8ad6f33e6dce693a54535377cb2c5bd026cb60a9` |
| `contentVersion` | `ae61218add4a5a7be205bd3d5f8f890a26cd0f18c12028ffdf0f027d8c2e1540` |
| `generatorVersion` | `levelgen_v1` |
| `campaignId` | `m4-dryrun-200` |
| `manifestHash` | `967c365cb5b76fad36af938e0a87e6dea79782e2bc95b897a3b15b0cfcb3dbd7` |
| Параметры драйвера | `--seeds 200 --shard-size 200 --workers 1 --jobs 4` |
| `uptime` до Run 1 | `load averages: 2.44 5.56 5.94` |
| `uptime` после Run 1 | `load averages: 2.44 5.56 5.94` |
| `uptime` до Run 2 | `load averages: 2.33 5.48 5.91` |
| `uptime` после Run 2 | `load averages: 2.33 5.48 5.91` |

Временные каталоги прогонов вынесены за пределы репозитория (`/private/tmp/m4-dryrun-1298/run1` и `run2`), рабочее дерево во время обоих запусков оставалось чистым (`treeDirty: false`).

### Запущенные команды (санитизированные)

```sh
# Run 1 (со сборкой Sim.Runner в Release и созданием build-stamp)
python3.12 tools/night_batch_m4.py \
  --out-dir <tmp>/run1 \
  --seeds 200 --shard-size 200 --workers 1 --jobs 4 \
  --campaign-id m4-dryrun-200 \
  --base-repo <pig-game-base>

# Run 2 (с проверенным build-stamp из Run 1, без повторного dotnet build)
python3.12 tools/night_batch_m4.py \
  --out-dir <tmp>/run2 \
  --seeds 200 --shard-size 200 --workers 1 --jobs 4 \
  --campaign-id m4-dryrun-200 --no-build \
  --base-repo <pig-game-base>
```

Примечание: выбор `--shard-size 200 --workers 1 --jobs 4` задаёт один шард (`0..199`) с 4 параллельными потоками раннера. В обоих запусках состав манифеста — ровно по 50 сидов на каждое число игроков (`1`, `2`, `3`, `4`).

## 2. Замеры времени и оценка ночного прогона 5 000 сидов

| Прогон | Код выхода | `performance.wallTimeSec` (шард), с | Полное время CLI (shell), с | `seedTimeSecP50`, с | `seedTimeSecP95`, с | Время на 1 сид (шард), с | Оценка 5 000 сидов (шард), с |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Run 1 (с `dotnet build`) | `0` | `0.273` | `2.521` | `0.000243` | `0.001370` | `0.001365` | `6.825` (~0,11 мин) |
| Run 2 (`--no-build`) | `0` | `0.256` | `0.550` | `0.000246` | `0.001359` | `0.001280` | `6.400` (~0,11 мин) |
| Среднее (шард) | — | `0.2645` | — | `0.000244` | `0.001364` | `0.0013225` | `6.613` (~0,11 мин) |
| Макс. (консерв., shell Run 2 `--no-build`) | — | — | `0.550` | — | — | `0.002750` | `13.750` (~0,23 мин) |
| Макс. (с полным `dotnet build`, shell Run 1) | — | — | `2.521` | — | — | `0.012605` | `63.025` (~1,05 мин) |

- По чистой длительности выполнения шардов (`0.2645 с` в среднем на 200 сидов при `--workers 1 --jobs 4`) один сид занимает **`1.32 мс`** в настенном времени.
- Экстраполяция на **5 000 сидов**: **`~6.6 с` (`0,11 мин`)** по чистому времени шардов, **`~13.8 с` (`0,23 мин`)** с полными накладными расходами CLI без пересборки, и **`~63.0 с` (`1,05 мин`)** даже при линейном масштабировании вместе с `dotnet build`.
- Целевой ночной бюджет (`< 8 ч` = `28 800 с`) выполняется с кратным запасом (**PASS**). При штатном запуске 5 000 сидов с шардами по 250 (`--workers 4 --jobs 2`) прогон также ожидаемо укладывается в минуты.

## 3. Воспроизводимость (SHA-256 и побайтовое сравнение)

Оба прогона дали побайтово идентичные сырые артефакты:

| Файл | SHA-256 Run 1 | SHA-256 Run 2 | `cmp -s` |
| --- | --- | --- | ---: |
| `corpus.jsonl` | `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344` | `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344` | `0` (идентичны) |
| `shards/shard-0000.jsonl` | `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344` | `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344` | `0` (идентичны) |
| `summary.csv` | `26149c1cbac9a3f6d3cc233e3df01cbb695ff04fc3731921d5509462324673b9` | `26149c1cbac9a3f6d3cc233e3df01cbb695ff04fc3731921d5509462324673b9` | `0` (идентичны) |
| `failed-seeds.csv` | `3adda0c0d6db2eecfc7e66db25ed1a9543f74d177ce7973b77d4ffbab5fe5bb9` | `3adda0c0d6db2eecfc7e66db25ed1a9543f74d177ce7973b77d4ffbab5fe5bb9` | `0` (идентичны) |
| `manifest.json` | `3a1262f71d2cd7f051f7012d03af2c04aa58bb45381938ac92bcc3afe1f31b71` | `3a1262f71d2cd7f051f7012d03af2c04aa58bb45381938ac92bcc3afe1f31b71` | `0` (идентичны) |
| `night-config.json` | `7ecccb07260ffc2159290de3cbe4e0b8513723a3f272e4bdc677ecb60032f27a` | `7ecccb07260ffc2159290de3cbe4e0b8513723a3f272e4bdc677ecb60032f27a` | `0` (идентичны) |

- `corpusSha256` в `report.json` обоих запусков: `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344`.
- Итог воспроизводимости: **PASS**.

## 4. Метрики, сходимость и проверка пустых строк

- Всего попыток: `200` (`missing=0`, `technicalFailures=0`, `anomalous=0`).
- Распределение по числу игроков: `1 -> 50`, `2 -> 50`, `3 -> 50`, `4 -> 50`.
- Распределение по породам: `breed.large_white -> 68`, `breed.mangalica -> 68`, `breed.pot_bellied -> 64`.
- Исходы (`outcome`): `escape -> 200` (100,00%).
- Очки (`score`) присутствуют во всех `200/200` записях `corpus.jsonl` (диапазон `140..185`, без `null`).
- Проверка пустых строк/ячеек в `summary.csv`: **13 строк (1 заголовок + 12 строк данных), пустых ячеек `0`**.
- `failed-seeds.csv`: только заголовок `runSeed,outcome,reason` (технических отказов и аномалий нет).

### 4.1. Сводка по породам и очкам

| Порода | Назначено | Побед (`escapes`) | Доля побед (`raw_wr`) | `std_wr` | `dev_pp` | `p90_s` | Средние очки | Мин–макс (медиана) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `breed.large_white` | 68 | 68 | `100.00%` | `100.00%` | `+0.00` | `73.6` | `149.06` | `140–154` (`154.00`) |
| `breed.mangalica` | 68 | 68 | `100.00%` | `100.00%` | `+0.00` | `73.6` | `179.00` | `168–185` (`185.00`) |
| `breed.pot_bellied` | 64 | 64 | `100.00%` | `100.00%` | `+0.00` | `55.1` | `148.75` | `140–154` (`154.00`) |

### 4.2. Разбивка `summary.csv` (порода × число игроков)

| `breedId` | `players` | `runs` | `escapes` | `winrate` | `meanScore` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `breed.large_white` | 1 | 17 | 17 | `1.0000` | `149.06` |
| `breed.large_white` | 2 | 17 | 17 | `1.0000` | `149.06` |
| `breed.large_white` | 3 | 17 | 17 | `1.0000` | `149.06` |
| `breed.large_white` | 4 | 17 | 17 | `1.0000` | `149.06` |
| `breed.mangalica` | 1 | 17 | 17 | `1.0000` | `179.00` |
| `breed.mangalica` | 2 | 17 | 17 | `1.0000` | `179.00` |
| `breed.mangalica` | 3 | 17 | 17 | `1.0000` | `179.00` |
| `breed.mangalica` | 4 | 17 | 17 | `1.0000` | `179.00` |
| `breed.pot_bellied` | 1 | 16 | 16 | `1.0000` | `148.75` |
| `breed.pot_bellied` | 2 | 16 | 16 | `1.0000` | `148.75` |
| `breed.pot_bellied` | 3 | 16 | 16 | `1.0000` | `148.75` |
| `breed.pot_bellied` | 4 | 16 | 16 | `1.0000` | `148.75` |

### 4.3. Доля маршрутов (порог `>= 5%`)

| Маршрут | Доступен (`available`) | Доля доступности | Выбран первым (`chosen`) | Доля (`chosenShare`) | Попыток (`attempted`) | Побед (`succeeded`) | Порог `>= 5%` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `route.ditch` | 200 / 200 | `100.00%` | 200 | `100.00%` | 200 | 200 | **PASS** |
| `route.dry` | 64 / 200 | `32.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.gap` | 64 / 200 | `32.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.latch` | 68 / 200 | `34.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.loft` | 200 / 200 | `100.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.main` | 200 / 200 | `100.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.mud` | 200 / 200 | `100.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |
| `route.ramp` | 200 / 200 | `100.00%` | 0 | `0.00%` | 0 | 0 | **FAIL** (`route_share_lt_5pct`) |

В `noSelection`: `0 / 200` (`0.00%`). Во всех 200 попытках политика `exploring` (`runnerPolicy: "route"`) выбрала и прошла исключительно `route.ditch` (`routeSwitched: false`). Остальные 7 маршрутов (`route.dry`, `route.gap`, `route.latch`, `route.loft`, `route.main`, `route.mud`, `route.ramp`) не выбирались ни разу и дают `7` предупреждений `route_share_lt_5pct` в `analysis.json`.

### 4.4. Тревоги `analysis.json` и проверка `verify_m4_seed_report.py`

- `alertsSummary`: всего `79` тревог, `hasCorrectnessBlockers: false`, `hasInsufficientCoverage: true`.
  - `72` × `insufficient_data`: `36` × `insufficient_seeds_lt_100` и `36` × `insufficient_escapes_lt_30` (ожидаемо для пробного прогона на 200 сидах).
  - `7` × `warning`: `route_share_lt_5pct` (по одному на каждый невыбранный маршрут).
- `verify_m4_seed_report.py` завершился кодом `1` (4 ожидаемых ошибки пробного прогона, не приёмочного корпуса на 5 000 сидов):
  - `seeds.count: ожидается 5000, получено 200`
  - `seeds.range: диапазон 0..199 покрывает не 5000 сидов`
  - `distribution.byPlayers: сумма 200 не сходится в 5000`
  - `distribution.byBreed: сумма 200 не сходится в 5000`
- В `report.json` выставлено `verdict.status = "FAIL"` с причиной: `корпус из 200 сидов, а не 5000: пробный прогон, не приёмочный; независимый пересчёт не выполнен (--recount-by)`.

## 5. Сырые выдержки CLI (санитизированные)

### Run 1 (`exit=0`, `WALL=2.521s`)

```text
Шардов всего 1, готовых 0, к запуску 1
  shard-0000 0..199: ok
Total attempts: 200 (missing=0, tech_fail=0) | spread_pp=0.00 | alerts=79
breedId             status             assigned  escapes  raw_wr   std_wr   dev_pp   p90_s
breed.large_white   measured                 68       68  100.00%  100.00%   +0.00    73.6
breed.mangalica     measured                 68       68  100.00%  100.00%   +0.00    73.6
breed.pot_bellied   measured                 64       64  100.00%  100.00%   +0.00    55.1
...
corpusSha256: b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344
report: report.json, verdict FAIL: корпус из 200 сидов, а не 5000: пробный прогон, не приёмочный; независимый пересчёт не выполнен (--recount-by)
Прогон занял 0.4 с (этот запуск)
verify_m4_seed_report.py: код 1 (4 ошибок)
```

### Run 2 (`exit=0`, `WALL=0.550s`, `--no-build`)

```text
Шардов всего 1, готовых 0, к запуску 1
  shard-0000 0..199: ok
Total attempts: 200 (missing=0, tech_fail=0) | spread_pp=0.00 | alerts=79
breedId             status             assigned  escapes  raw_wr   std_wr   dev_pp   p90_s
breed.large_white   measured                 68       68  100.00%  100.00%   +0.00    73.6
breed.mangalica     measured                 68       68  100.00%  100.00%   +0.00    73.6
breed.pot_bellied   measured                 64       64  100.00%  100.00%   +0.00    55.1
...
corpusSha256: b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344
report: report.json, verdict FAIL: корпус из 200 сидов, а не 5000: пробный прогон, не приёмочный; независимый пересчёт не выполнен (--recount-by)
Прогон занял 0.4 с (этот запуск)
verify_m4_seed_report.py: код 1 (4 ошибок)
```

## 6. Вердикт по критериям приёмки `#1298`

| # | Критерий приёмки | Результат | Фактическое свидетельство |
| ---: | --- | --- | --- |
| 1 | Оценка времени 5 000 сидов по замеру на машине (проходит за ночь) | **PASS** | `0.2645 с` среднее время шарда на 200 сидов (`1.32 мс/сид`); оценка на 5 000 сидов — **`~6.6 с` (`0,11 мин`)** по времени шарда (`~13.8 с` без пересборки / `~63.0 с` с `dotnet build`), многократно меньше 8 ч. |
| 2 | Два прогона 200 сидов дают одинаковый хэш сырого отчёта | **PASS** | `corpusSha256` обоих прогонов равен `b8ae39386d603076bbb1203724fe9f6abb75d32b9e36d5b2e8f1c17f48b82344`; `cmp -s` вернул `0` для `corpus.jsonl`, `shards/shard-0000.jsonl`, `summary.csv`, `failed-seeds.csv`, `manifest.json`, `night-config.json`. |
| 3 | Метрики: доля побед, доля каждого маршрута (порог `>= 5%`), очки по трём породам присутствуют, пустых строк нет | **FAIL** | Доля побед (`100.00%`), очки по всем 3 породам (`149.06`, `179.00`, `148.75`) и все 12 строк `summary.csv` присутствуют, пустых строк/ячеек нет (`0`). **Однако порог маршрутов `>= 5%` не выполнен:** `route.ditch = 100.00%`, остальные 7 маршрутов (`route.dry`, `route.gap`, `route.latch`, `route.loft`, `route.main`, `route.mud`, `route.ramp`) = `0.00%` (`7` предупреждений `route_share_lt_5pct`). |
| 4 | Условия замера записаны: машина, SHA, число задач `--jobs` | **PASS** | Записаны `s-mac` (характеристики из `docs/team/machines.yaml`), SHA обоих репозиториев (`treeDirty: false`), версии Python/.NET/Sim.Runner/контента, `--jobs 4 --workers 1 --shard-size 200` и `uptime`. |

### Рекомендуемый следующий шаг

Драйвер `night_batch_m4.py` работает быстро, детерминированно и генерирует полные таблицы без пустых строк. Перед приёмочным ночным прогоном 5 000 сидов необходимо разобраться с выбором маршрутов политикой ботов (`exploring` / `runnerPolicy: "route"`): сейчас она во всех 200/200 прогонах детерминированно выбирает только `route.ditch`, из-за чего 7 доступных маршрутов имеют долю `0.00%`. Также в `dry-run` все 200/200 прогонов завершились победой (`100.00%`) без потерь/поражений — стоит проверить сходимость сложности ботов/сценария вместе с распределением маршрутов.
