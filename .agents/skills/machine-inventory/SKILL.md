---
name: machine-inventory
description: Один раз на каждой машине снять опись железа (ОС, CPU, память, GPU, диск) и занести её в docs/team/machines.yaml через PR. Use when the session start reports that this machine has no inventory, when a new machine joins the team, or when asked to update the machine inventory (roadmap task 0.7).
---

# Skill: `machine-inventory`

Задача 0.7 роадмапы: опись машин команды. По решению встречи 9 декабря 2026 (РА-13 в `project-pig-research/roadmap/meeting-2026-12-09/README.md`) опись снимается автоматически, один раз на машину, и сама попадает в `docs/team/machines.yaml`.

Хук `~/work/project-pig/tools/pig-sync.sh` проверяет отметку на машине. Если её нет, в начале сессии он просит выполнить этот скилл. После описи отметка ставится, и просьба больше не появляется.

## Что не собираем

Имя хоста, серийные номера, имена пользователей, логины и имена аккаунтов Steam. Скрипты их не читают. Если человек их назовёт, в файл их не пишем.

## Порядок

1. Проверь отметку: `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --check`. Код 0 — опись уже снята, дальше ничего не делай, если человек не просил обновить.
2. Узнай у человека владельца машины: `S`, `L` или `C`. Предложи метку: `<владелец>-<mac|win|linux|deck>`, например `s-win` или `c-mac`. Если такая метка уже есть в `docs/team/machines.yaml` у другой машины, добавь номер: `s-win-2`.
3. Создай worktree и ветку `chore/machine-inventory-<метка>` (пушить в `main` нельзя, см. `AGENTS.md`).
4. Сними опись и занеси её в файл. Один и тот же вызов делает и то и другое:
   - macOS и Linux: `bash .agents/skills/machine-inventory/scripts/machine-inventory.sh <метка> <владелец> | python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --file docs/team/machines.yaml`
   - Windows: `powershell -ExecutionPolicy Bypass -File .agents\skills\machine-inventory\scripts\machine-inventory.ps1 -Label <метка> -Owner <владелец> | python .agents\skills\machine-inventory\scripts\merge_inventory.py --file docs\team\machines.yaml`

   Повторная опись той же метки заменяет запись. Поля, которые человек уже заполнил, сохраняются.
5. Спроси у человека три поля и впиши ответы в запись:
   - `at_or_below_reference_pc`: машина не мощнее эталона (Windows 11, 6–8 ядер, 16 ГБ, класс RTX 3060). Агент может предложить ответ по описи, человек подтверждает;
   - `second_steam_account`: можно ли на ней войти вторым аккаунтом Steam;
   - `runner_candidate`: может ли машина держать self-hosted раннер (включена днём, хватает диска).

   Если это Steam Deck, впиши его метку в `decisions.steam_deck`. Если человек не ответил, оставь `null` и запиши в `notes`, что спросить.
6. Закоммить `docs/team/machines.yaml` и открой PR с типом `chore` и ссылкой на задачу 0.7. Приёмку делает человек, как для любого PR.
7. Поставь отметку на машине: `python3 .agents/skills/machine-inventory/scripts/merge_inventory.py --mark <метка>`. Отметка лежит в `~/.local/state/pig-game/machine-inventory.json`, на Windows — в `%LOCALAPPDATA%\pig-game\machine-inventory.json`. Она не в git.

## Готово, когда

- в PR есть запись машины с `collected_on` и ответами человека или пометкой в `notes`;
- `merge_inventory.py --check` возвращает 0.

## Где ещё смотреть

- Вопросы, на которые отвечает опись, перечислены в шапке `docs/team/machines.yaml`.
- Решения по раннеру, второму аккаунту и слабой машине записываются в блок `decisions` того же файла, когда описаны все машины.
