---
name: rig-quadruped
description: Build or change a deform rig and skinned body for a pig, dog or other quadruped (or a greybox humanoid) from a rig.v1 JSON spec with Blender headless, then prove it with anim_check. For pigs the body is the styled gen_pig mesh (fit_rig + build_anim --body-glb) and the thin/fat morphs must survive. Use when a task adds a breed, growth stage, sow/boar, dog or worker body, or touches bones, sockets or weights.
---

# Риг четвероногого из спеки

Черновик от 9 декабря 2026 (`toolkit-anim`, исправлен `fix-tools-a`). Пути — в раскладке репозитория игры (ADR-007): скрипты анимации в `tools/anim/`, генераторы моделей в `tools/assets/`, наборы клипов в `content/anim/<set>/`, доказательства в `.evidence/<task>/`.

## Когда применять

- Новая порода, стадия роста, свиноматка, хряк, собака.
- Нужны новые кости или сокеты (пятак, рот для переноски, камера головы).
- Серый человек для kill-теста M3 (тот же скрипт, кубики).

Не применять: клипы без изменения рига (скилл `anim-clips`), ролик смерти (скилл `death-clip`), форма свиньи (скилл `model-pig`).

## Одна цепочка тела (свиньи)

| Шаг | Скрипт | Что делает |
|---|---|---|
| 1 | `tools/assets/gen_pig.py --landmarks-out` | Стилизованный low-poly меш породы и стадии: палитра стадии, морфы `thin` и `fat`; точки ног, головы, ушей, хвоста |
| 2 | `tools/anim/fit_rig.py` | Переносит кости шаблона `rig.pig.json` на эти точки. Имена, родители, сокеты и ноги те же для любой породы и стадии |
| 3 | `tools/anim/build_anim.py --body-glb` | Веса тепла на воксельной копии тела, перенос весов на меш, IK, запекание клипов, GLB + FBX + `.blend` + `build-report.json` (веса измерены на `.blend`) |
| 4 | `tools/assets/checks/glb_lint.py --require-morphs thin,fat` | Палитра стадии и морфы в GLB |
| 5 | `tools/anim/anim_check.py` на `.glb`, `.fbx`, `.blend` | Метрики движения; веса из `build-report.json`; морфы `thin`, `fat` читаются обратно из файла со значением 0; скрещивание ног |

`tools/anim/run_all.sh` делает всё это одной командой, если задан `BODY_BREED`. Без `BODY_BREED` тело строится из примитивов `mesh.parts` спеки (серый человек, собака до своего генератора).

## Правила

1. Риг делает только скрипт. Руками в Blender ничего не правим (ADR-005 §1).
2. Источник правды — `rig.<вид>.json` (`schema: rig.v1`). Координаты в метрах, Z вверх, вперёд −Y, левая сторона +X. Кости `.L` скрипт зеркалит в `.R`.
3. Бюджет свиньи: 25–35 костей, ≤ 5000 треугольников, ≤ 4 влияния на вершину (роадмап 2.6). Бюджет задаёт `limits` в спеке, проверка берёт его оттуда.
4. Все породы и стадии одного вида — **одинаковые имена и иерархия костей**. Меняются только координаты. Иначе клипы не подойдут по путям (Generic в Unity связывает кривые по пути кости). `build-report.json` пишет список `bone_names`: сравни его с базовым.
5. `root` не деформирует и несёт ход вперёд и покачивание. Остальные кости только вращаются.
6. В покое колени согнуты: длина ноги больше расстояния от сустава до щиколотки хотя бы на 3–5%. Иначе IK не дотянется на краю шага, и стопа поедет.
7. Копыта и ботинки привязываем жёстко (`"bind"` у примитива или радиус `hoof_bind_radius_m` у тела gen_pig). Смешанные веса тянут их под пол.
8. Сокеты — недеформирующие кости с `"socket": true`: `mouth_socket` (переноска, Р6), `head_cam` (вид от первого лица, Р5), `hand_socket.R` (работник).

## Порядок

1. Прочитай `docs/checks/anim-checks.md` и текущую спеку вида.
2. Свинья новой породы или стадии: спеку рига не копируй. Нужна порода в `tools/assets/data/breeds/<id>.json` (скилл `model-pig`) и папка набора `content/anim/<set>/` с `rig.json` (шаблон `rig.pig.json`), `clips.json` и `body.json` вида `{"breed": "tools/assets/data/breeds/<id>.json", "stage": "adult", "weight_kg": 60}`.
   Другой вид: скопируй спеку в `content/anim/<set>/rig.json` и измени координаты костей, `legs[].sole`, `mesh.parts`, палитру. Шаблоны `tools/anim/rig.*.json`, пороги и код `tools/anim/` меняет только задача с типом `tooling` (`--type animation,tooling`).
3. Собери и проверь из корня репозитория:
   ```
   BODY_BREED=tools/assets/data/breeds/<id>.json BODY_STAGE=adult BODY_KG=60 bash tools/anim/run_all.sh .evidence/<task>/anim/<set> tools/node_modules/gltf-validator
   bash tools/anim/run_all.sh .evidence/<task>/anim/human tools/node_modules/gltf-validator tools/anim/rig.human.json tools/anim/clips.human.json human
   ```
4. Открой `run-summary.tsv`. Все строки `ok`: зелёные шаги с кодом 0 и со своими выходными файлами, заложенные дефекты пойманы (код 1), заложенные падения (`raise_*`) дали ненулевой код и не оставили файла.
5. Посмотри `render/strip_*.png` сам (Read). Лист рисуется тем же TOON, что листы моделей. Проверь: силуэт читается, ноги не перекрещиваются, копыта на полу, уши и хвост не торчат из тела. Исправь спеку и повтори. Не больше 3 итераций, потом зови человека с листом и списком проблем.
6. Гейт задачи: `python3 tools/harness/run_gate.py --type animation`. Он запускает то же, что: `python3 tools/anim/anim_gate.py --content content/anim --out .evidence/<task>/anim --validator tools/node_modules/gltf-validator --reel-out .evidence/<task>/anim_reel.mp4 --repo . --report .evidence/<task>/anim/anim_gate.json`.
7. Приложи к PR: спеку, `*.build-report.json`, `*.check.{glb,fbx,blend}.json`, `*.lint.json`, `run-summary.tsv`, `render/sheet.png`, `anim_reel.mp4`.

## Готово, когда

- [ ] `build` и все `check_*` с кодом 0, glTF Validator: 0 ошибок.
- [ ] Повторная сборка даёт тот же sha256 GLB (`rebuild_same_glb`).
- [ ] Заложенные дефекты (`slide`, `loop`, `penetration`, `unweighted`, `bones`, `cross`, `noreport`, для свиньи ещё `nomorph`) дали код 1, а не 0 и не 2. Заложенные падения `raise_build_anim`, `raise_render_anim`, `raise_anim_check` красные.
- [ ] Кости в бюджете; `unweighted_verts = 0` на `.blend` и в `build-report.json`; `max_influences ≤ 4`.
- [ ] Свинья: `shape_keys` в `*.check.glb.json` и `*.check.fbx.json` = `{"thin": 0, "fat": 0}`; `lint_glb` зелёный.
- [ ] Имена костей совпадают с базовым ригом вида (`bone_names` в `build-report.json`).
- [ ] Агент посмотрел лист и записал в PR, что поправил по итерациям.
- [ ] Для арта (M4+) приложен ответ S по карточке `ANIM-S1`/`ANIM-S3`. Если PR утверждает визуальный стиль, ставится `human-gate`, и PR сливает человек кнопкой GitHub. Для серого контента M3 приёмки S нет.

## Известные ловушки

- glTF и FBX экспорт прячут вершины без весов. Гейт берёт веса из `build-report.json` (измерены на `.blend`) и проверяет сам `.blend`. GLB без отчёта о сборке — красный.
- Тело gen_pig собрано из многих перекрытых кусков: веса тепла на нём не считаются. Поэтому веса считаются на воксельной копии и переносятся на меш (`build_anim.py`, функция `skin`).
- `BVHTree.find_nearest` в Blender 5.2.5 недетерминирован. Не используй его для того, что попадает в файл.
- Импортёр glTF добавляет меш `Icosphere`; в подсчётах бери только меши с модификатором Armature.
- При импорте FBX с морфами появляются действия шейп-ключей; `anim_check` их пропускает.
- FBX не воспроизводится байт в байт (метка времени); сравнивай отчёты.

## Не проверено

- Импорт в Unity: ModelImporter `animationType = Generic` (свинья) или `Human` (работник), `motionNodeName = root`, аватар из модели ([ModelImporter](https://docs.unity.com/en-us/engine/6000.3/script-reference/unityeditor/modelimporter), [типы рига](https://docs.unity.com/en-us/engine/6000.3/manual/assets-and-media/asset-types/models/importing/fbximporter-rig)). Морфы `thin`/`fat` как blend shapes в Unity не проверены.
- Optimize Game Objects ломает Animation Rigging и ragdoll (они требуют иерархию трансформов): ближняя свинья с IK и дальняя оптимизированная — разные префабы (`project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/checkpoints/animation.verify.json`).
- Собака на своём генераторе (`gen_character.py`): риг пока только из примитивов спеки.
