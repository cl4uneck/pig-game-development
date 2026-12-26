---
name: narrative-event
description: Author a narrative or random event, fork, ending or scripted beat for 180 DAYS as an .event.json file named after the event ID under content/narrative/, using the one event schema content/schemas/event.schema.json (ADR-003 fields plus lore seed, evidence labels, humor source, cutscene format, string keys only), and verify it headless with the text-loc gate (tools/narrative/lint_event.py and tools/loc/check_strings.py). Use for cards NR-05, NR-11, NR-12, NR-13 and any new random event or fork.
---

# Событие как данные (одна схема событий)

Версия от 9 декабря 2026, прогон `2026-12-09-autonomy-readiness`, исправления `fix-tools-b`. Основа: Р2 (смешно от столкновения систем, нужна система случайных событий и катсцен), Р18 (развилки), ADR-003 §3 (событие — данные `{id, trigger, conditions, weight, effects, cutsceneId}`), библия этологии (семена `environmental_event_seeds`, метки S/E/D/U, раздел 5.3 «Постановка без проповеди»).

Проверено в этом прогоне: схема и линт на 3 зелёных и 9 красных событиях, те же события через `lint_content.py` и через гейт `text-loc` в тестовом репозитории. **Не проверено:** всё в Unity (SequencePlayer, катсцены), частоты событий ботами.

## Одна схема для всех событий

Раньше было две схемы: симуляционная (`event.<имя>`, `titleKey`) и нарративная (`narrative-event.v1`). Теперь одна: `content/schemas/event.schema.json`. Её читают оба гейта:

| Где лежит событие | Гейт | Проверка |
|---|---|---|
| `content/narrative/<id>.event.json` | `text-loc` | `narrative.lint_event` — `tools/narrative/lint_event.py` |
| `content/events/<id>.event.json` | `design-data` | `content.lint` — `tools/content/lint_content.py` |

Оба инструмента берут одну схему. Сюжетные события кладём в `content/narrative/`. Имя файла — `<id>.event.json`, иначе линт ругается.

## Что в репозитории

| Файл | Что это |
|---|---|
| `content/schemas/event.schema.json` | Схема события (JSON Schema 2020-12) |
| `tools/narrative/lint_event.py` | Схема плюс то, что схема не выражает: ключи строк есть в таблицах, id уникальны, имя файла |
| `tools/narrative/schema_check.py` | Проверка любой папки JSON по схеме (код 1 при ошибке) |
| `tools/narrative/examples/*.event.json` | 3 образца: случайное событие, бит пролога, развилка |
| `tools/narrative/examples/strings/*.csv` | Строки к образцам |
| `tools/narrative/examples-red/*.event.json` | 9 сломанных событий |

Доказательства прогона лежат в репозитории исследований: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/tasks/lint_event.green.log`, `lint_event.red.log`, `event-schema-validate.log` и `evidence/gates/run_gate.log`.

## Поля

| Поле | Что писать |
|---|---|
| `id` | `<stage>.<имя>`: `stage1.ventilation_silence`, `prologue.cord`. Префикс = `stage` |
| `stage` | `prologue`, `stage1` … `stage4` |
| `kind` | `random`, `scripted`, `fork`, `ending` |
| `trigger` | `type`: `time_of_day`, `system_state`, `player_action`, `stage_enter`, `run_end`; `when` — момент. Для `time_of_day` только распорядок Р6: `day_start`, `feeding`, `inspection`, `free_window`, `cleaning`, `night` |
| `conditions` | Список `{var, op, value}`. `var` начинается с `run.`, `player.`, `farm.`, `herd.`. Пределы: `run.day` 1–180, `run.players` 1–4, `farm.alert_level` 0–1, `player.trait` — id черты |
| `weight`, `cooldownRuns`, `cooldownDays`, `maxPerRun` | У `random` вес > 0 и `cooldownRuns` ≥ 1 |
| `players` | `{min, max}` в пределах 1–4 |
| `effects` | Только типы эффектов симуляции: `alarm_delta`, `weight_delta_kg`, `spawn_worker`, `lock_passage`, `unlock_passage`, `grant_trait`, `show_caption`, `tether_piglet`, `fork_choice`, `ambience_off`, `herd_move_to`. Кода нет |
| `cutsceneId` | `cutscene.<имя>` или `null` |
| `cutscene` | Подсказка формата для катсцены: `format`, `durationS`, `skippable`, `coopVisibility`. Если есть, нужен `cutsceneId` |
| `textKeys` | Только ключи строк `<таблица>.<область>.<имя>`. Текст живёт в `content/loc/*.csv` |
| `lore` | `seed` (одно из 11 семян или `null`), `evidence` (S, E, D), `sourceIds` — обязательно для S и E |
| `humorSource` | Какие системы сталкиваются. Пусто — шутки нет, линт красный |

**Форматы катсцен** (кандидаты NR-05; команда выбирает):

| Формат | Длина | Пропуск | Коллизия в коопе |
|---|---|---|---|
| `fp_no_takeover` | 3–6 с | можно | камеры не перехватываются |
| `third_person_cut` | 4–8 с | обязательно | у кого перехват — решает NR-05 |
| `freeze_caption` | 2–4 с | можно | как ролики смерти |

## Порядок работы агента

1. Прочитай `docs/narrative/bible.md`, `tone-guide.md`, `rubric.yaml`, документ стадии (GD-09) и YAML библии этологии.
2. Предложи кандидатов строкой на каждое: триггер, что происходит, откуда смех, семя или факт. Человек выбирает.
3. Напиши `content/narrative/<id>.event.json` по схеме. Начни с образца в `tools/narrative/examples/`. Текст — только ключи.
4. Добавь строки в `content/loc/<таблица>.csv` по скиллу `localization`.
5. Прогони гейт. Это та же проверка, что сделает хук остановки:

```bash
python3 tools/harness/run_gate.py --type text-loc
```

Для быстрой проверки одного шага (манифест тогда частичный и не зелёный):

```bash
tools/.venv/bin/python tools/narrative/lint_event.py content/narrative --schema content/schemas/event.schema.json --strings content/loc
python tools/loc/check_strings.py content/loc --glossary content/loc/glossary.csv --actions content/loc/actions.json --baseline-ref origin/main
```

6. Подложи ошибку (ключ, которого нет; `U` в `evidence`) и покажи красный прогон. Верни как было.
7. Приложи отчёт оценки по `rubric.yaml` к доказательствам в `.evidence/<задача>/`.
8. Приложи манифест и ответ S к PR. Ревью и слияние проходят по [AGENTS.md §8](../../../AGENTS.md#8-pull-request-ревью-и-слияние-в-main).

`lint_event.py` нужен venv инструментов (`jsonschema`). Без него код 2, а не тихий зелёный.

## Правила тона (из библии 5.3 и Р2)

- Свинья не знает слов и мотивов людей. Событие показывает то, что видно с высоты пятака: ноги, звук, пустое место.
- Шутка про ситуацию, не про боль. «Кормовой зов собирает группу слишком успешно» — да. Смешная смерть ради смеха — нет.
- Метка `U` никогда не попадает к игроку. `D` подаётся как игровая условность.
- Работники разные: нет общего «злого фермера» (библия, раздел 1).
- Реальные расследования (библия 5.2) — только как семя. Никаких реальных брендов, мест и «реконструкций».

## Что линт не проверяет

- Смешно ли. Это S по пакету.
- Частоту в игре. Это бот-прогон на 200 сидов (NR-12).
- Детерминизм катсцены. Это 10 прогонов с одним хэшем журнала в Unity (NR-02).
- Факты библии. Это `tools/narrative/fact_lint.py` (NR-07, ещё не написан).
