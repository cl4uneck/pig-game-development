using System;
using Xunit;

namespace Sim.Core.Tests;

public class PigExertionTests
{
    private const double RefWeight = 10.0;
    private const double NormalSatiety = 50.0;
    private const double Tol = 1e-9;

    private static PigExertion Make(
        double weight = RefWeight,
        double refWeight = RefWeight,
        double satiety = NormalSatiety,
        double staminaRegenPerSecond = 10.0,
        double staminaMax = BodyResources.DefaultStaminaMax,
        double fatigue = 0.0,
        long elapsedDayTicks = 0,
        DayPhaseClock? clock = null)
    {
        var resources = BodyResources.CreateWithPaidAbility(
            initialWeightKg: weight,
            staminaRegenPerSecond: staminaRegenPerSecond,
            staminaMax: staminaMax);
        return new PigExertion(resources, refWeight, satiety, clock, fatigue, elapsedDayTicks);
    }

    [Fact]
    public void FatigueTierBoundaries_ExactAt40And70_ChangeMultipliersActionCostAndRegen()
    {
        // Below 40: tier 1.0 regen / 1.0 cost.
        var justBelow40 = Make(fatigue: 39.9999);
        Assert.Equal(1.0, justBelow40.CurrentMultipliers.Regen, 9);
        Assert.Equal(1.0, justBelow40.CurrentMultipliers.Cost, 9);

        // At 40.0: moderate tier 0.85 regen / 1.1 cost.
        var at40 = Make(fatigue: 40.0);
        Assert.Equal(0.85, at40.CurrentMultipliers.Regen, 9);
        Assert.Equal(1.1, at40.CurrentMultipliers.Cost, 9);

        // Just below 70: still moderate tier 0.85 regen / 1.1 cost.
        var justBelow70 = Make(fatigue: 69.9999);
        Assert.Equal(0.85, justBelow70.CurrentMultipliers.Regen, 9);
        Assert.Equal(1.1, justBelow70.CurrentMultipliers.Cost, 9);

        // At 70.0: severe tier 0.65 regen / 1.25 cost.
        var at70 = Make(fatigue: 70.0);
        Assert.Equal(0.65, at70.CurrentMultipliers.Regen, 9);
        Assert.Equal(1.25, at70.CurrentMultipliers.Cost, 9);

        // Verify actual stamina spend and regen reflect the tier switch across both boundaries.
        // Spend 20 base stamina with ability:
        Assert.Equal(BodyActionResult.Started, justBelow40.TryUseAbility(0));
        Assert.Equal(80.0, justBelow40.Stamina, 9);

        var moderateSpend = Make(fatigue: 40.0);
        Assert.Equal(BodyActionResult.Started, moderateSpend.TryUseAbility(0));
        Assert.Equal(100.0 - 20.0 * 1.1, moderateSpend.Stamina, 9);

        var severeSpend = Make(fatigue: 70.0);
        Assert.Equal(BodyActionResult.Started, severeSpend.TryUseAbility(0));
        Assert.Equal(100.0 - 20.0 * 1.25, severeSpend.Stamina, 9);

        // Verify regen over 1 tick after spend (crossing 40 and 70 thresholds via Tick).
        var cross40 = Make(fatigue: 39.9999, elapsedDayTicks: 5400); // Freedom: 5/min => ~0.002777/tick
        Assert.Equal(BodyActionResult.Started, cross40.TryBeginAction(20.0, 0));
        double staminaAfterAction = cross40.Stamina; // 80.0
        cross40.Tick(NormalSatiety);
        Assert.True(cross40.Fatigue >= PigFatigueModel.ModerateFatigueThreshold);
        Assert.Equal(0.85, cross40.CurrentMultipliers.Regen, 9);
        Assert.Equal(staminaAfterAction + 10.0 * 0.85 * SimTick.SecondsPerTick, cross40.Stamina, 9);

        var cross70 = Make(fatigue: 69.9999, elapsedDayTicks: 5400);
        Assert.Equal(BodyActionResult.Started, cross70.TryBeginAction(20.0, 0)); // costs 22.0 => 78.0 left
        double staminaAt78 = cross70.Stamina;
        cross70.Tick(NormalSatiety);
        Assert.True(cross70.Fatigue >= PigFatigueModel.SevereFatigueThreshold);
        Assert.Equal(0.65, cross70.CurrentMultipliers.Regen, 9);
        Assert.Equal(staminaAt78 + 10.0 * 0.65 * SimTick.SecondsPerTick, cross70.Stamina, 9);
    }

    [Theory]
    [InlineData(7.999, PigWeightClass.Light, 1.1, 0.9)]
    [InlineData(8.0, PigWeightClass.Normal, 1.0, 1.0)]
    [InlineData(12.0, PigWeightClass.Normal, 1.0, 1.0)]
    [InlineData(12.001, PigWeightClass.Heavy, 0.85, 1.2)]
    public void WeightClassBoundaries_ComputeExpectedClassAndMultipliers(
        double weight,
        PigWeightClass expectedClass,
        double expectedRegen,
        double expectedCost)
    {
        var pig = Make(weight: weight, refWeight: RefWeight, satiety: NormalSatiety);
        Assert.Equal(expectedClass, pig.WeightClass);
        Assert.Equal(expectedRegen, pig.CurrentMultipliers.Regen, 9);
        Assert.Equal(expectedCost, pig.CurrentMultipliers.Cost, 9);
    }

    [Theory]
    [InlineData(0.0, PigSatietyClass.Hungry, 0.7, 1.1)]
    [InlineData(29.999, PigSatietyClass.Hungry, 0.7, 1.1)]
    [InlineData(30.0, PigSatietyClass.Normal, 1.0, 1.0)]
    [InlineData(79.999, PigSatietyClass.Normal, 1.0, 1.0)]
    [InlineData(80.0, PigSatietyClass.Overeaten, 0.85, 1.1)]
    [InlineData(100.0, PigSatietyClass.Overeaten, 0.85, 1.1)]
    public void SatietyClassBoundaries_AppliedOnTickAndActions(
        double satiety,
        PigSatietyClass expectedClass,
        double expectedRegen,
        double expectedCost)
    {
        var pig = Make(weight: RefWeight, refWeight: RefWeight, satiety: NormalSatiety);
        Assert.Equal(BodyActionResult.Started, pig.TryBeginAction(20.0, 0));
        double beforeTickStamina = pig.Stamina;

        pig.Tick(satiety);

        Assert.Equal(expectedClass, pig.SatietyClass);
        Assert.Equal(expectedRegen, pig.CurrentMultipliers.Regen, 9);
        Assert.Equal(expectedCost, pig.CurrentMultipliers.Cost, 9);
        Assert.Equal(beforeTickStamina + 10.0 * expectedRegen * SimTick.SecondsPerTick, pig.Stamina, 9);
    }

    [Fact]
    public void PhaseChangeWhileSprinting_MatchesFatigueSpanAcrossAllPhaseBoundaries()
    {
        // Start 30 ticks (1s) before Inspection (tick 2700), sprint across Feeding->Inspection,
        // then also across Cleaning->FreeTime (tick 15300).
        long startTick = 2670;
        var pig = Make(weight: 13.0, refWeight: RefWeight, satiety: 20.0, elapsedDayTicks: startTick);
        // Heavy (1.2 fatigue mult) + Hungry (1.2 fatigue mult) => 1.44 fatigue mult.
        for (int i = 0; i < 60; i++)
            pig.Tick(20.0, isSprinting: true);

        Assert.Equal(startTick + 60, pig.ElapsedDayTicks);
        Assert.Equal(DayPhase.Inspection, pig.DayPhaseState.Phase);

        double expectedFirst = FatigueSpan.Advance(
            pig.Clock,
            startTick,
            60,
            0.0,
            PigWeightClass.Heavy,
            PigSatietyClass.Hungry,
            isSprinting: true);
        Assert.Equal(expectedFirst, pig.Fatigue, 9);

        // Cross Cleaning (4/min) -> FreeTime (AfterCleaning 5/min) boundary at 15300 while sprinting.
        long cleaningStart = 15270;
        var latePig = Make(weight: 10.0, refWeight: RefWeight, satiety: 50.0, fatigue: 10.0, elapsedDayTicks: cleaningStart);
        for (int i = 0; i < 60; i++)
            latePig.Tick(50.0, isSprinting: true);

        Assert.Equal(DayPhase.FreeTime, latePig.DayPhaseState.Phase);
        double expectedSecond = FatigueSpan.Advance(
            latePig.Clock,
            cleaningStart,
            60,
            10.0,
            PigWeightClass.Normal,
            PigSatietyClass.Normal,
            isSprinting: true);
        // 1s of (4+0.5)/60 + 1s of (5+0.5)/60 = 10/60 = 1/6.
        Assert.Equal(10.0 + (4.5 + 5.5) / 60.0, latePig.Fatigue, 9);
        Assert.Equal(expectedSecond, latePig.Fatigue, 9);
    }

    [Fact]
    public void ActionAndAbility_CheckScaledCostBeforeAccepting_AndRejectionLeavesStateUnchanged()
    {
        // Base stamina max = 100. Base action cost = 85.
        // At fatigue 0 (cost mult 1.0): 85 <= 100 => affordable.
        // At fatigue 70 (cost mult 1.25): 85 * 1.25 = 106.25 > 100 => rejected!
        var exhausted = Make(fatigue: 70.0);
        Assert.Equal(106.25, exhausted.GetEffectiveActionCost(85.0), 9);
        ulong beforeHash = exhausted.ComputeStateHash();

        Assert.Equal(BodyActionResult.NotEnoughStamina, exhausted.TryBeginAction(85.0, 5));
        Assert.Equal(beforeHash, exhausted.ComputeStateHash());
        Assert.Equal(100.0, exhausted.Stamina, 9);
        Assert.False(exhausted.IsActing);

        // Ability costs 20 base stamina and 0.5 kg weight.
        // At Heavy (1.2) + Hungry (1.1) + Severe fatigue >= 70 (1.25) => cost mult = 1.65 => 33.0 stamina.
        // With staminaMax = 30.0 (enough for unscaled 20.0, NOT enough for scaled 33.0), ability must reject
        // without spending weight or stamina or starting cooldown.
        var heavyHungryTired = Make(weight: 13.0, refWeight: RefWeight, satiety: 10.0, staminaMax: 30.0, fatigue: 70.0);
        Assert.Equal(20.0 * 1.65, heavyHungryTired.GetEffectiveAbilityStaminaCost(), 9);
        ulong abilityBefore = heavyHungryTired.ComputeStateHash();

        Assert.Equal(BodyActionResult.NotEnoughStamina, heavyHungryTired.TryUseAbility(4));
        Assert.Equal(abilityBefore, heavyHungryTired.ComputeStateHash());
        Assert.Equal(13.0, heavyHungryTired.Weight, 9);
        Assert.Equal(30.0, heavyHungryTired.Stamina, 9);
        Assert.Equal(0, heavyHungryTired.CooldownTicksRemaining);
        Assert.False(heavyHungryTired.IsActing);
    }

    [Fact]
    public void DuringAction_IncludingCompletingTick_NoStaminaRegeneration()
    {
        var pig = Make(fatigue: 40.0); // Moderate tier: regen 0.85, cost 1.1
        Assert.Equal(BodyActionResult.Started, pig.TryUseAbility(actionTicks: 3));
        double postSpendStamina = pig.Stamina; // 100 - 20 * 1.1 = 78.0
        Assert.Equal(78.0, postSpendStamina, 9);
        Assert.True(pig.IsActing);
        Assert.Equal(3, pig.ActionTicksRemaining);

        // Ticks 1 and 2: acting continues, no regen.
        pig.Tick(NormalSatiety);
        Assert.True(pig.IsActing);
        Assert.Equal(2, pig.ActionTicksRemaining);
        Assert.Equal(postSpendStamina, pig.Stamina, 9);

        pig.Tick(NormalSatiety);
        Assert.True(pig.IsActing);
        Assert.Equal(1, pig.ActionTicksRemaining);
        Assert.Equal(postSpendStamina, pig.Stamina, 9);

        // Tick 3 (completing tick): ActionTicksRemaining drops 1 -> 0, STILL no regen!
        pig.Tick(NormalSatiety);
        Assert.False(pig.IsActing);
        Assert.Equal(0, pig.ActionTicksRemaining);
        Assert.Equal(postSpendStamina, pig.Stamina, 9);

        // Tick 4: action already finished, stamina regenerates with 0.85 multiplier.
        pig.Tick(NormalSatiety);
        Assert.Equal(postSpendStamina + 10.0 * 0.85 * SimTick.SecondsPerTick, pig.Stamina, 9);
    }

    [Fact]
    public void Feeding_RecomputesWeightClass_PreservesFatigue_AndDoesNotInventSatiety()
    {
        // Weight 7.5 / 10.0 => Light. Feed adds 1.0 kg => 8.5 / 10.0 => Normal.
        var pig = Make(weight: 7.5, refWeight: RefWeight, satiety: 20.0, fatigue: 52.5);
        Assert.Equal(PigWeightClass.Light, pig.WeightClass);
        Assert.Equal(PigSatietyClass.Hungry, pig.SatietyClass);

        pig.Feed();

        Assert.Equal(8.5, pig.Weight, 9);
        Assert.Equal(PigWeightClass.Normal, pig.WeightClass);
        Assert.Equal(52.5, pig.Fatigue, 9); // fatigue preserved
        Assert.Equal(20.0, pig.Satiety, 9); // no invented satiety change
        Assert.Equal(PigSatietyClass.Hungry, pig.SatietyClass);

        // Idempotent TryFeed: first call changes class Normal (11.5) -> Heavy (12.5); duplicate does nothing.
        var heavyCandidate = Make(weight: 11.5, refWeight: RefWeight, satiety: 50.0, fatigue: 45.0);
        Assert.Equal(PigWeightClass.Normal, heavyCandidate.WeightClass);
        Assert.True(heavyCandidate.TryFeed("feed-day-1", calendarDay: 1));
        Assert.Equal(12.5, heavyCandidate.Weight, 9);
        Assert.Equal(PigWeightClass.Heavy, heavyCandidate.WeightClass);
        Assert.Equal(45.0, heavyCandidate.Fatigue, 9);

        ulong afterFirstFeed = heavyCandidate.ComputeStateHash();
        Assert.False(heavyCandidate.TryFeed("feed-day-1", calendarDay: 1));
        Assert.False(heavyCandidate.TryFeed("feed-day-1-dup", calendarDay: 1));
        Assert.Equal(afterFirstFeed, heavyCandidate.ComputeStateHash());
    }

    [Fact]
    public void AbilityWeightSpend_RecomputesWeightClassImmediately()
    {
        // Exact lower boundary of Normal: 8.0 / 10.0 = 0.8. Spending 0.5 kg drops to 7.5 => Light.
        var pig = Make(weight: 8.0, refWeight: RefWeight, satiety: NormalSatiety);
        Assert.Equal(PigWeightClass.Normal, pig.WeightClass);

        Assert.Equal(BodyActionResult.Started, pig.TryUseAbility(0));
        Assert.Equal(7.5, pig.Weight, 9);
        Assert.Equal(PigWeightClass.Light, pig.WeightClass);
        Assert.Equal(1.1, pig.CurrentMultipliers.Regen, 9);
        Assert.Equal(0.9, pig.CurrentMultipliers.Cost, 9);
    }

    [Fact]
    public void FatigueAtMaximum_ClampsAt100_KeepsFinitePenalty_AndRecoversAfterSleepToAllowActionRepeat()
    {
        // Start in FreeTime (510s = 15300 ticks) near max fatigue.
        long unlockTicks = SimTick.FromSeconds(PigFatigueModel.SleepUnlockSeconds);
        var pig = Make(
            weight: RefWeight,
            refWeight: RefWeight,
            satiety: NormalSatiety,
            staminaRegenPerSecond: 10.0,
            staminaMax: 100.0,
            fatigue: 99.95,
            elapsedDayTicks: unlockTicks - 10);

        // Sprint 30 ticks (1s) across sleep unlock boundary -> fatigue saturates at 100.0.
        for (int i = 0; i < 30; i++)
            pig.Tick(NormalSatiety, isSprinting: true);

        Assert.Equal(PigFatigueModel.MaxFatigue, pig.Fatigue, 9);
        Assert.Equal(0.65, pig.CurrentMultipliers.Regen, 9);
        Assert.Equal(1.25, pig.CurrentMultipliers.Cost, 9);

        // Further sprinting stays clamped at 100.0.
        pig.Tick(NormalSatiety, isSprinting: true);
        Assert.Equal(PigFatigueModel.MaxFatigue, pig.Fatigue, 9);

        // Spend 80 base stamina? At F=100, cost=1.25 => 80*1.25 = 100 (succeeds, leaves 0 stamina).
        // First spend 20 base -> costs 25, leaves 75.0 stamina.
        Assert.Equal(BodyActionResult.Started, pig.TryBeginAction(20.0, actionTicks: 2));
        Assert.Equal(75.0, pig.Stamina, 9);

        // Now an 80-base-cost action needs 80*1.25 = 100.0 stamina -> Busy while acting, then NotEnoughStamina!
        Assert.Equal(BodyActionResult.Busy, pig.TryBeginAction(80.0, actionTicks: 0));
        pig.Tick(NormalSatiety); // acting 2->1, no regen
        pig.Tick(NormalSatiety); // acting 1->0, no regen
        Assert.Equal(75.0, pig.Stamina, 9);
        Assert.Equal(BodyActionResult.NotEnoughStamina, pig.TryBeginAction(80.0, actionTicks: 0));

        // Sleep recovers 60 fatigue (100 -> 40, dropping cost multiplier 1.25 -> 1.1 and raising regen 0.65 -> 0.85),
        // and resets day ticks to 0. Now 80 * 1.1 = 88.0 stamina is needed.
        Assert.True(pig.TrySleep());
        Assert.Equal(40.0, pig.Fatigue, 9);
        Assert.Equal(0, pig.ElapsedDayTicks);
        Assert.Equal(1.1, pig.CurrentMultipliers.Cost, 9);
        Assert.Equal(0.85, pig.CurrentMultipliers.Regen, 9);

        // Still only 75.0 stamina, so 80 base (88 effective) is not enough until resting ticks regen stamina!
        Assert.Equal(BodyActionResult.NotEnoughStamina, pig.TryBeginAction(80.0, actionTicks: 0));

        // Rest for 60 ticks (2 seconds): regen = 10 * 0.85 * 2 = 17.0 => 75 + 17 = 92.0 stamina (>= 88.0).
        for (int i = 0; i < 60; i++)
            pig.Tick(NormalSatiety);

        Assert.True(pig.Stamina >= 88.0);
        double staminaBeforeRepeat = pig.Stamina;
        Assert.Equal(BodyActionResult.Started, pig.TryBeginAction(80.0, actionTicks: 0));
        Assert.Equal(staminaBeforeRepeat - 80.0 * 1.1, pig.Stamina, 9);
    }

    [Fact]
    public void Sleep_BlockedBeforeUnlock_AndAllowedAtUnlock()
    {
        long unlockTicks = SimTick.FromSeconds(PigFatigueModel.SleepUnlockSeconds);
        var pig = Make(fatigue: 50.0, elapsedDayTicks: unlockTicks - 1);

        Assert.False(pig.CanSleep);
        ulong before = pig.ComputeStateHash();
        Assert.False(pig.TrySleep());
        Assert.Equal(before, pig.ComputeStateHash());

        pig.Tick(NormalSatiety);
        Assert.True(pig.CanSleep);
        Assert.True(pig.TrySleep());
        Assert.Equal(0.0, pig.Fatigue, 9);
        Assert.Equal(0, pig.ElapsedDayTicks);
    }

    [Fact]
    public void PausedTick_AndInvalidInputs_LeaveStateUnchanged()
    {
        var pig = Make(fatigue: 15.0);
        Assert.Equal(BodyActionResult.Started, pig.TryUseAbility(actionTicks: 5));
        ulong beforePause = pig.ComputeStateHash();

        pig.Tick(satiety: 10.0, isSprinting: true, paused: true);
        Assert.Equal(beforePause, pig.ComputeStateHash());
        Assert.Equal(NormalSatiety, pig.Satiety, 9);
        Assert.Equal(15.0, pig.Fatigue, 9);
        Assert.Equal(0, pig.ElapsedDayTicks);
        Assert.Equal(5, pig.ActionTicksRemaining);
        Assert.Equal(900, pig.CooldownTicksRemaining);

        Assert.Throws<ArgumentOutOfRangeException>(() => pig.Tick(-0.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => pig.Tick(100.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => pig.Tick(double.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => pig.SetSatiety(-1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => pig.GetEffectiveActionCost(-1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => pig.ApplySleep(-1.0));
        Assert.Equal(beforePause, pig.ComputeStateHash());

        Assert.Throws<ArgumentNullException>(() => new PigExertion(null!, RefWeight, NormalSatiety));
        Assert.Throws<ArgumentOutOfRangeException>(() => new PigExertion(new BodyResources(10.0, 10.0), 0.0, NormalSatiety));
        Assert.Throws<ArgumentOutOfRangeException>(() => new PigExertion(new BodyResources(10.0, 10.0), RefWeight, 101.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new PigExertion(new BodyResources(10.0, 10.0), RefWeight, NormalSatiety, initialFatigue: 101.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new PigExertion(new BodyResources(10.0, 10.0), RefWeight, NormalSatiety, elapsedDayTicks: -1));
    }

    [Fact]
    public void TickWithoutSatietyArgument_UsesStoredSatiety_AndZeroTickActionRegeneratesNextTick()
    {
        var pig = Make(satiety: 10.0); // Hungry: regen 0.7, cost 1.1
        Assert.Equal(BodyActionResult.Started, pig.TryBeginAction(20.0, actionTicks: 0));
        Assert.False(pig.IsActing);
        Assert.Equal(100.0 - 20.0 * 1.1, pig.Stamina, 9);

        double staminaAfterAction = pig.Stamina;
        pig.Tick(); // uses stored Hungry satiety
        Assert.Equal(staminaAfterAction + 10.0 * 0.7 * SimTick.SecondsPerTick, pig.Stamina, 9);
    }

    [Fact]
    public void Deterministic_IdenticalInputsProduceIdenticalHashAndState()
    {
        static (ulong hash, double fatigue, double stamina, double weight) RunScenario()
        {
            var pig = Make(weight: 8.2, refWeight: RefWeight, satiety: 45.0, staminaRegenPerSecond: 12.0);
            for (int t = 0; t < 2000; t++)
            {
                double satiety = t < 600 ? 45.0 : (t < 1200 ? 25.0 : 85.0);
                if (t % 450 == 100) pig.TryFeed($"feed-{t}", t / 450);
                if (t % 300 == 50) pig.TryUseAbility(actionTicks: 10);
                if (t % 40 == 0) pig.TryBeginAction(15.0, actionTicks: 4);
                bool sprint = t % 5 < 2;
                bool paused = t % 17 == 0;
                pig.Tick(satiety, isSprinting: sprint, paused: paused);
            }
            return (pig.ComputeStateHash(), pig.Fatigue, pig.Stamina, pig.Weight);
        }

        var a = RunScenario();
        var b = RunScenario();
        Assert.Equal(a.hash, b.hash);
        Assert.Equal(a.fatigue, b.fatigue);
        Assert.Equal(a.stamina, b.stamina);
        Assert.Equal(a.weight, b.weight);
    }
}
