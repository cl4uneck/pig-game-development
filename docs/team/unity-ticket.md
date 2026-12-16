# Тикет в Unity (задача 0.3)

Текст проверен 9 декабря 2026: цитаты разделов сверены с действующими условиями (Editor Software Terms и Terms of Service от 16 ноября 2026, исследование `unity-ticket`).

**Статус: отправлен.** Тикет `#3719513` O отправил 9 декабря 2026 с текстом из раздела [«Текст»](#текст) без изменений. Подтверждение O от 13.12.2026 — в [H-ЗР-06](https://github.com/cl4uneck/pig-game-development/issues/132). Подпись (имя и организацию Unity) O вписал сам при отправке, в репозитории их не храним. Ответа не ждём ([РА-1](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/meeting-2026-12-09/README.md)); когда он придёт, его разбирает [ЗР-06](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/decision-tasks.md#зр-06-ответ-unity-по-тикету-3719513).

## Как отправляли

1. Войти на https://support.unity.com своим Unity ID и создать запрос в категории **Licensing / Account**. Тема и текст — ниже.
2. Тот же текст отправить письмом на **compliance@unity3d.com**, в теме указать номер тикета.

   Для официальных уведомлений в ToS s.24.11 видимый адрес `legal_notices@unity3d.com`, но ссылка на странице ведёт на `legal@unity3d.com`. Можно поставить оба в копию.
3. Записать номер тикета и дату в таблицу ниже. Контрольная дата — через 10 рабочих дней.
4. Ответ поддержки — это разъяснение, а не изменение договора (ToS s.24.12). Поэтому в вопросе 7 прямо просим письменное разрешение по s.17.2 и s.26. Ответ сохраняем целиком, но не в репозиторий, если в нём есть личные данные: сюда пишем только выводы.

Ограничения «пока ответа нет» (batchmode помечен «заблокировано», гейт только на `dotnet test`, редакторы на одной машине за раз) сняты 10 декабря 2026 (РА-1, [M0.md](../decisions/M0.md)).

| Дата отправки | Номер тикета | Контрольная дата | Ответ | Что меняем |
|---|---|---|---|---|
| 9.12.2026 | `#3719513` | не ждём (РА-1) | нет на 13.12.2026 | — |

## Текст

**Subject:** Licensing clarification for Unity Personal: AI agents via Unity CLI, local batchmode tests and builds, Multiplayer Play Mode (Editor Software Terms s.2.5, s.2.8, s.4; ToS s.17.2(ff), s.26)

Hello,

We are three hobbyist developers (not incorporated, no revenue or funding, well under US$200,000) and each of us has our own Unity Personal seat. We are building one PC game for Steam on Unity 6.3 LTS (6000.3.x). AI coding agents (Claude Code and Codex) that we run ourselves operate the Editor only through the official Unity CLI 1.x. Please answer the questions below in writing, quoting the Editor Software Terms and Terms of Service dated 16 November 2026:

1. Local agent use with the GUI Editor. ToS s.26 says that "agents and other automated callers that you operate are authorized for access through the Unity command line interface". Please confirm that on Unity Personal an AI agent we operate may drive a normal, windowed Unity Editor on the seat holder's own computer through the Unity CLI under our Personal seat, and that this is not "Unity Build Server" use under Editor Software Terms s.2.5.
2. Local batchmode on Personal. The s.4 "Machine" definition refers to "batch-mode or other headless mode that Unity Build Server unlocks". Does a Personal seat, activated by its human owner via Unity Hub, permit running the Editor with -batchmode and/or -nographics on that same computer to run EditMode/PlayMode tests and make builds, started either by us or by our agent through the Unity CLI? Or does s.2.5 classify this as Build Server use, which s.2.5 says may not be used with Personal?
3. Instance counting. Do short-lived batchmode processes that `unity test` / `unity build` start, and each Multiplayer Play Mode virtual player, count toward the "no more than three (3) concurrent instances of the Unity Editor on that computer" limit in s.2.8? If yes, may we run MPPM with the main Editor plus 3 virtual players on Personal?
4. Self-hosted CI. May one of us use our own Personal seat on our own second computer (the "secondary computer" in s.2.8, never used at the same time as the primary) as a self-hosted CI runner that runs batchmode tests and builds for our project when we push code? If not, which product, and at what price, is the minimum compliant option: Pro seat, Build Server add-on, or Build License (s.2.4)?
5. Team eligibility. For an unincorporated group of individuals working together on one project, is the US$200,000 Total Finances threshold in s.1.1 applied to each person or to the group combined? Must all three of us be in one Unity Organization, or may each keep a separate Personal account while sharing the same project through Git?
6. Activations. How many simultaneous activations does a Personal seat allow (support article 4402049280276 says two per seat but does not mention Personal)? Does s.2.8 allow us to move between a Mac and a Windows PC without returning the license each time?
7. Written authorization. If any of the above is permitted, please confirm whether this reply counts as authorization "expressly permitted in writing by Unity" (ToS s.17.2) / "as Unity otherwise approves in writing" (ToS s.26). If it does not, please tell us where to obtain such written confirmation.

Thank you,
*(подпись: имя отправителя и название организации Unity; вписаны O при отправке, в репозитории не храним)*
