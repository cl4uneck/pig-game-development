# M5: комплектность глифов en и ru — методика и контрольные случаи

Статус: **методика и контрольные случаи; сборка и рендер шрифтов в Unity не выполнялись.** Шрифтового файла в репозитории нет, поэтому сверка «символы строк ↔ cmap шрифта» просчитана на внешних системных шрифтах как проверка инструмента, а не как результат приёмки. Задача M5-GLYPH-PACK-COVERAGE, 2026-12-13.

Документ отвечает на два разных вопроса и не смешивает их:

1. **Есть ли в выбранном шрифте все символы, которые игра обязана уметь показать** (латиница, кириллица с `Ё`/`ё`, цифры, пунктуация, длинное тире, неразрывный пробел, знаки валют/процентов/стрелок). Это проверяется **от набора символов**, независимо от текущего содержимого таблиц.
2. **Покрывает ли шрифт фактические символы `content/loc/strings.csv`** — проверка **от данных**: множество кодовых точек таблицы против набора глифов.

Оба счётчика независимы: пустая или короткая таблица даёт 100% по второму вопросу и ничего не говорит о первом.

## Основания и охват

| Источник | Что задаёт |
|---|---|
| [ADR-013, «Интерфейс», п. 3 и 5](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-013-ui-toolkit-and-audio-mix.md) | «Шрифты выбираем с подтверждённой лицензией и покрытием символов» (п. 5); подсказки ввода используют токены, а глифы ввода приходят из Steamworks после возврата к Steam по ЗР-04 (п. 3) — то есть **текстовые стрелки в подсказках не обязательны**, если решение принято в пользу глифов Steamworks |
| [ADR-013, «Что проверяет CI»](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-013-ui-toolkit-and-audio-mix.md) | «`check_font.py` проверяет глифы» — гейт назван, но в репозитории разработки не реализован |
| [ADR-015, «Формат строк» и «Последствия»](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-015-texts-localization-and-cutscenes.md) | Таблицы `content/loc/*.csv`; псевдолокаль расширяет строки примерно на 40%; для M3 «обязательны покрытие en/ru, **глифы** и читаемый UI в псевдолокали» |
| [Роадмап, строка 2.19](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md) | «UI и шрифты: UI Toolkit, геймпад, раскладка, **глифы**» — критерий «0 вылезаний» |
| [Роадмап M5](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md) | «**Шрифт с кириллицей (OFL) в реестре**» — требование M5, на 2026-12-13 не выполнено: шрифта в `assets/` нет |
| [Роадмап M6](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md) | «30 fps при 800p, шрифт ≥ 9 px» — нижняя граница кегля; из неё следует требование к **читаемости мелких знаков** (`%, ₽, →`), но не к их наличию |
| [Чек-лист доступности, D7 и E7](https://github.com/cl4uneck/pig-game-base/blob/main/design/m3-accessibility-input-checklist.md) | D7: «Резервный шрифт для имён с символами вне основного шрифта» — срок M4, не выбран; E7: «Покрытие символов шрифта: `check_font.py`, лицензия OFL и покрытие символов en и ru» — 2.19 |
| [`tools/dod/ui.yaml`](../../tools/dod/ui.yaml), [`tools/dod/text-loc.yaml`](../../tools/dod/text-loc.yaml) | Проверки `ui.check_font` («Шрифт OFL, покрытие глифов en/ru/псевдо») и `loc.glyphs` («`check_font.py`: все символы en/ru/псевдо есть в шрифте»); обе — `impl: planned`, `planned_in: M2 2.19` |
| [`content/loc/strings.csv`](../../content/loc/strings.csv) | Фактическая таблица, по которой считается второй счётчик. Blob `b2fbc36`, 2 строки данных, колонки `key,context,en,ru,ru_few,ru_many` |

Версии: работа ведётся в worktree `dev-task-482`, ветка `task/482-m5-glyph-pack-coverage`, база `815888b`. Таблица `strings.csv` не менялась: `git rev-parse HEAD:content/loc/strings.csv` = `b2fbc365a45b35c0244261d744e42760f007cecd` = `git hash-object content/loc/strings.csv`.

## Границы применения

- **Нет шрифтового файла.** Правая часть сверки (набор глифов) отсутствует, поэтому «шрифт игры» в этом документе не проверен ни разу. Всё, что ниже посчитано на `Arial.ttf`, `Helvetica.ttc`, `Georgia.ttf`, `Verdana.ttf`, `SFNS.ttf`, `Arial Unicode.ttf`, — **проверка работоспособности инструмента на внешних файлах**. Это не кандидат в шрифт игры, не лицензионная проверка и не доказательство приёмки.
- **Нет рендера.** Символ `□` (tofu) в этом документе — ожидаемое поведение UITK при отсутствии глифа и в основном, и в резервном шрифте. Визуально он не наблюдался: Unity не запускался, скриншотов нет.
- **Данных мало.** В таблице две строки (имена пород), 22 различные кодовые точки, ни одной цифры, знака пунктуации, `Ё`/`ё`, неразрывного пробела, знака валюты. Второй счётчик на текущих данных почти ничего не проверяет — это граница, а не прохождение.
- **Смежные документы.** Длины строк, кегль и переполнение — [m3-localization-overflow-cases.md](m3-localization-overflow-cases.md); наличие и полнота ключей — [m3-localization-runtime-trace.md](m3-localization-runtime-trace.md); классы дефектов CSV — [m2-text-gate-defect-cases.md](m2-text-gate-defect-cases.md). Здесь — только символы против глифов.
- **Steamworks-глифы ввода** (D5) не входят: до ЗР-04 их нет, и текстовые стрелки остаются единственным способом нарисовать направление.

## Набор требуемых символов (164 кодовые точки)

Набор задан в скрипте группой `all` = `core` (143) + `extra` (21). Группы можно запрашивать по отдельности (`--require cyrillic`), чтобы локализовать дефект.

| Группа | Символы и коды | Кол-во | Зачем в игре |
|---|---|---|---|
| `latin_basic` | `A–Z` U+0041–U+005A, `a–z` U+0061–U+007A | 52 | en-тексты, названия пород, HUD, ники |
| `digits` | `0–9` U+0030–U+0039 | 10 | очки, таймер, «180 дней», счётчики 1–4 игроков |
| `cyrillic` | `А–Я` U+0410–U+042F, `а–я` U+0430–U+044F, `Ё` U+0401, `ё` U+0451 | 66 | ru-тексты; `Ё`/`ё` выделены отдельно, потому что в шрифтах с частичной кириллицей отсутствуют чаще всего |
| `punct_basic` | `. , ; : ! ? ( ) [ ] " ' / \ -` | 15 | обычная пунктуация и пути/форматы в текстах |
| `punct_typo` | `—` U+2014, `–` U+2013, `«` U+00AB, `»` U+00BB, `…` U+2026, `‘` U+2018, `’` U+2019, `“` U+201C, `”` U+201D | 9 | русская типографика: длинное тире в репликах, «ёлочки», многоточие |
| `space_nbsp` | U+00A0 | 1 | неразрывный пробел (см. «layout-only» ниже) |
| `marks` | `%` U+0025, `$` U+0024 | 2 | множитель на бирке, проценты, суммы |
| `currency` | `₽` U+20BD, `€` U+20AC, `£` U+00A3 | 3 | цены и суммы; `₽` — знак валюты ru-локали |
| `arrows` | `→` U+2192, `↑` U+2191, `←` U+2190, `↓` U+2193, `▲` U+25B2, `▼` U+25BC | 6 | направления в подсказках и схеме побега, пока глифов Steamworks нет |
| `pseudo` | `⟦` U+27E6, `⟧` U+27E7 | 2 | **только аудит псевдолокали** (ADR-015, карточка narrative-loc): обёртка строк. Не входит в `all`, запрашивается `--require pseudo` |
| `tofu_marker` | `□` U+25A1 | 1 | диагностический маркер «глифа нет»; от шрифта **не требуется**, нужен только для описания расхождения |

Ожидание по локалям: шрифт **общий на обе локали**, поэтому кириллица требуется и там, где en-текст её не содержит (ники игроков, названия, будущие ru-строки в том же шрифте). Обратное неверно: латиница в ru-строках появляется (бренды, `%`, `$`), поэтому базовая латиница в ru-наборе тоже нужна.

### Три исхода для одного символа

| Исход | Условие | Влияние на прогон |
|---|---|---|
| `covered` | кодовая точка есть в cmap основного шрифта | норма |
| `layout-only` | U+00A0, U+00AD, U+200B отсутствуют в cmap | **не дефект сам по себе**: у этих символов нет собственной формы. Требуется отдельная проверка раскладки (U+00A0 не схлопывается и не рисуется как `□`); регистрируется как `layout_only_missing`, статус прогона не меняет |
| `covered_by_fallback` | нет в основном шрифте, есть в резервном (D7) | допустимо, но только пока резервный шрифт реально подключён в `PanelSettings`; без подключения это дефект |
| `tofu` | нет ни в основном, ни в резервном | **дефект**: игрок увидит `□` |

## Контрольные случаи

Колонка «регистрация расхождения» описывает, что именно остаётся в репозитории после провала. Общий формат — в разделе «Регистрация расхождения».

| ID | Исходные условия | Действия | Ожидаемый результат | Регистрация расхождения |
|---|---|---|---|---|
| GLY-01 | Выбранный шрифтовой файл; строки en из `strings.csv` (11 кодовых точек: `L M a c d e g i l n r`) | `--font <файл> --require latin_basic` | `required_missing` пусто; en `coverage_pct` 100.0 | `glyph-report.json` + issue; в тексте — `U+0041–U+005A`, `U+0061–U+007A` |
| GLY-02 | Тот же файл; ru-колонка (11 кодовых точек: `Л М а г д и л н р с ц`) | `--require cyrillic`: сначала `--require all`, затем сужение до группы | `А–Я`, `а–я`, `Ё` U+0401, `ё` U+0451 присутствуют; tofu нет | `missing_from_font` с кодом `U+0401`/`U+0451` и ключом строки, где символ встречается (или «набор, не контент») |
| GLY-03 | Файл-кандидат | `--require digits` | Все 10 цифр присутствуют | `U+0030–U+0039` по отдельности; отсутствие `0`/`1` — блокирующий дефект (очки, таймер) |
| GLY-04 | Файл-кандидат | `--require punct_basic` | 15 знаков присутствуют | Перечень отсутствующих кодов |
| GLY-05 | Файл-кандидат | `--require punct_typo` | `—` U+2014, `«»`, `…` и остальные 9 присутствуют | Отдельная строка на каждый знак: замена на ASCII-аналог — **решение**, а не молчаливая правка |
| GLY-06 | Файл-кандидат, строки с U+00A0 | `--require space_nbsp` | U+00A0 попадает в `layout_only_missing` (не в `required_missing`); прогон не краснеет; **отдельно** — визуальная проверка в UITK, что NBSP не схлопывается и не рисуется `□` | Если визуально `□` или склейка слов — дефект раскладки с кодом `U+00A0` и путём `TextElement` |
| GLY-07 | Файл-кандидат | `--require marks,currency` | `%`, `$`, `₽`, `€`, `£` присутствуют; иначе есть **записанное решение** не использовать знак в текстах (тогда он исключается из набора в скрипте, а не игнорируется) | `U+20BD` как отдельный дефект: измерено, что даже крупные шрифты его не имеют (см. ниже) |
| GLY-08 | Файл-кандидат | `--require arrows` | `→ ↑ ← ↓ ▲ ▼` присутствуют **или** принято решение о глифах Steamworks (D5) и стрелки убраны из текстов | `U+2190–U+2193`, `U+25B2`, `U+25BC`; для решений — ссылка на D5/ЗР-04 |
| GLY-09 | Основной шрифт без символа (например, без `ё`), резервный — с ним | `--fallback <резервный>` | Символ уходит в `covered_by_fallback`, `tofu_total` = 0, статус `pass`; если резервного нет — `missing_from_font`, `tofu_total` = 1, статус `fail` | Дефект только при `tofu`; при `covered_by_fallback` — пункт «резервный шрифт подключён в `PanelSettings`» проверяется отдельно |
| GLY-10 | `content/loc/strings.csv` (blob `b2fbc36`) | `--inventory-only`: инвентарь кодовых точек по колонкам; затем `--font <файл>` | `outside_required_set` пусто по каждой колонке; покрытие фактических символов 100% | Символ вне набора — расширение набора отдельным решением; символ в наборе, но не в шрифте — `missing_from_font` с ключом |
| GLY-11 | Аудит псевдолокали (обёртка `⟦…⟧`) | `--require pseudo` на файле, которым аудит рисует строки | Маркеры присутствуют **или** аудит использует другой маркер | Измерено: ни `Arial.ttf`, ни `SFNS.ttf` не содержат U+27E6/U+27E7 — аудит на них покажет `□` вместо маркеров и даст ложные дефекты «нет обёртки» |
| GLY-12 | Нет файла / файл не шрифт и не инвентарь / неизвестная группа | Запуск с неверным аргументом | Код возврата 2, сообщение в stderr, файлы отчёта не создаются | Не дефект игры; дефект инструмента — issue с командой и кодом 2 |

Каждый случай выполняется дважды: на **основном** шрифте и на **цепочке основной + резервный**. Прогон только по основному шрифту не отвечает на вопрос D7.

## Сверка с фактическими строками `content/loc/strings.csv`

Инвентарь снят `--inventory-only` на blob `b2fbc36` (3 строки файла: заголовок + 2 строки данных).

| Колонка | Различных кодовых точек | Символы | Вне набора `all` |
|---|---|---|---|
| `en` | 11 | `L M a c d e g i l n r` | 0 |
| `ru` | 11 | `Л М а г д и л н р с ц` | 0 |
| `ru_few` | 0 | — | 0 |
| `ru_many` | 0 | — | 0 |
| объединение | 22 | `LMacdegilnr` + `ЛМагдилнрсц` | 0 |

Что из этого следует:

- **Набор символов покрывает данные с запасом**: ни одного кода вне `all`, поэтому второй счётчик для любого шрифта с латиницей и кириллицей даёт 100%.
- **Рискованные классы данными не упражняются**: нет цифр, пунктуации, `Ё`/`ё`, U+00A0, `₽`, стрелок. Их наличие проверяется только **от набора** (GLY-01…GLY-08) — то есть до появления контента, а не после.
- `ru_few`/`ru_many` пусты, поэтому множественные формы не добавляют символов; при заполнении они попадут в те же колонки и будут учтены автоматически (скрипт берёт все колонки, кроме служебных).

## Проверка инструмента на внешних шрифтах (не результат приёмки)

Прогон `--require all` по фактической таблице на шести системных шрифтах macOS 2026-12-13:

| Шрифт (внешний, не кандидат) | Кодовых точек в cmap | `required_missing` | Статус (код возврата) |
|---|---|---|---|
| `Arial.ttf` | 2792 | `U+20BD ₽` | `fail` (1) |
| `Arial Unicode.ttf` | 38917 | `U+20BD ₽` | `fail` (1) |
| `Helvetica.ttc` | 2067 | `U+20BD ₽`, `← ↑ → ↓ ▲ ▼` | `fail` (1) |
| `Georgia.ttf` | 1111 | `U+20BD ₽`, `← ↑ → ↓ ▲ ▼` | `fail` (1) |
| `Verdana.ttf` | 738 | `U+20BD ₽`, `← ↑ → ↓ ▲ ▼` | `fail` (1) |
| `SFNS.ttf` | 1686 | пусто | `pass` (0) |

Три вывода, которые переносятся на выбор шрифта игры (и остаются требованиями, пока не проверены на реальном файле):

1. **Знак `₽` — реальный дефект, а не теория.** Его нет даже в шрифте на 38 917 кодовых точек. Либо шрифт с U+20BD, либо записанное решение не использовать `₽` (писать «руб.»), либо резервный шрифт.
2. **Стрелки отсутствуют в шрифтах с базовой кириллицей.** Подсказки направления на текстовых стрелках требуют отдельного шрифта; альтернатива — D5/Steamworks после ЗР-04.
3. **`Ё`/`ё` и U+00A0 во внешних шрифтах есть**, то есть «шрифт без ё» — не универсальный риск, но конкретная проверка GLY-02 остаётся обязательной: дефект появляется у файлов с частичной кириллицей, а не у всех.

Красный кейс на реалистичной строке (`/tmp`, в репозиторий не попадает) — `Arial.ttf`, таблица с `₽`, `—`, `→`, `%`, `$`:

```csv
key,context,en,ru,ru_few,ru_many
ui.demo.red,red,"Prices: 50% and $5 — go → there","Цены: 50% и ₽5 — Ёжик пошёл → там",,
```

Код возврата **1**, отчёт `arial-red.json` (сокращены пустые ветки `ru_few`/`ru_many`):

```json
{
  "source": "font:Arial.ttf",
  "font_codepoints": 2792,
  "required": 164,
  "required_missing": ["U+20BD ruble sign"],
  "layout_only_missing": [],
  "locales": {
    "en": {"distinct_codepoints": 21, "missing_from_font": [], "coverage_pct": 100.0},
    "ru": {"distinct_codepoints": 24, "missing_from_font": ["U+20BD ruble sign"], "coverage_pct": 95.8}
  },
  "tofu_total": 1,
  "status": "fail"
}
```

Расхождение локализовано: en чист, ru теряет `₽` — ровно то, что должен показать гейт.

## Воспроизводимый пересчёт

Скрипт живёт только в `/tmp` (в репозиторий не коммитится), stdlib only, Python 3.12. Полный текст — в приложении ниже.

```bash
python3.12 -B /tmp/glyph-482/glyph_coverage.py --selftest
```

Синтетика: таблица `synthetic-strings.csv` (одна строка, реалистичный en/ru текст с `—`, `50%`, `$`, `₽`, `→`, `Ё`/`ё`), инвентари `glyphs-green.txt`, `glyphs-no-yo.txt`, `glyphs-no-rub.txt`, `glyphs-no-nbsp.txt`, `glyphs-backup-yo.txt`. Наблюдаемый вывод (код возврата **0**):

```text
[ok] green: status pass, no tofu
[ok] green: nothing in required_missing / layout_only_missing
[ok] no-U+00A0: status stays pass, NBSP lands in layout_only_missing
[ok] red ё: U+0451 in required_missing
[ok] red ё: ru missing_from_font contains ё
[ok] red ё: tofu_total == 1 (only ru)
[ok] red ё: en stays clean
[ok] red ё: status fail
[ok] red ₽: U+20BD in ru missing
[ok] red ₽: status fail
[ok] red ₽: en clean
[ok] ё + fallback font: pass, ё in covered_by_fallback, no tofu
synthetic validation passed: green=pass, red cases reproduce missing U+0451 / U+20BD
```

| Кейс | Ожидание | Факт (скрипт) |
|---|---|---|
| Зелёный: инвентарь = текст + `all` | `pass`, `tofu_total` 0, `required_missing` пусто | да |
| Красный `ё`: из инвентаря удалён U+0451 | `U+0451` в `required_missing`, `tofu_total` 1 только в ru, `fail` | да |
| Красный символ: удалён U+20BD | `₽` в `missing_from_font` ru, en чист, `fail` | да |
| Красный NBSP: удалён U+00A0 | `status` остаётся `pass`, NBSP в `layout_only_missing` | да |
| Fallback: сломанный инвентарь + резервный | `pass`, `ё` в `covered_by_fallback`, `tofu_total` 0 | да |

Скрипт возвращает 0 только если воспроизведены **все 12** утверждений; на любом расхождении печатает `synthetic validation failed: [...]` и выходит с кодом 1.

Порядок прогона на реальном шрифте (когда файл появится):

```bash
python3.12 -B /tmp/glyph-482/glyph_coverage.py --strings content/loc/strings.csv \
  --inventory-only --json /tmp/glyph-482/strings-inventory.json
python3.12 -B /tmp/glyph-482/glyph_coverage.py --strings content/loc/strings.csv \
  --font <путь к шрифту> --fallback <путь к резервному> \
  --json /tmp/glyph-482/glyph-report.json
python3.12 -B /tmp/glyph-482/glyph_coverage.py --strings content/loc/strings.csv \
  --font <путь к шрифту> --require pseudo
```

Коды возврата: `0` — покрытие полное, `1` — есть `required_missing` или `tofu`, `2` — ошибка аргументов или чтения файла.

## Регистрация расхождения

Единый формат записи на каждый отсутствующий символ (в `.evidence/<issue>/glyph-report.json` и в тексте issue):

| Поле | Значение |
|---|---|
| `key` | ключ строки из `content/loc/*.csv`, где символ встречается; для символа только из набора — `null` и пометка «набор, не контент» |
| `locale` | `en` / `ru` / `both` |
| `char` | сам символ и код: `ё`, `U+0451` |
| `class` | `missing_from_font` / `layout_only_missing` / `tofu` |
| `source` | `font:<имя файла>`, `inventory:<имя>`, либо `both` |
| `decision` | `fix-font` / `fallback` / `exclude-from-set` (для `exclude` обязательна ссылка на принятое решение) |
| `evidence` | путь к скриншоту `TextElement` и/или вывод скрипта с кодом 1 |

Порядок: (1) прогон скрипта, код возврата и `glyph-report.json`; (2) issue `type:task` с метками `M5`, `repo:development`, `prio:*` и ссылкой на ключ + код символа; (3) при визуальном подтверждении — скриншот экрана на 1280×800 и `PanelSettings`, где подключён (или не подключён) резервный шрифт.

Красным считается прогон при `required_missing > 0` или `tofu > 0` для любого класса, кроме `layout_only_missing`. Пустой список строк — **не** прохождение (критерий 7 M3).

## Открытые решения

Не приняты и здесь не выдуманы:

1. **Финальный шрифтовой файл.** Ни один файл не выбран и не внесён в `assets/` и реестр происхождения. Требования к нему после этой задачи: OFL-совместимая лицензия (ADR-013 п. 5, allowlist `OFL-1.1`), кириллица с `Ё`/`ё`, `—`, `«»`, `…`, `%`, `₽` (или решение без `₽`), стрелки (или решение D5). Владелец выбора — S (ADR-013, «Что меняется для людей»).
2. **Резервный шрифт (D7).** Срок M4, не выбран; до выбора класс `covered_by_fallback` не применяется, и любой отсутствующий символ считается тофу.
3. **Маркеры псевдолокали `⟦⟧`.** Измерено отсутствие U+27E6/U+27E7 в проверенных шрифтах. Решение: шрифт с этими кодами, другой маркер (например `[[ ]]`) или признание, что обёртка видна только в текстовом отчёте аудита, а не в рендере.
4. **Табличные (tabular) цифры.** Наличие `0–9` не гарантирует одинаковой ширины; для таймера и счёта это отдельное требование к шрифту, здесь не проверяется.
5. **Нормализация перед сверкой.** Unicode NFC/NFKC может заменить визуально одинаковые последовательности. Решение: сверять кодовые точки как есть (байт-в-байт из CSV) или нормализовать — не принято; текущий скрипт не нормализует.
6. **Объём Unicode.** Порог «покрытие шрифта» задан списком групп, а не процентом Unicode. Расширение набора (например, символы из ников игроков вне латиницы/кириллицы) — отдельное решение.
7. **Владелец гейта.** `check_font.py` / `loc.glyphs` остаются `impl: planned`; кто переводит их в `ready` и на каком прогоне 2.19 — не назначено.
8. **Порог по локалям.** Требование «оба языка покрыты» относится к общему шрифту; допустимость отдельного шрифта на локаль (и связанная с ним верстка) не обсуждалась.

## Что закрывает и что не закрывает этот документ

- **Закрывает:** критерий «составить проверки наличия кириллицы, латиницы, знаков пунктуации и fallback шрифта, включая диагностику отсутствующих глифов» — методика, 12 контрольных случаев, набор из 164 кодовых точек, воспроизводимый пересчёт с зелёным и красными кейсами.
- **Не закрывает:** требование M5 «шрифт с кириллицей (OFL) в реестре» — файла нет; гейт `check_font.py` — не реализован; визуальное отсутствие `□` — не проверялось, Unity не запускался; резервный шрифт D7 — не выбран.

## Проверки документа

| Проверка | Код |
|---|---|
| `git diff --check` | 0 |
| `git diff --cached --check` | 0 |
| `python3.12 tools/supervisor_sync.py --dry-run --check-links` | 0 |
| `python3.12 -B -m unittest tests.test_docs_commands -v` | 0 |
| `python3.12 -B /tmp/glyph-482/glyph_coverage.py --selftest` (12 утверждений: зелёный + 4 красных) | 0 |
| `--inventory-only` на `content/loc/strings.csv` (22 кодовые точки, 0 вне набора) | 0 |
| `--font SFNS.ttf --require all` (зелёный путь инструмента на реальном шрифте) | 0 |
| `--font Arial.ttf` на реалистичной строке с `₽` (красный путь, tofu=1) | 1 |
| `--require pseudo` на `Arial.ttf` и `SFNS.ttf` (U+27E6/U+27E7 отсутствуют) | 1 |

## Приложение. Полный текст скрипта пересчёта

Запускать из `/tmp`; в репозиторий файл не попадает. Никаких зависимостей, кроме stdlib.

```python
#!/usr/bin/env python3.12
"""glyph_coverage.py - coverage of the actual string codepoints by a font (or a glyph inventory).

Stdlib only. Exit 0 when the requested recount reproduces every expected result,
1 when any case diverges (or tofu is found), 2 on usage/IO error.

Modes:
  --font FILE            real .ttf/.otf/.ttc: cmap formats 4 and 12 are parsed with struct
  --glyphs FILE          plain inventory: one codepoint per line ("U+0451", "0x451") or raw text
  --strings FILE         localization CSV; every column except key/context is a locale column
  --require GROUPS       comma list: core,extra,all (default all)
  --locale COL           restrict to one locale column
  --json OUT             machine report
  --selftest             synthetic green + red cases; exit 0 only if all reproduced
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path

NBSP = "\u00a0"
TOFU = "\u25a1"  # □ generic missing-glyph box used by Unity/UITK font fallback
# Codepoints that affect layout but have no visible glyph of their own: their absence
# from cmap is not tofu, so they are reported apart from the hard missing set.
LAYOUT_ONLY = {0x00A0, 0x00AD, 0x200B}  # no-break space, soft hyphen, zero-width space

GROUPS: dict[str, list[str]] = {
    "latin_basic": [chr(c) for c in range(0x41, 0x5B)] + [chr(c) for c in range(0x61, 0x7B)],
    "digits": [chr(c) for c in range(0x30, 0x3A)],
    "cyrillic": [chr(c) for c in range(0x410, 0x450)] + ["\u0401", "\u0451"],  # А-я, Ё, ё
    "punct_basic": list(".,;:!?()[]\"'/\\-"),
    "punct_typo": list("\u2014\u2013\u00ab\u00bb\u2026\u2018\u2019\u201c\u201d"),
    "space_nbsp": [NBSP],
    "marks": list("%$"),
    "currency": ["\u20bd", "\u20ac", "\u00a3"],  # ₽ € £
    "arrows": ["\u2192", "\u2191", "\u2190", "\u2193", "\u25b2", "\u25bc"],  # → ↑ ← ↓ ▲ ▼
    "tofu_marker": [TOFU],
    # pseudo-locale audit markers (ADR-015 / narrative-loc): test-only, never shipped text,
    # so they are outside "all" and are requested with --require pseudo by the audit run.
    "pseudo": ["\u27e6", "\u27e7"],  # ⟦ ⟧
}
GROUPS["core"] = GROUPS["latin_basic"] + GROUPS["digits"] + GROUPS["cyrillic"] + GROUPS["punct_basic"]
GROUPS["extra"] = (GROUPS["punct_typo"] + GROUPS["space_nbsp"] + GROUPS["marks"]
                   + GROUPS["currency"] + GROUPS["arrows"])
GROUPS["all"] = GROUPS["core"] + GROUPS["extra"]

NAMES = {
    "\u0401": "КИРИЛЛИЧЕСКАЯ ЗАГЛАВНАЯ Ё", "\u0451": "кириллическая строчная ё",
    "\u2014": "em dash", "\u2013": "en dash", "\u00ab": "«", "\u00bb": "»",
    "\u2026": "ellipsis", NBSP: "no-break space", "\u20bd": "ruble sign",
    "\u20ac": "euro sign", "\u2192": "rightwards arrow", TOFU: "tofu/missing-glyph box",
}


def cp_name(ch: str) -> str:
    label = NAMES.get(ch)
    head = f"U+{ord(ch):04X}"
    return f"{head} {label}" if label else head


# ---------------------------------------------------------------- font reading
def _sfnt_offset(data: bytes) -> int:
    if data[:4] == b"ttcf":  # font collection: first face
        return struct.unpack(">I", data[12:16])[0]
    return 0


def font_codepoints(path: Path) -> set[int]:
    data = path.read_bytes()
    base = _sfnt_offset(data)
    num_tables = struct.unpack(">H", data[base + 4:base + 6])[0]
    tables: dict[bytes, tuple[int, int]] = {}
    for i in range(num_tables):
        off = base + 12 + 16 * i
        tag = data[off:off + 4]
        t_off, t_len = struct.unpack(">II", data[off + 8:off + 16])
        tables[tag] = (t_off, t_len)
    if b"cmap" not in tables:
        raise ValueError(f"{path}: no cmap table")
    cmap = tables[b"cmap"][0]
    n_sub = struct.unpack(">H", data[cmap + 2:cmap + 4])[0]
    best = None
    for i in range(n_sub):
        rec = cmap + 4 + 8 * i
        pid, eid, sub_off = struct.unpack(">HHI", data[rec:rec + 8])
        fmt = struct.unpack(">H", data[cmap + sub_off:cmap + sub_off + 2])[0]
        if (pid, eid) == (3, 10) and fmt == 12:
            best = (cmap + sub_off, 12)
            break
        if best is None and fmt in (4, 12):
            best = (cmap + sub_off, fmt)
    if best is None:
        raise ValueError(f"{path}: no usable cmap subtable")
    sub, fmt = best
    out: set[int] = set()
    if fmt == 4:
        seg2 = struct.unpack(">H", data[sub + 6:sub + 8])[0]
        seg = seg2 // 2
        ends = struct.unpack(f">{seg}H", data[sub + 14:sub + 14 + seg2])
        starts = struct.unpack(f">{seg}H", data[sub + 16 + seg2:sub + 16 + 2 * seg2])
        deltas_off = sub + 16 + 2 * seg2
        deltas = struct.unpack(f">{seg}h", data[deltas_off:deltas_off + seg2])
        ro_base = deltas_off + seg2
        ros = struct.unpack(f">{seg}H", data[ro_base:ro_base + seg2])
        for i in range(seg):
            if starts[i] == 0xFFFF:
                continue
            for c in range(starts[i], min(ends[i], 0xFFFE) + 1):
                if ros[i] == 0:
                    gid = (c + deltas[i]) & 0xFFFF
                else:
                    pos = ro_base + 2 * i + ros[i] + 2 * (c - starts[i])
                    gid = struct.unpack(">H", data[pos:pos + 2])[0]
                    if gid:
                        gid = (gid + deltas[i]) & 0xFFFF
                if gid:
                    out.add(c)
    else:  # format 12
        n_groups = struct.unpack(">I", data[sub + 12:sub + 16])[0]
        for i in range(n_groups):
            g = sub + 16 + 12 * i
            s, e, sg = struct.unpack(">III", data[g:g + 12])
            if sg:
                out.update(range(s, e + 1))
    return out


def inventory_codepoints(path: Path) -> set[int]:
    out: set[int] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        probe = line.lstrip()
        if probe.startswith("#"):
            continue
        if probe.upper().startswith(("U+", "0X")):
            out.add(int(probe[2:].split()[0], 16))
        else:
            out.update(ord(ch) for ch in line)
    return out


FONT_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1", b"ttcf")


def read_codepoints(path: Path) -> set[int]:
    """A font file is detected by its sfnt magic; anything else is read as a textual inventory."""
    with path.open("rb") as fh:
        head = fh.read(4)
    return font_codepoints(path) if head in FONT_MAGIC else inventory_codepoints(path)


# ------------------------------------------------------------- strings reading
def strings_by_locale(path: Path) -> dict[str, set[int]]:
    import csv

    out: dict[str, set[int]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return out
    skip = {"key", "context", "slot", "max_chars", "status", "source_ref", "notes",
            "origin_en", "origin_ru"}
    for col in rows[0].keys():
        if not col or col in skip or col.startswith("origin_"):
            continue
        chars = {ord(ch) for r in rows for ch in (r.get(col) or "")}
        out[col] = chars
    return out


def inventory_report(strings: Path, groups: list[str], locale: str | None) -> dict:
    required: set[int] = set()
    for g in groups:
        required.update(ord(ch) for ch in GROUPS[g])
    per_locale = strings_by_locale(strings)
    if locale:
        per_locale = {k: v for k, v in per_locale.items() if k == locale}
    out: dict = {"source": f"strings:{strings.name}", "groups": groups, "locales": {}}
    total: set[int] = set()
    for name, used in sorted(per_locale.items()):
        total |= used
        out["locales"][name] = {
            "distinct_codepoints": len(used),
            "chars": "".join(sorted(chr(c) for c in used)),
            "codepoints": [cp_name(chr(c)) for c in sorted(used)],
            "in_required_set": len(used & required),
            "outside_required_set": [cp_name(chr(c)) for c in sorted(used - required)],
        }
    out["union_distinct_codepoints"] = len(total)
    out["union_chars"] = "".join(sorted(chr(c) for c in total))
    out["outside_required_set_union"] = [cp_name(chr(c)) for c in sorted(total - required)]
    out["status"] = "inventory_only"  # right-hand side (font cmap) is not available
    return out


def report(strings: Path, have: set[int], groups: list[str], locale: str | None,
           source: str, fallback: set[int] | None = None) -> dict:
    fallback = fallback or set()
    required: set[int] = set()
    for g in groups:
        required.update(ord(ch) for ch in GROUPS[g])
    per_locale = strings_by_locale(strings)
    if locale:
        per_locale = {k: v for k, v in per_locale.items() if k == locale}
    uncovered_req = sorted((required - have - fallback) - LAYOUT_ONLY)
    fallback_req = sorted((required - have) & fallback)
    layout_missing = sorted((required - have) & LAYOUT_ONLY)
    res: dict = {
        "source": source,
        "fallback_size": len(fallback),
        "groups": groups,
        "font_codepoints": len(have),
        "required": len(required),
        "required_missing": [cp_name(chr(c)) for c in uncovered_req],
        "required_covered_by_fallback": [cp_name(chr(c)) for c in fallback_req],
        "layout_only_missing": [cp_name(chr(c)) for c in layout_missing],
        "locales": {},
    }
    tofu = 0
    for name, used in sorted(per_locale.items()):
        uncovered = sorted((used - have - fallback) - LAYOUT_ONLY)
        via_fb = sorted((used - have) & fallback)
        layout_used = sorted((used - have) & LAYOUT_ONLY)
        tofu += len(uncovered)
        res["locales"][name] = {
            "distinct_codepoints": len(used),
            "missing_from_font": [cp_name(chr(c)) for c in uncovered],
            "covered_by_fallback": [cp_name(chr(c)) for c in via_fb],
            "layout_only_missing": [cp_name(chr(c)) for c in layout_used],
            "covered_by_font": len(used) - len(uncovered),
            "coverage_pct": round(100.0 * (len(used) - len(uncovered)) / len(used), 1) if used else 100.0,
        }
    res["tofu_total"] = tofu
    res["status"] = "fail" if (uncovered_req or tofu) else "pass"
    return res


# ------------------------------------------------------------------- selftest
CHARSET_EN = "The pig ran off \u2014 Hedgehog ate 50% of feed for $5 and went \u2192 there"
CHARSET_RU = "Свинья убежала в хлев \u2014 Ёжик съел 50% корма за \u20bd5 и пошёл \u2192 там"
FIXTURE_STRINGS = (
    "key,context,en,ru,ru_few,ru_many\n"
    f'ui.selftest.green,green,"{CHARSET_EN}","{CHARSET_RU}",,\n'
)


def selftest(workdir: Path) -> int:
    strings = workdir / "synthetic-strings.csv"
    strings.write_text(FIXTURE_STRINGS, encoding="utf-8")

    def inventory(name: str, drop: set[str]) -> Path:
        chars = {ch for ch in CHARSET_EN + CHARSET_RU if ch not in drop}
        chars.update(ch for g in ("core", "extra") for ch in GROUPS[g] if ch not in drop)
        p = workdir / name
        p.write_text("\n".join(sorted(chars)), encoding="utf-8")
        return p

    green_inventory = inventory("glyphs-green.txt", set())
    green = report(strings, inventory_codepoints(green_inventory), ["all"], None, "synthetic-green")
    red_yo = report(strings, inventory_codepoints(inventory("glyphs-no-yo.txt", {"ё"})), ["all"],
                    None, "synthetic-no-yo")
    red_sym = report(strings, inventory_codepoints(inventory("glyphs-no-rub.txt", {"\u20bd"})), ["all"],
                     None, "synthetic-no-ruble")
    red_nbsp = report(strings, inventory_codepoints(inventory("glyphs-no-nbsp.txt", {NBSP})), ["all"],
                      None, "synthetic-no-nbsp")
    # the same broken inventory plus a reserve font: ё moves to covered_by_fallback, no tofu
    primary_no_yo = inventory_codepoints(workdir / "glyphs-no-yo.txt")
    backup = inventory_codepoints(inventory("glyphs-backup-yo.txt", set()))
    rescued = report(strings, primary_no_yo, ["all"], None, "synthetic-no-yo+fallback", backup)

    checks = [
        ("green: status pass, no tofu", green["status"] == "pass" and green["tofu_total"] == 0),
        ("green: nothing in required_missing / layout_only_missing",
         green["required_missing"] == [] and green["layout_only_missing"] == []),
        ("no-U+00A0: status stays pass, NBSP lands in layout_only_missing",
         red_nbsp["status"] == "pass"
         and any("U+00A0" in x for x in red_nbsp["layout_only_missing"])
         and not any("U+00A0" in x for x in red_nbsp["required_missing"])),
        ("red \u0451: U+0451 in required_missing", any("U+0451" in x for x in red_yo["required_missing"])),
        ("red \u0451: ru missing_from_font contains \u0451",
         any("U+0451" in x for x in red_yo["locales"]["ru"]["missing_from_font"])),
        ("red \u0451: tofu_total == 1 (only ru)", red_yo["tofu_total"] == 1),
        ("red \u0451: en stays clean", red_yo["locales"]["en"]["missing_from_font"] == []),
        ("red \u0451: status fail", red_yo["status"] == "fail"),
        ("red \u20bd: U+20BD in ru missing", any("U+20BD" in x for x in red_sym["locales"]["ru"]["missing_from_font"])),
        ("red \u20bd: status fail", red_sym["status"] == "fail"),
        ("red \u20bd: en clean", red_sym["locales"]["en"]["missing_from_font"] == []),
        ("\u0451 + fallback font: pass, \u0451 in covered_by_fallback, no tofu",
         rescued["status"] == "pass" and rescued["tofu_total"] == 0
         and any("U+0451" in x for x in rescued["locales"]["ru"]["covered_by_fallback"])),
    ]
    ok = True
    for label, passed in checks:
        print(f"[{'ok' if passed else 'FAIL'}] {label}")
        ok &= passed
    print(json.dumps({"green": green, "red_no_yo": red_yo, "red_no_ruble": red_sym,
                      "red_no_nbsp": red_nbsp, "red_no_yo_with_fallback": rescued},
                     ensure_ascii=False, indent=2))
    if not ok:
        print("synthetic validation failed: expected cases not reproduced", file=sys.stderr)
        return 1
    print("synthetic validation passed: green=pass, red cases reproduce missing U+0451 / U+20BD")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--strings", type=Path)
    ap.add_argument("--font", type=Path)
    ap.add_argument("--glyphs", type=Path)
    ap.add_argument("--fallback", type=Path,
                    help="reserve font/inventory: chars missing in the primary source are checked there first")
    ap.add_argument("--require", default="all")
    ap.add_argument("--locale")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--inventory-only", action="store_true",
                    help="print the codepoint inventory of the strings without a font")
    args = ap.parse_args()
    try:
        if args.selftest:
            work = Path(args.strings).parent if args.strings else Path(tempfile.mkdtemp(prefix="glyph-selftest-"))
            return selftest(work)
        if not args.strings:
            raise ValueError("--strings is required outside --selftest")
        groups = [g.strip() for g in args.require.split(",") if g.strip()]
        unknown = [g for g in groups if g not in GROUPS]
        if unknown:
            raise ValueError(f"unknown group(s): {', '.join(unknown)}")
        if args.inventory_only:
            res = inventory_report(args.strings, groups, args.locale)
            if args.json:
                args.json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if bool(args.font) == bool(args.glyphs):
            raise ValueError("give exactly one of --font / --glyphs")
        have = read_codepoints(args.font or args.glyphs)
        source = f"font:{args.font.name}" if args.font else f"inventory:{args.glyphs.name}"
        fb = read_codepoints(args.fallback) if args.fallback else set()
        res = report(args.strings, have, groups, args.locale, source, fb)
    except (OSError, ValueError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        args.json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
```
