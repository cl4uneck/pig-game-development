# game/ — проект Unity

Проект Unity 6.3 LTS (6000.3.30f1, URP), адаптер движка к `sim/`. Создан задачей C1 (роадмап 1.6a, issue #33).

## Состав

- Шаблон `com.unity.template.urp-blank`, создан CLI с `--bare` (без Cinemachine и без скилла Unity).
- Пакеты закреплены точно в `Packages/manifest.json` по [toolchain.md](../../pig-game-base/architecture/unity/toolchain.md), раздел «Пакеты»: URP 17.3.0, Input System 1.20.2, Test Framework 1.6.0, `com.unity.pipeline` 1.1.0, NGO 2.14.0, UTP 2.7.5, Localization 1.5.14, Newtonsoft 3.2.2, Steamworks.NET 2025.165.0 (git-тег).
- Asset Serialization = Force Text, Line Endings For New Scripts = Unix.
- Сборка игры: `Assets/Scripts/Pig.Game.asmdef`, ссылается на `Sim.Core`.

## Sim.Core внутри Unity (решение П3)

Пакет `com.pig.sim` — это сам каталог `sim/Sim.Core`: там лежат `package.json`, `Sim.Core.asmdef` (`noEngineReferences: true`, без precompiled DLL) и `csc.rsp` (`-nullable:enable`). В `Packages/manifest.json` стоит `"com.pig.sim": "file:../../sim/Sim.Core"`. Копий исходников нет, симлинков нет.

- `.NET`-сборка складывает `bin/` и `obj/` в `sim/.artifacts/` (`UseArtifactsOutput` в `sim/Directory.Build.props`), поэтому Unity не видит сгенерированные `.cs` и DLL.
- Unity создаёт `.meta` для файлов `sim/Sim.Core`. Их коммитим вместе с файлами. Новый файл в Sim.Core — открыть проект Unity (или `unity recompile`), закоммитить появившийся `.meta`.
- Если в старой копии остались `sim/*/bin` или `sim/*/obj` (сборка до C1), удалите их один раз: иначе Unity скомпилирует `obj/**/*.cs` второй раз.

## Команды

Путь проекта пишем буквально, без переменных (`AGENTS.md` §10.1). Пример для worktree задачи C1:

```
unity open /Users/<user>/work/project-pig/worktrees/<worktree>/game --batchmode --until-ready --timeout 1500 --format json
unity recompile --strict --project-path /Users/<user>/work/project-pig/worktrees/<worktree>/game --format json
unity close /Users/<user>/work/project-pig/worktrees/<worktree>/game --if-saved --format json
```

Перед работой `unity preflight --format json`: `.data.auth.success`, `.data.license.success`, `.data.license.data.active` должны быть `true`. Если редактор пишет «You are not signed in» при скачивании пакетов (`sessionState: stale`), повторный вход делает человек.

Проверки после правок: `python3 tools/unity_meta_check.py game/Assets` и `tools/check` (проверка `unity-meta-pairs`).

## Привет-PR на новой машине (1.10)

В свежем клоне из корня репозитория проверьте тестовую палитру из 1.2 до открытия Unity.

```sh
git lfs pull --include=assets/source/palette/palette-16.png
git lfs ls-files -l | grep 'assets/source/palette/palette-16.png$'
shasum -a 256 assets/source/palette/palette-16.png
```

Вторая команда должна показать `*` между SHA-256 и путём. Если видите `-`, на диске остался указатель. Проверьте настройку Git LFS в клоне и повторите загрузку. Хеш файла должен совпасть с OID из второй команды и с записью в [реестре происхождения](../assets/provenance.jsonl).

Затем выполните команды открытия, строгой перекомпиляции и закрытия из раздела выше. Приложите к PR SHA клона, оба хеша, вывод Unity и результат `git status --short`.
