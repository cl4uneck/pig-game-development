---
name: machine-inventory
description: Один раз на каждой машине снять опись железа (ОС, CPU, память, GPU, диск) и занести её в docs/team/machines.yaml через PR. Use when the session start reports that this machine has no inventory, when `merge_inventory.py --check` exits with 1, when a new machine joins the team, or when asked to update the machine inventory (roadmap task 0.7).
---

# Skill: `machine-inventory`

Задача 0.7 роадмапы: опись машин команды. По решению встречи 9 декабря 2026 (РА-13 в `pig-game-base/production/roadmap/meeting-2026-12-09/README.md`) опись снимается автоматически, один раз на машину, и сама попадает в `docs/team/machines.yaml`.

Проверка в начале сессии идёт через git: `AGENTS.md` и скилл `milestone-kickoff` просят запустить `merge_inventory.py --check`. Хук `~/work/project-pig/tools/pig-sync.sh` дополнительно напоминает об описи, если на машине нет отметки. После описи отметка ставится, и просьба больше не появляется.

## Где работаем

Работа идёт в worktree репозитория `~/work/project-pig/pig-game-development`. Все пути ниже относительны корня этого worktree.

До переноса репозитория игры (карточка ЗР-01 в `pig-game-base/production/roadmap/decision-tasks.md`) `docs/team/machines.yaml` живёт здесь. При переносе ЗР-01 сливает его с `~/work/180-days/docs/team/machines.yaml`.

## Что не собираем

Имя хоста, серийные номера, имена пользователей, логины и имена аккаунтов Steam. Скрипты их не читают. Если человек их назовёт, в файл их не пишем.

## Порядок

1. Проверь отметку: `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --check` (Windows: `py -3 .agents\skills\machine-inventory\scripts\merge_inventory.py --check`). Код 0 — опись уже снята, дальше ничего не делай, если человек не просил обновить. Код 1 — продолжай.
2. Узнай у человека владельца машины: `S`, `L` или `C`. Предложи метку: `<владелец>-<mac|win|linux|deck>` строчными буквами, например `s-win` или `c-deck`. Метка `lead-mac` уже в файле и остаётся как есть. Если такая метка уже есть в `docs/team/machines.yaml` у другой машины, добавь номер: `s-win-2`.
3. Выбери ветку по `AGENTS.md`, разделы 3.1 и 8.2:
   - если открыта ветка текущего майлстоуна, добавь опись в неё;
   - иначе создай worktree и ветку `m0/machine-inventory-<метка>`. Отдельный маленький PR на опись разрешён по просьбе лида (решение встречи РА-13, 9 декабря 2026).

   Пушить в `main` нельзя.
4. Сними опись и занеси её в файл. Один и тот же вызов делает и то и другое:
   - macOS и Linux:
     ```bash
     bash .agents/skills/machine-inventory/scripts/machine-inventory.sh <метка> <владелец> | python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --file docs/team/machines.yaml
     ```
   - Windows: открой `pwsh` (PowerShell 7), если он есть, иначе `powershell` (Windows PowerShell 5.1). В 5.1 сначала переключи кодировку конвейера на UTF-8, иначе кириллица дойдёт до Python знаками `?`. В `pwsh` эти строки ничего не ломают.
     ```powershell
     $OutputEncoding = [Text.UTF8Encoding]::new()
     [Console]::OutputEncoding = [Text.UTF8Encoding]::new()
     Set-ExecutionPolicy -Scope Process Bypass -Force
     .\.agents\skills\machine-inventory\scripts\machine-inventory.ps1 -Label <метка> -Owner <владелец> | py -3 .agents\skills\machine-inventory\scripts\merge_inventory.py --file docs\team\machines.yaml
     ```

   Повторная опись той же метки заменяет запись. Поля, которые человек уже заполнил, и его комментарии к ним сохраняются. Файл пишется в UTF-8 с переводами строк LF.
5. Спроси у человека три поля и впиши ответы в запись:
   - `at_or_below_reference_pc`: машина не мощнее эталона (Windows 11, 6–8 ядер, 16 ГБ, класс RTX 3060). Агент может предложить ответ по описи, человек подтверждает;
   - `second_steam_account`: можно ли на ней войти вторым аккаунтом Steam;
   - `runner_candidate`: может ли машина держать self-hosted раннер (включена днём, хватает диска).

   Если это Steam Deck, впиши его метку в `decisions.steam_deck`. Если человек не ответил, оставь `null` и запиши в `notes`, что спросить.
6. Закоммить `docs/team/machines.yaml` и открой PR со ссылкой на задачу 0.7 и РА-13. Если опись ушла в ветку майлстоуна, она попадёт в его PR. Приёмку делает человек, как для любого PR.
7. После того как PR открыт, поставь отметку на машине и сохрани в ней ссылку на PR:
   `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --mark <метка> --pr <URL PR>` (Windows: `py -3 …`).
   Отметка лежит в `$XDG_STATE_HOME/pig-game/machine-inventory.json` (по умолчанию `~/.local/state/pig-game/machine-inventory.json`), на Windows — в `%LOCALAPPDATA%\pig-game\machine-inventory.json`. `--mark` и `--check` берут путь из одной функции `marker_path()`. Отметка не в git.

## Готово, когда

- в PR есть запись машины с `collected_on` и ответами человека или пометкой в `notes`;
- `merge_inventory.py --check` возвращает 0 и печатает отметку со ссылкой на PR.

## Где ещё смотреть

- Вопросы, на которые отвечает опись, перечислены в шапке `docs/team/machines.yaml`.
- Решения по раннеру, второму аккаунту и слабой машине записываются в блок `decisions` того же файла, когда описаны все машины.
- Тесты скриптов: `python3 -m unittest tests.test_machine_inventory`.
