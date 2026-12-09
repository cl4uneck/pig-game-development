---
name: milestone-retro-log
description: Формирование итоговых рекомендаций по скиллам, субагентам и тулзам в pig-game-base/log/ после завершения майлстоуна.
---

# Skill: `milestone-retro-log`

Выполняется в конце каждого майлстоуна после прогона `library-supervisor`.

## Порядок действий
1. Проанализируй итоги майлстоуна в `README.md` и `logs/sessions/*_<M#>_*.json`:
   - какие `external`-скиллы/тулзы использовались чаще всего;
   - на каких операциях тратилось больше всего времени и API-стоимости;
   - где возникали повторные ошибки или трение.
2. Создай файл `../pig-game-base/log/milestones/<M#>-recommendations.md` строго по шаблону `../pig-game-base/log/milestones/M0-recommendations.template.md`.
3. Добавь строку в индекс `../pig-game-base/log/README.md`.
4. **Строго `recommendations-only`:** не изменяй скиллы, роли субагентов и скрипты автоматически по этим заметкам — дождись отдельного решения команды.
