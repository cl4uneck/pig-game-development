---
name: anim-clips
description: Author or change animation clips (idle, walk, trot, run, snout actions, props) as clips.v1 JSON, bake them headless in Blender with leg IK, and prove foot contact, loops and root motion with anim_check plus a contact sheet and reel. Use for any clip task for pigs, dogs, greybox humans or props.
---

# Клипы из спеки: генератор, запекание, метрики

Черновик от 9 декабря 2026 (`toolkit-anim`, исправлен `fix-tools-a`). Код: `tools/anim/` в репозитории игры (ADR-007), наборы клипов: `content/anim/<set>/clips.json`. Решение по инструментам — в `tools/anim/README.md`, раздел 1.

## Как устроен клип

Клип — это запись в `clips.<вид>.json` (`schema: clips.v1`), а не ручные ключи.

| Поле | Смысл |
|---|---|
| `frames`, `loop` | Длина петли в кадрах при 30 к/с. Кадр `frames` повторяет кадр 0 |
| `speed_mps` | Ход корня вперёд (−Y). 0 — на месте |
| `gait.duty` | Доля цикла, когда нога стоит. 1.0 — все ноги стоят (idle) |
| `gait.phases` | Сдвиг каждой ноги в цикле. Шаг свиньи: HL 0, FL 0.25, HR 0.5, FR 0.75. Рысь: диагонали 0 и 0.5 |
| `gait.lift_m`, `toe_pitch_deg` | Высота подъёма копыта и наклон носком вниз в переносе |
| `root_z` | Смещение и покачивание корня по высоте |
| `osc[]` | Синусоида на кость: ось X (кивок), Y (крен), Z (поворот); `freq` — целое число циклов на клип, поэтому петля замыкается сама |
| `requiredBy` | Майлстоун, к которому клип нужен (M2, M3, …) |

Скрипт ставит цель IK для каждой стопы. В опоре стопа неподвижна в мире, корень идёт вперёд. Потом позы запекаются в ключи вращения на каждый кадр (линейные), у `root` — ещё и положение. Помощники IK удаляются до экспорта.

## Порядок

1. Найди клип в `content/anim/<set>/clips.json` или добавь новый. Новый набор начинай с копии шаблона `tools/anim/clips.<вид>.json`. Сам шаблон, пороги `tools/anim/anim-thresholds.json` и код `tools/anim/` принадлежат типу `tooling`: задача, которая их меняет, идёт как `--type animation,tooling`. Длину шага держи в пределах ноги: ход стопы в опоре `speed × duty × frames / 30` не больше ≈ 0,55 длины ноги (у прототипа: walk 0,18 м и trot 0,21 м при ноге 0,39 м).
2. Прогон из корня репозитория (свинья на теле gen_pig; без `BODY_BREED` — тело из примитивов спеки):
   ```
   BODY_BREED=tools/assets/data/breeds/yorkshire.json bash tools/anim/run_all.sh .evidence/<task>/anim/pig tools/node_modules/gltf-validator tools/anim/rig.pig.json content/anim/<set>/clips.json pig
   ```
   Один и тот же `clips.json` должен проходить на всех телах вида: прогони его хотя бы на двух породах или весах (гейт G-anim-2, вариант спеки).
3. Читай `run-summary.tsv` и `*.check.glb.json`: `fails` пуст.
4. Посмотри `render/strip_<клип>.png` (Read). Лист — тот же TOON, что у моделей, поэтому стиль и движение судятся на одной свинье. Копыта на клетках пола стоят, пока нога в опоре; диагонали рыси работают парами; ноги не перекрещиваются; голова и хвост живые, но не дёргаются. Не больше 3 итераций.
5. Приложи доказательства к PR (как в скилле `rig-quadruped`). Для набора клипов S получает один пакет: `sheet.png`, `reel.mp4`, отчёт (карточка `ANIM-S1`).

## Готово, когда

- [ ] `anim_check` зелёный на GLB, FBX и .blend (пороги в `tools/anim/anim-thresholds.json`, описание в `docs/checks/anim-checks.md`), в том числе скрещивание ног: зазор левой и правой стопы ≥ 50% от зазора в покое.
- [ ] Заложенные дефекты пойманы (код 1), заложенные падения `raise_*` красные (`run-summary.tsv`).
- [ ] Петли: ≤ 1° по каждой кости, корень сходится ≤ 0,5 см.
- [ ] Скорость корня в пределах 5% от `speed_mps`.
- [ ] У каждой ноги подъём в переносе не меньше половины `lift_m` (нога не волочится).
- [ ] Ролик `reel.mp4` открывается (`reel_probe` в `logs/render.log` показывает число кадров).

## Что делает движок (не Blender)

Не проверено в этом прогоне, план по `checkpoints/animation.research.json`:

- Blend tree по скорости. Скорость проигрывания = скорость / длина шага варианта.
- Animation Rigging 1.4.1: Two Bone IK на каждую ногу с лучом в землю (склон 20°, роадмап 2.6), Multi-Aim для головы, Damped Transform для ушей и хвоста.
- `OnPostprocessAnimation` удаляет кривые положения и масштаба у всех костей, кроме `root` (экспортёр FBX пишет их для каждой кости), и тест проверяет, что их нет ([AssetPostprocessor](https://docs.unity3d.com/ScriptReference/AssetPostprocessor.OnPostprocessAnimation.html)).
- Контроллеры собирает editor-скрипт из `clips.json` ([AnimatorController](https://docs.unity.com/en-us/engine/6000.3/script-reference/unityeditor/animations/animatorcontroller)).
- В движке те же метрики считают хуки FootContactProbe (ровно и склон) по ADR-008.

## Чего генератор пока не умеет

- Разовые клипы (`loop: false`) с ключевыми позами: лечь, встать, упасть, поддеть пятаком. Нужен тип `keys` — позы по кадрам. Это следующий шаг до M3 (в `fix-tools-a` не сделан).
- Парные действия (спасение по Р22, драка): выравнивание двух корней.
- Перекат стопы с пятки на носок у человека: сейчас стопа плоская, таз опущен на 5 см. Для серого M3 хватает, для арта M4 — нет.
