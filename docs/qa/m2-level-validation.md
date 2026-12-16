# M2 · 2.4 — Валидатор уровня 2 и сходимость L1/L2 (200 сидов)

**Задача:** `cl4uneck/pig-game-development#117` (`2.4`, вторая часть — сходимость L1/L2 ≥ 99% из 200 сидов; первая часть слита в PR #1382).  
**Спецификация:** `pig-game-base/architecture/m2-validator-agreement.md` и `ADR-004`.

## Реализация L2 и сравнивателя

- `sim/Sim.Core/Validator/ValidatorModel.cs` — опциональные 3D-координаты узлов `NodeDef.Position` (обратная совместимость сохранена).
- `sim/Sim.Core/Validator/ValidationReport.cs` — публичные конструкторы и поле `Version` (`validator_l1_v1` / `validator_l2_v1`).
- `sim/Sim.Core/Validator/ValidatorAgreement.cs` — строгий сравниватель пар и 200-сидовой выборки (`ValidatorAgreementEvaluator`):
  - `MissingReport` / `RunError` / несовпадение входов (`input_mismatch`) классифицируются как `not_comparable` и переводят пакет в `incomplete`.
  - Порог сходимости — целочисленный (`agreedSeeds >= 198` из 200 уникальных сидов, без округления вверх).
  - Сид согласован, только если все обязательные пары `(seed, sizeClass)` сопоставимы и совпали.
- `sim/Sim.Core.Tests/ValidatorAgreementTests.cs` — модульные тесты сравнивателя (5/5, Red-then-Green для границы 198/200 vs 197/200, `missing_report`, `input_mismatch`, дубликатов сидов и матрицы размеров).
- `game/ProjectSettings/NavMeshAreas.asset` — области NavMesh под теги проходов (`narrow_gap`, `soft_ground`, `latch`, `high_threshold`, `crowd`, `electric_fence`, `crowd_conditional`, `electric_fence_conditional`).
- `game/Assets/Probes/LevelValidation/LevelContentLoader.cs`, `LevelValidatorL2.cs`, `LevelValidationAgreementTests.cs`:
  - Загружает каталог `stage.farm_1` (`stage1.skeleton.json`, 10 `*.module.json`, контрмеры, `tunables`).
  - Для каждого класса размера (`large`: `0.30 м`, `small`: `0.15 м`) запекает отдельную навигационную сетку через `NavMeshBuilder.BuildNavMeshData` (`voxelSize = 0.025 м`, без графики), проверяет маршруты через `NavMesh.CalculatePath` с масками областей, проверяет видимость ключевых точек постам охраны через `Physics.Raycast`, а также перекрёстную исключительность маршрутов по классу размера.

## Контрольные пары (Red-then-Green)

Проверены реальными `LevelValidatorL1` и `LevelValidatorL2` в `LevelValidationAgreementTests.ControlPairs_AgreeAndDiverge_MatchSpecification`:

| Фикстура | L1 | L2 | Итог сравнения |
| --- | --- | --- | --- |
| `agree-pass` | `pass` | `pass` | `agree` (`pass/pass`) |
| `agree-fail` (закрытый коридор `lane_a`) | `fail` | `fail` | `agree` (`fail/fail`) |
| `graph-pass-engine-fail` (навигация: блок в `lane_a` и сужение `fence_gap` < 600 мм) | `pass` | `fail` | `disagree` (`pass/fail`) |
| `graph-pass-engine-fail` (видимость: 3D-коллайдер перекрывает луч `start/watch -> start/spawn`) | `pass` | `fail` | `disagree` (`pass/fail`) |
| `graph-fail-engine-pass` (навигация: удалённые рёбра в тестовой копии графа) | `fail` | `pass` | `disagree` (`fail/pass`) |
| `graph-fail-engine-pass` (видимость: удалённая `guardVisibility` в тестовой копии) | `fail` | `pass` | `disagree` (`fail/pass`) |

## Выборка 200 сидов (`0..199`)

Запуск в Unity EditMode (`LevelValidationAgreementTests.TwoHundredSeeds_L1AndL2ConvergeAtLeast99Percent`) на `stage.farm_1` (`contentVersion: ae61218add4a5a7be205bd3d5f8f890a26cd0f18c12028ffdf0f027d8c2e1540`, `generationContextHash: 27b9e61c3c7ded597d249af3775823e443de991c16ec3677f7ba6de695502f96`):

- **Матрица классов размера:** `large` (`breed.large_white`, радиус `0.30 м`) и `small` (`breed.pot_bellied`, радиус `0.15 м`) — `400` пар на `200` уникальных сидах (`200` уникальных раскладок).
- **Итог:** `Outcome = Pass`, `AgreedSeeds = 200 / 200 (100.00%)`, `DisagreedSeeds = 0`, `IncompleteSeeds = 0`.
- **Счётчики пар:** `pass/pass = 400`, `fail/fail = 0`, `pass/fail = 0`, `fail/pass = 0`, `not_comparable = 0`.
- **Совпадение маршрутов по профилям:** `RouteMismatches = 0` (`MandatoryRoutes` и `OptionalRoutes` идентичны у L1 и L2 для всех 200 сидов).
- **Сырой JSON-отчёт:** [`docs/qa/m2-level-validation/agreement-200-seeds.json`](m2-level-validation/agreement-200-seeds.json).
