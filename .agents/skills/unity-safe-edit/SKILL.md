---
name: unity-safe-edit
description: Безопасная работа со сценами, префабами, ассетами, .meta и GUID в Unity-проекте.
---

# Skill: `unity-safe-edit`

Обязателен для `tech-artist`, `ui-ux-programmer`, `gameplay-programmer` и `code-reviewer` при правках файлов Unity.

## Правила
1. **Один владелец:** не правь `.unity`, `.prefab`, `.asset` или `ProjectSettings/` параллельно из двух задач/субагентов.
2. **Никогда не создавай/удаляй/перемещай ассеты без синхронного `.meta`** и не копируй `.meta` с чужим `guid:`.
3. После любых правок в `Assets/` запускай быструю проверку за <1 сек:
   `python tools/unity_meta_check.py Assets`
4. При падении сборки Unity сначала сжимай лог: `python tools/log_trim.py <unity.log>`.
