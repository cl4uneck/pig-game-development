using System;
using Xunit;

namespace Sim.Core.Tests;

public class PigFatigueModelTests
{
    [Theory]
    [InlineData(510.0, PigWeightClass.Normal, PigSatietyClass.Normal, 35.0, 0.0, 1.0, 1.0)]
    [InlineData(510.0, PigWeightClass.Heavy, PigSatietyClass.Overeaten, 46.20, 0.0, 0.614125, 1.452)]
    [InlineData(510.0, PigWeightClass.Light, PigSatietyClass.Hungry, 37.80, 0.0, 0.77, 0.99)]
    [InlineData(543.0, PigWeightClass.Normal, PigSatietyClass.Normal, 37.75, 0.0, 1.0, 1.0)]
    public void Zr11_SleepScenarios_MatchReferenceTable(
        double seconds,
        PigWeightClass weightClass,
        PigSatietyClass satietyClass,
        double expectedFatigueBefore,
        double expectedFatigueAfter,
        double expectedRegenMultiplier,
        double expectedCostMultiplier)
    {
        double before = PigFatigueModel.ComputeDayFatigue(seconds, weightClass, satietyClass);
        Assert.Equal(expectedFatigueBefore, before, 6);

        Assert.True(PigFatigueModel.TrySleep(before, seconds, out double after));
        Assert.Equal(expectedFatigueAfter, after, 6);

        StaminaMultipliers stamina = PigFatigueModel.GetStaminaMultipliers(before, weightClass, satietyClass);
        Assert.Equal(expectedRegenMultiplier, stamina.Regen, 6);
        Assert.Equal(expectedCostMultiplier, stamina.Cost, 6);
    }

    [Fact]
    public void Zr11_NoSleepAt900Seconds_MatchesReferenceTable()
    {
        double fatigue = PigFatigueModel.ComputeDayFatigue(900.0, PigWeightClass.Normal, PigSatietyClass.Normal);
        Assert.Equal(67.5, fatigue, 6);

        StaminaMultipliers stamina = PigFatigueModel.GetStaminaMultipliers(
            fatigue,
            PigWeightClass.Normal,
            PigSatietyClass.Normal);
        Assert.Equal(0.85, stamina.Regen, 6);
        Assert.Equal(1.1, stamina.Cost, 6);
    }

    [Theory]
    [InlineData(0.0, 1.0, 1.0)]
    [InlineData(39.999, 1.0, 1.0)]
    [InlineData(40.0, 0.85, 1.1)]
    [InlineData(69.999, 0.85, 1.1)]
    [InlineData(70.0, 0.65, 1.25)]
    [InlineData(100.0, 0.65, 1.25)]
    public void FatigueTierThresholds_ApplyCorrectStaminaMultipliers(
        double fatigue,
        double expectedRegen,
        double expectedCost)
    {
        StaminaMultipliers tier = PigFatigueModel.GetFatigueTierMultipliers(fatigue);
        Assert.Equal(expectedRegen, tier.Regen, 6);
        Assert.Equal(expectedCost, tier.Cost, 6);
    }

    [Theory]
    [InlineData(79.99, 100.0, PigWeightClass.Light)]
    [InlineData(80.0, 100.0, PigWeightClass.Normal)]
    [InlineData(120.0, 100.0, PigWeightClass.Normal)]
    [InlineData(120.01, 100.0, PigWeightClass.Heavy)]
    public void ClassifyWeight_RespectsInclusiveNormalBoundaries(
        double weight,
        double referenceWeight,
        PigWeightClass expected)
    {
        Assert.Equal(expected, PigFatigueModel.ClassifyWeight(weight, referenceWeight));
    }

    [Theory]
    [InlineData(0.0, PigSatietyClass.Hungry)]
    [InlineData(29.99, PigSatietyClass.Hungry)]
    [InlineData(30.0, PigSatietyClass.Normal)]
    [InlineData(79.99, PigSatietyClass.Normal)]
    [InlineData(80.0, PigSatietyClass.Overeaten)]
    [InlineData(100.0, PigSatietyClass.Overeaten)]
    public void ClassifySatiety_RespectsBoundaries(double satiety, PigSatietyClass expected)
    {
        Assert.Equal(expected, PigFatigueModel.ClassifySatiety(satiety));
    }

    [Theory]
    [InlineData(0.0, FatigueDayPhase.Feeding)]
    [InlineData(89.99, FatigueDayPhase.Feeding)]
    [InlineData(90.0, FatigueDayPhase.Inspection)]
    [InlineData(179.99, FatigueDayPhase.Inspection)]
    [InlineData(180.0, FatigueDayPhase.Freedom)]
    [InlineData(419.99, FatigueDayPhase.Freedom)]
    [InlineData(420.0, FatigueDayPhase.Cleaning)]
    [InlineData(509.99, FatigueDayPhase.Cleaning)]
    [InlineData(510.0, FatigueDayPhase.AfterCleaning)]
    public void GetPhaseAtElapsedSeconds_RespectsPhaseBoundaries(double elapsedSeconds, FatigueDayPhase expected)
    {
        Assert.Equal(expected, PigFatigueModel.GetPhaseAtElapsedSeconds(elapsedSeconds));
    }

    [Fact]
    public void Sleep_IsBlockedBefore510Seconds_AndAllowedAt510Seconds()
    {
        Assert.False(PigFatigueModel.CanSleep(0.0));
        Assert.False(PigFatigueModel.CanSleep(509.999));
        Assert.True(PigFatigueModel.CanSleep(510.0));

        Assert.False(PigFatigueModel.TrySleep(35.0, 509.999, out double blockedAfter));
        Assert.Equal(35.0, blockedAfter, 6);

        Assert.True(PigFatigueModel.TrySleep(35.0, 510.0, out double allowedAfter));
        Assert.Equal(0.0, allowedAfter, 6);
    }

    [Theory]
    [InlineData(60.0, 0.0)]
    [InlineData(67.5, 7.5)]
    [InlineData(100.0, 40.0)]
    public void SleepRecovery_CarriesOverRemainderAbove60(double fatigueBefore, double expectedRemainder)
    {
        Assert.Equal(expectedRemainder, PigFatigueModel.ApplySleepRecovery(fatigueBefore), 6);
    }

    [Fact]
    public void Fatigue_IsClampedAt100_AndSprintAddsExtraRateWithMultipliers()
    {
        double clamped = PigFatigueModel.ComputeDayFatigue(10_000.0, PigWeightClass.Heavy, PigSatietyClass.Hungry);
        Assert.Equal(100.0, clamped, 6);

        double withSprint = PigFatigueModel.AdvanceFatigue(
            0.0,
            FatigueDayPhase.Feeding,
            60.0,
            PigWeightClass.Heavy,
            PigSatietyClass.Overeaten,
            isSprinting: true);
        // (2.0 + 0.5) * (60/60) * 1.2 * 1.1 = 3.3
        Assert.Equal(3.3, withSprint, 6);
    }

    [Fact]
    public void StepByStepAccumulation_IsDeterministic_AndMatchesComputeDayFatigue()
    {
        double stepped = 0.0;
        for (int second = 0; second < 510; second++)
        {
            FatigueDayPhase phase = PigFatigueModel.GetPhaseAtElapsedSeconds(second);
            stepped = PigFatigueModel.AdvanceFatigue(
                stepped,
                phase,
                1.0,
                PigWeightClass.Heavy,
                PigSatietyClass.Overeaten);
        }

        double direct = PigFatigueModel.ComputeDayFatigue(510.0, PigWeightClass.Heavy, PigSatietyClass.Overeaten);
        Assert.Equal(direct, stepped, 6);
    }

    [Fact]
    public void InvalidInputs_ThrowArgumentOutOfRangeException()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(-1.0, 10.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(10.0, 0.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifyWeight(double.NaN, 10.0));

        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(-0.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(100.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ClassifySatiety(double.PositiveInfinity));

        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetPhaseAtElapsedSeconds(-1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.CanSleep(-0.5));

        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(-0.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.GetFatigueTierMultipliers(100.1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PigFatigueModel.ApplySleepRecovery(105.0));

        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PigFatigueModel.ComputeDayFatigue(100.0, PigWeightClass.Normal, PigSatietyClass.Normal, sprintSeconds: 101.0));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PigFatigueModel.AdvanceFatigue(0.0, FatigueDayPhase.Feeding, -1.0, PigWeightClass.Normal, PigSatietyClass.Normal));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PigFatigueModel.GetPhaseRatePerMinute((FatigueDayPhase)99));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PigFatigueModel.GetWeightFatigueMultiplier((PigWeightClass)99));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            PigFatigueModel.GetSatietyFatigueMultiplier((PigSatietyClass)99));
    }
}
