# Контрольные примеры ссылочной целостности контента: модуль, событие, черта/порода, локализация

Подготовка к задаче **M2-CONTENT-LINK-CASES** (issue cl4uneck/pig-game-development#441): компактный комплект фрагментов данных и точечные дефекты ссылок для валидаторов ЗР-01.7 и подготовки данных M2. Это **не прогон теста**: документ фиксирует, какие дефекты обязан различать конвейер проверки `content/`, даёт минимальный пример для каждого и ожидаемый диагноз. Фрагменты живут только здесь — в `content/` ничего не вносится.

Каждый пример сверён с единственными источниками правил: [content/schemas/breed.schema.json](../../content/schemas/breed.schema.json) (правила структуры) и `sim/Sim.Core.Tests/ContentValidator.cs` (правила ссылок) на SHA `cbb192e9f5fb7fa77fcee90e1313d7835073b672`. Ожидаемые сообщения — форматы ошибок `ContentValidator`, а не выдуманные правила.

## Источники и что берётся из каждого

| Источник | Что задаёт |
|---|---|
| `pig-game-base/decisions/adr/ADR-003-simulation-and-data.md`, разделы 1 и 3 | Слой Sim.Content: стабильные строковые id (`breed.*`, `trait.*`, `ability.*`, `skill.*`, `module.*`, `cond.*`, `tag.passage.*`); JSON/CSV в репозитории проверяет JSON Schema в CI; модели данных breed, trait, ability, event (`{id, trigger, conditions, weight, effects, cutsceneId}`), module |
| [breed.schema.json](../../content/schemas/breed.schema.json) | Правила структуры: `$schema` обязателен и равен `../schemas/breed.schema.json`; `id` — `^[a-z]+(\.[a-z0-9_]+)+$` **и** префикс `^breed\.`; `nameKey` — `^[a-z0-9_.]+$`; `sizeClass` — enum; `baseStats.*` — 0…10; `permissionTags` — uniqueItems + enum реестра тегов; `scoreMult` — >0, ≤5 |
| `sim/Sim.Core.Tests/ContentValidator.cs` | Правила ссылок и порядок этапов: мета-схема draft 2020-12 → разрешение `$schema` относительно файла данных → оценка по схеме → реестр id всех data-файлов (формат `^[a-z]+(\.[a-z0-9_]+)+$`, уникальность) → ссылки: свойства на `Id`/`Ids` — на существующий id, на `Key` — на ключ `loc/strings.csv`; дубли ключей loc; посторонние файлы в `data/` |
| `sim/Sim.Core.Tests/ContentTests.cs` | Что уже покрыто тестами на `main`: тег вне реестра, формат id, дубль id, висячий `skillTreeId`, вложенные ссылки, висячий loc-ключ, дубль loc-ключа, посторонние файлы |
| [content/data/breeds.json](../../content/data/breeds.json), [content/loc/strings.csv](../../content/loc/strings.csv) | Базовые данные комплекта (на `main`, не меняются) |
| `backlog/M2.yaml`, задачи B0 и B3 | B0 (выполнено): реестр 6 тегов ADR-004 (РА-2), `breeds.json` на нём, правило id, отсутствие `gore_level`. B3 (запланировано): `content/schemas/layout.schema.json`, `content/schemas/module.schema.json`, `content/data/modules/**` — схем module/event/trait на `main` ещё нет |
| `AGENTS.md`, раздел 8 п. 2 | Проверки документов: `git diff --check` и `tools/supervisor_sync.py --dry-run --check-links` |

## Этапы обнаружения

Валидатор проверяет один файл двумя разными проходами; дефект ниже размечен этапом, где он **должен** быть пойман:

- **Этап A — структура:** мета-схема draft 2020-12 для схем, разрешение `$schema` и оценка данных по схеме. Работает в пределах одного файла, реестр id и ключей loc не нужен.
- **Этап B — разрешение ссылок:** второй проход по всем data-файлам после сбора реестра: формат и уникальность `id`, ссылки `*Id`/`*Ids` → id любого data-файла, `*Key` → ключ `loc/strings.csv`, дубли ключей loc.

Смысл разделения: дефект этапа A ловит одна схема, дефект этапа B — только полный комплект данных; примеры R1 и S1 показывают, почему их нельзя путать.

## Согласованный комплект

База комплекта — данные на `main`, без изменений: `content/data/breeds.json` (`breed.landrace`, `breed.mangalica`) и `content/loc/strings.csv` (ключи `breed.landrace.name`, `breed.mangalica.name`). К ним добавляются три фрагмента-предложения; каждое поле выбрано так, чтобы одна ссылка комплекта проверяла одно правило.

**1. `content/loc/strings.csv` — комплект** (строки 1–3 уже на `main`, 4–6 — предложение):

```csv
key,context,en,ru,ru_few,ru_many
breed.landrace.name,Breed name in the litter screen,Landrace,Ландрас,,
breed.mangalica.name,Breed name in the litter screen,Mangalica,Мангалица,,
module.gate_probe.name,Module title in the level map,Gate probe,Воротный щуп,,
event.ration_mix.name,Event title in the log,Ration mix,Пересчёт рациона,,
trait.thick_hide.name,Trait title in the litter screen,Thick hide,Густая щетина,,
```

Правило: заголовок начинается с `key,` и все строки той же ширины, ключи уникальны (`ContentValidator.ReadLocKeys`).

**2. Предлагаемый `content/data/modules.json`** (схемы `module.schema.json` ещё нет — задача B3):

```json
{
  "$schema": "../schemas/module.schema.json",
  "items": [
    {
      "id": "module.gate_probe",
      "nameKey": "module.gate_probe.name",
      "breedIds": ["breed.landrace", "breed.mangalica"],
      "eventIds": ["event.ration_mix"]
    }
  ]
}
```

Правила: `$schema` разрешается относительно файла (`data/` + `../schemas/` → `schemas/module.schema.json`); `id` — `^[a-z]+(\.[a-z0-9_]+)+$` (ADR-003: префикс `module.*`); `breedIds`, `eventIds` — ссылочный суффикс `Ids` → существующие id; `nameKey` — суффикс `Key` → ключ `strings.csv`.

**3. Предлагаемый `content/data/events.json`** (модель события из ADR-003 раздел 3, усечённая до ссылочных полей):

```json
{
  "$schema": "../schemas/event.schema.json",
  "items": [
    {
      "id": "event.ration_mix",
      "nameKey": "event.ration_mix.name",
      "trigger": "day_start",
      "weight": 10,
      "moduleIds": ["module.gate_probe"]
    }
  ]
}
```

Правила: те же конвенции суффиксов; `moduleIds` замыкает кольцо модуль ↔ событие в обе стороны.

**4. Предлагаемый `content/data/traits.json`** (модель черты из ADR-003 раздел 3, усечённая):

```json
{
  "$schema": "../schemas/trait.schema.json",
  "items": [
    {
      "id": "trait.thick_hide",
      "nameKey": "trait.thick_hide.name",
      "polarity": "positive",
      "statMods": { "stamina": 1 },
      "grantsTags": ["tag.passage.soft_ground"],
      "revokesTags": [],
      "breedIds": ["breed.mangalica"]
    }
  ]
}
```

Правила: `grantsTags` — id-суффикс на элементах массива (ссылка на любой глубине проверяется, `CollectReferences` ходит по вложенным объектам и массивам); значение из реестра тегов ADR-004; `breedIds` → `breed.mangalica` из базовых данных.

В полном комплекте каждая ссылка разрешается: модуль → породы и событие, событие → модуль, черта → тег и порода, все `*Key` → строки CSV. Валидатор на таком комплекте ошибок не выдаёт.

## Дефекты этапа A — структура

### S1. id породы без префикса `breed.`

`content/data/breeds.json`, `items[0].id`: `breed.landrace` → `pig.landrace`.

**Что нарушено:** `breed.schema.json`, `#/$defs/breed/properties/id` — второй элемент `allOf`, паттерн `^breed\.`. Общий формат при этом валиден (`pig.landrace` подходит под `^[a-z]+(\.[a-z0-9_]+)+$`), поэтому правило уникально именно для схемы породы.

**Ожидаемый диагноз:** ошибка схемы по JSON Path `#/items/0/id` — несоответствие `pattern: ^breed\.`. **Этап A. Статус: реализовано** (схема на `main`; тесты `ContentTests.BadIdFormat_Fails` покрывают общий формат, префиксный случай — `SchemaViolation_Fails` по классу).

### S2. scoreMult = 0

`content/data/breeds.json`, `items[0].scoreMult`: `1.0` → `0`.

**Что нарушено:** `breed.schema.json`, `scoreMult` — `exclusiveMinimum: 0` (ноль запрещён, множитель 1.0…5 включительно; `maximum` отдельно).

**Ожидаемый диагноз:** ошибка схемы `#/items/0/scoreMult` — `exclusiveMinimum`. **Этап A. Статус: реализовано.**

### S3. Характеристика выше 10

`content/data/breeds.json`, `items[0].baseStats.stealth`: `4` → `12`.

**Что нарушено:** `breed.schema.json`, `baseStats/properties/stealth` — `maximum: 10` (та же граница у всех четырёх статов).

**Ожидаемый диагноз:** ошибка схемы `#/items/0/baseStats/stealth` — `maximum`. **Этап A. Статус: реализовано.**

### S4. Тег вне реестра ADR-004

`content/data/breeds.json`, `items[0].permissionTags`: `[]` → `["tag.passage.laser_grid"]`.

**Что нарушено:** `breed.schema.json`, `$defs/passageTagId` — закрытый enum из 6 тегов (задача B0, РА-2; `ContentTests.PassageTagRegistry_MatchesAdr004` сверяет enum с ADR-004).

**Ожидаемый диагноз:** `data/breeds.json#/items/0/permissionTags/0: enum:` (формат из `ContentTests.UnregisteredPassageTag_Fails`). **Этап A. Статус: реализовано.**

### S5. Дубль внутри массива `*Ids`

Предлагаемый `content/data/modules.json`, `items[0].breedIds`: `["breed.landrace", "breed.mangalica"]` → `["breed.landrace", "breed.landrace"]`.

**Что нарушено:** по образцу `permissionTags` в `breed.schema.json` (`uniqueItems: true`) — массив ссылок не должен содержать повторов. На `main` схемы `module.schema.json` нет, а сам `ContentValidator` уникальность внутри массивов `*Ids` не проверяет.

**Ожидаемый диагноз:** ошибка схемы `#/items/0/breedIds` — `uniqueItems`. **Этап A. Статус: предложение** — реализуется схемой в задаче B3 (или договорённостью о `uniqueItems` во всех будущих схемах `*Ids`).

## Дефекты этапа B — разрешение ссылок

### R1. Висячий ключ локализации

`content/data/breeds.json`, `items[0].nameKey`: `breed.landrace.name` → `breed.landrace.nam`.

**Что нарушено:** конвенция описания схемы и `ContentValidator.Validate()`: свойство на `Key` обязано указывать на ключ `loc/strings.csv`. Формат `^[a-z0-9_.]+$` при этом проходит — структуру файла схема не отвергает.

**Ожидаемый диагноз:** `data/breeds.json#/items/0/nameKey: missing loc key 'breed.landrace.nam' in loc/strings.csv`. **Этап B. Статус: реализовано** (`ContentTests.MissingLocKey_Fails`).

### R2. Висячая ссылка на content id

Предлагаемый `content/data/modules.json`, `items[0].breedIds`: → `["breed.mangalitsa"]`.

**Что нарушено:** конвенция суффикса `Ids` в `ContentValidator`: цель обязана быть существующим id из любого data-файла. Опечатка похожа на `breed.mangalica`, но реестр её не содержит.

**Ожидаемый диагноз:** `data/modules.json#/items/0/breedIds/0: reference to missing id 'breed.mangalitsa'`. **Этап B. Статус: реализовано** (`ContentTests.DanglingIdReference_Fails` на `skillTreeId`; вложенные ссылки — `NestedReferences_AreChecked`).

### R3. Дубль id между файлами комплекта

Предлагаемый `content/data/events.json`: добавлен второй item с `id: "event.ration_mix"` (первый — в том же файле; дубли между файлами ловятся так же, реестр общий).

**Что нарушено:** `ContentValidator.CollectItem`: id уникален во всех data-файлах, при дубликате выводится и место первой встречи.

**Ожидаемый диагноз:** `data/events.json#/items/1: duplicate id 'event.ration_mix' (first at data/events.json#/items/0)`. **Этап B. Статус: реализовано** (`ContentTests.DuplicateId_Fails`).

### R4. Дубль ключа локализации

`content/loc/strings.csv`: строка `module.gate_probe.name,...` добавлена дважды.

**Что нарушено:** `ContentValidator`: ключи loc уникальны; дубль собирается на этапе подготовки реестра, до всякой схемы.

**Ожидаемый диагноз:** `loc/strings.csv: duplicate key 'module.gate_probe.name'`. **Этап B. Статус: реализовано** (`ContentTests.DuplicateLocKey_Fails`).

## Предлагаемые проверки — явно не реализованы на `main`

### P1. Пустующий ключ локализации (обратное направление)

Удалить предлагаемый `content/data/modules.json`, оставив в `strings.csv` строку `module.gate_probe.name,...`.

**Что происходит сегодня:** валидатор молчит — проверяется только направление контент → loc (ссылка обязана разрешаться), но не loc → контент. Ключ остаётся в CSV без владельца; на M3 критерий «100% ключей есть и непусты» этого направления не различает.

**Предлагаемая проверка:** после успешного прохода B — множество ключей `strings.csv` минус множество всех `*Key`-целей данных пусто; иначе предупреждение с перечнем пустующих ключей (решение о жёсткости — за ЗР-01.7).

### P2. Ссылка вне конвенции суффиксов

Предлагаемый `content/data/events.json`, поле `cutsceneId` переименовано в `cutscene` со значением `clip.ration_mix` при отсутствии такого id.

**Что происходит сегодня:** проверка ссылок завязана на суффиксы `Id`/`Ids`/`Key`; свойство `cutscene` не опознаётся как ссылка, и висячее значение проходит молча — отступление от модели ADR-003 (`cutsceneId`) уводит ссылку из-под контроля.

**Предлагаемая проверка:** предупреждение на свойства строкового типа, чьё значение совпадает с форматом id (`^[a-z]+(\.[a-z0-9_]+)+$`), но без ссылочного суффикса — либо явный запрет схемой (`additionalProperties`/`pattern` на имени поля), решает задача B3.

## Границы выполнения

- Фрагменты существуют только в этом документе; `content/` и код валидатора не менялись. Состояние кода прочитано на SHA `cbb192e9f5fb7fa77fcee90e1313d7835073b672`.
- Пометка «реализовано» — из чтения `ContentValidator.cs` и `ContentTests.cs` на этом SHA, без прогона dotnet-тестов здесь; их прогон (`tools/check --only dotnet-test`) — доказательство задач B0/B3, не этого документа.
- Прогон дефектов S1–S4, R1–R4 против реального валидатора возможен сразу (схемы и конвенции на `main`); S5, P1, P2 требуют схем/правил задач B3 и ЗР-01.7.
