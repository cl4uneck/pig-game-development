---
name: localization
description: Write, translate and check player-facing strings for 180 DAYS in CSV tables under content/loc/ (en and ru, Russian plural forms one/few/many/other, input tokens instead of literal keys, glossary, origin and status per row, legal-locked rows), then pass the text-loc gate (tools/loc/check_strings.py with glossary and legal baseline, pseudo-locale). Use for every text-loc task, cards NR-01, NR-03, NR-06, NR-09, NR-11..NR-15, PROD-L2 consent strings and L-12 input tokens.
---

# Строки и локализация

Версия от 9 декабря 2026, прогон `2026-12-09-autonomy-readiness`, исправления `fix-tools-b`. Основа: Р31 (все тексты в таблицах строк с первого дня, en и ru), ADR-003 §4 (ключи в коде и данных, один канонический CSV, линтер зашитых строк, псевдолокаль в CI), критерий 7 M3, карточки `docs/cards/S-narrative.md`.

Проверено в этом прогоне: `check_strings.py` на образцах этой страницы (зелёный и красный прогоны) и гейт `text-loc` в тестовом репозитории. **Не проверено:** импорт в Unity Localization, псевдолокаль на экранах, глифы шрифта, LanguageTool.

## Один гейт для строк

Раньше было два линтера: гейт `check_strings.py` и черновик скилла `lint_strings.py`. Теперь один: `tools/loc/check_strings.py`. В него перенесены 4 правила черновика: глоссарий, `origin_*`, префикс ключа по таблице, строки `legal-locked`. Статусы везде одни: `draft`, `review`, `accepted`.

| Файл | Что это |
|---|---|
| `tools/loc/check_strings.py` | Гейт `text-loc`, проверка `loc.check_strings` (`tools/dod/text-loc.yaml`) |
| `tools/loc/examples/*.csv` | 4 таблицы образца (`tutorial`, `tag`, `death`, `legal`) и `glossary.csv` |
| `tools/loc/examples/input_actions.json` | Пример списка действий ввода (решение L-12) |
| `tools/loc/examples-red/*.csv` | Строки с заложенными дефектами и изменённая юридическая строка |

Доказательства: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/gates/check_strings.log` и `toolkit/evidence/tasks/crosscheck_check_strings.log`.

## Формат таблицы

Файл `content/loc/<таблица>.csv`, ключ `<таблица>.<область>.<имя>`. Таблицы: `ui`, `tutorial`, `events`, `cutscenes`, `death`, `forks`, `endings`, `tag`, `journal`, `breeds`, `traits`, `modules`, `store`, `steam`, `a11y`, `legal`.

| Колонка | Обязательна | Что писать |
|---|---|---|
| `key` | да | `tutorial.prologue.free`. Первая часть = имя файла |
| `context` | да | Где видно и что происходит. Переводчику без этого не понять |
| `slot` | нет | `hint`, `caption`, `button`, `body`, `tag` |
| `max_chars` | да | Лимит длины. Плейсхолдер считается за 4 знака, `{input:...}` за 2 |
| `en`, `ru` | да | Обычная строка |
| `en_one`, `en_other`, `ru_one`, `ru_few`, `ru_many`, `ru_other` | нет | Строка с числом. Категории CLDR; `en` и `ru` тогда пустые |
| `origin_en`, `origin_ru` | да | `human`, `ai_draft`, `ai_translated`, `ai_edited_by_human` — для раскрытия ИИ (NR-09) |
| `status` | да | `draft`, `review`, `accepted`. С M4 в сборку идут только `accepted` (`--require-accepted`) |
| `source_ref` | нет | Карточка, событие или факт библии |
| `notes` | нет | `legal-locked` — юридический текст |

Unity Localization 1.5 переводит формы в Smart String `{n:plural:...}`; форматтер использует категории CLDR и локаль таблицы, это покрывает русские one/few/many ([Unity docs](https://docs.unity3d.com/Packages/com.unity.localization@1.5/manual/Smart/Plural-Formatter.html); проверено в `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/checkpoints/narrative-loc.research.json`).

## Правила

- **Никаких буквальных клавиш.** Вместо «Нажми E» — `{input:snout_push}`. Глиф подставляет игра по активному устройству: так требует Valve для Deck ([partner.steamgames.com](https://partner.steamgames.com/doc/steamdeck/compat)). Список действий — `content/loc/actions.json`, решение L-12.
- **Плейсхолдеры одинаковые** во всех заполненных колонках строки.
- **Глоссарий** (`content/loc/glossary.csv`): `forbidden_ru` и `forbidden_en` через `|`. Пример: «кабан» вместо «хряк» — ошибка. Пока файла нет, гейт пишет предупреждение `no_glossary`.
- **Язык-источник** — по решению NR-00. Второй язык — адаптация, а не дословный перевод.
- **Юридические строки** (`notes=legal-locked`) меняй только в пределах прямого поручения O в чате. До слияния O может изменить или отменить поручение. Поручения достаточно, в том числе после push. Соблюдай [обычные правила PR](../../../AGENTS.md#8-pull-request-ревью-и-слияние-в-main). [Решение O от 16.12.2026](https://github.com/cl4uneck/pig-game-development/issues/1384#issuecomment-7774675319) задаёт порядок работы и само по себе не утверждает тексты.
- **Сравнение с базой** (`--baseline-ref` или `--baseline DIR`) показывает изменение текста и снятие метки как `legal_locked_changed`, удаление ключа как `legal_locked_removed`. Оба сообщения имеют уровень `info` даже с `--strict`. Нечитаемая база и технические ошибки строк останавливают проверку.
- **Факты о свиньях** — только [S] и [E] из библии этологии с идентификаторами источников в `source_ref`.

## Порядок работы агента

1. Прочитай `docs/narrative/tone-guide.md`, `rubric.yaml`, `content/loc/glossary.csv`, карточку задачи.
2. Пиши строки на языке-источнике, `origin_<язык>=ai_draft`, `status=draft`.
3. Сделай второй язык, `origin=ai_translated`.
4. Прогони гейт:

```bash
python3 tools/harness/run_gate.py --type text-loc
```

Для быстрой проверки таблиц и импорта выполни

```bash
python3 tools/loc/import_strings.py --baseline-ref origin/main \
  --out .evidence/loc/projection.json --report .evidence/loc/loc_report.json --pseudo-out .evidence/loc/pseudo
```

5. Подложи ошибку (буквальная клавиша, пустой `ru_many`) и покажи красный прогон. Верни как было.
6. Собери `review/<партия>.md`: ключ — ru — en — обратный перевод — оценка рубрики. Приложи отчёт оценки по рубрике к PR.
7. После ответа S поставь `status=accepted` только по строкам, которые он принял. Где S переписал сам — `origin=ai_edited_by_human`.

## Проверки гейта `text-loc`

| Проверка | Где | Статус |
|---|---|---|
| Ключи событий в таблицах | `tools/narrative/lint_event.py --strings` | готово, в гейте |
| Ключи из C# в таблицах | `tools/loc/hardcoded_scan.py --coverage` | в гейте |
| Зашитые строки в C# и UXML | `tools/loc/hardcoded_scan.py` | в гейте |
| Вылезания под псевдолокалью | `ui_text_audit` (NR-02) | не написан; файлы псевдолокали уже пишет `check_strings.py --pseudo-out` |
| Глифы шрифта | `tools/loc/glyphs.py` на fontTools (NR-02) | не написан |
| Разметка фактов и ссылки на источники | `python3 tools/narrative/fact_lint.py content/loc --facts <каталог-фактов.json>` | запускай отдельно с JSON-каталогом фактов, подключение к гейту запланировано |
