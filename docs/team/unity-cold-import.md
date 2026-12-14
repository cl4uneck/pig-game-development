# Замер холодного импорта и размера Library (задача 1.6a.3)

Замер 14 декабря 2026, issue `cl4uneck/pig-game-development#35`. Цель: знать, сколько стоит первый запуск Unity в свежем `worktree` (без `Library`) и сколько места занимает `game/Library`, чтобы планировать слоты Unity (AGENTS.md, раздел 4, п. 6) и `unity-worktree-cow`.

## Условия

| Параметр | Значение |
|---|---|
| Unity | 6000.3.30f1 (2fdaaa454674), arm64, `/Applications/Unity/Hub/Editor/6000.3.30f1` |
| Машина | `lead-mac` (метка сессии). В `machines.yaml` записи с такой меткой нет; железо совпадает с `oleksandr-mac`: Apple M4 Pro, 12 ядер, 24 ГБ RAM, macOS 27 |
| Коммит | `c81effb7fe1f7c429139b06dbb014b208084bd1d` (`origin/main`), дерево чистое до замера (`git status --short` пуст), `game/Library` отсутствовала |
| Проект | `game/`: 19 файлов в `Assets/` (без `.meta`), пакеты из `Packages/manifest.json` (URP, Input System, Netcode и др.) |
| Целевая платформа | активная по умолчанию для проекта (StandaloneOSX), без `-buildTarget` |

## Команда

```
/usr/bin/time -l /Applications/Unity/Hub/Editor/6000.3.30f1/Unity.app/Contents/MacOS/Unity -batchmode -quit -nographics -projectPath <worktree>/game -logFile <cold.log>
```

Запуск напрямую (batchmode разрешён РА-1), без `unity auth|license|terms|setup`. Один редактор на папку проекта.

## Результат

| Прогон | Код возврата | Wall time | user / sys CPU | Пик RSS | `du -sk game/Library` |
|---|---|---|---|---|---|
| Холодный (без `Library`) | 0 | **40,2 с** | 96,2 / 43,0 с | 2,86 ГиБ (peak footprint 3,02 ГиБ) | **2 405 332 КБ (около 2,29 ГиБ)** |
| Тёплый (повтор сразу после) | 0 | 8,6 с (по `date` 9 с) | 10,3 / 2,8 с | не снимали | 2 402 760 КБ |

Из лога холодного прогона:
- `Asset Pipeline Refresh ... Total: 34.495 seconds - Initiated by InitialRefreshV2(ForceSynchronousImport)`.
- Компиляция скриптов: 6,5 с.
- Строк `Start importing`: 4722 (почти все из пакетов, не из `Assets/`).

Состав `game/Library` (после холодного прогона):

| Папка | Размер |
|---|---|
| `PackageCache` | 1,8 ГБ |
| `Bee` | 169 МБ |
| `BurstCache` | 131 МБ |
| `Artifacts` | 119 МБ |
| `ScriptAssemblies` | 35 МБ |

## Выводы

- Холодный импорт пустого по контенту проекта занимает около 40 с, в основном импорт пакетов. С ростом контента `Artifacts` будет расти; цифру нужно пересмотреть замером на веховых точках.
- Основной вес `Library` (около 1,8 из 2,3 ГБ) занимает `PackageCache`: он не зависит от контента и одинаков для каждого `worktree`. Это довод в пользу общего кэша или копии `Library` через `unity-worktree-cow` (toolchain.md, строка про CoW).
- Для слотов Unity: каждый новый `worktree` с редактором стоит около 2,3 ГБ диска и около 40 с первого запуска, пик памяти batchmode около 3 ГБ.
- `Library/` в `.gitignore`: `git status` после замера пуст.

## Заметки и ограничения

- В логе есть строка `[Licensing::Module] Error: Access token is unavailable; failed to update`. Редактор при этом завершился с кодом 0, окон и кода 18 не было; лицензионные команды не запускались.
- Один холодный прогон, без повторов: разброс не измерен. Тёплый прогон снят для сравнения, он включает старт редактора и пустой refresh.
- После замера процесс редактора завершён; остался только фоновый `VBCSCompiler` (кэш компилятора Roslyn), он завершается сам.
- Сырые логи (`cold.log`, `cold.err`, `warm.err`) лежали во временной папке сессии и в репозиторий не добавлены.
