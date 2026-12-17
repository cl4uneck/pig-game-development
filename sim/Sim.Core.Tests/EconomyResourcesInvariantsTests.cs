using System;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M4 economy invariants E01-E03 (R1-R4): BodyResources and PigFatigueModel.
/// Source: design/m4-economy-progression-invariants.md section 7.
/// </summary>
public class EconomyResourcesInvariantsTests
{
    private const double Cw = BodyResources.DefaultAbilityWeightCostKg; // 0.5

    // ---------- helpers ----------

    private static BodyResources Make(double weight = 10.0, double staminaMax = BodyResources.DefaultStaminaMax,
        double regen = 10.0) => new BodyResources(weight, regen, staminaMax: staminaMax);

    private static void AssertThrowsAndKeepsState(BodyResources b, Action act)
    {
        ulong before = b.ComputeStateHash();
        Assert.ThrowsAny<ArgumentOutOfRangeException>(act);
        Assert.Equal(before, b.ComputeStateHash());
    }

    // ---------- E01: weight vs Cw ----------

    [Theory]
    [InlineData(0.4999, BodyActionResult.NotEnoughWeight)]
    [InlineData(0.5, BodyActionResult.Started)]
    [InlineData(0.5001, BodyActionResult.Started)]
    [InlineData(10.0, BodyActionResult.Started)]
    public void E01_WeightBelowEqualAboveCost(double weight, BodyActionResult expected)
    {
        var b = Make(weight);
        ulong before = b.ComputeStateHash();
        double staminaBefore = b.Stamina;

        Assert.Equal(expected, b.TryUseAbility(1.0, 0));

        if (expected == BodyActionResult.Started)
        {
            Assert.Equal(weight - Cw, b.Weight, 12);
            Assert.Equal(staminaBefore - BodyResources.DefaultAbilityStaminaCost, b.Stamina, 12);
            Assert.Equal(900, b.CooldownTicksRemaining);
        }
        else
        {
            Assert.Equal(before, b.ComputeStateHash());
            Assert.Equal(weight, b.Weight);
            Assert.Equal(staminaBefore, b.Stamina);
            Assert.Equal(0, b.CooldownTicksRemaining);
            Assert.False(b.IsActing);
        }
    }

    // ---------- E01: stamina vs Cs ----------

    [Theory]
    [InlineData(9.999, BodyActionResult.NotEnoughStamina)]
    [InlineData(10.0, BodyActionResult.Started)]
    [InlineData(10.001, BodyActionResult.Started)]
    public void E01_StaminaBelowEqualAboveCost(double staminaMax, BodyActionResult expected)
    {
        // Cs = 20 * 0.5 = 10 (exact in binary). Stamina starts at staminaMax.
        var b = Make(10.0, staminaMax);
        ulong before = b.ComputeStateHash();

        Assert.Equal(expected, b.TryUseAbility(0.5, 3));

        if (expected == BodyActionResult.Started)
        {
            Assert.Equal(staminaMax - 10.0, b.Stamina, 12);
            Assert.Equal(10.0 - Cw, b.Weight, 12);
            Assert.Equal(3, b.ActionTicksRemaining);
        }
        else
        {
            Assert.Equal(before, b.ComputeStateHash());
            Assert.Equal(10.0, b.Weight);
            Assert.Equal(staminaMax, b.Stamina);
            Assert.False(b.IsActing);
        }
    }

    [Fact]
    public void E01_PaidAbility_IsNeverFree()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
        Assert.True(b.Weight < 10.0);
        Assert.True(b.Stamina < b.StaminaMax);
    }

    [Fact]
    public void E01_NotEnoughStamina_DoesNotSpendWeight()
    {
        // enough weight, not enough stamina: weight must stay untouched (no clamp-after-effect)
        var b = Make(10.0, 5.0);
        Assert.Equal(BodyActionResult.NotEnoughStamina, b.TryUseAbility(1.0, 0));
        Assert.Equal(10.0, b.Weight);
        Assert.Equal(5.0, b.Stamina);
    }

    [Fact]
    public void E01_NotEnoughWeight_DoesNotSpendStamina()
    {
        var b = Make(0.1);
        Assert.Equal(BodyActionResult.NotEnoughWeight, b.TryUseAbility(1.0, 0));
        Assert.Equal(0.1, b.Weight);
        Assert.Equal(b.StaminaMax, b.Stamina);
    }

    [Fact]
    public void E01_RepeatedCommand_SpendsExactlyOnce()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
        ulong afterFirst = b.ComputeStateHash();
        double w = b.Weight, s = b.Stamina;

        for (int i = 0; i < 5; i++)
            Assert.Equal(BodyActionResult.OnCooldown, b.TryUseAbility(1.0, 0));

        Assert.Equal(afterFirst, b.ComputeStateHash());
        Assert.Equal(10.0 - Cw, w, 12);
        Assert.Equal(w, b.Weight);
        Assert.Equal(s, b.Stamina);
    }

    [Fact]
    public void E01_RepeatedCommandWhileActing_IsBusyWithoutSpend()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryBeginAction(10.0, 1.0, 5));
        ulong after = b.ComputeStateHash();
        Assert.Equal(BodyActionResult.Busy, b.TryBeginAction(10.0, 1.0, 5));
        Assert.Equal(BodyActionResult.Busy, b.TryUseAbility(1.0, 0));
        Assert.Equal(after, b.ComputeStateHash());
        Assert.Equal(90.0, b.Stamina, 12);
    }

    [Fact]
    public void E01_OrdinaryAction_SpendsStaminaOnly_AtBoundary()
    {
        var b = Make(10.0, 10.0);
        Assert.Equal(BodyActionResult.NotEnoughStamina, b.TryBeginAction(10.001, 1.0, 1));
        Assert.Equal(10.0, b.Stamina);
        Assert.Equal(BodyActionResult.Started, b.TryBeginAction(10.0, 1.0, 1));
        Assert.Equal(0.0, b.Stamina);
        Assert.Equal(10.0, b.Weight);
    }

    [Fact]
    public void E01_NegativeNanInfinityMultiplier_RejectedWithoutStateChange()
    {
        var b = Make(10.0);
        AssertThrowsAndKeepsState(b, () => b.TryUseAbility(-1.0, 0));
        AssertThrowsAndKeepsState(b, () => b.TryUseAbility(double.NaN, 0));
        AssertThrowsAndKeepsState(b, () => b.TryUseAbility(double.PositiveInfinity, 0));
        AssertThrowsAndKeepsState(b, () => b.TryUseAbility(double.NegativeInfinity, 0));
        AssertThrowsAndKeepsState(b, () => b.TryUseAbility(1.0, -1));
        AssertThrowsAndKeepsState(b, () => b.TryBeginAction(-1.0, 1.0, 0));
        AssertThrowsAndKeepsState(b, () => b.TryBeginAction(double.NaN, 1.0, 0));
        AssertThrowsAndKeepsState(b, () => b.TryBeginAction(1.0, double.NaN, 0));
        AssertThrowsAndKeepsState(b, () => b.TryBeginAction(1.0, -0.5, 0));
        AssertThrowsAndKeepsState(b, () => b.TryBeginAction(1.0, 1.0, -1));
        AssertThrowsAndKeepsState(b, () => b.Tick(-1.0));
        AssertThrowsAndKeepsState(b, () => b.Tick(double.NaN));
        Assert.Equal(10.0, b.Weight);
        Assert.Equal(b.StaminaMax, b.Stamina);
    }

    [Theory]
    [InlineData(-1.0, 1.0)]
    [InlineData(double.NaN, 1.0)]
    [InlineData(double.PositiveInfinity, 1.0)]
    [InlineData(10.0, -1.0)]
    [InlineData(10.0, double.NaN)]
    public void E01_Constructor_RejectsInvalidResources(double weight, double regen)
    {
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() => new BodyResources(weight, regen));
    }

    [Fact]
    public void E01_StatesStayFiniteAndInBounds_OverLongTrace()
    {
        var b = Make(3.0);
        for (int i = 0; i < 20000; i++)
        {
            if (i % 7 == 0) b.TryUseAbility(1.25, 4);
            if (i % 11 == 0) b.TryBeginAction(3.0, 1.1, 2);
            if (i % 997 == 0) b.Feed();
            b.Tick(0.65);
            Assert.True(double.IsFinite(b.Weight) && b.Weight >= 0.0);
            Assert.True(double.IsFinite(b.Stamina) && b.Stamina >= 0.0 && b.Stamina <= b.StaminaMax);
            Assert.True(b.CooldownTicksRemaining >= 0 && b.ActionTicksRemaining >= 0);
        }
    }

    [Fact]
    public void E01_PaidAbilityZeroCostRejected()
    {
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() =>
            new BodyResources(10.0, 10.0, abilityWeightCostKg: 0.0, strictPaidAbility: true));
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() =>
            new BodyResources(10.0, 10.0, abilityStaminaCost: 0.0, strictPaidAbility: true));
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() =>
            BodyResources.CreateWithPaidAbility(10.0, 10.0, abilityWeightCostKg: 0.0));
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() =>
            BodyResources.CreateWithPaidAbility(10.0, 10.0, abilityStaminaCost: 0.0));

        var strict = BodyResources.CreateWithPaidAbility(10.0, 10.0);
        AssertThrowsAndKeepsState(strict, () => strict.TryUseAbility(0.0, 0));

        // Backwards compatibility: existing constructor calls without strictPaidAbility still allow 0 cost.
        var legacy = new BodyResources(10.0, 10.0, abilityWeightCostKg: 0.0, abilityStaminaCost: 0.0);
        Assert.Equal(BodyActionResult.Started, legacy.TryUseAbility(1.0, 0));
    }

    // ---------- E02: sources, regen, cooldown, no second portion ----------

    [Fact]
    public void E02_NoSources_NoRegenAtMax_NoWeightChange()
    {
        var b = Make(10.0);
        ulong before = b.ComputeStateHash();
        for (int i = 0; i < 300; i++) b.Tick(1.0);
        Assert.Equal(before, b.ComputeStateHash());
    }

    [Fact]
    public void E02_WeightBalance_FeedAndAbility()
    {
        var b = Make(10.0);
        double start = b.Weight;
        b.Feed();
        b.TryUseAbility(1.0, 0);
        double sources = BodyResources.DefaultFeedWeightGainKg;
        double sinks = Cw;
        Assert.Equal(start + sources - sinks, b.Weight, 12);
    }

    [Fact]
    public void E02_Feed_DoesNotTouchStaminaCooldownOrAction()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        double s = b.Stamina;
        int cd = b.CooldownTicksRemaining;
        b.Feed();
        Assert.Equal(s, b.Stamina);
        Assert.Equal(cd, b.CooldownTicksRemaining);
        Assert.Equal(10.0 - Cw + 1.0, b.Weight, 12);
    }

    [Fact]
    public void E02_StaminaBalance_RegenOnlyOutsideActionAndSaturatesAtMax()
    {
        var b = Make(10.0, regen: 30.0); // 1.0 stamina per tick at multiplier 1
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 3)); // 80 left, action 3 ticks
        b.Tick(1.0); b.Tick(1.0); b.Tick(1.0);
        Assert.Equal(80.0, b.Stamina, 12); // no regen while acting
        b.Tick(1.0);
        Assert.Equal(81.0, b.Stamina, 9);
        for (int i = 0; i < 1000; i++) b.Tick(1.0);
        Assert.Equal(b.StaminaMax, b.Stamina);
    }

    [Fact]
    public void E02_Cooldown_ExpiresOnceAndNeverNegative_NoSecondCharge()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        for (int i = 0; i < 2000; i++) b.Tick(1.0);
        Assert.Equal(0, b.CooldownTicksRemaining);
        // exactly one charge available after cooldown: first succeeds, immediate repeat is on cooldown
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
        Assert.Equal(BodyActionResult.OnCooldown, b.TryUseAbility(1.0, 0));
        Assert.Equal(10.0 - 2 * Cw, b.Weight, 12);
    }

    [Fact]
    public void E02_RegenMultiplierZero_GivesNoStamina()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        double s = b.Stamina;
        for (int i = 0; i < 100; i++) b.Tick(0.0);
        Assert.Equal(s, b.Stamina);
    }

    [Fact]
    public void E02_Determinism_SameTraceSameHash()
    {
        ulong Run()
        {
            var b = Make(6.0);
            for (int i = 0; i < 3000; i++)
            {
                if (i % 40 == 0) b.TryUseAbility(1.1, 5);
                if (i % 250 == 0) b.Feed();
                b.Tick(0.85);
            }
            return b.ComputeStateHash();
        }
        Assert.Equal(Run(), Run());
    }

    [Fact]
    public void E02_DuplicateFeedEvent_GivesNoSecondPortion()
    {
        var b = Make(10.0);
        Assert.True(b.TryFeed("feed-day-1", calendarDay: 1));
        Assert.Equal(11.0, b.Weight, 12);
        ulong afterFirst = b.ComputeStateHash();

        // Duplicate eventId on same or different day gives no second portion.
        Assert.False(b.TryFeed("feed-day-1", calendarDay: 1));
        Assert.False(b.TryFeed("feed-day-1", calendarDay: 2));
        Assert.Equal(11.0, b.Weight, 12);
        Assert.Equal(afterFirst, b.ComputeStateHash());

        // Second distinct eventId on the same calendarDay is also rejected (R3).
        Assert.False(b.TryFeed("feed-day-1-extra", calendarDay: 1));
        Assert.Equal(11.0, b.Weight, 12);
        Assert.Equal(afterFirst, b.ComputeStateHash());

        // Next calendarDay with a fresh eventId succeeds.
        Assert.True(b.TryFeed("feed-day-2", calendarDay: 2));
        Assert.Equal(12.0, b.Weight, 12);

        // Invalid arguments rejected without state change.
        ulong beforeInvalid = b.ComputeStateHash();
        Assert.ThrowsAny<ArgumentException>(() => b.TryFeed("", 3));
        Assert.ThrowsAny<ArgumentException>(() => b.TryFeed("   ", 3));
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() => b.TryFeed("feed-day-neg", -1));
        Assert.Equal(beforeInvalid, b.ComputeStateHash());
    }

    [Fact]
    public void E02_DuplicateRecoveryEvent_GivesNoSecondRecovery()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryBeginAction(40.0, 1.0, 0));
        Assert.Equal(60.0, b.Stamina, 12);

        Assert.True(b.TryRecoverStamina("recover-1", 15.0));
        Assert.Equal(75.0, b.Stamina, 12);
        ulong afterFirst = b.ComputeStateHash();

        // Duplicate eventId returns false and leaves Weight/Stamina/Hash unchanged.
        Assert.False(b.TryRecoverStamina("recover-1", 15.0));
        Assert.Equal(75.0, b.Stamina, 12);
        Assert.Equal(10.0, b.Weight, 12);
        Assert.Equal(afterFirst, b.ComputeStateHash());

        // Saturation at StaminaMax, then duplicate eventId.
        Assert.True(b.TryRecoverStamina("recover-2", 50.0));
        Assert.Equal(b.StaminaMax, b.Stamina, 12);
        ulong afterSecond = b.ComputeStateHash();
        Assert.False(b.TryRecoverStamina("recover-2", 50.0));
        Assert.Equal(afterSecond, b.ComputeStateHash());

        // Invalid arguments rejected without state change.
        AssertThrowsAndKeepsState(b, () => b.TryRecoverStamina("recover-neg", -1.0));
        AssertThrowsAndKeepsState(b, () => b.TryRecoverStamina("recover-nan", double.NaN));
        AssertThrowsAndKeepsState(b, () => b.TryRecoverStamina("recover-inf", double.PositiveInfinity));
        Assert.ThrowsAny<ArgumentException>(() => b.TryRecoverStamina("", 5.0));
        Assert.Equal(afterSecond, b.ComputeStateHash());
    }

    // ---------- E03: PigFatigueModel boundaries ----------

    [Theory]
    [InlineData(7.999, PigWeightClass.Light)]
    [InlineData(8.0, PigWeightClass.Normal)]
    [InlineData(10.0, PigWeightClass.Normal)]
    [InlineData(12.0, PigWeightClass.Normal)]
    [InlineData(12.001, PigWeightClass.Heavy)]
    public void E03_WeightBoundaries_0_8_and_1_2_OfReference(double weight, PigWeightClass expected)
    {
        Assert.Equal(expected, PigFatigueModel.ClassifyWeight(weight, 10.0));
    }

    [Theory]
    [InlineData(0.0, PigSatietyClass.Hungry)]
    [InlineData(29.999, PigSatietyClass.Hungry)]
    [InlineData(30.0, PigSatietyClass.Normal)]
    [InlineData(79.999, PigSatietyClass.Normal)]
    [InlineData(80.0, PigSatietyClass.Overeaten)]
    [InlineData(100.0, PigSatietyClass.Overeaten)]
    public void E03_SatietyBoundaries_30_and_80(double satiety, PigSatietyClass expected)
    {
        Assert.Equal(expected, PigFatigueModel.ClassifySatiety(satiety));
    }

    [Theory]
    [InlineData(0.0, 1.0, 1.0)]
    [InlineData(39.999, 1.0, 1.0)]
    [InlineData(40.0, 0.85, 1.1)]
    [InlineData(69.999, 0.85, 1.1)]
    [InlineData(70.0, 0.65, 1.25)]
    [InlineData(100.0, 0.65, 1.25)]
    public void E03_FatigueTierBoundaries_40_70_100(double fatigue, double regen, double cost)
    {
        var m = PigFatigueModel.GetFatigueTierMultipliers(fatigue);
        Assert.Equal(regen, m.Regen);
        Assert.Equal(cost, m.Cost);
    }

    [Theory]
    [InlineData(PigWeightClass.Light, 1.1, 0.9)]
    [InlineData(PigWeightClass.Normal, 1.0, 1.0)]
    [InlineData(PigWeightClass.Heavy, 0.85, 1.2)]
    public void E03_WeightStaminaMultipliers(PigWeightClass c, double regen, double cost)
    {
        var m = PigFatigueModel.GetWeightStaminaMultipliers(c);
        Assert.Equal(regen, m.Regen);
        Assert.Equal(cost, m.Cost);
    }

    [Theory]
    [InlineData(PigSatietyClass.Hungry, 0.7, 1.1)]
    [InlineData(PigSatietyClass.Normal, 1.0, 1.0)]
    [InlineData(PigSatietyClass.Overeaten, 0.85, 1.1)]
    public void E03_SatietyStaminaMultipliers(PigSatietyClass c, double regen, double cost)
    {
        var m = PigFatigueModel.GetSatietyStaminaMultipliers(c);
        Assert.Equal(regen, m.Regen);
        Assert.Equal(cost, m.Cost);
    }

    [Fact]
    public void E03_Combined_UsesHighestTierOnly_AndIndependentFactors()
    {
        // F=100 -> only the severe tier (0.65/1.25), not severe * moderate
        var m = PigFatigueModel.GetStaminaMultipliers(100.0, PigWeightClass.Heavy, PigSatietyClass.Hungry);
        Assert.Equal(0.85 * 0.7 * 0.65, m.Regen, 12);
        Assert.Equal(1.2 * 1.1 * 1.25, m.Cost, 12);

        var n = PigFatigueModel.GetStaminaMultipliers(40.0, PigWeightClass.Normal, PigSatietyClass.Normal);
        Assert.Equal(0.85, n.Regen, 12);
        Assert.Equal(1.1, n.Cost, 12);

        var z = PigFatigueModel.GetStaminaMultipliers(0.0, PigWeightClass.Normal, PigSatietyClass.Normal);
        Assert.Equal(1.0, z.Regen);
        Assert.Equal(1.0, z.Cost);
    }

    [Fact]
    public void E03_MultipliersFeedBodyResources_CostScalesAbilityExactlyOnce()
    {
        var m = PigFatigueModel.GetStaminaMultipliers(70.0, PigWeightClass.Normal, PigSatietyClass.Normal); // cost 1.25
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(m.Cost, 0));
        Assert.Equal(100.0 - 20.0 * 1.25, b.Stamina, 12);
    }

    [Fact]
    public void E03_Food_DoesNotLowerFatigue()
    {
        foreach (PigSatietyClass s in new[] { PigSatietyClass.Hungry, PigSatietyClass.Normal, PigSatietyClass.Overeaten })
        foreach (PigWeightClass w in new[] { PigWeightClass.Light, PigWeightClass.Normal, PigWeightClass.Heavy })
        foreach (FatigueDayPhase p in Enum.GetValues(typeof(FatigueDayPhase)))
        {
            foreach (double f in new[] { 0.0, 40.0, 70.0, 100.0 })
                Assert.True(PigFatigueModel.AdvanceFatigue(f, p, 10.0, w, s) >= f);
            Assert.True(PigFatigueModel.ComputeDayFatigue(300.0, w, s) >= 0.0);
        }
        // feeding a pig (BodyResources.Feed) does not expose or alter F: weight only
        var b = Make(10.0);
        b.Feed();
        Assert.Equal(11.0, b.Weight);
    }

    [Fact]
    public void E03_AdvanceFatigue_NeverDecreasesAndClampsAt100()
    {
        Assert.Equal(100.0, PigFatigueModel.AdvanceFatigue(99.99, FatigueDayPhase.AfterCleaning, 3600.0,
            PigWeightClass.Heavy, PigSatietyClass.Hungry, true));
        Assert.Equal(40.0, PigFatigueModel.AdvanceFatigue(40.0, FatigueDayPhase.Freedom, 0.0,
            PigWeightClass.Normal, PigSatietyClass.Normal));
    }

    [Fact]
    public void E03_Sleep_RefusedBeforeUnlock_ChangesNothing()
    {
        double elapsed = PigFatigueModel.SleepUnlockSeconds - 0.001;
        Assert.False(PigFatigueModel.TrySleep(80.0, elapsed, out double after));
        Assert.Equal(80.0, after);
        Assert.False(PigFatigueModel.CanSleep(elapsed));
    }

    [Theory]
    [InlineData(100.0, 40.0)]
    [InlineData(70.0, 10.0)]
    [InlineData(40.0, 0.0)]
    [InlineData(30.0, 0.0)]
    public void E03_Sleep_AtUnlock_RecoversExactly60_ClampedAtZero(double f, double expected)
    {
        Assert.True(PigFatigueModel.TrySleep(f, PigFatigueModel.SleepUnlockSeconds, out double after));
        Assert.Equal(expected, after);
    }

    [Fact]
    public void E03_InvalidInputs_Rejected()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(double.NaN, 10.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(-1.0, 10.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(10.0, 0.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(10.0, double.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(-0.001));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(100.001));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(double.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(-1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(100.001));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(double.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.TrySleep(double.NaN, 1000.0, out _));
    }

    [Fact(Skip = "API gap: no model of 'sleep refusal must not force day transition'; day control lives outside PigFatigueModel (covered by SleepSession tests)")]
    public void E03_SleepRefusal_DoesNotForceDayChange() { }
}
