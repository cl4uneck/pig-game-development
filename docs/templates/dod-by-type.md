# «Готово» по типам задач: версия для людей

Черновик от 9 декабря 2026, прогон `2026-12-09-autonomy-readiness`, пункт `toolkit-tasks`. Это предложение для ADR-009, команда его разбирает.

## Как читать

- **Источник правды — машинный файл.** Машинное «готово» лежит в `tools/dod/<type>.yaml` (схема `tools/dod/dod.schema.json`). Здесь приведена сводка для людей. При расхождении сверяйтесь с машинным файлом.
- **Тип задачи** стоит в issue меткой `type:<type>`. Продюсер ставит его при разборе майлстоуна (PROD-L1).
- **Агент не говорит «готово»**, пока Stop-хук (`stop_gate.py`) не увидел в манифесте `.evidence/<issue>/manifest.json` все обязательные проверки зелёными.
- **Красный, потом зелёный.** У каждой новой проверки есть прогон на подложенной ошибке. Без него проверка не считается.
- **Ревью PR** вне зоны самослияния выполняет один агент другого участника по [AGENTS.md §8](../../AGENTS.md#8-pull-request-ревью-и-слияние-в-main). Менеджер публикует `APPROVE` или `REQUEST_CHANGES` на проверенном SHA.
- **Приёмка человека** — пакетом в дайджесте (PROD-S1): не больше 3 итераций, ответ одной строкой.

## Общее для всех типов

| Что | Где | Кто проверяет |
|---|---|---|
| Манифест доказательств: команды, коды возврата, пути к отчётам, sha256, красный и зелёный прогон | `.evidence/<issue>/manifest.json` | `stop_gate.py` |
| Сырой вывод проверок, а не пересказ | `.evidence/<issue>/*.log`, `*.json` | ревьюер PR, если ревью нужно |
| Ссылка на issue и карточку | описание PR | автор PR |
| Вердикт ревью на проверенном SHA, если PR вне зоны самослияния | ревью в GitHub | менеджер сессии |
| Запись в `progress.md`, если задача меняет план | `progress.md` | агент |

## Сводная таблица

| Тип (`type:`) | Задачи этого типа | Машинный файл | Кто принимает | Главное доказательство |
|---|---|---|---|---|
| `code` | Код игры (`game/Assets/**/*.cs`, `*.asmdef`, `game/Packages`, `game/ProjectSettings`), симуляция `sim/` | `tools/dod/code.yaml` | только видимое игроку: S | `recompile --strict`, EditMode, T0, тест на баг |
| `asset-3d` | Модели, предметы, модули кита | `tools/dod/asset-3d.yaml` | S (золотые), C (выборочно предметы) | Лист 4 видов, линт, glTF-Validator, `geo_hash` |
| `animation` | Риги, клипы, ролики смерти, катсцены | `tools/dod/animation.yaml` | S | Лист и ролик ≤ 30 с, `anim_check.py`, 5 подложенных дефектов |
| `level-module` | Модули уровня, скелет стадии | `tools/dod/level-module.yaml` | S пачками по 10 | Снимки 4 ракурсов, граф проходов, валидатор 1–3, бот 95% |
| `design-data` | Решения, механики, числа, полосы | `tools/dod/design-data.yaml` | S, голос всех | `lint_content.py`, модель 2.15, `check_bands.py` |
| `text-loc` | Сюжет, тексты, переводы, строки UI | `tools/dod/text-loc.yaml` | S пакетом ≤ 2000 слов | `check_strings.py`, оценка по рубрике, `fact_lint.py` |
| `audio` | Банки звуков, музыка, микс | `tools/dod/audio.yaml` | S (голоса, музыка), C (шумы, UI) | `audio_analyze.py`, `coverage.py`, ролик банка |
| `ui` | Экраны, меню, шрифты, 2D, иконки | `tools/dod/ui.yaml` | S | FlowTests с геймпадом, LayoutTests en/ru/псевдо, листы экранов |
| `release` | Магазин, капсулы, трейлер, ачивки, сборки в Steam | `tools/dod/release.yaml` | S выбирает, O сверяет и жмёт кнопки | `steam_assets_check.py`, ffprobe, чек-лист Valve |
| `network` | Кооп, лобби, репликация, Steam P2P | `tools/dod/network.yaml` | C | Профили P0–P3, шлюзы G1–G3, логи двух сторон |
| `vfx-lighting` | Шейдеры, материалы, свет, VFX | `tools/dod/vfx-lighting.yaml` | S | Компиляция Metal и D3D11, контраст ≥ 3:1, SetPass |
| `perf` | Бюджеты кадра, памяти, сборки | `tools/dod/perf.yaml` | C | `perf.json`, `compare.py`, подложенная задержка 10 мс |
| `legal` | Лицензии, реестр, раскрытие ИИ, приватность | `tools/dod/legal.yaml` | O | `provenance.jsonl`, снимки условий, `deps_notices.py` |
| `tooling` | Инструменты `tools/`, «готово», хуки, скиллы, схемы контента, `.gitignore`, `AGENTS.md` | `tools/dod/tooling.yaml` | C | `tools/parallel_test_runner.py --full-gate`, `migrate_toolkit.py --check-only`, наборы Blender при правке генераторов |

Типы из задания `toolkit-tasks` и их метки:

| Тип для людей | Тип в метке |
|---|---|
| Код | `code` |
| 3D-ассет | `asset-3d` |
| Анимация | `animation` |
| Модуль уровня | `level-module` |
| Дизайн-данные | `design-data` |
| Сюжетный текст | `text-loc` (подтип `narrative`) |
| Локализация | `text-loc` (подтип `loc`) |
| Звук | `audio` |
| UI | `ui` |
| Маркетинговый ассет | `release` (подтип `marketing`) |


## Проверки в машинном «готово» на 9 декабря 2026

Исторический снимок от 9 декабря 2026. Актуальные наборы и статусы проверок указаны в `tools/dod/*.yaml`. `ready` означает, что инструмент был прогнан, `planned` обозначает запланированную проверку.

| Тип | Владелец «готово» | Проверки (`id` [статус]) | Кто принимает |
|---|---|---|---|
| `code` | C | `unity.recompile_strict` [planned], `unity.editmode_tests` [planned], `t0.dotnet_test` [planned], `lint.sim_boundary` [planned], `lint.asmdef_whitelist` [planned], `playtest.scripted` [planned], `repo.progress_updated` [ready] | none |
| `asset-3d` | C | `asset.build` [ready], `asset.provenance` [planned], `asset.unity_import_clean` [planned] | S |
| `animation` | C | `anim.check` [ready], `anim.deathclip_lint` [ready], `anim.engine_probe` [planned], `anim.frame_hash` [planned] | S |
| `level-module` | C | `content.lint_modules` [ready], `level.structure_check` [planned], `level.validator_t1_t3` [planned], `level.graph_vs_navmesh` [planned] | S |
| `design-data` | C | `content.lint` [ready], `design.check_bands` [planned], `design.bots_t0` [planned] | S |
| `text-loc` | C | `loc.check_strings` [ready], `narrative.lint_event` [ready], `loc.hardcoded_scan` [planned], `loc.ui_text_audit` [planned], `loc.glyphs` [planned], `loc.fact_lint` [planned] | S |
| `audio` | C | `audio.analyze` [ready], `audio.coverage` [planned], `audio.provenance` [planned], `audio.t2_run` [planned] | S, C |
| `ui` | C | `ui.strings` [ready], `ui.lint_uxml` [planned], `ui.check_font` [planned], `ui.flow_tests` [planned], `ui.layout_tests` [planned] | S |
| `release` | O | `store.assets` [ready], `store.ocr_text` [planned], `trailer.ffprobe` [planned], `release.vdf_lint` [planned] | O, S |
| `network` | C | `net.loopback_profiles` [planned], `net.protocol_version` [planned], `net.guest_presentation` [planned], `net.t3_session` [planned] | C |
| `vfx-lighting` | C | `vfx.shader_compile` [planned], `vfx.cross_platform_de` [planned], `vfx.contrast` [planned], `vfx.setpass` [planned] | S |
| `perf` | C | `perf.compare` [planned], `perf.memory` [planned], `perf.deck` [planned] | C |
| `legal` | O | `legal.provenance_all` [planned], `legal.license_denylist` [planned], `legal.deps_notices` [planned], `legal.credits_generated` [planned], `legal.secrets_scan` [planned] | O |
| `tooling` | C | `tooling.tests` [ready], `tooling.migrate_check` [ready], `tooling.assets_suite` [ready], `tooling.anim_suite` [ready] | C |

Дальше — по типу. В каждом разделе: что приложить, что проверяет машина, кто смотрит, что не считается «готово».

---

## code

**Машинное «готово»:** `tools/dod/code.yaml`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Лог `unity recompile --strict --format json` | 0 ошибок, 0 предупреждений CS0618 | Подложенный `Rigidbody.velocity` |
| Отчёт EditMode-тестов | Все зелёные | Подложенный падающий тест |
| Отчёт T0 (`dotnet test` по `sim/`) | Зелёный; линтер границы `sim/` без ссылок на `UnityEngine` | Подложенный `using UnityEngine` в `sim/` |
| Тест на каждый исправленный баг | Тест красный до правки, зелёный после | Тот же тест на старом коммите |
| Сценарный плейтест Game Test API, если меняется поведение | Отчёт ADR-008 без `error` | — |
| Скриншот или видео, если меняется видимое игроку | Снят командой движка, sha256 в манифесте | — |

- **Ревью:** агент другого участника читает дифф и проверяет результаты тестов.
- **Человек:** только если меняется видимое игроку (S по дайджесту).
- **Не готово:** «тесты проходят у меня» без лога; тест, который не падает на старом коде; правка YAML сцены руками.
- **Пока нет ответа на тикет 0.3:** Unity-шаги помечены «заблокировано», гейт — только `dotnet test` (задача 1.11).

## asset-3d

**Машинное «готово»:** `tools/dod/asset-3d.yaml`. Скиллы: `.agents/skills/model-prop`, `model-pig`, `model-character`. Проверки: `docs/checks/asset-checks.md`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Спека JSON ассета | Генератор строит только из спеки | — |
| `build-report.json` | Код 0, `geo_hash` | — |
| Вывод glTF-Validator | 0 ошибок | Битый GLB |
| `lint.json` (`glb_lint.py`) | Треугольники в бюджете, палитра ΔE2000 ≤ 3, ноги на полу, пивоты, 1 материал | 10 подложенных дефектов (пример: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/logs/red_*`) |
| Повторная сборка | `geo_hash` совпал (sha256 GLB не годится: экспорт Blender 5.2.5 не побайтовый) | — |
| Лист 4 видов, линейка масштаба | PNG в манифесте | — |
| Строка реестра | `assets/provenance.jsonl` | Ассет без строки |
| Импорт в Unity (после 0.3 и 1.13) | 0 предупреждений, `.meta` в коммите | `.meta` без пары |

- **Ревью:** другой вендор пересчитывает линт; `style_score` и ВЛМ только сортируют.
- **Человек:** S — золотые и ключевые ассеты (ART-S1…S3); C — предметы выборочно (по таблице делегирования ALL-02).
- **Не готово:** нет листа; лист из Workbench вместо TOON-превью (тёмные цвета обманывают); модель вне общей библиотеки стиля `pg_style.py`.

## animation

**Машинное «готово»:** `tools/dod/animation.yaml`. Скиллы: `.agents/skills/rig-quadruped`, `anim-clips`, `death-clip`. Проверки: `docs/checks/anim-checks.md`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Спеки `rig.*.json`, `clips.*.json` | Схема зелёная | — |
| `anim_check.py` по GLB, FBX и .blend | Скольжение < 2 см, проникновение < 1 см, петли замкнуты, нет NaN, ≤ 4 влияний | 5 подложенных дефектов (пример: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/anim/pig/defects/`) |
| Лист и ролик ≤ 30 с | mp4 прочитан обратно | — |
| Повторная сборка | Тот же GLB | — |
| Ролик смерти | `lint_deathclip.py` зелёный, у каждой причины `none` и `cartoon` | `examples-red/` |
| Хуки в движке (после 0.3) | FootContactProbe, RagdollGuard: 0 NaN на 1000 сидов | — |

- **Человек:** S по ANIM-S1…S4; тон смертей — голос всех (ANIM-ALL1).
- **Не готово:** клип без петли; клип только для одного телосложения, если спека требует двух (G-anim-2).

## level-module

**Машинное «готово»:** `tools/dod/level-module.yaml`. Скилл `author-module` пока не написан (обзор, раздел 9).

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| `content/modules/<id>.module.json` | Схема модуля; один JSON для префаба и графа проходов (ADR-004) | — |
| Отчёт валидатора уровня 1 | Каждая порода проходит ≥ 2 маршрута; генератор отклоняет ≤ 20% раскладок | Модуль с тупиком |
| Отчёт валидатора уровня 2 (после 2.4) | Уровни 1 и 2 сходятся ≥ 99% из 200 сидов | — |
| Отчёт бота | ≥ 95% проходов из 200 сидов, никто не застрял > 30 с | — |
| Снимки 4 ракурсов с сеткой 2 м, картинка графа | PNG в манифесте | — |

- **Человек:** S пачками по 10 модулей в пакете ревью (GD-07).
- **Не готово:** модуль без теста; граф и геометрия из разных файлов.

## design-data

**Машинное «готово»:** `tools/dod/design-data.yaml`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Решение `docs/design/decisions/D-NNN-*.md` | Ссылки на Р, варианты, голоса | Решение без голосов |
| `content/tunables/*.json` | У каждого числа `min`, `max`, `unit`, `source` | Число без `min` |
| `content/design/acceptance/*.json` | Машинные и человеческие пункты | — |
| Отчёт модели 2.15 или ботов | Воспроизводим по сиду; полосы `check_bands.py` | Полоса, которую бот нарушает |
| `spec_coverage.py` (для спеки kill-теста) | 0 пунктов «не решено» | — |

- **Человек:** S предлагает; все трое голосуют (Р34). Агент меняет числа сам только внутри рамки GD-04.
- **Не готово:** мнение LLM о балансе вместо прогона ботов.

## text-loc

**Машинное «готово»:** `tools/dod/text-loc.yaml`. Скиллы: `.agents/skills/narrative-event`, `.agents/skills/localization`. Карточки: `docs/cards/S-narrative.md`.

**Подтип `narrative`** (сюжет, события, журнал, титры):

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Данные `content/narrative/**/*.json` | `lint_event.py` (схема, ключи строк, ссылки на факты библии, вес, катсцена ≤ 8 с) | Событие с ключом, которого нет в CSV |
| `tools/narrative/fact_lint.py` (пишет NR-02) | Только факты [S] и [E] в тексте для игрока; [U] нет | Запись со ссылкой на [U] |
| Пакет `digest/<дата>/<партия>.md` | Ключ — ru — en — обратный перевод — оценка рубрики | — |
| Отчёт оценки по рубрике | Каждая строка выше порога рубрики | 3 подложенные плохие строки ниже порога |

**Подтип `loc`** (строки, переводы, UI-тексты):

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| `loc_report.json` (`tools/loc/check_strings.py`, проверка `loc.check_strings`) | Покрытие en = ru = 1.0; 0 зашитых строк; формы ru one/few/many/other; плейсхолдеры совпадают; длина ≤ `max_chars`; глоссарий | Строка без ru, сломанная форма, `E` вместо `{input:...}` |
| Снимки псевдолокали (+40%) | 0 вылезаний | Вылезающая строка |
| Глифы шрифта (`glyphs.py`) | 100% | Символ не из шрифта |
| Колонки `origin_en`, `origin_ru`, `status` | Есть у каждой строки | Строка без `origin` |

- **Человек:** S принимает пакет ≤ 2000 слов (NR-06); английский тон — ответственный по NR-00; строки `legal-locked` агент меняет только по прямому поручению O в чате.
- **Не готово:** строка в сборке M4+ со `status` ниже `accepted`.

## audio

**Машинное «готово»:** `tools/dod/audio.yaml`. Карточки: `docs/cards/audio-ui.md`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| `content/audio/banks/<id>.json` | Схема; флаги `gameplay_critical`, `distress` | — |
| Строки реестра и снимки условий | Лицензия из белого списка ADR-005 | Файл CC BY-NC |
| `analyze.json` (`tools/audio/audio_analyze.py`, проверка `audio.analyze`) | True peak ≤ −1 dBTP, нет клиппинга, тишина в начале ≤ 20 мс, громкость категории | Клиппующий файл |
| `coverage.json` | 100% событий; `events_missing = 0`; субтитр у каждого `gameplay_critical` | Событие без звука |
| `reel.mp3` + `reel-index.md` | Ролик 2–3 мин | — |

- **Человек:** S — голоса свиней и музыка; C — шумы и UI (AUI-S1, AUI-S2, AUI-C2).
- **Не готово:** агент выбрал звук сам, не дав послушать шорт-лист (AUI-C2); у музыки значок Content ID.

## ui

**Машинное «готово»:** `tools/dod/ui.yaml`. Карточка: AUI-S3, AUI-S4.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| UXML, USS по `theme.uss`, `flows/*.json` | `lint_uxml.py`; 0 зашитых строк | Литерал в UXML |
| FlowTests (InputTestFixture) | 100% переходов с геймпада, 0 ловушек фокуса | Кнопка без соседа по навигации |
| LayoutTests | en, ru, псевдо × 1920×1080, 1280×800, 1280×720, 3840×2160: 0 вылезаний; шрифт ≥ 17 px при 1080p | Длинная строка |
| Глифы ввода | Совпадают с активным устройством; токены `{input:...}` (L-12) | Буквальное «E» |
| Листы экранов en и ru, видео навигации 10 с | PNG и mp4 в манифесте | — |
| `check_font.py` | Шрифт OFL, покрытие символов | — |

- **Человек:** S по листам; C проверяет на Deck и PS-геймпаде (C-06).
- **Не готово:** экран, который работает только мышью.

## release

**Машинное «готово»:** `tools/dod/release.yaml`. Подтипы: `marketing` (капсулы, скриншоты, трейлер, тексты магазина), `steam` (сборки, ачивки, Cloud).

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| 8 картинок магазина точных размеров (920×430, 462×174, 1232×706, 748×896, 600×900, 3840×1240 без текста, логотип, фон) | `steam_assets_check.py`: размеры, OCR только название, на hero 0 слов | Капсула с надписью «Wishlist now» |
| Скриншоты | ≥ 5, только геймплей, 1920×1080 | — |
| Трейлер | `ffprobe`: H.264 1920×1080 ≥ 5000 кбит/с; 0 застывших кусков > 1 с | Застывший кусок |
| Тексты магазина en и ru | Каждая функция связана с id механики в сборке; гейт `text-loc` | Функция, которой нет |
| Раскрытие ИИ | Доли из реестра (`stats.py --disclosure`) | — |
| Чек-лист шагов Steamworks | `docs/release/checklist-<ver>.md`: скриншот и дата каждого ручного шага | — |

- **Человек:** S выбирает из 3 вариантов (PROD-S2); O сверяет правила Valve и жмёт кнопки (PROD-L4, L-10, L-11). Агент в партнёрский кабинет не входит.

## network

**Машинное «готово»:** `tools/dod/network.yaml`. Карточки: `docs/cards/C-coop-qa.md`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Прогоны на петле с профилями P0–P3 (ADR-002) | G1–G3 зелёные; 0 исключений | Подложенная потеря пакета ломает тест |
| Хэш состояния у хоста и клиентов | Совпадает; изменение любого поля свиньи меняет хэш | Тест чувствительности хэша |
| Блок `network` отчёта ADR-008 | RTT, потери, признак ретранслятора | — |
| Уровень Steam (T3), если задача его требует | Логи двух сторон, совпадают по id сессии | — |

- **Человек:** C ведёт сессии через Steam (C-02…C-04). Агент сам гоняет только петлю.
- **Не готово:** «работает на одной машине», если задача про Steam P2P.

## vfx-lighting

**Машинное «готово»:** `tools/dod/vfx-lighting.yaml`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Шейдер URP HLSL | Компилируется на Metal и D3D11/Vulkan; SRP Batcher совместим | — |
| `lighting/<stage>.json`, палитры | Скрипт пишет Volume и риг; GI не запекаем | — |
| Снимки на 2 платформах | ≥ 95% пикселей ΔE2000 ≤ 3 | — |
| Контраст меток | ≥ 3:1 | Метка в цвет фона |
| `perf.json` | SetPass ≤ 20 | — |

- **Человек:** S по листу света («рабочий день, не хоррор»).

## perf

**Машинное «готово»:** `tools/dod/perf.yaml`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| `perf.json` (PerfProbe) | Кадр p95 ≤ 16,7 мс (эталонный ПК), Sim.Core p95 в бюджете | Подложенная задержка 10 мс |
| `compare.py` против базы | Повтор p95 расходится < 5% | — |
| Память, GC, VRAM, размер сборки, холодный старт, рывки за 60 с | В бюджетах `budgets.json` | Подложенная утечка |

- **Человек:** C читает недельный тренд; владелец Deck присылает лог (C-06).

## legal

**Машинное «готово»:** `tools/dod/legal.yaml`. Карточки: `docs/cards/L-steam-legal.md`, PROD-L2, AUI-L1.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| `assets/provenance.jsonl` | 100% ассетов в реестре; лицензии из белого списка | Ассет CC BY-NC или QAL |
| Снимки условий | sha256 и дата | Снимок без даты |
| `deps_notices.py` | У каждой зависимости кода есть лицензия; THIRD_PARTY_NOTICES собран | Пакет без лицензии |
| `CREDITS.md` | Сгенерирован | — |
| Ответы анкеты контента | `docs/legal/content-survey.md` сгенерирован и сравнён со сборкой (L-07) | `gore_level` без ответа |

- **Человек:** O подписывает раскрытие ИИ, приватность, ответы анкеты. Для правок строк `legal-locked` действует [правило локализации](../../.agents/skills/localization/SKILL.md#правила).
- **Не готово:** «лицензия, кажется, свободная» без снимка условий.

---

## tooling

**Машинное «готово»:** `tools/dod/tooling.yaml`. Кто меняет инструменты, «готово», хуки, скиллы или схемы — идёт этим типом. Задача, которая меняет и генератор, и спеку, — `--type asset-3d,tooling`. Первый PR с переносом инструментария (C-00) — `--type tooling,asset-3d`.

| Обязательно приложить | Проверка | Красный прогон |
|---|---|---|
| Лог `python3.12 tools/parallel_test_runner.py --full-gate --tests-dir tests --workers 4` | Полный набор тестов, код 0 | Внутри наборов: каждый красный случай остаётся красным |
| Лог `python3 tools/migrate/migrate_toolkit.py --target . --check-only` | `misses: 0` | Удалённый файл, на который ссылается карточка, — код 1 |
| Полный прогон `tools/assets/build_models.py` и `tools/anim/run_all.sh`, если менялся код `tools/assets` или `tools/anim` | Все зелёные прошли, все красные пойманы | Подложенные дефекты и падения в наборах |
| Лог `python3.12 tools/harness/test_gate.py` | Валидация DoD и красный и зелёный прогоны харнесса | Подложенный дефект манифеста |

- **Хозяин файлов:** `tooling` владеет `tools/**`, `budgets.json`, палитрами, `content/schemas/**`, `.claude`, `.agents`, `.codex`, `.github`, `.gitignore`, `AGENTS.md`, `CLAUDE.md`. Ослабить пороги внутри задачи другого типа нельзя: `gate.scope` красный.
- **Человек:** C (красные прогоны остались красными, пороги не ослаблены).
- **Не готово:** удалённый красный случай; ослабленный порог без голосования; путь в карточке, которого нет в репозитории.

## Что не входит в «готово» ни для какого типа

- Пересказ вместо сырого вывода.
- Проверка, у которой нет красного прогона.

## Слияние PR

Менеджер сливает PR через `gh pr merge` с `--match-head-commit <SHA>` по условиям [AGENTS.md §8, п. 4–6](../../AGENTS.md#8-pull-request-ревью-и-слияние-в-main). PR с `human-gate` сливает человек кнопкой GitHub.

## Открытые вопросы

- Пороги H0 и 2.21 временные, пока не набрано n ≥ 30 задач или вердиктов (критик выполнимости).
- Пока нет ответа на 0.3, все Unity-строки таблиц — условные.
- Статус «принято с замечаниями» вводится голосованием ALL-02.
- **Статус строк — одно слово:** `draft`, `review`, `accepted` в гейте, в скилле и карточках.
- **Один гейт строк.** Четыре правила черновика скилла (глоссарий, `origin_*`, префикс ключа по имени таблицы, сравнение строк `legal-locked` с базой) перенесены в `tools/loc/check_strings.py`; отдельного `lint_strings.py` больше нет. Различия по `legal-locked` выводятся для информации. Прогоны: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/gates/check_strings.log`.
