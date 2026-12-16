# Pig Game Development (**180 DAYS**)

Репозиторий разработки кооперативной 3D-игры **180 DAYS** на Unity.

- **Правила оркестрации (точка входа для агентов):** [AGENTS.md](AGENTS.md)
- **Библиотека-навигатор и таблица шаблонов:** [library.md](library.md)
- **Команда гейм-студии (субагенты):** [subagents.md](subagents.md)
- **Скиллы и встроенные тулзы:** [skills.md](skills.md)
- **База знаний проекта:** [cl4uneck/pig-game-base](https://github.com/cl4uneck/pig-game-base)
- **Исследования, ADR и роадмапа:** живут в `pig-game-base` (`research/`, `decisions/adr/`, `production/roadmap/`); репозиторий `project-pig-research` выведен из работы 10 декабря 2026.
- **Локальная раскладка:** два репозитория лежат рядом в `~/work/project-pig/` (`pig-game-development/`, `pig-game-base/`); на этом построены относительные пути в `library.md` и `tools/kb_lookup.py`.

> Секция статистики ниже поддерживается **`library-supervisor`** и пересобирается автоматически скриптом `tools/supervisor_sync.py` из по-сессионных логов `logs/sessions/`. Не редактируйте таблицы вручную.

---

<!-- STATS:START -->
## 📊 Статистика проекта

> Снимок `2026-12-16` · период `2026-12-09 — 2026-12-16` · сессий `112` · автосборка `tools/supervisor_sync.py`

| Сессии | Записи задач (готово / всего) | Активное время | Слито в рое | Цикл claim → merge | API-эквивалент (оценка) |
| --- | --- | --- | --- | --- | --- |
| 112 | 661 / 794 · 83% · 548 уник. | 33h 44m | 73 · возвраты 23% | 46m · p90 22h 18m | T3 Code · ~$615.11+ (1755/1814) |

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

Формальная приёмка по данным GitHub добавлена 2026-12-16. Дата проверки указана рядом с этапами.

</details>

### 👥 Команда и вклад

| Контрибьютор | Сессии | Задачи (уник. / готово) | Активное время | Доля | Рой (слито / ревью / возвраты) | Основная модель | Профиль |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `o-e-lytvynskyi` | 52 | 385 / 474 | 23h 38m | `███████░░░` 70% | 45 / 35 / 14 | gpt-6.3-astra | [JSON](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 29 | 72 / 72 | 5h 22m | `██░░░░░░░░` 16% | 8 / 58 / 4 | gpt-6.2-sol | [JSON](logs/contributors/cl4uneck.json) |
| `Serafym-lab` | 31 | 108 / 115 | 4h 43m | `█░░░░░░░░░` 14% | 18 / 41 / 11 | gpt-6.2-sol | [JSON](logs/contributors/Serafym-lab.json) |

Доля считается от измеренного времени всех агентов. Уникальные задачи учитываются после завершения. Слияния без профиля в таблице — 2.

### 🎯 Майлстоуны

Этапы идут по [дорожной карте](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md). Дата проверки приёмки в GitHub — `2026-12-16`.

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
| M0 | 7 | 16 / 18 | 4h 52m | `█░░░░░░░░░` 14% | claude-opus-5.5 |
| M1b | 2 | 7 / 9 | н/д | н/д | gpt-6.3-astra |
| M2 | 6 | 2 / 3 | н/д | н/д | gpt-6.1-sol |
| M4 | 3 | 0 / 0 | н/д | н/д | н/д |

| Служебная или общая метка | Сессии | Записи задач (готово / всего) | Время | Доля | Ведущая модель |
| --- | --- | --- | --- | --- | --- |
| audit | 1 | 1 / 1 | 24m | `░░░░░░░░░░` 1% | gpt-6.3-astra |
| feedback-proposal | 1 | 0 / 1 | н/д | н/д | gpt-6.3-astra |
| skills-roles | 1 | 0 / 1 | н/д | н/д | gpt-6.2-sol |
| SW | 8 | 32 / 43 | н/д | н/д | gpt-6.1-terra |
| swarm | 83 | 603 / 718 | 28h 27m | `████████░░` 84% | gpt-6.1-terra |

### 🐝 Поток роя и качество

| Показатель | Значение | Детали |
| --- | --- | --- |
| События роя | 3184 | Клеймы 635 · слияния 73 · ревью 134 |
| Возвраты | 43 | 23% открытых PR |
| claim → PR | Медиана 11m | p90 35m · n = 67 |
| PR → 1-е ревью | Медиана 1h 54m | p90 21h 54m · n = 39 |
| ревью → merge | Медиана 4s | p90 54m · n = 64 |
| claim → merge | Медиана 46m | p90 22h 18m · n = 65 |
| needs-human | 7 | 97% слияний без эскалации |
| Конкуренция | Перехваты 4 | Проиграно гонок 33 · очищено stale 348 · групп трений 36 |
| Параллельные тесты | 161 из 163 задач с тестами (99%) | 8813/8815 наборов пройдено · no-fail-fast 161 из 163 |
| Остановки сессий | 107 | done 80 · queue-empty 13 · quota 13 · needs-human-only 1 |

### 🤖 Модели и роли по журналам сессий

#### Топ моделей *(по запускам)*

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `gpt-6.1-terra` | 176 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.3-astra` | 163 | 28m | `░░░░░░░░░░` 1% | н/д |
| `claude-sonnet-5.5` | 126 | 11h 51m | `████░░░░░░` 35% | ~$19.77+ (38/126) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `claude-opus-5.5` | 86 | 10h 3m | `███░░░░░░░` 30% | ~$318.49+ (61/86) |
| `gemini-4-hydrogen` | 42 | 12m | `░░░░░░░░░░` 1% | н/д |

#### Топ ролей субагентов *(по запускам)*

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 144 | 6h 16m | `██░░░░░░░░` 19% |
| `tool-engineer` | 134 | 6h 42m | `██░░░░░░░░` 20% |
| `build-runner` | 87 | 2h 58m | `█░░░░░░░░░` 9% |
| `code-reviewer` | 65 | 3h 53m | `█░░░░░░░░░` 12% |
| `researcher` | 63 | 3h 21m | `█░░░░░░░░░` 10% |
| `gameplay-programmer` | 48 | 1h 3m | `░░░░░░░░░░` 3% |

### Расход токенов

С 16.12.2026 для участника со снимком T3 Code берём счётчики провайдера, для остальных — журналы сессий. У каждого участника один источник.

**cl4uneck** · T3 Code за 2026-12-10 — 2026-12-16 UTC · тарифы T3 от 2026-12-15. Для deepseek-v4.1-flash, muse-ember-1.1 взяты ставки проекта от 2026-12-12.

| Контрибьютор | Источник | Input | Cached (hit %) | Output | Всего | API-оценка | Покрытие / точность |
|---|---|---:|---:|---:|---:|---:|---|
| `cl4uneck` | T3 Code | 2 019 915 996 | 1 943 735 774 (96%) | 11 751 757 | 2 031 667 753 | ~$615.11+ (1755/1814) | 1755/1814 · 107 част. |
| `o-e-lytvynskyi` | Журналы | 69 089 711 | 60 210 118 (95% из 63 358 397) | 2 593 176 | 71 682 887 | ~$338.29+ (100/594) | 100/594 · смешанная |
| `Serafym-lab` | Журналы | 885 549 | 828 032 (94%) | 6 289 | 891 838 | ~$1.45+ (1/122) | 1/122 · оценка |
| **Итого** | T3 Code | 2 019 915 996 | 1 943 735 774 (96%) | 11 751 757 | 2 031 667 753 | ~$615.11+ (1755/1814) | 1755/1814 · 107 част. |
| **Итого** | Журналы | 69 975 260 | 61 038 150 (95% из 64 243 946) | 2 599 465 | 72 574 725 | ~$339.74+ (101/716) | 101/716 · смешанная |

T3 Code считает ходы агентов и субагентов с данными / все окончившиеся ходы. «част.» — ходы с неполными счётчиками. Журналы считают запуски. Cached уже входит в Input, reasoning — в Output. API показывает расчётный эквивалент в USD. На бесплатном маршруте (например, Muse Ember :free) списание равно $0, даже когда по ставкам проекта показана ненулевая оценка. Знак + означает неполные данные.

<details><summary>По моделям T3 Code</summary>

| Модель | Input | Cached | Output | Всего | API-оценка | Ходы |
|---|---:|---:|---:|---:|---:|---|
| gemini-4-neon | 700 626 301 | 680 418 575 (97%) | 3 575 974 | 704 202 275 | ~$216.33+ (618/635) | 618/635 · 9 част. |
| gpt-6.2-sol | 350 103 356 | 337 422 080 (96%) | 1 842 942 | 351 946 298 | ~$77.53+ (193/193) | 193/193 · 14 част. |
| gpt-6.3-astra | 332 883 845 | 326 666 440 (98%) | 1 132 191 | 334 016 036 | ~$225.69+ (187/187) | 187/187 · 12 част. |
| gpt-6.1-terra | 235 393 941 | 224 349 432 (95%) | 1 147 821 | 236 541 762 | ~$28.00+ (324/324) | 324/324 · 11 част. |
| deepseek-v4.1-flash | 163 778 390 | 156 250 112 (95%) | 1 149 207 | 164 927 597 | ~$14.01+ (94/106) | 94/106 · 21 част. |
| gemini-4-hydrogen | 77 984 998 | 70 398 946 (90%) | 1 156 951 | 79 141 949 | ~$25.34+ (90/111) | 90/111 · 9 част. |
| gpt-6-luna | 76 256 369 | 70 599 926 (93%) | 517 958 | 76 774 327 | ~$1.53+ (143/145) | 143/145 · 3 част. |
| deepseek-v4-flash | 27 079 763 | 25 190 400 (93%) | 749 372 | 27 829 135 | ~$1.62+ (48/50) | 48/50 · 17 част. |
| gpt-6.2-astra | 24 324 929 | 23 963 904 (99%) | 61 410 | 24 386 339 | ~$14.93 (12/12) | 12/12 · 0 част. |
| muse-ember-1.1 | 14 272 455 | 13 315 768 (93%) | 188 130 | 14 460 585 | ~$0.97+ (14/16) | 14/16 · 7 част. |
| claude-sonnet-5-5 | 10 900 936 | 9 520 020 (87%) | 168 492 | 11 069 428 | ~$5.40+ (25/28) | 25/28 · 3 част. |
| gpt-6.1-sol | 3 352 601 | 3 021 312 (90%) | 30 577 | 3 383 178 | ~$1.27 (5/5) | 5/5 · 0 част. |
| claude-opus-5-5 | 2 958 112 | 2 618 859 (89%) | 30 732 | 2 988 844 | ~$2.50+ (2/2) | 2/2 · 1 част. |

По нативным журналам восстановлено ходов Codex — 9, Pi — 73. Без счётчиков — 59.

</details>

### 🖥️ Парк машин

| Машина | ОС / Arch | CPU / RAM | Unity-слоты | Статус |
| --- | --- | --- | --- | --- |
| o-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-09 |
| s-mac | macOS 27.0.1 / arm64 | Apple M4 Pro / 24 ГБ | 2 | Опись 2026-12-11 |
| c-win | Windows 10 Домашняя / AMD64 | Intel Core i5-9400F / 16 ГБ | 1 | Опись 2026-12-13 |

<details><summary><b>🛠️ Реестр инструментов, скиллов и ролей</b> (158)</summary>

#### Скиллы

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `continue-work` | `home` | 150 | 2 | 2026-12-16 |
| `parallel-qa-run` | `home` | 96 | 2 | 2026-12-16 |
| `pig-game-project` | `home` | 59 | 2 | 2026-12-16 |
| `orchestration-audit` | `home` | 28 | 2 | 2026-12-14 |
| `workflow-authoring` | `home` | 22 | 1 | 2026-12-11 |
| `unity-safe-edit` | `home` | 21 | 1 | 2026-12-16 |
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
| `pr-reviewer` | `home` | 144 | 3 | 2026-12-16 |
| `tool-engineer` | `home` | 134 | 3 | 2026-12-16 |
| `build-runner` | `home` | 90 | 3 | 2026-12-16 |
| `code-reviewer` | `home` | 68 | 3 | 2026-12-15 |
| `researcher` | `home` | 64 | 3 | 2026-12-16 |
| `gameplay-programmer` | `home` | 49 | 3 | 2026-12-16 |
| `operational-worker` | `external` | 46 | 1 | 2026-12-16 |
| `qa-tester` | `home` | 42 | 3 | 2026-12-16 |
| `game-designer` | `home` | 25 | 3 | 2026-12-14 |
| `library-supervisor` | `home` | 25 | 3 | 2026-12-16 |
| `tech-writer` | `home` | 21 | 1 | 2026-12-16 |
| `netcode-programmer` | `home` | 10 | 2 | 2026-12-16 |
| `operations` | `external` | 7 | 1 | 2026-12-16 |
| `operations-worker` | `external` | 7 | 1 | 2026-12-16 |
| `debugger` | `home` | 6 | 3 | 2026-12-11 |
| `ui-ux-programmer` | `home` | 4 | 1 | 2026-12-16 |
| `operational` | `external` | 3 | 1 | 2026-12-16 |
| `ops-worker` | `external` | 3 | 1 | 2026-12-16 |
| `qa` | `external` | 3 | 1 | 2026-12-16 |
| `worker` | `external` | 3 | 2 | 2026-12-15 |
| `implementation` | `external` | 2 | 2 | 2026-12-15 |
| `level-designer` | `external` | 2 | 1 | 2026-12-14 |
| `recorder` | `external` | 2 | 1 | 2026-12-14 |
| `standalone_runner` | `external` | 2 | 1 | 2026-12-14 |
| `3d-artist` | `home` | 1 | 1 | 2026-12-14 |
| `developer` | `external` | 1 | 1 | 2026-12-16 |
| `general` | `external` | 1 | 1 | 2026-12-15 |
| `integrator` | `external` | 1 | 1 | 2026-12-14 |
| `operational-analyst` | `external` | 1 | 1 | 2026-12-15 |
| `ops` | `external` | 1 | 1 | 2026-12-16 |
| `qa-engineer` | `external` | 1 | 1 | 2026-12-16 |
| `reviewer` | `external` | 1 | 1 | 2026-12-16 |
| `sim-programmer` | `external` | 1 | 1 | 2026-12-16 |
| `tech-artist` | `home` | 1 | 1 | 2026-12-14 |
| `test` | `external` | 1 | 1 | 2026-12-16 |

#### Инструменты

| Название | Источник | Использования | Участники | Последняя дата |
| --- | --- | --- | --- | --- |
| `git` | `external` | 229 | 3 | 2026-12-16 |
| `gh` | `external` | 205 | 3 | 2026-12-16 |
| `tools/swarm_claim.py` | `home` | 114 | 2 | 2026-12-16 |
| `tools/parallel_test_runner.py` | `home` | 110 | 3 | 2026-12-16 |
| `tools/swarm_queue.py` | `home` | 99 | 2 | 2026-12-16 |
| `bash` | `external` | 85 | 2 | 2026-12-12 |
| `tools/t3_limits.py` | `home` | 84 | 1 | 2026-12-16 |
| `python` | `external` | 80 | 3 | 2026-12-16 |
| `tools/log_session.py` | `home` | 67 | 3 | 2026-12-16 |
| `read` | `external` | 52 | 1 | 2026-12-12 |
| `edit` | `external` | 37 | 1 | 2026-12-12 |
| `write` | `external` | 37 | 1 | 2026-12-10 |
| `tools/swarm_seed.py` | `home` | 36 | 1 | 2026-12-16 |
| `dotnet` | `external` | 35 | 2 | 2026-12-16 |
| `tools/supervisor_sync.py` | `home` | 33 | 3 | 2026-12-16 |
| `unittest` | `external` | 31 | 3 | 2026-12-16 |
| `tools/unity_meta_check.py` | `home` | 30 | 2 | 2026-12-16 |
| `rg` | `external` | 29 | 2 | 2026-12-15 |
| `tools/checks/unity_gate.py` | `home` | 21 | 1 | 2026-12-16 |
| `tools/merge` | `home` | 19 | 3 | 2026-12-11 |
| `tools/check` | `home` | 16 | 1 | 2026-12-16 |
| `tools/checks/unity_proof_privacy.py` | `home` | 15 | 1 | 2026-12-16 |
| `tools/harness/test_gate.py` | `home` | 14 | 1 | 2026-12-16 |
| `tools/install-agent-guards` | `home` | 14 | 2 | 2026-12-16 |
| `unity_slots.py` | `home` | 9 | 1 | 2026-12-16 |
| `tools/unity_slot.py` | `home` | 8 | 1 | 2026-12-16 |
| `tools/harness/run_gate.py` | `home` | 7 | 2 | 2026-12-16 |
| `unity` | `external` | 7 | 2 | 2026-12-16 |
| `websearch` | `external` | 7 | 1 | 2026-12-12 |
| `jq` | `external` | 6 | 2 | 2026-12-14 |
| `curl` | `external` | 5 | 2 | 2026-12-16 |
| `merge_inventory.py` | `home` | 5 | 2 | 2026-12-14 |
| `tools/harness/stop_gate.py` | `home` | 5 | 2 | 2026-12-16 |
| `tools/loc/import_strings.py` | `home` | 5 | 1 | 2026-12-16 |
| `whoami.py` | `home` | 4 | 2 | 2026-12-16 |
| `actionlint` | `external` | 3 | 2 | 2026-12-16 |
| `blender` | `external` | 3 | 2 | 2026-12-14 |
| `exec_command` | `external` | 3 | 1 | 2026-12-11 |
| `ps` | `external` | 3 | 1 | 2026-12-14 |
| `pull_request_read` | `external` | 3 | 2 | 2026-12-16 |
| `tools/contributor.py` | `home` | 3 | 1 | 2026-12-16 |
| `tools/dev_analytics.py` | `home` | 3 | 1 | 2026-12-16 |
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
| `check_all.sh` | `external` | 1 | 1 | 2026-12-11 |
| `ci_logs` | `external` | 1 | 1 | 2026-12-16 |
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

<details><summary><b>📋 Журнал задач и запусков · 30</b> (из 794)</summary>

Внутри одной даты записи идут в обратном порядке чтения журналов. Время запуска в них не указано.

| Дата | Задача | Статус | Автор | Модель (effort) | Время | Ресурсы | API-оценка |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-16 | `SW-CONTINUE-EMPTY` continue-work: два пустых прохода | 🔄 `in_review` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | tool-engineer | н/д |
| 2026-12-16 | `M3-SIM-FARM-FEEDING` Исключено повторное кормление после смены контроллера | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer | н/д |
| 2026-12-16 | `M3-SIM-MOUTH-OWNERSHIP` [M3-SIM-MOUTH-OWNERSHIP] Исключить двойной захват одного пр… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, tools/swarm_claim.py, tools/swarm_queue.py, tools/parallel_test_runner.py +4 | н/д |
| 2026-12-16 | `M3-SIM-HIGH-THRESHOLD` Исполнить переход через высокий порог с ценой черты low_pro… | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `M3-SIM-ABILITY-RESOURCES` [M3-SIM-ABILITY-RESOURCES] Bind TryActivateAbility to BodyR… | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `M3-B9-COUNTERMEASURE-RECOUNT.1` Возврат PR 1423: проверка moduleId | ✅ `done` | o-e-lytvynskyi | `gpt-6.1-terra` (`medium`) | — | parallel-qa-run, tool-engineer | н/д |
| 2026-12-16 | `OPS-PASS7-CON` Операционный проход pass7: сверка approvals и unblock | ⚠️ `blocked` | o-e-lytvynskyi | `gpt-6-luna` (`low`) | — | build-runner, gh, git, tools/swarm_queue.py +1 | н/д |
| 2026-12-16 | `M3-SIM-FATIGUE-RESOURCES` Применять усталость поросёнка к реальному расходу и восстан… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner, tools/checks/unity_gate.py, tools/checks/unity_proof_privacy.py, gh +1 | н/д |
| 2026-12-16 | `M3-SIM-DAY-TICK` Вести фазы дня и игровые таймеры от одного тика хоста | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner, tools/checks/unity_gate.py, tools/checks/unity_proof_privacy.py, tools/swarm_claim.py +1 | н/д |
| 2026-12-16 | `M3-SIM-L1-ROUTE-LIMITS` Применять границы числа именованных маршрутов при выдаче ра… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | parallel-qa-run, unity-safe-edit, gameplay-programmer, dotnet +6 | н/д |
| 2026-12-16 | `M4-SIM-CORPUS-RUNNER` [M4-SIM-CORPUS-RUNNER] Sim.Runner: режим corpus для шардово… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, dotnet, unity, gh | н/д |
| 2026-12-16 | `M3-SIM-HIGH-THRESHOLD` Исполнить переход через высокий порог с ценой черты low_pro… | 🔄 `in_progress` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, dotnet:external, git:external, tools/unity_meta_check.py +3 | н/д |
| 2026-12-16 | `QA-1339-1340-1341` Интеграционная проверка sim-ветвей 1339, 1340, 1341 в изоли… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | qa-tester, tools/t3_limits.py, tools/unity_meta_check.py, dotnet-test | н/д |
| 2026-12-16 | `M3-SIM-ABILITY-RESOURCES` Сохранить единую цену способности при проходе лаза и открыт… | 🔄 `in_progress` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, dotnet, git, tools/unity_meta_check.py +3 | н/д |
| 2026-12-16 | `OPS-PASS7-BATCH4` Queue snapshot, #1340 unity_gate slot-timeout check, and un… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `M3-SIM-FARM-FEEDING` [M3-SIM-FARM-FEEDING] Начислять корм и рост свободных сибли… | ⚠️ `blocked` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer | н/д |
| 2026-12-16 | `M3-SIM-DAY-TICK` [M3-SIM-DAY-TICK] Вести фазы дня и игровые таймеры от одног… | ⚠️ `paused` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, dotnet, git, tools/unity_meta_check.py +3 | н/д |
| 2026-12-16 | `M3-SIM-FATIGUE-RESOURCES` M3-SIM-FATIGUE-RESOURCES (#1340) | ⚠️ `blocked` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | gameplay-programmer, dotnet, git, tools/unity_meta_check.py +3 | н/д |
| 2026-12-16 | `OPS-PASS7-BATCH3` Queue snapshot and checks pass7 batch3 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner, tools/t3_limits.py, unity_slots.py, tools/swarm_queue.py +1 | н/д |
| 2026-12-16 | `FU-UNITY-SLOT-SETGID-TMPDIR` Изолировать тест setgid в test_unity_slot.py от gid системн… | 🔄 `in_review` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | tool-engineer | н/д |
| 2026-12-16 | `OPS-PASS7-BATCH2` Операционная проверка очереди pass7 batch2 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`low`) | — | build-runner | н/д |
| 2026-12-16 | `OPS-1430-live-evidence` Добавлены живые доказательства в PR #1430 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | tool-engineer, gh, tools/swarm_queue.py, tools/t3_limits.py +1 | н/д |
| 2026-12-16 | `QA-1426-current-main` Проверка main-checks/gate на ced821eb с локальным слиянием… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | qa-tester | н/д |
| 2026-12-16 | `QA-1430-live` Точечная live-проверка #1430 (cold + warm swarm_queue.py sn… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | qa-tester, tools/t3_limits.py, tools/swarm_queue.py, tools/swarm_lib.py +1 | н/д |
| 2026-12-16 | `OPS-198188-release-restored` Heartbeat и release --to in-review для #1366, #1362, #1422,… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner | н/д |
| 2026-12-16 | `OPS-198188-post-1400-1406` Операции после слияний #1400 и #1406, проверка #1416/#1428… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`medium`) | — | build-runner, tools/t3_limits.py, gh, tools/swarm_queue.py +1 | н/д |
| 2026-12-16 | `SW-QUEUE-SNAPSHOT-RATE` Фикс кэша коммитов PR по base.sha/baseRefOid (#1422, PR #14… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | tool-engineer, tools/swarm_lib.py, tools/swarm_queue.py, tools/parallel_test_runner.py +2 | н/д |
| 2026-12-16 | `QA-1430-conditional-local` Локальная QA экономии REST (#1422) в PR #1430 | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | qa-tester, tools/t3_limits.py, gh, git +1 | н/д |
| 2026-12-16 | `M3-GUEST-REJOIN-CASES.2` Восстановление управления после разрыва во время повторного… | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | parallel-qa-run, netcode-programmer, dotnet, tools/checks/unity_gate.py +4 | н/д |
| 2026-12-16 | `SW-QUEUE-SNAPSHOT-RATE` Сократить расход GitHub API полного snapshot очереди (#1422) | ✅ `done` | o-e-lytvynskyi | `gemini-4-hydrogen` (`high`) | — | parallel-qa-run, tool-engineer, tools/swarm_lib.py, tools/swarm_queue.py +2 | н/д |

</details>

<details><summary><b>📊 Полная аналитика: модели, роли, статусы, эффективность роя и трения</b></summary>

Стоимость и эффективность в этом разделе рассчитаны только по журналам сессий.

#### Все модели

| Модель | Запуски | Активное время | Доля | API-оценка |
| --- | --- | --- | --- | --- |
| `gpt-6.1-terra` | 176 | 39m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.3-astra` | 163 | 28m | `░░░░░░░░░░` 1% | н/д |
| `claude-sonnet-5.5` | 126 | 11h 51m | `████░░░░░░` 35% | ~$19.77+ (38/126) |
| `gpt-6.2-sol` | 91 | 4h 27m | `█░░░░░░░░░` 13% | ~$1.45+ (1/91) |
| `claude-opus-5.5` | 86 | 10h 3m | `███░░░░░░░` 30% | ~$318.49+ (61/86) |
| `gemini-4-hydrogen` | 42 | 12m | `░░░░░░░░░░` 1% | н/д |
| `gpt-6.1-sol` | 36 | 1h 28m | `░░░░░░░░░░` 4% | н/д |
| `gpt-6-luna` | 22 | 33m | `░░░░░░░░░░` 2% | н/д |
| `gpt-6.2-astra` | 10 | 23m | `░░░░░░░░░░` 1% | н/д |
| `mistral/zai-glm-5-3-flash-vibe-free` | 7 | 15m | `░░░░░░░░░░` 1% | н/д |
| `terra` | 7 | н/д | н/д | н/д |
| `deepseek-v4.1-flash-free` | 6 | 15m | `░░░░░░░░░░` 1% | н/д |
| `deepseek-v4.1-flash-1017` | 5 | 29m | `░░░░░░░░░░` 1% | н/д |
| `astra` | 3 | 16m | `░░░░░░░░░░` 1% | н/д |
| `claude-fable-5.2` | 3 | 1h 57m | `█░░░░░░░░░` 6% | н/д |
| `qoder/efficient` | 3 | 16m | `░░░░░░░░░░` 1% | н/д |
| `claude-haiku-5.5` | 2 | 33s | `░░░░░░░░░░` <1% | ~$0.04+ (1/2) |
| `unassigned` | 2 | н/д | н/д | н/д |
| `codex` | 1 | н/д | н/д | н/д |
| `gemini-4-hydrogen-(low)` | 1 | н/д | н/д | н/д |
| `gemini-4-neon` | 1 | н/д | н/д | н/д |
| `openrouter/meta/muse-ember-1.1:free` | 1 | 5m | `░░░░░░░░░░` <1% | н/д |

#### Все роли субагентов

| Роль | Запуски | Активное время | Доля |
| --- | --- | --- | --- |
| `pr-reviewer` | 144 | 6h 16m | `██░░░░░░░░` 19% |
| `tool-engineer` | 134 | 6h 42m | `██░░░░░░░░` 20% |
| `build-runner` | 87 | 2h 58m | `█░░░░░░░░░` 9% |
| `code-reviewer` | 65 | 3h 53m | `█░░░░░░░░░` 12% |
| `researcher` | 63 | 3h 21m | `█░░░░░░░░░` 10% |
| `gameplay-programmer` | 48 | 1h 3m | `░░░░░░░░░░` 3% |
| `operational-worker` | 46 | н/д | н/д |
| `qa-tester` | 41 | 40m | `░░░░░░░░░░` 2% |
| `game-designer` | 25 | 51m | `░░░░░░░░░░` 3% |
| `library-supervisor` | 25 | 20m | `░░░░░░░░░░` 1% |
| `tech-writer` | 21 | 1h 18m | `░░░░░░░░░░` 4% |
| `netcode-programmer` | 10 | н/д | н/д |
| `operations` | 7 | н/д | н/д |
| `operations-worker` | 7 | н/д | н/д |
| `debugger` | 5 | 30m | `░░░░░░░░░░` 2% |
| `ui-ux-programmer` | 4 | н/д | н/д |
| `operational` | 3 | н/д | н/д |
| `ops-worker` | 3 | н/д | н/д |
| `qa` | 3 | н/д | н/д |
| `standalone_runner` | 3 | н/д | н/д |
| `implementation` | 2 | 2m | `░░░░░░░░░░` <1% |
| `level-designer` | 2 | н/д | н/д |
| `worker` | 2 | н/д | н/д |
| `3d-artist` | 1 | н/д | н/д |
| `developer` | 1 | н/д | н/д |
| `general` | 1 | н/д | н/д |
| `integrator` | 1 | н/д | н/д |
| `operational-analyst` | 1 | н/д | н/д |
| `ops` | 1 | н/д | н/д |
| `qa-engineer` | 1 | н/д | н/д |
| `recorder` | 1 | н/д | н/д |
| `reviewer` | 1 | н/д | н/д |
| `sim-programmer` | 1 | н/д | н/д |
| `tech-artist` | 1 | н/д | н/д |
| `test` | 1 | н/д | н/д |
| `операционный воркер` | 1 | н/д | н/д |

#### Статусы задач

| Статус | Записи | Доля |
| --- | --- | --- |
| done | 661 | 83% |
| in_review | 50 | 6% |
| in_progress | 28 | 4% |
| claimed | 25 | 3% |
| blocked | 15 | 2% |
| partial | 7 | 1% |
| cancelled | 2 | <1% |
| declined | 1 | <1% |
| skipped | 1 | <1% |
| preflight | 1 | <1% |
| no_go | 1 | <1% |
| needs_human | 1 | <1% |
| paused | 1 | <1% |

Уникальность считаем по завершённым `task_id` без учёта регистра. Ревью и доработки с отдельным ID считаются отдельно.

Среднее время на завершённую запись — `5m` (измерено 314/661).

Средняя стоимость запуска с известной стоимостью — `$3.36` (101/794, точных 21, оценочных 80). Тарифы в `tools/pricing.json`.

#### Эффективность роя

Токены и API за сессии роя делим на число слияний участника. В скобках указано покрытие запусков.

| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | Медиана цикла | Токены / задачу | API / задачу |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Serafym-lab` | 270 | 18 | 41 | 11 | 1 | 2h 7m | 49 547 (1/122) | ~$0.08+ (1/122) |
| `alice` | 6 | 2 | 0 | 2 | 0 | 20h 59m | н/д | н/д |
| `bob` | 1 | 0 | 0 | 0 | 2 | — | н/д | н/д |
| `carol` | 1 | 0 | 0 | 0 | 1 | — | н/д | н/д |
| `cl4uneck` | 68 | 8 | 58 | 4 | 0 | 4h 36m | н/д | н/д |
| `o-e-lytvynskyi` | 289 | 45 | 35 | 14 | 0 | 32m | 1 592 953 (100/593) | ~$7.52+ (100/593) |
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

Лимиты параллельности по `tools/swarm_config.json`: майлстоуны: без предела (снят); таски на участника: без предела (снят); до 6 субагентов на сессию; открытые PR на участника: без предела (снят); см. `docs/swarm/calibration.md`

</details>
<!-- STATS:END -->
