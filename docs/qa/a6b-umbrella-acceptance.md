# Сводная приёмка A6b — гейт Unity (1.11f)

**14 декабря 2026 · M1b · [#38](https://github.com/cl4uneck/pig-game-development/issues/38) · частичная поставка.** На [коммите #1122](https://github.com/cl4uneck/pig-game-development/commit/627d3d9f20293bb5aa8045bfc8ec3187a2c184b1) оба отрицательных контроля дали ожидаемый отказ. После удаления инъекций полный гейт прошёл с чистого старта. Сборка зафиксировала уже изменённое дерево. Это результат локального прогона, не подтверждение чистоты сборки или проверки другого SHA.

## 1. Что проверяли вместе

Все три зависимости закрыты. Для каждого коммита слияния `git merge-base --is-ancestor <merge> 627d3d9f` вернул `0`.

| Задача | PR и merge | Проверенная часть |
| --- | --- | --- |
| [#184](https://github.com/cl4uneck/pig-game-development/issues/184) · ЗР-01.1 | [#157](https://github.com/cl4uneck/pig-game-development/pull/157) · `58d8d3b` | Проект `game/` в репозитории разработки |
| [#36](https://github.com/cl4uneck/pig-game-development/issues/36) · A6b.1 | [#770](https://github.com/cl4uneck/pig-game-development/pull/770) · `ba295f2` | [Гейт](../../tools/checks/unity_gate.py): строгая компиляция, тесты, сборка и отчёты |
| [#37](https://github.com/cl4uneck/pig-game-development/issues/37) · A6b.2 | [#1021](https://github.com/cl4uneck/pig-game-development/pull/1021) · `2e3fec3` | [Workflow](../../.github/workflows/checks.yml) и [§8 правил](../../AGENTS.md) |

На проверенном коммите [конфигурацию A6b.2](https://github.com/cl4uneck/pig-game-development/blob/627d3d9f20293bb5aa8045bfc8ec3187a2c184b1/.github/workflows/checks.yml) сверяли по файлам, запуск Unity в CI не проверяли.

**Приёмка с 15.12.2026 (CI-LOCAL, [§8 правил](../../AGENTS.md)).** Для `game/**` или `sim/**` автор запускает полный гейт локально на своей машине. В PR сверяем текущий SHA, приложенный `gate.json`, все четыре шага, `pass` и код `0`. Зелёный CI, `skipped` или `blocked` не заменяют этот результат. Для визуальной проверки автор отдельно делает снимки на своём GPU. Условия обоих отрицательных контролей и проверки чистоты ниже сохраняются.

## 2. Два отказа и контрольный прогон

`o-mac`, Unity `6000.3.30f1`, отдельный worktree, один редактор за раз. `HEAD` на всех трёх стартах — `627d3d9f20293bb5aa8045bfc8ec3187a2c184b1`, `git rev-parse HEAD^{tree}` — `c99d6e2715708811cf72a32404701503f50f69fe`. Далее `R` — `Reports/runs/627d3d9f20293bb5aa8045bfc8ec3187a2c184b1`. Время указано в UTC.

| Старт | Каталог в `R` | `dirty` → `dirty_after` | Ступень и код Unity CLI | Гейт и время |
| --- | --- | --- | --- | --- |
| 20:57:47 | `unity-red/cs0618/` | `true` → `true` | `recompile --strict` → `6`; EditMode `not-run` | `fail`, `1`, 67,494 с |
| 20:59:14 | `unity-red/failing_editmode/` | `true` → `true` | `recompile` прошёл; EditMode → `8`, упал 1 из 51 | `fail`, `1`, 134,300 с |
| 21:01:52 | `unity/` | `false` → `true` | `recompile`, EditMode 50/50, PlayMode 4/4, Win64 — все `0` | `pass`, `0`, 203,510 с |

В обоих контролях запускали `python3 tools/checks/unity_gate.py --steps recompile,editmode --report-dir <каталог контроля>`. В третьем запуске список шагов и каталог оставили по умолчанию. Для холодного импорта и полного прогона слот занимал внешний `python3 tools/unity_slot.py run --exclusive --timeout 0 --project-path <game> -- …`, поэтому гейту передали `--no-slot`. Во втором запуске слот брал сам гейт с `--slot-timeout 0`.

**Инъекции и возврат.** Менялся только [PigLegIKTests.cs](../../game/Assets/Characters/Pig/Tests/Editor/PigLegIKTests.cs). Сначала добавили вызов метода с `[System.Obsolete("A6b #38 CS0618 probe")]`. Затем вместо метода и вызова добавили один `[Test]` с `Assert.Fail("A6b #38 EditMode probe")`. В обоих красных отчётах `changed_by_unity: []`. Перед третьим стартом удалили тест: `git status --porcelain` пуст, `git hash-object` файла и `git rev-parse HEAD:<путь>` совпали (`6b198495dc7a2801bed8260afadd877c4d0f9b3e`). Проверка `python3 tools/unity_meta_check.py game/Assets` после каждой правки вернула `0`.

## 3. Выдержки из отчётов

**CS0618.** Строка `unity-red/cs0618/Editor.log` и поля команды `recompile` из `gate.json`:

```text
Assets/Characters/Pig/Tests/Editor/PigLegIKTests.cs(20,48): warning CS0618: 'PigLegIKTests.ObsoleteGateProbe()' is obsolete: 'A6b #38 CS0618 probe'
{"exit_code":6,"error_code":"RECOMPILE_STRICT_WARNINGS"}
```

**EditMode.** Поля команды и объект `tests` из `unity-red/failing_editmode/gate.json`:

```json
{"exit_code":8,"error_code":"TESTS_FAILED"}
```

```json
{"result":"Failed(Child)","total":51,"passed":50,"failed":1,"skipped":0,"inconclusive":0,"failed_tests":[{"name":"Pig.Characters.Tests.PigLegIKTests.A6b38FailsOnPurpose","message":"A6b #38 EditMode probe"}]}
```

**Полный прогон.** Поля `unity/gate.json`, затем поля `unity/build/StandaloneWindows64/Game.provenance.json`:

```json
{"status":"pass","exit_code":0,"dirty":false,"dirty_after":true,"duration_s":203.51,"steps_selected":["recompile","editmode","playmode","build"]}
```

```json
{"source":{"vcs":"git","revision":"627d3d9f20293bb5aa8045bfc8ec3187a2c184b1","dirty":true},"outcome":"success","exitCode":0}
```

Число элементов `test-case` и их `result` пересчитаны отдельно от `gate.json` в NUnit XML: `unity-red/failing_editmode/editmode.xml` — 50 `Passed`, 1 `Failed` (именно `A6b38FailsOnPurpose`); `unity/editmode.xml` и `unity/playmode.xml` — 50 и 4 `Passed`, без пропусков и падений. В `unity/build/StandaloneWindows64/` создан `Game.exe` (667 136 байт).

SHA-256 исходных `gate.json` для сверки локальных экземпляров:

```text
4a232a90b89af53e5503d5414ee76e14ea81e13947692a684bfc2d51f75e20a0  unity-red/cs0618/gate.json
009520601605904e658991ac9307526edebd12aea975eef9371da86f5968d7ee  unity-red/failing_editmode/gate.json
0e5386cb82663ee5d8ea51b3d47a378b0aca6cabfe01a61f815d7f458880be6e  unity/gate.json
```

## 4. Что изменилось после чистого старта

Список `unity/gate.json → changed_by_unity` совпал с `git status --porcelain -- game`. Содержимое сверено по `git diff` и новому JSON. Гейт сравнивает состояние до и после всего запуска, а не каждого шага.

| Путь от `game/` | Наблюдаемое изменение |
| --- | --- |
| `Assets/Settings/DefaultVolumeProfile.asset` | Добавлены `worldOffset` и `filter`, удалены две ссылки на компоненты профиля. |
| `Assets/Settings/PC_RPAsset.asset` | Изменены 13 параметров `m_Prefilter*` для вариантов шейдеров, включая освещение и тени. |
| `Assets/Settings/UniversalRenderPipelineGlobalSettings.asset` | В пустой `m_RuntimeSettings.m_List` записано 16 ссылок `rid`. |
| `ProjectSettings/ProjectSettings.asset` | В `m_BuildTargetBatching` добавлена запись `Standalone`: static `1`, dynamic `0`. |
| `ProjectSettings/SceneTemplateSettings.json` | Новый неотслеживаемый файл настроек шаблонов сцен и их зависимостей. |

Эти пять файлов не содержат инъекций и не меняют уже записанные результаты двух отказов. Однако настройки рендеринга и сборки могут влиять на результат сборки. Гейт передаёт `--allow-dirty-build`: `exitCode: 0` подтверждает успешную сборку, а не её воспроизводимость из чистого Git-дерева. Ни один из пяти файлов в поставку не входит.

**Остаток.** По [плану, A6b и §6.2](https://github.com/cl4uneck/pig-game-base/blob/31ad1700dab6dbf79ae9f692fc33b842d8288e32/production/roadmap/parallel-plan.md) отчёт на другом SHA не заменяет проверку головы PR. Для окончательной сдачи нужно на чистой голове PR повторить оба контроля отдельно от чистого проекта, выполнить полный гейт и приложить привязанные к этой голове результаты. Контроли с инъекциями не выдавать за чистые прогоны; отдельно сверить `dirty`, `dirty_after` и `source.dirty` сборки.
