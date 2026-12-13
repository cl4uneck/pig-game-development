# 3D-модели силами агентов: инструменты и прототипы

Составлено 9 декабря 2026 в прогоне `2026-12-09-autonomy-readiness` (пункт `toolkit-models`), исправлено `fix-tools-a` по критику `toolkit-critic-tools`. Это черновик, команда его разбирает. Всё ниже прогнано на Mac M4 Pro в Blender 5.2.5 LTS без окна. Unity не запускали.

В репозитории игры (ADR-007, скрипт переноса `tools/migrate/migrate_toolkit.py`) эта папка — `tools/assets/`, проверки — `tools/assets/checks/`, анимация — `tools/anim/`. Пути ниже даны в этой раскладке; как запустить в папке прогона — в разделе «Как запустить».

## Решение: чем агенты делают модели

**Основной путь — процедурный low-poly из примитивов на bpy через общую библиотеку стиля `lib/pg_style.py`.** Остальные пути — дополнения для узких задач.

| Вариант | Что умеет | Чего не умеет | Лицензия | Вердикт |
|---|---|---|---|---|
| **bpy, примитивы и лофт (`pg_style.Kit`)** | Предметы, свиньи 4 пород × 2 стадии, человек, собака; палитра в цветах вершин; shape keys веса; экспорт GLB; рендер листа; риг свиньи на этом же меше (`tools/anim/`) | Сложную органику (лица, складки) | GPL касается только самого Blender, не того, что в нём сделано ([руководство Blender](https://docs.blender.org/manual/en/latest/getting_started/about/license.html)) | **Основной.** Прогнан: 16 моделей, 0 ошибок валидатора |
| Geometry Nodes, собранные из Python | Разброс и вариации: солома, трава, мусор, болты по сетке | Хуже читается в диффе, чем код Kit; цвет палитры надо протаскивать атрибутом | Как Blender | **Дополнение** для разброса. Проба `probes/gn_scatter_probe.py`: граф собран из Python, 962 треугольника, 0,06 с, валидатор 0 ошибок |
| ИИ картинка → 3D (FLUX.1 schnell → SF3D или TripoSR → bpy) | Органические и странные предметы | Плотная сетка, чужой стиль; нужна чистка, прореживание, перекраска; пик памяти до 16 ГБ | По ADR-005: FLUX Apache-2.0, TripoSR MIT, SF3D — Stability Community License | **Только по ADR-005 и пробе 2.8.** Здесь не запускали: нужны скачивание весов и вход L на Hugging Face |
| Чистый Python без Blender (trimesh) | Чтение и проверки сеток | Нет рендера, авто-весов, shape keys, модификаторов | MIT ([LICENSE](https://github.com/mikedh/trimesh/blob/main/LICENSE.md)) | Нет. Линт написан на stdlib без зависимостей |
| Unity: ProBuilder и скрипты редактора | Серые модули (greybox) прямо в сцене | Один редактор на проект, снимки только в живой GPU-сессии; сетки живут в YAML сцен | Unity Companion License (art-3d) | **Только greybox** в 2.2 |
| CC0-киты (Kenney, Quaternius только CC0) | Быстрый запасной путь | Чужой узнаваемый стиль; Р26 против | CC0 (art-3d) | **Только после голосования 0.6**, с перекраской в палитру |
| MPFB / MakeHuman для людей | Реалистичные люди | Слишком реалистично для стиля; код MPFB GPL | CC0 ассеты, GPL/AGPL код (art-3d) | Нет: блочный работник из примитивов занял 1124 треугольника |

Почему bpy-Kit:

- Стиль задаётся в одном месте: `STYLE` и палитра. Правку S агент вносит одной строкой, и она доходит до всех моделей (критик feasibility: «стиль как система, а не 6 предметов»).
- Топология зависит только от кода. Поэтому одна и та же свинья строится в трёх весах и превращается в shape keys `thin`/`fat` для видимого веса (Р1).
- Каждый шаг даёт число: треугольники, размеры, ΔE2000 палитры, geo_hash. Это машинные гейты, а не мнение.
- Всё бесплатно и работает без окна: генерация модели 0,6 с, лист 1,8–2,0 с.

## Раскладка

| Путь (репозиторий игры) | В папке прогона | Что |
|---|---|---|
| `tools/assets/lib/pg_style.py` | `tools/assets/lib/pg_style.py` | Общая библиотека стиля: палитра, Kit (box, tube, ellipsoid, prism, loft), нормали наружу, триангуляция, материал, экспорт GLB, провенанс в extras, `run_main` (исключение → код 2) |
| `tools/assets/lib/pg_toon.py` | `tools/assets/lib/pg_toon.py` | Один TOON-превью для всех рендеров: листы моделей, линейки, листы и ролики анимации; крюк красных прогонов `PG_TEST_RAISE` |
| `tools/assets/gen_prop.py` | `tools/assets/gen_prop.py` | Кормушка, ворота с щеколдой, тюк соломы |
| `tools/assets/gen_pig.py` | `tools/assets/gen_pig.py` | Свинья: порода, стадия, вес, кондиция; shape keys `thin`, `fat`; `--landmarks-out` для рига |
| `tools/assets/gen_character.py` | `tools/assets/gen_character.py` | Работник (A-поза) и собака |
| `tools/assets/render_sheet.py` | `tools/assets/render_sheet.py` | Лист из 4 видов по экспортированному GLB (`--engine TOON` или `BLENDER_WORKBENCH`), линейка `--lineup` |
| `tools/assets/build_models.py` | `tools/assets/build_models.py` | Конвейер: генерация → валидатор → линт → лист → пересборка → отчёт; красные прогоны; линейки; общий лист `contact_sheet.png` |
| `tools/assets/probes/gn_scatter_probe.py` | `tools/assets/probes/gn_scatter_probe.py` | Проба Geometry Nodes из Python |
| `tools/assets/data/palettes/stage1.json` | `tools/assets/data/palettes/stage1.json` | Палитра стадии 1, 16 цветов (гипотеза агента до референсов 0.8) |
| `tools/assets/data/budgets.json` | `tools/assets/data/budgets.json` | Бюджеты классов: треугольники, размеры, допуски |
| `tools/assets/data/breeds/*.json` | `tools/assets/data/breeds/*.json` | Йоркшир, беркшир, тэмворт, Lợn Ỉ: пропорции и цвета |
| `tools/assets/data/props/*.json`, `characters/*.json` | `tools/assets/data/...` | Спеки предметов и персонажей |
| `tools/assets/data/jobs.models.json` | `tools/assets/data/jobs.models.json` | Задания: 16 зелёных, 14 красных, 4 линейки. Пути внутри — от папки `tools/assets/` |
| `tools/assets/checks/glb_lint.py`, `gltf_validate.js` | `checks/` | Линт GLB на чистом Python 3; обёртка Khronos glTF-Validator |
| `tools/anim/` | `tools/anim/` | Риг и анимация (свой README) |

Скрипты находят соседей в обеих раскладках сами, поэтому перенос не требует правки путей внутри кода. Спеки игрового контента позже переедут в `content/art/` (предложение art-3d B1), выход — в `game/Assets/Art/Generated/<класс>/` вместе с `.meta`, `*.glb` в LFS.

## Как запустить

Один раз поставить валидатор (в репозитории игры — в `tools/`, в папке прогона — в scratch-папке):

```
npm install gltf-validator@2.0.0-dev.3.10
```

Из корня репозитория игры (так же вызывает DoD `asset-3d`):

```
python3 tools/assets/build_models.py --jobs tools/assets/data/jobs.models.json --out .evidence/<task>/models --validator tools/node_modules/gltf-validator
```

Код возврата: 0 — все зелёные прошли и все красные пойманы; 1 — что-то красное; 2 — неизвестный id в `--only` или ноль зелёных задач. `--only id1,id2` пишет `summary.partial.json` (с фильтром), а не `summary.json`; линейка из `--only` сама добавляет свои модели.

Проверка репозитория `tools/check` (имя `gltf-validate`, `tools/checks/gltf_validate.py`) гонит тот же валидатор по каждому `.glb`/`.gltf` в дереве; без `npm ci` локально пропускается, в `--ci` падает. JSON-отчёт: переменная `PIG_GLTF_REPORT=<файл>`. Замер 13 декабря 2026 на lead-mac (M-серия, Blender 5.2): полный прогон `build_models.py` 83 с, `--changed` одной спеки 27 с. Тесты: `tests/game_tools/test_gltf_pipeline.py`.

Гейт `asset-3d` собирает только изменённое: `run_gate` передаёт изменённые файлы задачи в `--changed`.

| Что изменилось | Что собирается |
|---|---|
| спека (`--spec`, `--breed` задачи в `jobs.models.json`) | задачи с этой спекой |
| генератор (`gen_pig.py`, `gen_prop.py`, `gen_character.py`) | все его задачи |
| `jobs.models.json`, палитра, `budgets.json`, общий код (`lib/`, `render_sheet.py`, `checks/`) | все зелёные задачи |
| спека в `data/`, которой нет ни в одной задаче | ничего: код 2, сначала добавь задачу в `jobs.models.json` |

К выбранным задачам добавляются линейки, где они есть, и все красные задачи. `contact_sheet.png` показывает только изменённые ассеты, около 320 px на ассет. В `summary.json` поле `attachments` перечисляет `contact_sheet.png` и `sheets/<id>.png` каждого изменённого ассета; `run_gate` делает их обязательными вложениями. Задача, которая меняет генератор или общий код, идёт как `--type asset-3d,tooling`: код инструментов принадлежит типу `tooling`, спеки — `asset-3d`.

Одна модель вручную (из корня репозитория игры):

```
blender --background --factory-startup --python-exit-code 1 --python tools/assets/gen_pig.py -- --breed tools/assets/data/breeds/berkshire.json --stage piglet --palette tools/assets/data/palettes/stage1.json --out /tmp/p.glb
python3 tools/assets/checks/glb_lint.py /tmp/p.glb --class pig.piglet --budgets tools/assets/data/budgets.json --palette tools/assets/data/palettes/stage1.json
blender --background --factory-startup --python-exit-code 1 --python tools/assets/render_sheet.py -- --glb /tmp/p.glb --engine TOON --palette tools/assets/data/palettes/stage1.json --out /tmp/p.png
```

`--python-exit-code 1` всегда **до** `--python`: Blender читает аргументы по порядку, и флаг после скрипта не действует (исключение даёт код 0). Проверено: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/probes/fix-tools-a_probes.log`.

## Что прогнано 9 декабря 2026 (`fix-tools-a`, 13:20–13:22 UTC)

- `build_models.py` полностью: 16 из 16 зелёных прошли все гейты, 14 из 14 красных пойманы, 4 линейки и общий лист отрисованы, `ALL_OK`, код 0, 87 с (`project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/build_run.log`, `summary.json`).
- Красные: 10 правил линта и валидатора; `red_corrupt_glb` засчитан только при коде генератора 0 и существующем до обрезки файле; падения генератора (`--inject raise`, код 2), листа, линейки и общего листа (`PG_TEST_RAISE`, код 1, «старый» PNG удалён, нового нет).
- Пробы `--only`: опечатка в id → код 2; ноль зелёных → код 2 и `summary.partial.json` с `error`; частичный прогон не трогает `summary.json` (`models/probes/fix-tools-a_probes.log`).
- Время на модель: генерация 0,66–0,83 с, лист TOON 1,9–2,8 с.
- Треугольники: предметы 592–676 (бюджет 2000), свиньи 760–832 (5000), работник 1124 (4000), собака 784 (3000). Палитра: максимум ΔE2000 = 0,0.
- geo_hash совпал при пересборке у 16 из 16, байты GLB — у 4 из 16.

## Что нашли по ходу

- **Байты GLB нестабильны, геометрия стабильна.** Пересборка той же спеки даёт другой sha256 у части моделей. Причина сужена (`models/probes/determinism_rootcause.log`, 3 сборки беркшира): JSON-часть, позиции, нормали, цвета и дельты морфов совпадают байт в байт, множество треугольников с обходом тоже; меняется только порядок 40–128 из 832 треугольников в индексном буфере. Какая функция Blender переставляет их, не найдено (не помогли триангуляция в bpy, `-t 1`, `PYTHONHASHSEED=0`, `probes/determinism_probe.log`). Вывод для ADR-007: CI сравнивает `geo_hash` (канонический порядок треугольников), а не sha256; выход пересобирается только при изменении спеки. Набор анимации, который импортирует готовый GLB тела, даёт одинаковые байты (`rebuild_same_glb`).
- **Падение шага Blender выглядело зелёным** (критик `toolkit-critic-tools`). Флаг стоял после `--python`, старый PNG мог сойти за новый. Исправлено: порядок флагов, удаление выхода до шага, проверка свежего файла после, красные прогоны на каждый шаг.
- **Shape keys в Blender 5.2 создаются со значением 1.0.** Без явного `value = 0` в GLB уходят веса морфов `[1, 1]`, и в движке свинья сразу «худая плюс толстая». Добавлено правило линта `morph_default_zero`.
- **Валидатор Khronos не ловит стиль.** На красных прогонах «чужой цвет», «перебор треугольников», «масштаб ×100», «лишний материал» валидатор дал 0 ошибок. Нужен свой линт.
- **Линт поймал два настоящих дефекта генератора:** копыта на 2,3 см под полом и брюхо Lợn Ỉ на 3,9 см сквозь пол.

## Не проверено

- Импорт этих GLB в Unity (glTFast), вид в URP с шейдером PigToon. Нужна задача 2.5 в Unity. Все листы — превью Blender, на каждом надпись «Blender preview, not URP».
- Риг, веса, клипы: `tools/anim/README.md`. Риг свиньи теперь ставится на меш `gen_pig`, морфы переживают экспорт (проверено в Blender).
- ИИ-3D (2.8), LOD, коллайдеры, модули окружения.
- Ролик-поворот 10 с (`models/turntable.mp4`, необязательное вложение DoD). Системный ffmpeg не нужен: `tools/anim/render_anim.py` уже пишет mp4 встроенным FFmpeg Blender. Шаг в `build_models.py` не сделан.

## Вид моделей (агент посмотрел листы сам, 9 декабря 2026)

Мерка — стилизованный low-poly прототип игры за $5 в Steam. Предметы, линейка масштаба и линейка пород держат уровень наборов ассетов: плоская палитра, ясные силуэты, породы различимы по окрасу и ушам. Исправлено после критика: морда сбоку стала короче и тупее (не трубка тапира), ноги взрослых короче, ухо сбоку видно треугольником, а не шипом. Остаётся: у взрослой свиньи сбоку нижняя челюсть свисает «бегемотом»; ноги сужаются от окорока к голени, но читаются столбиками; чёрные породы читаются хуже на тёмном полу. Решение о стиле — за S по карточке приёмки.
