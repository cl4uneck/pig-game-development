---
name: death-clip
description: Author a DeathClipSpec (one death cause x one gore level) as data in content/deathclips/ for the Unity SequencePlayer, split the work between Blender (victim poses, one-shot clips) and Unity (camera, freeze, squash, VFX, baked ragdoll), and verify it headless with tools/anim/deathclip/lint_deathclip.py --causes-file content/sim/death_causes.json and the animation gate (deterministic replay hashes in Unity later). Use for roadmap 2.7 and every new DeathCause.
---

# Ролик смерти как данные (DeathClipSpec)

Черновик от 9 декабря 2026 (прогон `2026-12-09-autonomy-readiness`, пункт `toolkit-anim`; пути и команды поправлены в `fix-tools-b`). Основа: ADR-005 §5 (ролик в движке, без ИИ-видео, 2–4 с, пропускается, `gore_level`), ADR-003 (причина — перечисление в симуляции, ролик — данные презентации), Р3 (мультяшная смерть с титром причины), роадмап 2.7.

Запущено в этом прогоне: схема и линт (зелёный и красный прогоны). **Не запущено:** всё в Unity.

## Что в репозитории

| Файл | Что это |
|---|---|
| `tools/anim/deathclip/deathclip.schema.json` | JSON Schema (draft 2020-12) одного файла `deathclip.v1` |
| `tools/anim/deathclip/lint_deathclip.py` | Линт без зависимостей: правила схемы плюс правила между файлами |
| `tools/anim/deathclip/death_causes.example.json` | Образец `content/sim/death_causes.json` |
| `tools/anim/deathclip/examples/*.json` | 3 причины роадмапы 2.7 (`electric_fence`, `crush`, `fight`) × `none`/`cartoon` |
| `tools/anim/deathclip/examples-red/*.json` | Сломанные спеки для красного прогона |
| `content/sim/death_causes.json` | Список причин. Его генерирует Sim.Core из перечисления `DeathCause` (M2). Без него линт даёт код 2 |

Доказательства: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/anim/deathclip/` — `lint-green.log` (6 файлов, PASS), `lint-red.log` (7 проблем, код 1), `lint-no-causes.log` (без списка причин — код 2), `schema-validate.log` (jsonschema 4.26.0 из venv инструментов: схема ловит только часть сломанных файлов, остальное ловит линт — поэтому нужны оба).

## Спека: один файл = причина × уровень

```json
{"schema": "deathclip.v1", "id": "electric_fence.none", "cause": "electric_fence", "gore_level": "none",
 "duration_s": 3.0, "skippable": true,
 "camera": {"preset": "third_person", "offset_m": [1.6, -1.2, 0.9], "fov_deg": 45},
 "victim": {"mode": "clip", "clip": "pig.death_shock"},
 "steps": [{"t": 0.0, "type": "sfx", "id": "sfx.zap_short_01"},
           {"t": 0.6, "type": "freeze", "dur": 0.4, "time_scale": 0.0},
           {"t": 1.2, "type": "caption", "dur": 1.4, "key": "death.cause.electric_fence"}, "..."],
 "coop_visibility": "victim_fullscreen_others_inworld"}
```

Правила линта: `id = <cause>.<gore_level>`; 2–4 с; `skippable: true`; камера `third_person`/`top_down`/`closeup`; у жертвы режим и ссылка на клип, позу или запечённый ragdoll (ragdoll требует `seed`); каждый шаг кончается внутри ролика; эффект с `gore: cartoon` не может стоять в ролике `none`; есть титр с ключом `death.*` (строка из таблицы локализации, не текст) и есть звук; у каждой причины есть оба уровня.

## Кто что делает

| Часть | Где | Как проверяем без человека |
|---|---|---|
| Спека JSON | Агент, `content/deathclips/` | `lint_deathclip.py` + схема в CI |
| Разовые клипы жертвы (дрожь от тока, падение, «звёздочки») | Blender, `build_anim.py` (нужен тип клипа `keys`, см. `anim-clips`) | `anim_check.py`: проникновение, NaN, кости; петлю не проверяем (`loop: false`) |
| Плоские «кляксы» и искры | Unity: частицы и декали; текстуры — скрипт (bpy-рендер или Python) | Снимок кадра на GPU-машине; в `none` нет ни одной кляксы (линт) |
| Камера, стоп-кадр, squash, титр, звук, затемнение | Unity: общий SequencePlayer (`Presentation/Sequences/`), пресеты Cinemachine | Тест ниже |
| Ragdoll | Unity editor-скрипт: `Physics.simulationMode = Script`, шаги `Physics.Simulate`, запись `GameObjectRecorder` в AnimationClip, 3 сида на причину | Тест ниже; это отдельный подгейт 2.7, в batchmode не проверялось |
| Стоп-кадр в коопе | Только презентация. Симуляция у хоста идёт дальше (ADR-002) | Хост и клиент: хэш состояния Sim не зависит от ролика |

Ссылки: [GameObjectRecorder](https://docs.unity.com/en-us/engine/6000.3/script-reference/unityeditor/animations/gameobjectrecorder), [Physics.simulationMode](https://docs.unity3d.com/ScriptReference/Physics-simulationMode.html).

## Порядок

1. Возьми причину из перечисления `DeathCause` (Sim.Core). Создай 2 файла: `<cause>.none.json` и `<cause>.cartoon.json`. Начни с примера в `examples/`.
2. Проверь: `python3 tools/anim/deathclip/lint_deathclip.py content/deathclips --causes-file content/sim/death_causes.json --report .evidence/<задача>/deathclip_lint.json`. Код 0. Список причин — только из файла; если причины нет в `content/sim/death_causes.json`, сначала добавь её в Sim.Core. Потом прогони гейт `python3 tools/harness/run_gate.py --type animation`.
3. Если нужен новый клип жертвы — сделай его по скиллу `anim-clips` и прогони `anim_check`.
4. В Unity (не проверено): тест PlayMode в batchmode через Unity CLI проигрывает каждую спеку 2 раза и пишет хэш трансформов жертвы и камеры по кадрам. Ролик в mp4 пишет GPU-машина (визуальный уровень ADR-008).
5. Тон роликов не решает агент: команда голосует по карточке `ANIM-ALL1` (`docs/cards/anim-acceptance-S.md`).

## Готово, когда

- [ ] Линт и схема зелёные, красный прогон линта есть в PR.
- [ ] Для каждой причины есть `none` и `cartoon`.
- [ ] (Unity) 2 прогона дают одинаковые хэши кадров; нет NaN; длина 2–4 с; пропуск срабатывает за ≤ 1 кадр; переход к сиблингу виден в отчёте прогона (роадмап 2.7).
- [ ] (Unity) mp4 каждого ролика при обоих уровнях, ≤ 4 с, приложен к PR.
- [ ] Тон принят голосованием команды (один раз на 2.7, дальше — пакетами по карточке).

## Открытые вопросы

- Кто видит ролик в коопе. В примерах — `victim_fullscreen_others_inworld` (умерший видит ролик, остальные видят позу в мире). Решает 2.12.
- Ragdoll запекаем или считаем на лету. Предложение: запекаем (детерминизм, нет NaN во время игры), на лету — только для косметических тел.
- Катсцены случайных событий (Р2) пойдут тем же плеером, формат — расширение этой схемы (`CutsceneSpec`), решение в M3.
