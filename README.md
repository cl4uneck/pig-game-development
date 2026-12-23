# Pig Game Development (**180 DAYS**)

Репозиторий разработки кооперативной 3D-игры **180 DAYS** на Unity.

- [Flow setup and task lifecycle](docs/flow/README.md) · [Cutover and rollback](docs/flow/cutover.md) · [Decision proposal](docs/flow/decision.md)
- **Правила оркестрации (точка входа для агентов):** [AGENTS.md](AGENTS.md)
- **Библиотека-навигатор и таблица шаблонов:** [library.md](library.md)
- **Команда гейм-студии (субагенты):** [subagents.md](subagents.md)
- **Скиллы и встроенные тулзы:** [skills.md](skills.md)
- **База знаний проекта:** [cl4uneck/pig-game-base](https://github.com/cl4uneck/pig-game-base)
- **Исследования, ADR и роадмапа:** живут в `pig-game-base` (`research/`, `decisions/adr/`, `production/roadmap/`); репозиторий `project-pig-research` выведен из работы 10 декабря 2026.
- **Локальная раскладка:** два репозитория лежат рядом в `~/work/project-pig/` (`pig-game-development/`, `pig-game-base/`); на этом построены относительные пути в `library.md` и `tools/kb_lookup.py`.

> Historical statistics preserve tool and skill names as recorded. Use the Flow guide above for current commands.
> Секция статистики ниже поддерживается **`library-supervisor`** и пересобирается автоматически скриптом `tools/supervisor_sync.py` из по-сессионных логов `logs/sessions/`. Не редактируйте таблицы вручную.

---

<!-- STATS:START -->
## 📊 Статистика проекта

> Снимок `2026-12-17` · период `2026-12-09 — 2026-12-17` · сессий `119` · автосборка `tools/supervisor_sync.py`

| Сессии | Записи задач (готово / всего) | Активное время | Слито в рое | Цикл claim → merge | API-эквивалент (оценка) |
| --- | --- | --- | --- | --- | --- |
| 119 | 713 / 867 · 82% · 596 уник. | 34h 23m | 73 · возвраты 23% | 46m · p90 22h 18m | T3 Code · ~$639.43+ (1768/1827) |

<details><summary><b>📅 С какого числа ведётся статистика</b></summary>

Дата введения показывает, когда расчёт появился в отчёте. Первичные данные могут быть старше или моложе этой даты. Для запусков указана дата сессии, для событий роя — день в UTC. Пустые поля не считаются измерениями.

| Показатель | Введён | Первые данные |
| --- | --- | --- |
| Сессии и участники | 2026-12-09 | 2026-12-09 |
| Записи задач | 2026-12-09 | 2026-12-09 |
| Запуски моделей | 2026-12-09 | 2026-12-09 |
| Метки этапов в сессиях | 2026-12-09 | 2026-12-09 |
| Активное время и доли | 2026-12-09 | 2026-12-09 |
| Скиллы, субагенты и инструменты | 2026-12-09 | 2026-12-09 |
| Параллельные тесты | 2026-12-09 | 2026-12-09 |
| Токены из журналов | 2026-12-09 | 2026-12-10 |
| Доля попаданий в кеш | 2026-12-09 | 2026-12-11 |
| Расчётная стоимость API из журналов | 2026-12-09 | 2026-12-10 |
| События роя | 2026-12-10 | 2026-12-10 |
| Клеймы | 2026-12-10 | 2026-12-10 |
| Открытия PR | 2026-12-10 | 2026-12-10 |
| Ревью | 2026-12-10 | 2026-12-10 |
| Слияния | 2026-12-10 | 2026-12-10 |
| Возвраты | 2026-12-10 | 2026-12-10 |
| Перехваты | 2026-12-10 | 2026-12-10 |
| Запросы к участникам | 2026-12-10 | 2026-12-10 |
| Трения | 2026-12-10 | 2026-12-10 |
| Статусы задач | 2026-12-12 | 2026-12-09 |
| Уникальные завершённые задачи | 2026-12-12 | 2026-12-09 |
| Покрытие стоимости по запускам | 2026-12-12 | 2026-12-10 |
| Сводка по этапам | 2026-12-15 | 2026-12-09 |
| Топ моделей и ролей | 2026-12-15 | 2026-12-09 |
| Покрытие токенов по запускам | 2026-12-15 | 2026-12-10 |
| Остановки сессий | 2026-12-15 | 2026-12-09 |
| Парк машин в сводке | 2026-12-15 | 2026-12-09 |
| Счётчики и стоимость T3 Code | 2026-12-16 | 2026-12-10 |
| Разбивка T3 Code по провайдерам | 2026-12-17 | 2026-12-10 |

Формальная приёмка по данным GitHub добавлена 2026-12-16. Дата проверки указана рядом с этапами.

</details>

### 👥 Команда и вклад

| Контрибьютор | Сессии | Задачи (уник. / готово) | Активное время | Доля | Рой (слито / ревью / возвраты) | Основная модель | Профиль |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `o-e-lytvynskyi` | 56 | 433 / 526 | 24h 17m | `███████░░░` 71% | 45 / 35 / 14 | gpt-6.3-astra | [JSON](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 29 | 72 / 72 | 5h 22m | `██░░░░░░░░` 16% | 8 / 58 / 4 | gpt-6.2-sol | [JSON](logs/contributors/cl4uneck.json) |
| `Serafym-lab` | 34 | 108 / 115 | 4h 43m | `█░░░░░░░░░` 14% | 18 / 43 / 11 | gpt-6.2-sol | [JSON](logs/contributors/Serafym-lab.json) |

Доля считается от измеренного времени всех агентов. Уникальные задачи учитываются после завершения. Слияния без профиля в таблице — 2.

### 🎯 Майлстоуны

Этапы идут по [дорожной карте](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md). Дата проверки приёмки в GitHub — `2026-12-17`.

| Этап | Название и ход работ | Формальная приёмка |
| --- | --- | --- |
| M0 | Решения и выбор движка | [Решение от 09.12.2026](https://github.com/cl4uneck/pig-game-development/blob/main/docs/decisions/M0.md) |
| M1a | Можно работать | [Принято 14.12.2026 · #73](https://github.com/cl4uneck/pig-game-development/issues/73) |
| M1b | Полная среда · работы завершены по сообщению владельца от 16.12.2026 | [Приёмка открыта · #99](https://github.com/cl4uneck/pig-game-development/issues/99) |
| M2 | Технические пробы | [Приёмка открыта · #130](https://github.com/cl4uneck/pig-game-development/issues/130) |
| M3 | Kill-тест в greybox | [Приёмка открыта · #142](https://github.com/cl4uneck/pig-game-development/issues/142) |
| M4 | MVP · стадия 1 | [Приёмка открыта · #145](https://github.com/cl4uneck/pig-game-development/issues/145) |
| M5 | Внутренний EA · стадии 1–2 | [Приёмка открыта · #146](https://github.com/cl4uneck/pig-game-development/issues/146) |
| M6 | Релиз 1.0 | [Приёмка открыта · #147](https://github.com/cl4uneck/pig-game-development/issues/147) |

#### Сессии по меткам

Числа показывают записи в журналах. Одна задача может встречаться несколько раз. Сессии с меткой `swarm` могут охватывать несколько этапов.

| Этап | Сессии | Записи задач (готово / всего) | Время | Доля | Ведущая модель |
| --- | --- | --- | --- | --- | --- |
| M0 | 9 | 16 / 18 | 4h 52m | `█░░░░░░░░░` 14% | claude-opus-5.5 |
| M1b | 2 | 7 / 9 | н/д | н/д | gpt-6.3-astra |
| M2 | 7 | 2 / 3 | н/д | н/д | gpt-6.1-sol |
| M4 | 3 | 0 / 0 | н/д | н/д | н/д |

| Служебная или общая метка | Сессии | Записи задач (готово / всего) | Время | Доля | Ведущая модель |
| --- | --- | --- | --- | --- | --- |
| audit | 1 | 1 / 1 | 24m | `░░░░░░░░░░` 1% | gpt-6.3-astra |
| feedback-proposal | 1 | 0 / 1 | н/д | н/д | gpt-6.3-astra |
| skills-roles | 1 | 0 / 1 | н/д | н/д | gpt-6.2-sol |
| SW | 8 | 32 / 43 | н/д | н/д | gpt-6.1-terra |
| swarm | 87 | 655 / 791 | 29h 5m | `████████░░` 85% | gpt-6.1-terra |

### 🐝 Поток роя и качество

| Показатель | Значение | Детали |
| --- | --- | --- |
| События роя | 3252 | Клеймы 650 · слияния 73 · ревью 136 |
| Возвраты | 43 | 23% открытых PR |
| claim → PR | Медиана 11m | p90 35m · n = 67 |
| PR → 1-е ревью | Медиана 1h 54m | p90 21h 54m · n = 39 |
| ревью → merge | Медиана 4s | p90 54m · n = 64 |
| claim → merge | Медиана 46m | p90 22h 18m · n = 65 |
| needs-human | 7 | 97% слияний без эскалации |
| Конкуренция | Перехваты 6 | Проиграно гонок 33 · очищено stale 364 · групп трений 36 |
| Параллельные тесты | 176 из 181 задач с тестами (97%) | 10253/10258 наборов пройдено · no-fail-fast 176 из 181 |
| Остановки сессий | 114 | done 85 · queue-empty 15 · quota 13 · needs-human-only 1 |

### 🤖 Модели и роли по журналам сессий

#### Топ моделей *(по запускам)*

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `gpt-6.1-terra` | 177 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.3-astra` | 163 | 28m | `░░░░░░░░░░` 1% | н/д |
| `claude-sonnet-5.5` | 140 | 11h 51m | `███░░░░░░░` 34% | ~$19.77+ (38/140) |
| `claude-opus-5.5` | 99 | 10h 23m | `███░░░░░░░` 30% | ~$318.49+ (61/99) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `gemini-4-hydrogen` | 78 | 31m | `░░░░░░░░░░` 2% | н/д |

#### Топ ролей субагентов *(по запускам)*

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 165 | 6h 26m | `██░░░░░░░░` 19% |
| `tool-engineer` | 141 | 6h 42m | `██░░░░░░░░` 20% |
| `build-runner` | 93 | 3h 17m | `█░░░░░░░░░` 10% |
| `code-reviewer` | 65 | 3h 53m | `█░░░░░░░░░` 11% |
| `researcher` | 64 | 3h 21m | `█░░░░░░░░░` 10% |
| `gameplay-programmer` | 60 | 1h 3m | `░░░░░░░░░░` 3% |

### Расход токенов

С 16.12.2026 для участника с измеренными ходами T3 Code берём счётчики провайдера, для остальных — журналы сессий. У каждого участника один источник.

`cl4uneck` · `m-da56aea9829f` · 2026-12-10 — 2026-12-17 UTC · тарифы T3 от 2026-12-17. Для deepseek-v4.1-flash, muse-ember-1.1 взяты ставки проекта от 2026-12-12.

| Контрибьютор | Источник | Input | Cached (hit %) | Output | Всего | API-оценка | Покрытие / точность |
|---|---|---:|---:|---:|---:|---:|---|
| `cl4uneck` | T3 Code | 2 059 094 768 | 1 982 279 847 (96%) | 11 849 351 | 2 070 944 119 | ~$639.43+ (1768/1827) | 1768/1827 · 111 част. |
| `o-e-lytvynskyi` | Журналы · нет снимка T3 | 69 089 711 | 60 210 118 (95% из 63 358 397) | 2 593 176 | 71 682 887 | ~$338.29+ (100/667) | 100/667 · смешанная |
| `Serafym-lab` | Журналы · нет снимка T3 | 885 549 | 828 032 (94%) | 6 289 | 891 838 | ~$1.45+ (1/122) | 1/122 · оценка |
| **Итого** | T3 Code | 2 059 094 768 | 1 982 279 847 (96%) | 11 849 351 | 2 070 944 119 | ~$639.43+ (1768/1827) | 1768/1827 · 111 част. |
| **Итого** | Журналы | 69 975 260 | 61 038 150 (95% из 64 243 946) | 2 599 465 | 72 574 725 | ~$339.74+ (101/789) | 101/789 · смешанная |

T3 Code считает ходы агентов и субагентов с данными / все окончившиеся ходы. «част.» — ходы с неполными счётчиками. Журналы считают запуски. Cached уже входит в Input, reasoning — в Output. API показывает расчётный эквивалент в USD. Оценка по базовым ставкам не отражает списания по подпискам и бесплатным квотам. Знак + означает неполные данные. При неизвестном тарифе токены учитываются без цены.

#### Провайдеры T3 Code по участникам и машинам

С 17.12.2026 показаны также выключенные и архивные подключения. Статус относится к моменту снимка. Номера различают подключения на одной машине. Первая дата — первый измеренный ход в этом снимке, в том числе исторический.

| Участник · машина | Провайдер | Состояние | Первые данные UTC | Input | Cached | Output | Всего | API-оценка | Ходы |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| `cl4uneck` · `m-da56aea9829f` | Antigravity 1 | выключен | 2026-12-13 | 359 401 225 | 345 559 833 (96%) | 2 577 430 | 361 978 655 | ~$110.56+ (297/306) | 297/306 · 13 част. |
| `cl4uneck` · `m-da56aea9829f` | Antigravity 2 | включён | 2026-12-11 | 306 948 644 | 297 655 885 (97%) | 1 451 335 | 308 399 979 | ~$91.39+ (179/181) | 179/181 · 4 част. |
| `cl4uneck` · `m-da56aea9829f` | Antigravity 3 | выключен | 2026-12-14 | 126 120 478 | 119 740 682 (95%) | 903 384 | 127 023 862 | ~$47.61+ (259/289) | 259/289 · 5 част. |
| `cl4uneck` · `m-da56aea9829f` | Claude 1 | выключен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | Codex 1 | выключен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | Codex 2 | включён | 2026-12-10 | 407 343 393 | 393 712 114 (97%) | 1 776 871 | 409 120 264 | ~$148.02+ (285/286) | 285/286 · 21 част. |
| `cl4uneck` · `m-da56aea9829f` | Codex 3 | выключен | 2026-12-10 | 654 130 472 | 630 844 045 (96%) | 3 053 272 | 657 183 744 | ~$225.25+ (591/592) | 591/592 · 22 част. |
| `cl4uneck` · `m-da56aea9829f` | Cursor 1 | статус неизвестен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | FX 1 | статус неизвестен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | FreeInference 1 | включён | 2026-12-14 | 59 344 388 | 54 303 216 (92%) | 1 124 142 | 60 468 530 | ~$4.80+ (72/79) | 72/79 · 23 част. |
| `cl4uneck` · `m-da56aea9829f` | Kiro 1 | статус неизвестен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | Muse 1 | статус неизвестен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | OpenCode 1 | выключен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | OpenRouter 1 | выключен | 2026-12-11 | 12 456 241 | 11 599 688 (93%) | 165 622 | 12 621 863 | ~$0.85+ (12/15) | 12/15 · 6 част. |
| `cl4uneck` · `m-da56aea9829f` | Pi 1 | статус неизвестен | н/д | н/д | н/д | н/д | н/д | н/д | нет ходов |
| `cl4uneck` · `m-da56aea9829f` | Pi Packet 1 | выключен | 2026-12-11 | 133 349 927 | 128 864 384 (97%) | 797 295 | 134 147 222 | ~$10.95+ (73/79) | 73/79 · 17 част. |

<details><summary>По моделям T3 Code</summary>

| Модель | Input | Cached | Output | Всего | API-оценка | Ходы |
|---|---:|---:|---:|---:|---:|---|
| gemini-4-neon | 700 626 301 | 680 418 575 (97%) | 3 575 974 | 704 202 275 | ~$216.33+ (618/635) | 618/635 · 9 част. |
| gpt-6.3-astra | 372 042 669 | 365 199 505 (98%) | 1 229 435 | 373 272 104 | ~$250.00+ (199/199) | 199/199 · 15 част. |
| gpt-6.2-sol | 350 103 356 | 337 422 080 (96%) | 1 842 942 | 351 946 298 | ~$77.53+ (193/193) | 193/193 · 14 част. |
| gpt-6.1-terra | 235 393 941 | 224 349 432 (95%) | 1 147 821 | 236 541 762 | ~$28.00+ (324/324) | 324/324 · 11 част. |
| deepseek-v4.1-flash | 163 798 338 | 156 261 120 (95%) | 1 149 557 | 164 947 895 | ~$14.01+ (95/107) | 95/107 · 22 част. |
| gemini-4-hydrogen | 77 984 998 | 70 398 946 (90%) | 1 156 951 | 79 141 949 | ~$25.34+ (90/111) | 90/111 · 9 част. |
| gpt-6-luna | 76 256 369 | 70 599 926 (93%) | 517 958 | 76 774 327 | ~$1.53+ (143/145) | 143/145 · 3 част. |
| deepseek-v4-flash | 27 079 763 | 25 190 400 (93%) | 749 372 | 27 829 135 | ~$1.62+ (48/50) | 48/50 · 17 част. |
| gpt-6.2-astra | 24 324 929 | 23 963 904 (99%) | 61 410 | 24 386 339 | ~$14.93 (12/12) | 12/12 · 0 част. |
| muse-ember-1.1 | 14 272 455 | 13 315 768 (93%) | 188 130 | 14 460 585 | ~$0.97+ (14/16) | 14/16 · 7 част. |
| claude-sonnet-5-5 | 10 900 936 | 9 520 020 (87%) | 168 492 | 11 069 428 | ~$5.40+ (25/28) | 25/28 · 3 част. |
| gpt-6.1-sol | 3 352 601 | 3 021 312 (90%) | 30 577 | 3 383 178 | ~$1.27 (5/5) | 5/5 · 0 част. |
| claude-opus-5-5 | 2 958 112 | 2 618 859 (89%) | 30 732 | 2 988 844 | ~$2.50+ (2/2) | 2/2 · 1 част. |

По нативным журналам восстановлено ходов Codex — 9, Pi — 73, OpenCode — 1. Без счётчиков — 59.

</details>

<details><summary>Сбор T3 Code по участникам с 17.12.2026</summary>

Снимок можно передать отдельно или вместе с журналом. В последнем столбце показана только попытка в завершённой сессии. Отсутствие снимка не означает нулевой расход.

| Участник | Машин со снимком | Последний ход, UTC | Последняя попытка в журнале, UTC |
| --- | --- | --- | --- |
| `Serafym-lab` | 0 | н/д | нет записи о сборе |
| `cl4uneck` | 1 | 2026-12-17 | нет записи о сборе |
| `o-e-lytvynskyi` | 0 | н/д | нет записи о сборе |

</details>

### 🖥️ Парк машин

| Машина | ОС / Arch | CPU / RAM | Unity-слоты | Статус |
| --- | --- | --- | --- | --- |
| o-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-09 |
| s-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-11 |
| c-win | Windows 10 Домашняя / AMD64 | Intel Core i5-9400F / 16 ГБ | 1 | Опись 2026-12-13 |

<details><summary><b>🛠️ Реестр инструментов, скиллов и ролей</b> (162)</summary>

#### Скиллы

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `continue-work` | `home` | 170 | 2 | 2026-12-16 |
| `parallel-qa-run` | `home` | 105 | 2 | 2026-12-16 |
| `pig-game-project` | `home` | 59 | 2 | 2026-12-16 |
| `orchestration-audit` | `home` | 28 | 2 | 2026-12-14 |
| `unity-safe-edit` | `home` | 22 | 1 | 2026-12-16 |
| `workflow-authoring` | `home` | 22 | 1 | 2026-12-11 |
| `localization` | `home` | 13 | 2 | 2026-12-16 |
| `dev-analytics` | `home` | 12 | 1 | 2026-12-16 |
| `library-maintenance` | `home` | 11 | 2 | 2026-12-16 |
| `task-delegation` | `home` | 4 | 2 | 2026-12-11 |
| `model-prop` | `home` | 3 | 1 | 2026-12-14 |
| `t3-delegation` | `external` | 3 | 1 | 2026-12-14 |
| `machine-inventory` | `home` | 2 | 2 | 2026-12-12 |
| `t3-hand-in-pr` | `external` | 2 | 1 | 2026-12-14 |
| `checkpoint-handoff` | `home` | 1 | 1 | 2026-12-09 |
| `milestone-kickoff` | `home` | 1 | 1 | 2026-12-09 |
| `skill-creator` | `external` | 1 | 1 | 2026-12-14 |
| `t3-checkpoint-handoff` | `external` | 1 | 1 | 2026-12-12 |

#### Субагенты

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `pr-reviewer` | `home` | 165 | 3 | 2026-12-17 |
| `tool-engineer` | `home` | 141 | 3 | 2026-12-17 |
| `build-runner` | `home` | 96 | 3 | 2026-12-16 |
| `code-reviewer` | `home` | 68 | 3 | 2026-12-15 |
| `researcher` | `home` | 65 | 3 | 2026-12-16 |
| `gameplay-programmer` | `home` | 61 | 3 | 2026-12-16 |
| `operational-worker` | `external` | 50 | 1 | 2026-12-16 |
| `qa-tester` | `home` | 49 | 3 | 2026-12-16 |
| `game-designer` | `home` | 25 | 3 | 2026-12-14 |
| `library-supervisor` | `home` | 25 | 3 | 2026-12-16 |
| `tech-writer` | `home` | 21 | 1 | 2026-12-16 |
| `netcode-programmer` | `home` | 11 | 2 | 2026-12-16 |
| `operations-worker` | `external` | 8 | 1 | 2026-12-16 |
| `operations` | `external` | 7 | 1 | 2026-12-16 |
| `debugger` | `home` | 6 | 3 | 2026-12-11 |
| `ops-worker` | `external` | 6 | 1 | 2026-12-16 |
| `ui-ux-programmer` | `home` | 4 | 1 | 2026-12-16 |
| `operational` | `external` | 3 | 1 | 2026-12-16 |
| `ops` | `external` | 3 | 1 | 2026-12-16 |
| `qa` | `external` | 3 | 1 | 2026-12-16 |
| `test` | `external` | 3 | 1 | 2026-12-16 |
| `worker` | `external` | 3 | 2 | 2026-12-15 |
| `implementation` | `external` | 2 | 2 | 2026-12-15 |
| `level-designer` | `external` | 2 | 1 | 2026-12-14 |
| `recorder` | `external` | 2 | 1 | 2026-12-14 |
| `simulation-programmer` | `external` | 2 | 1 | 2026-12-16 |
| `standalone_runner` | `external` | 2 | 1 | 2026-12-14 |
| `3d-artist` | `home` | 1 | 1 | 2026-12-14 |
| `developer` | `external` | 1 | 1 | 2026-12-16 |
| `general` | `external` | 1 | 1 | 2026-12-15 |
| `integrator` | `external` | 1 | 1 | 2026-12-14 |
| `operational-analyst` | `external` | 1 | 1 | 2026-12-15 |
| `qa-engineer` | `external` | 1 | 1 | 2026-12-16 |
| `reviewer` | `external` | 1 | 1 | 2026-12-16 |
| `security-reviewer` | `external` | 1 | 1 | 2026-12-16 |
| `sim-programmer` | `external` | 1 | 1 | 2026-12-16 |
| `sw-rev` | `external` | 1 | 1 | 2026-12-16 |
| `tech-artist` | `home` | 1 | 1 | 2026-12-14 |

#### Инструменты

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `git` | `external` | 235 | 3 | 2026-12-16 |
| `gh` | `external` | 214 | 3 | 2026-12-16 |
| `tools/swarm_claim.py` | `home` | 126 | 2 | 2026-12-16 |
| `tools/parallel_test_runner.py` | `home` | 121 | 3 | 2026-12-16 |
| `tools/t3_limits.py` | `home` | 106 | 1 | 2026-12-16 |
| `tools/swarm_queue.py` | `home` | 102 | 2 | 2026-12-16 |
| `bash` | `external` | 85 | 2 | 2026-12-12 |
| `python` | `external` | 81 | 3 | 2026-12-16 |
| `tools/log_session.py` | `home` | 81 | 3 | 2026-12-16 |
| `read` | `external` | 52 | 1 | 2026-12-12 |
| `dotnet` | `external` | 42 | 2 | 2026-12-16 |
| `tools/unity_meta_check.py` | `home` | 39 | 2 | 2026-12-16 |
| `edit` | `external` | 37 | 1 | 2026-12-12 |
| `write` | `external` | 37 | 1 | 2026-12-10 |
| `tools/swarm_seed.py` | `home` | 36 | 1 | 2026-12-16 |
| `tools/supervisor_sync.py` | `home` | 33 | 3 | 2026-12-16 |
| `unittest` | `external` | 31 | 3 | 2026-12-16 |
| `rg` | `external` | 30 | 2 | 2026-12-16 |
| `tools/checks/unity_gate.py` | `home` | 25 | 1 | 2026-12-16 |
| `tools/checks/unity_proof_privacy.py` | `home` | 20 | 1 | 2026-12-16 |
| `tools/merge` | `home` | 19 | 3 | 2026-12-11 |
| `tools/check` | `home` | 18 | 1 | 2026-12-16 |
| `tools/harness/test_gate.py` | `home` | 14 | 1 | 2026-12-16 |
| `tools/install-agent-guards` | `home` | 14 | 2 | 2026-12-16 |
| `pull_request_read` | `external` | 13 | 2 | 2026-12-16 |
| `unity_slots.py` | `home` | 10 | 1 | 2026-12-16 |
| `ci_logs` | `external` | 9 | 1 | 2026-12-16 |
| `tools/unity_slot.py` | `home` | 8 | 1 | 2026-12-16 |
| `tools/harness/run_gate.py` | `home` | 7 | 2 | 2026-12-16 |
| `unity` | `external` | 7 | 2 | 2026-12-16 |
| `websearch` | `external` | 7 | 1 | 2026-12-12 |
| `jq` | `external` | 6 | 2 | 2026-12-14 |
| `curl` | `external` | 5 | 2 | 2026-12-16 |
| `merge_inventory.py` | `home` | 5 | 2 | 2026-12-14 |
| `tools/harness/stop_gate.py` | `home` | 5 | 2 | 2026-12-16 |
| `tools/loc/import_strings.py` | `home` | 5 | 1 | 2026-12-16 |
| `whoami.py` | `home` | 5 | 2 | 2026-12-16 |
| `tools/contributor.py` | `home` | 4 | 1 | 2026-12-16 |
| `tools/dev_analytics.py` | `home` | 4 | 1 | 2026-12-16 |
| `actionlint` | `external` | 3 | 2 | 2026-12-16 |
| `blender` | `external` | 3 | 2 | 2026-12-14 |
| `exec_command` | `external` | 3 | 1 | 2026-12-11 |
| `ps` | `external` | 3 | 1 | 2026-12-14 |
| `tools/swarm_lib.py` | `home` | 3 | 1 | 2026-12-16 |
| `tools/timer.py` | `home` | 3 | 1 | 2026-12-11 |
| `cmp` | `external` | 2 | 1 | 2026-12-11 |
| `grep` | `external` | 2 | 1 | 2026-12-12 |
| `pytest` | `external` | 2 | 2 | 2026-12-14 |
| `read_issue` | `external` | 2 | 1 | 2026-12-14 |
| `sysctl` | `external` | 2 | 1 | 2026-12-14 |
| `tools/loc/check_strings.py` | `home` | 2 | 1 | 2026-12-16 |
| `tools/log_trim.py` | `home` | 2 | 1 | 2026-12-14 |
| `tools/migrate/migrate_toolkit.py` | `home` | 2 | 1 | 2026-12-13 |
| `tools/recount/m3_fork.py` | `home` | 2 | 1 | 2026-12-14 |
| `tools/recount/recount.py` | `home` | 2 | 1 | 2026-12-16 |
| `tools/tests/redgreen.py` | `home` | 2 | 1 | 2026-12-16 |
| `tools/tests/test_accept.py` | `home` | 2 | 1 | 2026-12-16 |
| `webfetch` | `external` | 2 | 1 | 2026-12-10 |
| `apply_patch` | `external` | 1 | 1 | 2026-12-14 |
| `check-runs)` | `external` | 1 | 1 | 2026-12-16 |
| `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `comment_on_issue` | `external` | 1 | 1 | 2026-12-14 |
| `depth` | `external` | 1 | 1 | 2026-12-14 |
| `df` | `external` | 1 | 1 | 2026-12-14 |
| `dotnet-test` | `external` | 1 | 1 | 2026-12-16 |
| `dotnet:external` | `external` | 1 | 1 | 2026-12-16 |
| `gh_api_graphql` | `external` | 1 | 1 | 2026-12-16 |
| `git:external` | `external` | 1 | 1 | 2026-12-16 |
| `graphql` | `external` | 1 | 1 | 2026-12-16 |
| `guard_bash` | `external` | 1 | 1 | 2026-12-11 |
| `lsof` | `external` | 1 | 1 | 2026-12-14 |
| `machine-inventory` | `external` | 1 | 1 | 2026-12-14 |
| `main_audit.py` | `external` | 1 | 1 | 2026-12-10 |
| `memory_pressure` | `external` | 1 | 1 | 2026-12-14 |
| `merge-queue` | `external` | 1 | 1 | 2026-12-14 |
| `mine` | `external` | 1 | 1 | 2026-12-14 |
| `next` | `external` | 1 | 1 | 2026-12-14 |
| `nl` | `external` | 1 | 1 | 2026-12-14 |
| `npm` | `external` | 1 | 1 | 2026-12-11 |
| `quota_check` | `external` | 1 | 1 | 2026-12-11 |
| `review-queue` | `external` | 1 | 1 | 2026-12-14 |
| `set_issue_state` | `external` | 1 | 1 | 2026-12-14 |
| `shasum` | `external` | 1 | 1 | 2026-12-14 |
| `sips` | `external` | 1 | 1 | 2026-12-11 |
| `swarm_claim.py(github)` | `external` | 1 | 1 | 2026-12-16 |
| `swarm_lib.emit_event` | `external` | 1 | 1 | 2026-12-14 |
| `system-readonly` | `external` | 1 | 1 | 2026-12-14 |
| `t3_thread_read` | `external` | 1 | 1 | 2026-12-10 |
| `tools/assets/checks/glb_lint.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/assets/checks/gltf_validate.js` | `home` | 1 | 1 | 2026-12-14 |
| `tools/audio/coverage.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/ci_cost.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/content/lint_content.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/loc/check_runtime_trace.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/loc/compare_projection.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/narrative/lint_event.py` | `home` | 1 | 1 | 2026-12-15 |
| `tools/recount/coop_cost.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/swarm_github_setup.py` | `home` | 1 | 1 | 2026-12-09 |
| `tools/swarm_snapshot.py` | `home` | 1 | 1 | 2026-12-16 |
| `tools/swarm_stats.py` | `home` | 1 | 1 | 2026-12-11 |
| `tools/t3_route.py` | `home` | 1 | 1 | 2026-12-14 |
| `tools/worktree_guard.py` | `home` | 1 | 1 | 2026-12-12 |
| `uv` | `external` | 1 | 1 | 2026-12-11 |
| `vm_stat` | `external` | 1 | 1 | 2026-12-14 |
| `web` | `external` | 1 | 1 | 2026-12-10 |
| `write_stdin` | `external` | 1 | 1 | 2026-12-11 |

</details>

<details><summary><b>📋 Журнал задач и запусков · 30</b> (из 867)</summary>

Внутри одной даты записи идут в обратном порядке чтения журналов. Время запуска в них не указано.

| Дата | Задача | Статус | Автор | Модель (effort) | Время | Ресурсы | API-оценка |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-17 | `M4-TOOLS-NIGHT-BATCH-DRIVER` Ночной драйвер прогона 5000 сидов M4 | 🔄 `in_review` | o-e-lytvynskyi | `claude-sonnet-5.5` (`medium`) | — | tool-engineer | н/д |
| 2026-12-17 | `PR-1483-review` Review PR #1483 (SW-STATS-REFRESH) | ✅ `done` | o-e-lytvynskyi | `claudeagent/claude-opus-5-5` (`medium`) | — | pr-reviewer | н/д |
| 2026-12-17 | `SW-WORKTREE-CLEANUP` Безопасная очистка worktree и game/Library | ✅ `done` | o-e-lytvynskyi | `claude-sonnet-5.5` (`medium`) | — | tool-engineer | н/д |
| 2026-12-17 | `SW-CI-PYTHON-DOTNET-SDK` Установить SDK из global.json перед checks / python | ✅ `done` | o-e-lytvynskyi | `claude-sonnet-5.5` (`low`) | — | tool-engineer | н/д |
| 2026-12-16 | `SW-CLOSE` Завершение сессии по просьбе пользователя (шаг 7) | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | — | н/д |
| 2026-12-16 | `SW-QA-1481` Проверка приватности #1481 | ✅ `done` | o-e-lytvynskyi | `claude-sonnet-5.5` (`low`) | — | test | н/д |
| 2026-12-16 | `B4.4.1` Доставка PR #1485: Unity proof для #1358 | ✅ `done` | o-e-lytvynskyi | `sonnet` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `M3-SIM-WORKER-RUNTIME-STEP` Доставка PR #1480: чистый Unity proof | ✅ `done` | o-e-lytvynskyi | `claude-sonnet-5.5` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `SW-WORKTREE-CLEANUP` Checkpoint #1401 (только заявка, без кода) | ⚠️ `paused` | o-e-lytvynskyi | `claude-sonnet-5.5` (`medium`) | — | tool-engineer | н/д |
| 2026-12-16 | `M4-SIM-SAVE-LINEAGE-MIGRATE` Unity gate, sanitized proof archive, PR #1478 and in-review… | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | 8m | build-runner, tools/checks/unity_gate.py, tools/checks/unity_proof_privacy.py, tools/swarm_claim.py +1 | н/д |
| 2026-12-16 | `SW-CI-1477` CI разбор run 49919685308 job 153854668457 @8d83702 | ✅ `done` | o-e-lytvynskyi | `claude-sonnet-5.5` (`low`) | — | qa-tester | н/д |
| 2026-12-16 | `QA-1474-CI-FULL` QA-1474-CI-FULL: t3_limits and CI logs 153852080388/1538453… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`low`) | — | qa-tester | н/д |
| 2026-12-16 | `M3-SIM-LITTER-START` Unity gate, sanitized proof archive, PR #1477 for #1451 | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | 9m | build-runner, tools/checks/unity_gate.py, tools/checks/unity_proof_privacy.py, tools/swarm_claim.py +1 | н/д |
| 2026-12-16 | `SW-STATUS-1401` Исправление no_status для #1401 (SW-WORKTREE-CLEANUP) | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | ops | н/д |
| 2026-12-16 | `QA-1474-PROOF` Проверка фильтра unity_proof_privacy на локальных отчётах #… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | qa-tester, tools/checks/unity_proof_privacy.py, tools/t3_limits.py, tools/log_session.py | н/д |
| 2026-12-16 | `SW-CI-1476` Check CI logs for PR #1476 and #1439 status | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`low`) | — | qa-tester | н/д |
| 2026-12-16 | `SW-UNITY-PROOF-REDACTION` Доработка unity_proof_privacy.py: next-line значения licens… | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | tool-engineer, tools/swarm_claim.py, tools/parallel_test_runner.py, tools/check +1 | н/д |
| 2026-12-16 | `M3-SIM-SNOUT-HOLD-GATE` Unity gate и PR для SnoutHoldControllerGate (#1450) | 🔄 `in_review` | o-e-lytvynskyi | `sonnet` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `SW-STATUS` Проверка лимитов antigravity и статусов #1401, #1472, #113 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | ops | н/д |
| 2026-12-16 | `SW-QUEUE-2` Второй проход SW-QUEUE и фиксация итога ревью #1468–1471 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | ops-worker | н/д |
| 2026-12-16 | `SW-CI-1474` SW-CI-1474: t3_limits, ci_logs PR #1474, issue #1439 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`low`) | — | qa-tester | н/д |
| 2026-12-16 | `1454` M4-SIM-SAVE-ALIAS-MIGRATE unity_gate + PR #1475 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `B4.4.1` Поддержать полный LayoutDescriptor v1 в load и validate Tes… | 🔄 `in_progress` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | parallel-qa-run, gameplay-programmer, tools/parallel_test_runner.py, tools/unity_meta_check.py | н/д |
| 2026-12-16 | `PR-1473` Ревью cl4uneck/pig-game-development#1473 @5f40bbeb (M3-SIM-… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | continue-work, pr-reviewer, tools/t3_limits.py, tools/log_session.py +2 | н/д |
| 2026-12-16 | `SW-UNITY-PROOF-REDACTION` Скрывать значения Unity licensing в unity_proof_privacy.py | 🔄 `in_review` | o-e-lytvynskyi | `claude-opus-5.5` (`high`) | — | tool-engineer | н/д |
| 2026-12-16 | `SW-SLICE` Шаг 6 continue-work: проверка очереди и нарезка SW-SLICE #17 | ⚠️ `skipped` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | researcher | н/д |
| 2026-12-16 | `QA-SAVE-COMPAT` QA-SAVE-COMPAT: SaveLineagePipeline (#1453) and SaveAliasPi… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | qa-tester, git, dotnet, tools/t3_limits.py | н/д |
| 2026-12-16 | `M3-SIM-PHASE-EVENT-COMMIT` Запускать события фермы по границам фаз без повтора пропуще… | 🔄 `in_progress` | o-e-lytvynskyi | `claude-opus-5.5` (`high`) | — | parallel-qa-run, gameplay-programmer, dotnet, tools/unity_meta_check.py +2 | н/д |
| 2026-12-16 | `PR-1470` Ревью cl4uneck/pig-game-development#1470 @b3ec8690 (B2b.2) | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | continue-work, pr-reviewer, tools/t3_limits.py, tools/log_session.py | н/д |
| 2026-12-16 | `PR-1471-review` PR-1471 review (M3-SIM-HOST-DAYCLOCK-BIND) | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | continue-work, pr-reviewer | н/д |

</details>

<details><summary><b>📊 Полная аналитика: модели, роли, статусы, эффективность роя и трения</b></summary>

Стоимость и эффективность в этом разделе рассчитаны только по журналам сессий.

#### Все модели

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `gpt-6.1-terra` | 177 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.3-astra` | 163 | 28m | `░░░░░░░░░░` 1% | н/д |
| `claude-sonnet-5.5` | 140 | 11h 51m | `███░░░░░░░` 34% | ~$19.77+ (38/140) |
| `claude-opus-5.5` | 99 | 10h 23m | `███░░░░░░░` 30% | ~$318.49+ (61/99) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `gemini-4-hydrogen` | 78 | 31m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.1-sol` | 36 | 1h 28m | `░░░░░░░░░░` 4% | н/д |
| `gpt-6-luna` | 22 | 33m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.2-astra` | 10 | 23m | `░░░░░░░░░░` 1% | н/д |
| `mistral/zai-glm-5-3-flash-vibe-free` | 7 | 15m | `░░░░░░░░░░` 1% | н/д |
| `terra` | 7 | н/д | н/д | н/д |
| `deepseek-v4.1-flash-free` | 6 | 15m | `░░░░░░░░░░` 1% | н/д |
| `pending` | 6 | н/д | н/д | н/д |
| `deepseek-v4.1-flash-1017` | 5 | 29m | `░░░░░░░░░░` 1% | н/д |
| `astra` | 3 | 16m | `░░░░░░░░░░` 1% | н/д |
| `claude-fable-5.2` | 3 | 1h 57m | `█░░░░░░░░░` 6% | н/д |
| `qoder/efficient` | 3 | 16m | `░░░░░░░░░░` 1% | н/д |
| `claude-haiku-5.5` | 2 | 33s | `░░░░░░░░░░` <1% | ~$0.04+ (1/2) |
| `sonnet` | 2 | н/д | н/д | н/д |
| `unassigned` | 2 | н/д | н/д | н/д |
| `claudeagent/claude-opus-5-5` | 1 | н/д | н/д | н/д |
| `codex` | 1 | н/д | н/д | н/д |
| `gemini-4-hydrogen-(low)` | 1 | н/д | н/д | н/д |
| `gemini-4-neon` | 1 | н/д | н/д | н/д |
| `openrouter/meta/muse-ember-1.1:free` | 1 | 5m | `░░░░░░░░░░` <1% | н/д |

#### Все роли субагентов

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 165 | 6h 26m | `██░░░░░░░░` 19% |
| `tool-engineer` | 141 | 6h 42m | `██░░░░░░░░` 20% |
| `build-runner` | 93 | 3h 17m | `█░░░░░░░░░` 10% |
| `code-reviewer` | 65 | 3h 53m | `█░░░░░░░░░` 11% |
| `researcher` | 64 | 3h 21m | `█░░░░░░░░░` 10% |
| `gameplay-programmer` | 60 | 1h 3m | `░░░░░░░░░░` 3% |
| `operational-worker` | 50 | н/д | н/д |
| `qa-tester` | 49 | 50m | `░░░░░░░░░░` 2% |
| `game-designer` | 25 | 51m | `░░░░░░░░░░` 3% |
| `library-supervisor` | 25 | 20m | `░░░░░░░░░░` 1% |
| `tech-writer` | 21 | 1h 18m | `░░░░░░░░░░` 4% |
| `netcode-programmer` | 11 | н/д | н/д |
| `operations-worker` | 8 | н/д | н/д |
| `operations` | 7 | н/д | н/д |
| `ops-worker` | 6 | н/д | н/д |
| `debugger` | 5 | 30m | `░░░░░░░░░░` 1% |
| `ui-ux-programmer` | 4 | н/д | н/д |
| `operational` | 3 | н/д | н/д |
| `ops` | 3 | н/д | н/д |
| `qa` | 3 | н/д | н/д |
| `standalone_runner` | 3 | н/д | н/д |
| `implementation` | 2 | 2m | `░░░░░░░░░░` <1% |
| `level-designer` | 2 | н/д | н/д |
| `simulation-programmer` | 2 | н/д | н/д |
| `test` | 2 | н/д | н/д |
| `worker` | 2 | н/д | н/д |
| `3d-artist` | 1 | н/д | н/д |
| `developer` | 1 | н/д | н/д |
| `general` | 1 | н/д | н/д |
| `integrator` | 1 | н/д | н/д |
| `operational-analyst` | 1 | н/д | н/д |
| `qa-engineer` | 1 | н/д | н/д |
| `recorder` | 1 | н/д | н/д |
| `reviewer` | 1 | н/д | н/д |
| `security-reviewer` | 1 | н/д | н/д |
| `sim-programmer` | 1 | н/д | н/д |
| `sw-rev` | 1 | н/д | н/д |
| `tech-artist` | 1 | н/д | н/д |
| `операционный воркер` | 1 | н/д | н/д |

#### Статусы задач

| Статус | Записи | Доля |
| --- | --- | --- |
| done | 713 | 82% |
| in_review | 58 | 7% |
| in_progress | 33 | 4% |
| claimed | 31 | 4% |
| blocked | 15 | 2% |
| partial | 7 | 1% |
| cancelled | 2 | <1% |
| skipped | 2 | <1% |
| paused | 2 | <1% |
| declined | 1 | <1% |
| preflight | 1 | <1% |
| no_go | 1 | <1% |
| needs_human | 1 | <1% |

Уникальность считаем по завершённым `task_id` без учёта регистра. Ревью и доработки с отдельным ID считаются отдельно.

Среднее время на завершённую запись — `6m` (измерено 316/713).

Средняя стоимость запуска с известной стоимостью — `$3.36` (101/867, точных 21, оценочных 80). Тарифы в `tools/pricing.json`.

#### Эффективность роя

Токены и API за сессии роя делим на число слияний участника. В скобках указано покрытие запусков.

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | Медиана цикла | Токены / задачу | API / задачу |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Serafym-lab` | 271 | 18 | 43 | 11 | 1 | 2h 7m | 49 547 (1/122) | ~$0.08+ (1/122) |
| `alice` | 6 | 2 | 0 | 2 | 0 | 20h 59m | н/д | н/д |
| `bob` | 1 | 0 | 0 | 0 | 2 | — | н/д | н/д |
| `carol` | 1 | 0 | 0 | 0 | 1 | — | н/д | н/д |
| `cl4uneck` | 68 | 8 | 58 | 4 | 0 | 4h 36m | н/д | н/д |
| `o-e-lytvynskyi` | 303 | 45 | 35 | 14 | 2 | 32m | 1 592 953 (100/666) | ~$7.52+ (100/666) |
| `unknown` | 0 | 0 | 0 | 12 | 0 | — | н/д | н/д |

#### Частые трения

| Тип | Где | События | Сессии | Минуты | Последний случай |
| --- | --- | --- | --- | --- | --- |
| rule | file_zone_conflict | 7 | 6 | 47 | #291: зона tools/swarm_queue.py блокирует #304 (prio 1) до слияния PR… |
| tool | tools/log_session.py | 5 | 5 | 15 | init создал неотслеживаемый JSON в основном checkout main и заблокиро… |
| skill | .agents/skills/continue-work/SKILL.md | 4 | 4 | 18 | шаг 1.8: log_session.py init из основного checkout кладёт лог в logs/… |
| env | tools/install-agent-guards | 2 | 2 | 4 | Codex subagents running install-agent-guards --check inside old-branc… |
| tool | tools/worktree_guard.py | 2 | 2 | 15 | Path.write_text(..., newline="\n") breaks macOS system python3 3.9.6… |
| tool | .claude/hooks/guard.sh | 2 | 1 | 8 | хук блокирует составную команду, где git push origin task/... стоит р… |
| tool | tools/merge | 2 | 2 | 7 | base#33: одобренный K0 не сливается из-за расхождения префикса модели… |
| env | tools/t3_limits.py | 2 | 2 | 6 | [локальный путь скрыт] |
| rule | tools/swarm_config.json | 1 | 1 | 30 | Пределы 5 PR и 3 клейма остановили взятие задач, когда ревьюить было… |
| tool | tests/test_merge.py | 1 | 1 | 21 | tools/merge --full-gate timed out at 1200s on Windows solely on test_… |

Лимиты параллельности по `tools/team_config.json`: майлстоуны: без предела (снят); таски на участника: без предела (снят); до 6 субагентов на сессию; открытые PR на участника: без предела (снят); см. `docs/swarm/calibration.md`

</details>
<!-- STATS:END -->
