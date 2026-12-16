using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// §7 сценарии карточки сиблинга (sibling-skills.md R1–R3, §4, §7; killtest-spec R23),
/// не зависящие от открытых чисел Q7: пороги веса и пары навыков передаются параметрами.
/// Рост сиблингов вне управления — LitterRelayState, взаимоисключающий выбор уровня — SkillLevelChoice.
/// </summary>
public class SiblingGrowthCasesTests
{
    // Предложение Q7 (§6 sibling-skills.md): пороги [2, 4] кг сверх веса рождения.
    // Значения передаются параметром конструктора — поведение не должно быть зашито.
    private static readonly float[] Q7ThresholdsKg = { 2f, 4f };

    // Пары уровней R5 как варианты пула породы (дерево плоское в LitterRelayState,
    // взаимоисключающие пары уровней проверяются через SkillLevelChoice).
    private static readonly string[] Q7BreedSkillPool =
    {
        "quick_snout", "quiet_snout", "steady_runner", "rested_runner",
    };

    private static LitterRelayState CreateLitter(
        ulong runSeed,
        int siblingCount = 3,
        float birthWeightKg = 1.5f,
        IReadOnlyList<float>? thresholdsKg = null,
        IReadOnlyList<string>? breedSkillPool = null,
        float offscreenGrowthFactor = LitterRelayState.DefaultOffscreenGrowthFactor)
    {
        var seeds = new List<SiblingSeed>(siblingCount);
        for (int i = 1; i <= siblingCount; i++)
        {
            seeds.Add(new SiblingSeed(i, birthWeightKg));
        }

        return new LitterRelayState(
            seeds,
            runSeed,
            thresholdsKg ?? Q7ThresholdsKg,
            breedSkillPool ?? Q7BreedSkillPool,
            litterTraits: null,
            offscreenGrowthFactor: offscreenGrowthFactor);
    }

    private static void ControlSiblings(LitterRelayState state, int playerCount)
    {
        for (int i = 1; i <= playerCount; i++)
        {
            Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer((ulong)(100 * i), 0).Outcome);
            Assert.True(state.TrySelectSibling((ulong)(100 * i), i));
        }
    }

    [Fact]
    public void ThresholdCrossing_BelowAtAndAbove_GrantsExactlyOncePerLevel()
    {
        // factor 0.5 передан параметром: прирост NPC = 0.5 * gainKg, числа точны во float.
        var state = CreateLitter(runSeed: 1UL, offscreenGrowthFactor: 0.5f);
        var pig = state.GetSibling(2)!;

        // Ниже порога 2.0: 1.5 + 0.5 * 0.5 = 1.75 — выдач нет.
        state.ApplyOffscreenGrowthFromPlayerGain(0.5f);
        Assert.Equal(1.75f, pig.WeightKg, 5);
        Assert.Empty(pig.Skills);
        Assert.Equal(0, pig.NextThresholdIndex);

        // Ровно на пороге 2.0: 1.75 + 0.5 * 0.5 = 2.0 — ровно одна выдача.
        state.ApplyOffscreenGrowthFromPlayerGain(0.5f);
        Assert.Equal(2f, pig.WeightKg, 5);
        Assert.Single(pig.Skills);
        Assert.Equal(1, pig.NextThresholdIndex);

        // Выше порога 2.0, ниже порога 4.0: 2.0 + 0.5 * 3 = 3.5 — второй выдачи нет.
        state.ApplyOffscreenGrowthFromPlayerGain(3f);
        Assert.Equal(3.5f, pig.WeightKg, 5);
        Assert.Single(pig.Skills);

        // Ровно на пороге 4.0: 3.5 + 0.5 * 1 = 4.0 — ровно одна выдача за второй уровень.
        state.ApplyOffscreenGrowthFromPlayerGain(1f);
        Assert.Equal(4f, pig.WeightKg, 5);
        Assert.Equal(2, pig.Skills.Count);
        Assert.Equal(2, pig.NextThresholdIndex);
    }

    [Fact]
    public void MultipleThresholdsInOneTick_GrantsLevelsInAscendingOrderSameAsStepwise()
    {
        // Один вызов накопителя, пересекающий оба порога сразу, обязан дать тот же результат,
        // что пошаговое прохождение порогов по возрастанию (R4), включая порядок навыков.
        // Помёт из одного сиблинга: общий RNG-поток не зависит от порядка обхода.
        var stepwise = CreateLitter(runSeed: 7UL, siblingCount: 1, offscreenGrowthFactor: 0.5f);
        var oneTick = CreateLitter(runSeed: 7UL, siblingCount: 1, offscreenGrowthFactor: 0.5f);
        var slow = stepwise.GetSibling(1)!;
        var fast = oneTick.GetSibling(1)!;

        // Пошагово: 1.5 -> 2.0 (порог 1) -> 4.0 (порог 2).
        stepwise.ApplyOffscreenGrowthFromPlayerGain(1f);
        stepwise.ApplyOffscreenGrowthFromPlayerGain(4f);

        // За один тик: 1.5 + 0.5 * 5 = 4.0 — оба порога сразу.
        oneTick.ApplyOffscreenGrowthFromPlayerGain(5f);

        Assert.Equal(4f, fast.WeightKg, 5);
        Assert.Equal(slow.WeightKg, fast.WeightKg, 5);
        // Порядок навыков в списке совпадает с порядком порогов по возрастанию.
        Assert.Equal(slow.Skills, fast.Skills);
        Assert.Equal(2, fast.Skills.Count);
        Assert.Equal(2, fast.NextThresholdIndex);
    }

    [Fact]
    public void RepeatedFeedingAfterThreshold_DoesNotRegrantOrDuplicateSkills()
    {
        var state = CreateLitter(runSeed: 3UL, offscreenGrowthFactor: 0.5f);
        var pig = state.GetSibling(1)!;

        state.ApplyOffscreenGrowthFromPlayerGain(1f); // вес 2.0 — порог 1
        var firstSkill = Assert.Single(pig.Skills);

        // Повторная кормёжка выше порога, но ниже следующего: перевыбора нет.
        state.ApplyOffscreenGrowthFromPlayerGain(1f); // 2.5
        state.ApplyOffscreenGrowthFromPlayerGain(1f); // 3.0
        Assert.Single(pig.Skills);
        Assert.Contains(firstSkill, pig.Skills);

        state.ApplyOffscreenGrowthFromPlayerGain(2f); // 4.0 — порог 2
        Assert.Equal(2, pig.Skills.Count);
        Assert.Contains(firstSkill, pig.Skills);
        // Навыки не дублируются и не перевыбираются.
        Assert.Equal(pig.Skills.Distinct().ToList(), pig.Skills.ToList());

        state.ApplyOffscreenGrowthFromPlayerGain(4f); // 6.0 — выше всех порогов
        Assert.Equal(2, pig.Skills.Count);
        Assert.Equal(2, pig.NextThresholdIndex);
    }

    [Fact]
    public void WeightDownAndUpAcrossSameThreshold_DoesNotRegrant()
    {
        var state = CreateLitter(runSeed: 7UL, offscreenGrowthFactor: 0.5f);
        var pig = state.GetSibling(1)!;
        state.ApplyOffscreenGrowthFromPlayerGain(1f);
        Assert.Equal(2f, pig.WeightKg);
        var skill = Assert.Single(pig.Skills);
        Assert.Equal(1, pig.NextThresholdIndex);

        ControlSiblings(state, 1);
        Assert.True(state.TrySpendControlledPigWeight(1, 0.5f));
        Assert.Equal(1.5f, pig.WeightKg);
        Assert.Equal(skill, Assert.Single(pig.Skills));
        Assert.Equal(1, pig.NextThresholdIndex);

        Assert.True(state.DisconnectPlayer(100));
        state.ApplyOffscreenGrowthFromPlayerGain(1f);
        Assert.Equal(2f, pig.WeightKg);
        Assert.Equal(skill, Assert.Single(pig.Skills));
        Assert.Equal(1, pig.NextThresholdIndex);
    }

    [Fact]
    public void ControlledWeight_InvalidChangesLeaveWeightUnchanged()
    {
        var state = CreateLitter(runSeed: 7UL);
        ControlSiblings(state, 1);
        foreach (float invalid in new[] { -1f, float.NaN, float.PositiveInfinity, float.NegativeInfinity })
        {
            Assert.Throws<ArgumentOutOfRangeException>(() => state.TryAddControlledPigWeight(1, invalid));
            Assert.Throws<ArgumentOutOfRangeException>(() => state.TrySpendControlledPigWeight(1, invalid));
        }

        Assert.False(state.TrySpendControlledPigWeight(1, 2f));
        Assert.False(state.TrySpendControlledPigWeight(2, 0.5f));
        Assert.All(state.Siblings, pig => Assert.Equal(1.5f, pig.WeightKg));
    }

    [Fact]
    public void NpcGrant_PicksExactlyOneSkillFromPair_ReplayWithSameInputsGivesSameIds()
    {
        // Пул из ровно двух навыков — пара уровня; NPC берёт по сиду ровно один ID (R5, R23).
        var pool = new[] { "quick_snout", "quiet_snout" };
        var first = CreateLitter(runSeed: 42UL, thresholdsKg: new[] { 2f }, breedSkillPool: pool, offscreenGrowthFactor: 0.5f);
        var replay = CreateLitter(runSeed: 42UL, thresholdsKg: new[] { 2f }, breedSkillPool: pool, offscreenGrowthFactor: 0.5f);
        var otherSeed = CreateLitter(runSeed: 43UL, thresholdsKg: new[] { 2f }, breedSkillPool: pool, offscreenGrowthFactor: 0.5f);

        first.ApplyOffscreenGrowthFromPlayerGain(1f);   // 1.5 + 0.5 = 2.0
        replay.ApplyOffscreenGrowthFromPlayerGain(1f);
        otherSeed.ApplyOffscreenGrowthFromPlayerGain(1f);

        for (int id = 1; id <= 3; id++)
        {
            var a = first.GetSibling(id)!;
            var b = replay.GetSibling(id)!;
            var c = otherSeed.GetSibling(id)!;

            var granted = Assert.Single(a.Skills);
            Assert.Contains(granted, pool);
            Assert.Single(b.Skills);
            Assert.Single(c.Skills);

            // Повтор с теми же входами (сид, расписание кормёжки) даёт те же ID.
            Assert.Equal(granted, Assert.Single(b.Skills));
            Assert.Equal(a.Skills, b.Skills);
            // Другой сид легитимно может взять второй вариант пары, но тоже ровно один ID.
            Assert.Contains(Assert.Single(c.Skills), pool);
        }
    }

    [Fact]
    public void SkillLevelChoice_ExactlyOneIdFromPairPerLevel_ReplaySameInputsSameIds()
    {
        // Пары уровней R5: work = quick_snout | quiet_snout, sprint = steady_runner | rested_runner.
        IReadOnlyDictionary<int, IReadOnlyList<string>> Catalog() => new Dictionary<int, IReadOnlyList<string>>
        {
            [1] = new[] { "quick_snout", "quiet_snout" },
            [2] = new[] { "steady_runner", "rested_runner" },
        };

        (string pigId, int level, string skillId)[] commands =
        {
            ("pig-1", 1, "quiet_snout"),
            ("pig-1", 1, "quick_snout"),   // второй вариант уровня — отказ
            ("pig-1", 1, "quiet_snout"),   // повтор того же входа — отказ
            ("pig-1", 2, "rested_runner"),
            ("pig-2", 1, "quick_snout"),
        };

        var host = new SkillLevelChoice(Catalog());
        var replay = new SkillLevelChoice(Catalog());
        var committed = new List<(string pigId, int level, string? skillId)>();

        foreach (var (pigId, level, skillId) in commands)
        {
            bool grantedHost = host.TryChoose(pigId, level, skillId);
            Assert.Equal(grantedHost, replay.TryChoose(pigId, level, skillId));

            host.TryGetChoice(pigId, level, out var hostChoice);
            replay.TryGetChoice(pigId, level, out var replayChoice);
            Assert.Equal(hostChoice, replayChoice);
            if (grantedHost)
            {
                committed.Add((pigId, level, hostChoice));
            }
        }

        // Ровно один ID из пары на уровень, ни один ID не продублирован.
        Assert.Equal(
            new[] { ("pig-1", 1, (string?)"quiet_snout"), ("pig-1", 2, "rested_runner"), ("pig-2", 1, "quick_snout") },
            committed);
        Assert.True(host.TryGetChoice("pig-1", 1, out var level1));
        Assert.Equal("quiet_snout", level1);
        Assert.False(host.TryChoose("pig-1", 1, "quick_snout"));
        Assert.True(host.TryGetChoice("pig-1", 1, out var unchanged));
        Assert.Equal("quiet_snout", unchanged);
    }

    [Fact]
    public void NpcGrowth_SameFarmSchedule_IsIndependentOfPlayerCountAndSplit()
    {
        // R7: NPC получает прирост одного активного поросёнка × sibling.offscreen_growth_factor
        // при том же расписании фермы; число игроков и число кормлений не складываются.
        // Сиблинги 5–8 вне управления во всех составах; порог 100 заведомо недостижим,
        // чтобы навыковые броски общего RNG не влияли на сравнение составов.
        float[] schedule = { 2f, 3f, 1f }; // суммарно 6 кг кормёжки за расписание
        var thresholds = new[] { 100f };

        var solo = CreateLitter(runSeed: 11UL, siblingCount: 8, thresholdsKg: thresholds);
        var duo = CreateLitter(runSeed: 11UL, siblingCount: 8, thresholdsKg: thresholds);
        var quad = CreateLitter(runSeed: 11UL, siblingCount: 8, thresholdsKg: thresholds);
        ControlSiblings(solo, 1);
        ControlSiblings(duo, 2);
        ControlSiblings(quad, 4);

        foreach (float feeding in schedule)
        {
            solo.ApplyOffscreenGrowthFromPlayerGain(feeding);
            duo.ApplyOffscreenGrowthFromPlayerGain(feeding);
            quad.ApplyOffscreenGrowthFromPlayerGain(feeding);
        }

        // То же расписание (те же 6 кг), раздробленное на отдельные кормления, — тот же прирост NPC.
        float[] splitSchedule = { 1f, 0.5f, 1f, 1.5f, 1f, 1f };
        var split = CreateLitter(runSeed: 11UL, siblingCount: 8, thresholdsKg: thresholds);
        foreach (float feeding in splitSchedule)
        {
            split.ApplyOffscreenGrowthFromPlayerGain(feeding);
        }

        for (int id = 5; id <= 8; id++)
        {
            var inSolo = solo.GetSibling(id)!;
            var inDuo = duo.GetSibling(id)!;
            var inQuad = quad.GetSibling(id)!;
            var inSplit = split.GetSibling(id)!;

            Assert.Equal(inSolo.WeightKg, inDuo.WeightKg, 5);
            Assert.Equal(inSolo.WeightKg, inQuad.WeightKg, 5);
            Assert.Equal(inSolo.WeightKg, inSplit.WeightKg, 5);
            // Прирост NPC при составе 1/2/4 игрока равен factor * 6 = 4.2 кг при коэффициенте 0.7.
            Assert.Equal(5.7f, inSolo.WeightKg, 3); // 1.5 + 0.7 * 6
        }

        // Управляемые свиньи в каждом составе не получили прирост накопителя.
        Assert.Equal(1.5f, solo.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(1.5f, duo.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(1.5f, duo.GetSibling(2)!.WeightKg, 5);
        for (int id = 1; id <= 4; id++)
        {
            Assert.Equal(1.5f, quad.GetSibling(id)!.WeightKg, 5);
        }
    }

    [Fact]
    public void OffscreenGrowthFactor_IsParameter_NpcGainEqualsFactorTimesPlayerGain()
    {
        foreach (float factor in new[] { LitterRelayState.DefaultOffscreenGrowthFactor, 0.5f, 1f })
        {
            var state = CreateLitter(runSeed: 21UL, thresholdsKg: new[] { 100f }, offscreenGrowthFactor: factor);
            var pig = state.GetSibling(1)!;

            state.ApplyOffscreenGrowthFromPlayerGain(10f);

            Assert.Equal(1.5f + factor * 10f, pig.WeightKg, 3);
            Assert.Empty(pig.Skills); // порог 100 не достигнут — выдач нет
        }
    }

    [Fact]
    public void ControlledAndDeadPigs_GetNoOffscreenAccumulatorGrowth()
    {
        var state = CreateLitter(runSeed: 5UL);
        ControlSiblings(state, 1); // peer 100 управляет pig 1

        Assert.Equal(DeathOutcome.NpcDied, state.ReportPigDeath(3, 0).Outcome);

        state.ApplyOffscreenGrowthFromPlayerGain(10f); // NPC-накопитель: 0.7 * 10 = 7 кг

        var controlled = state.GetSibling(1)!;
        var npc = state.GetSibling(2)!;
        var dead = state.GetSibling(3)!;

        // Управляемая свинья не получает прирост накопителя.
        Assert.Equal(1.5f, controlled.WeightKg, 5);
        Assert.Empty(controlled.Skills);

        // Погибшая свинья не получает прирост накопителя.
        Assert.False(dead.IsAlive);
        Assert.Equal(0f, dead.WeightKg, 5);
        Assert.Empty(dead.Skills);

        // Живой сиблинг вне управления получил 0.7 * 10 кг и пороги [2, 4].
        Assert.Equal(8.5f, npc.WeightKg, 3);
        Assert.Equal(2, npc.Skills.Count);

        // Прирост управляемой свиньи — только явная кормёжка, без автовыдачи навыков (R5).
        Assert.True(state.TryAddControlledPigWeight(1, 2f));
        Assert.Equal(3.5f, controlled.WeightKg, 5);
        Assert.Empty(controlled.Skills);
        Assert.False(state.TryAddControlledPigWeight(2, 1f)); // NPC — отказ
        Assert.False(state.TryAddControlledPigWeight(3, 1f)); // погибшая — отказ
    }

    [Fact]
    public void Thresholds_AreParameterized_CustomAndUnsortedLists()
    {
        // Нестандартные пороги (не Q7 [2, 4]) — рост обязан подчиняться им.
        var state = CreateLitter(
            runSeed: 9UL,
            thresholdsKg: new[] { 8.25f, 3.5f }, // неотсортированный список
            offscreenGrowthFactor: 0.5f);

        // Конструктор сортирует пороги по возрастанию.
        Assert.Equal(new[] { 3.5f, 8.25f }, state.WeightThresholdsKg);

        var pig = state.GetSibling(1)!;
        state.ApplyOffscreenGrowthFromPlayerGain(1f); // 2.0 — ниже порога 3.5
        Assert.Empty(pig.Skills);

        state.ApplyOffscreenGrowthFromPlayerGain(3f); // 3.5 — ровно на пороге
        Assert.Single(pig.Skills);

        state.ApplyOffscreenGrowthFromPlayerGain(9.5f); // 8.25 — ровно на втором пороге
        Assert.Equal(2, pig.Skills.Count);
        Assert.Equal(2, pig.NextThresholdIndex);
    }

    [Fact]
    public void InitialWeightAlreadyAboveThresholds_DoesNotGrantRetroactively()
    {
        // Сиблинг, рождённый выше всех порогов, не получает навыки задним числом.
        var state = CreateLitter(runSeed: 13UL, birthWeightKg: 5f);
        Assert.All(state.Siblings, s => Assert.Equal(2, s.NextThresholdIndex));

        state.ApplyOffscreenGrowthFromPlayerGain(10f); // 5 + 7 = 12 кг

        Assert.All(state.Siblings, s =>
        {
            Assert.Equal(12f, s.WeightKg, 3);
            Assert.Empty(s.Skills);
            Assert.Equal(2, s.NextThresholdIndex);
        });
    }
}
