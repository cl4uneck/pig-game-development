# Проверки 3D-ассетов: спецификация гейтов

Составлено 9 декабря 2026 (`toolkit-models`), исправлено `fix-tools-a`. Спецификация для `tools/dod/asset-3d.json` и задачи 1.13 (линт ассетов, красный и зелёный прогон). Пути — в раскладке репозитория игры (ADR-007): `tools/assets/`, `tools/assets/checks/`. Все правила ниже реализованы и прогнаны 9 декабря 2026, кроме раздела «Ещё не сделано».

Главный принцип: геометрию судит код, а не ИИ-зритель. ВЛМ ошибаются на простых геометрических задачах (BlindTest, в среднем 58%, [arXiv 2407.06581](https://arxiv.org/abs/2407.06581)). Человек (S) смотрит только стиль и читаемость.

## Порядок гейтов

| № | Гейт | Инструмент | Красный, если | Время на ассет |
|---|---|---|---|---|
| 1 | Генерация | `blender --background --factory-startup --python-exit-code 1 --python tools/assets/<gen>.py -- ...` | код ≠ 0 или нет свежего GLB | 0,7–0,8 с |
| 2 | Формат glTF | `node tools/assets/checks/gltf_validate.js <glb> <путь к node_modules/gltf-validator>` | errors > 0 или warnings > 0 | 0,04 с |
| 3 | Линт | `python3 tools/assets/checks/glb_lint.py <glb> --class <класс> --budgets tools/assets/data/budgets.json --palette tools/assets/data/palettes/stage1.json` | любое правило из таблицы ниже | 0,03 с |
| 4 | Лист 4 видов | `blender ... --python tools/assets/render_sheet.py -- --glb <glb> --engine TOON --step-name sheet ...` | код ≠ 0 или нет свежего PNG | 2,0–2,8 с |
| 5 | Детерминизм | вторая сборка той же спеки, сравнение `geo_hash` | geo_hash отличается | 0,7 с |
| 6 | Линейки и общий лист | `render_sheet.py --lineup` по нужным GLB; `contact_sheet.png` — до 16 зелёных ассетов прогона | код ≠ 0, нет свежего PNG, нет нужного GLB | 2–4 с |
| 7 | Приёмка | S по карточке `docs/cards/art-acceptance-S.md` | метка `rejected` с id ассета | 5–10 мин на лист |

Конвейер гейтов 1–6: `tools/assets/build_models.py`. Код 0 — все зелёные прошли и все красные пойманы; 1 — что-то красное; 2 — ошибка запуска (неизвестный id в `--only`, ноль зелёных задач). Прогон с `--only` пишет `summary.partial.json` со списком фильтра и не трогает `summary.json`.

Правила «закрыто при сбое» (исправлено 9 декабря 2026 после критика `toolkit-critic-tools`):

- `--python-exit-code 1` стоит **до** `--python`. Blender читает аргументы по порядку: флаг после скрипта не действует, и исключение в скрипте даёт код 0. Проба: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/probes/fix-tools-a_probes.log` (после — 0, до — 1). Источник: [аргументы командной строки Blender](https://docs.blender.org/manual/en/latest/advanced/command_line/arguments.html).
- Каждый шаг сначала удаляет свой выход (GLB, PNG листа, линейки, общего листа) и после шага требует свежий непустой файл. Нет файла — шаг красный при любом коде возврата. Старый PNG прошлого прогона не может сойти за новый.
- Генераторы обёрнуты в `pg_style.run_main`: любое исключение — код 2.

## Правила линта `glb_lint.py`

Пороги берутся из `tools/assets/data/budgets.json` и палитры. Оси glTF: X — ширина, Y — вверх, Z — длина; модель смотрит в +Z.

| Правило | Что проверяет | Порог | Откуда порог | Как сделать красным (прогнано) |
|---|---|---|---|---|
| `tris` | Треугольники во всех примитивах | prop 2000, pig 5000, human 4000, dog 3000 | Роадмап 2.5, 2.6; art-3d | `--inject over_budget` (скрытая сфера ~4k) → `red_over_budget` |
| `size_x/y/z` | Габарит AABB в мировых координатах | диапазон класса, м | `budgets.json`, игровые пропорции | `--inject bad_scale` (×100, путаница см/м) → `red_bad_scale`; взрослая свинья в классе `pig.piglet` → `red_wrong_class_size` |
| `pivot_ground` | Низ AABB на земле | \|min Y\| ≤ 0,01 м | Правило пивота art-3d | `--inject off_ground` (+0,25 м) → `red_off_ground`. Ловил реальные баги: копыта −2,3 см, брюхо −3,9 см |
| `color_attr` | У каждого примитива есть `COLOR_0` | 0 примитивов без цвета | ADR-005: цвет только вершинами | `--inject no_color` → `red_no_color` |
| `palette` | Каждый цвет вершины близок к палитре | ΔE2000 ≤ 3 | Роадмап 2.5 | `--inject off_palette` (каждая 7-я грань кислотно-зелёная) → `red_off_palette` |
| `materials` | Число материалов | ≤ 1 | ADR-005: один материал палитры | `--inject extra_material` → `red_extra_material` |
| `no_textures` | Нет текстур и картинок | 0 | ADR-005 (текстура-палитра 16×16 делается в Unity) | Не прогнано отдельно |
| `mode_triangles` | Только треугольники (mode 4) | 0 других | glTFast и URP | Не прогнано отдельно |
| `morph_default_zero` | Веса морфов по умолчанию | все 0 | Найдено 9.12: Blender 5.2 ставит 1.0 | `--inject morph_nonzero` → `red_morph_nonzero` |
| `required_nodes` | Узлы-пивоты для интерактивных частей | `gate_leaf`, `latch_bolt` у `prop.gate` | Теги проходов Р16 («щеколда») | Тюк соломы в классе `prop.gate` → `red_missing_pivot_node` |
| Битый файл | Файл читается как GLB | — | — | Обрезанный GLB → валидатор exit 1, линт exit 2 → `red_corrupt_glb`. Засчитывается, только если генератор дал код 0 и файл был до обрезки |
| `required_morphs` | Нужные морфы есть (`--require-morphs thin,fat`) | все имена | Р1: видимый вес на ригнутой свинье | Набор анимации без морфов (`--defect nomorph`) → `defect_nomorph_lint` |
| Падение шага Blender | Исключение в генераторе, листе, линейке, общем листе | код ≠ 0 и нет файла | C1 | `red_generator_raises` (`--inject raise`), `red_sheet_raises`, `red_lineup_raises`, `red_contact_sheet_raises` (`PG_TEST_RAISE=<шаг>`: исключение после рендера, до записи PNG; заранее положен «старый» PNG) |

Цвет: `COLOR_0` в glTF линейный и умножается на base color ([спецификация glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html), раздел Metallic-Roughness). Линт переводит его в sRGB, потом в Lab и считает CIEDE2000 по Sharma, Wu, Dalal 2005. Реализация сверена с их тестовыми парами: 2,0425; 27,1492; 0,9082 ([данные](https://hajim.rochester.edu/ece/sites/gsharma/ciede2000/)).

## geo_hash

- sha256 по: именам узлов, позициям в мировых координатах с округлением 0,1 мм, треугольникам в каноническом порядке (каждый повёрнут к наименьшему индексу, список отсортирован, обход сохранён), цветам в 8 бит sRGB, дельтам морфов.
- Зачем канонический порядок: 8 сборок работника дали 8 разных sha256 и один geo_hash (`project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/probes/determinism_probe.log`).
- Где именно разница (`project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/probes/determinism_rootcause.log`, 3 сборки беркшира): JSON-часть GLB, позиции, нормали, цвета и дельты морфов совпадают байт в байт; множество треугольников с обходом тоже совпадает. Меняется только порядок 40–128 из 832 треугольников в индексном буфере. Какая функция Blender переставляет их, не найдено. Набор анимации, который импортирует готовый GLB тела и экспортирует заново, даёт одинаковые байты.
- CI в репозитории игры сравнивает geo_hash закоммиченного GLB с пересборкой по спеке. Разные байты при равном geo_hash — норма.

## Доказательства на один ассет

| Файл | Где |
|---|---|
| GLB | `.evidence/<task>/models/glb/<id>.glb` |
| Отчёт | `.evidence/<task>/models/reports/<id>.report.json` (генерация, валидатор, линт, лист, детерминизм, время) |
| Полный линт | `.evidence/<task>/models/reports/<id>.lint.json` |
| Лист 4 видов | `.evidence/<task>/models/sheets/<id>.png` |
| Линейки | `.evidence/<task>/models/lineups/<id>.png` |
| Общий лист (вложение DoD) | `.evidence/<task>/models/contact_sheet.png` |
| Логи | `.evidence/<task>/models/logs/<id>.*.log` (команда, вывод, код возврата, секунды) |
| Сводка прогона | `.evidence/<task>/models/summary.json` (или `summary.partial.json` при `--only`) |

Прогон 9 декабря 2026: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/models/` (`build_run.log`, `summary.json`).

## Как читать лист

- Сверху: id, треугольники, габарит (Ш × Д × В).
- 4 вида: спереди, сбоку справа, сверху (орто), 3/4 в перспективе.
- Снизу полоса палитры: высокий образец — цвет используется, низкий — нет.
- Режим TOON — превью задуманного вида в игре: освещённая сторона ровно цвета палитры, две полосы тени, тени от солнца, без контуров. Отсечение задних граней включено, как в Unity: вывернутая грань видна дырой.
- Режим Workbench быстрее и с контуром, но темнит цвета. Для приёмки S — только TOON.

## Ещё не сделано

| Проверка | Зачем | Где делать |
|---|---|---|
| Non-manifold и вырожденные грани | Коллайдеры, запекание | Blender-сторона, `bmesh` |
| Силуэт IoU между породами | Породы не должны сливаться | `render_sheet.py` с альфа-масками |
| Минимальный размер в пикселях на 800p | Читаемость на Steam Deck | Рендер с камеры игрока |
| `style_score` (DINOv2) к золотому набору S | Дрейф стиля | После 2.15 |
| Импорт в Unity без предупреждений | Б1, 1.13 | Unity, ArtImportPostprocessor |
| Проверка рига и весов | ≤ 4 веса на вершину, имена костей | Сделано в `tools/anim/anim_check.py` (`docs/checks/anim-checks.md`) |
| Красные прогоны `no_textures` и `mode_triangles` | Полнота red/green | Добавить инъекции |
| Ролик-поворот `turntable.mp4` | Необязательное вложение DoD | Путь `render_anim.py` (встроенный FFmpeg Blender) уже пишет mp4; шаг в `build_models.py` не сделан |
