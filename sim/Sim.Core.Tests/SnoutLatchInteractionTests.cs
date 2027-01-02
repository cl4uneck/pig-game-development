using System;
using System.Collections.Generic;
using Sim.Core;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SnoutLatchInteractionTests
{
    private static readonly TraitDefinition BroadSnout =
        new("broad_snout", durationMultiplier: 0.8f, noiseMultiplier: 1.25f);

    private static readonly AbilityDefinition Lever =
        new("lever", overrideDurationSeconds: 8f, overrideNoise: 25f);

    [Theory]
    [InlineData(false, false, 360, 20f)]   // SN-R01
    [InlineData(true, false, 240, 25f)]    // SN-R02
    [InlineData(true, true, 240, 31.25f)]  // SN-R03
    [InlineData(false, true, 288, 25f)]
    public void OpensOnTheRequiredTickAndEmitsNoiseOnce(
        bool useLever, bool broadSnout, int requiredTicks, float noise)
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout(useLever, broadSnout);
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, requiredTicks - 1, useLever);
        Assert.Equal(requiredTicks - 1, latch.HeldTicks);

        var opening = Tick(latch, loadout, pig, useLever);
        Assert.True(latch.IsOpen);
        Assert.Equal(noise, Assert.IsType<SnoutLatchOpening>(opening).Noise);
        Assert.Equal(useLever ? 9.5f : 10f, pig.WeightKg);
        Assert.Equal(useLever ? 60f : 80f, pig.Stamina);
        Assert.Equal(useLever ? 30f : 0f, pig.CooldownRemainingSeconds);

        Assert.Null(Tick(latch, loadout, pig, useLever));
        Assert.Null(Tick(latch, loadout, pig, useLever, held: false));
        Assert.Null(Tick(latch, loadout, pig, useLever));
        Assert.Equal(useLever ? 9.5f : 10f, pig.WeightKg);
    }

    [Fact]
    public void ReleasingInputOnTheFinalTickResetsImmediately()
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Null(latch.Tick(held: false, hasValidContact: true, hasFreeTravel: true, loadout, pig));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig)).Noise);
    }

    [Theory]
    [InlineData(false, true)]
    [InlineData(true, false)]
    public void BriefContactOrTravelLossWithinGraceWindowPreservesProgress(
        bool contact, bool freeTravel)
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Null(latch.Tick(held: true, contact, freeTravel, loadout, pig));
        Assert.Equal(359, latch.HeldTicks);
        Assert.Equal(1, latch.MissedContactTicks);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig)).Noise);
        Assert.True(latch.IsOpen);
    }

    [Theory]
    [InlineData(false, true)]
    [InlineData(true, false)]
    public void SustainedContactOrTravelLossPastGraceWindowRequiresAnEntireNewHold(
        bool contact, bool freeTravel)
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 359);
        for (int i = 0; i <= SnoutLatchConfig.DefaultContactGraceTicks; i++)
            Assert.Null(latch.Tick(held: true, contact, freeTravel, loadout, pig));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig)).Noise);
    }

    [Fact]
    public void LeverIsNotChargedUntilCompletionAndInterruptionCostsNothing()
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout(lever: true);
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 239, useLever: true);
        Assert.Equal(10f, pig.WeightKg);
        Assert.Equal(80f, pig.Stamina);
        Assert.Equal(0f, pig.CooldownRemainingSeconds);

        Assert.True(latch.CancelHold(pig));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(10f, pig.WeightKg);
        Assert.Equal(80f, pig.Stamina);
        Assert.Equal(0f, pig.CooldownRemainingSeconds);

        HoldWithoutOpening(latch, loadout, pig, 239, useLever: true);
        Assert.Equal(10f, pig.WeightKg);
        Assert.Equal(80f, pig.Stamina);
        Assert.Equal(0f, pig.CooldownRemainingSeconds);

        var opening = Tick(latch, loadout, pig, useLever: true);
        Assert.True(latch.IsOpen);
        Assert.Equal(25f, Assert.IsType<SnoutLatchOpening>(opening).Noise);
        Assert.Equal(9.5f, pig.WeightKg);
        Assert.Equal(60f, pig.Stamina);
        Assert.Equal(30f, pig.CooldownRemainingSeconds);
    }

    [Fact]
    public void BlockedTravelCannotStartEvenWithLever()
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout(lever: true);
        var pig = new PigResourceState(10f, 80f);

        for (int tick = 0; tick < 360; tick++)
            Assert.Null(Tick(latch, loadout, pig, useLever: true, freeTravel: false));

        Assert.False(latch.IsOpen);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(10f, pig.WeightKg);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void InstalledPinRequiresSeparatePreparation(bool useLever) // SN-R04
    {
        var latch = new SnoutLatchInteraction(hasInstalledPin: true);
        var loadout = Loadout(useLever);
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 360, useLever);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(10f, pig.WeightKg);

        Assert.False(latch.IsOpen);
        HoldWithoutOpening(latch, loadout, pig, useLever ? 239 : 359, useLever);
        Assert.Equal(useLever ? 25f : 20f,
            Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig, useLever)).Noise);
    }

    [Theory]
    [InlineData(false, 10f, 80f, 0f)]
    [InlineData(true, 0.25f, 80f, 0f)]
    [InlineData(true, 10f, 19f, 0f)]
    [InlineData(true, 10f, 80f, 1f)]
    public void UnavailableLeverDoesNotStart(bool lever, float weight, float stamina, float cooldown)
    {
        var latch = new SnoutLatchInteraction();
        var pig = new PigResourceState(weight, stamina, cooldownRemainingSeconds: cooldown);

        Assert.Null(Tick(latch, Loadout(lever), pig, useLever: true));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(weight, pig.WeightKg);
        Assert.Equal(stamina, pig.Stamina);
        Assert.Equal(cooldown, pig.CooldownRemainingSeconds);
    }

    [Fact]
    public void AnotherPigMustStartItsOwnHold()
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout();
        var firstPig = new PigResourceState(10f, 80f);
        var secondPig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, firstPig, 359);
        HoldWithoutOpening(latch, loadout, secondPig, 359);
        Assert.NotNull(Tick(latch, loadout, secondPig));
    }

    [Fact]
    public void CustomConfigOverridesDurationsNoiseAndGraceWindow()
    {
        var config = new SnoutLatchConfig(
            baseDurationSeconds: 2f,
            baseNoise: 7.5f,
            preparationDurationSeconds: 1f,
            preparationNoise: 5f,
            contactGraceTicks: 3);
        var latch = new SnoutLatchInteraction(hasInstalledPin: true, config);
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);
        var prepared = new List<float>();
        latch.PinPrepared += prepared.Add;

        // Preparation takes 30 ticks (1s) and survives 3 missed ticks.
        HoldWithoutOpening(latch, loadout, pig, 29);
        for (int i = 0; i < 3; i++)
            Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, pig));
        Assert.Equal(29, latch.HeldTicks);
        Assert.Equal(3, latch.MissedContactTicks);

        Assert.Null(Tick(latch, loadout, pig));
        Assert.Equal(new[] { 5f }, prepared);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);

        // Opening takes 60 ticks (2s) with noise 7.5.
        HoldWithoutOpening(latch, loadout, pig, 59);
        var opening = Tick(latch, loadout, pig);
        Assert.Equal(7.5f, Assert.IsType<SnoutLatchOpening>(opening).Noise);
        Assert.True(latch.IsOpen);
    }

    [Fact]
    public void FromEdgeAppliesCustomConfig()
    {
        var edge = new EdgeDef(
            "latch_edge",
            "latch",
            "east",
            new[] { new RequirementDef(RequirementDef.LatchTag, verified: false, latchSplint: true) },
            clearanceWidthMm: 800,
            clearanceHeightMm: 600,
            new[] { "route.latch" });
        var config = new SnoutLatchConfig(
            baseDurationSeconds: 0.5f,
            baseNoise: 4f,
            preparationDurationSeconds: 0.2f,
            preparationNoise: 3f,
            contactGraceTicks: 2);
        var latch = SnoutLatchInteraction.FromEdge(edge, config);
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);
        var prepared = new List<float>();
        latch.PinPrepared += prepared.Add;

        HoldWithoutOpening(latch, loadout, pig, 5);
        Assert.Null(Tick(latch, loadout, pig));
        Assert.Equal(new[] { 3f }, prepared);

        HoldWithoutOpening(latch, loadout, pig, 14);
        Assert.Equal(4f, Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig)).Noise);
    }

    [Fact]
    public void GraceWindowBoundaryPreservesAtLimitAndResetsWhenExceeded()
    {
        var config = new SnoutLatchConfig(contactGraceTicks: 3);
        var latch = new SnoutLatchInteraction(hasInstalledPin: false, config);
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 10);
        for (int i = 1; i <= 3; i++)
        {
            Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, pig));
            Assert.Equal(10, latch.HeldTicks);
            Assert.Equal(i, latch.MissedContactTicks);
        }

        // Valid tick resets missed counter and resumes progress.
        Assert.Null(Tick(latch, loadout, pig));
        Assert.Equal(11, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);

        // 4 consecutive missed ticks (> 3) resets the hold.
        for (int i = 0; i < 4; i++)
            Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, pig));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);
    }

    [Fact]
    public void ZeroGraceTicksResetsImmediatelyOnFirstMissedTick()
    {
        var latch = new SnoutLatchInteraction(hasInstalledPin: false, new SnoutLatchConfig(contactGraceTicks: 0));
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 5);
        Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, pig));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);
    }

    [Fact]
    public void NonHolderMissedContactTickDoesNotAdvanceHolderMissedContactCounter()
    {
        var config = new SnoutLatchConfig(contactGraceTicks: 5);
        var latch = new SnoutLatchInteraction(hasInstalledPin: false, config);
        var loadout = Loadout();
        var holder = new PigResourceState(10f, 80f);
        var other = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, holder, 10);
        Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, holder));
        Assert.Equal(10, latch.HeldTicks);
        Assert.Equal(1, latch.MissedContactTicks);

        // A non-holder tick without valid contact must not increment the holder's MissedContactTicks.
        Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, other));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0, latch.MissedContactTicks);
    }

    [Fact]
    public void CancelHoldAndHolderOrModeSwitchResetImmediatelyDuringGraceWindow()
    {
        var config = new SnoutLatchConfig(contactGraceTicks: 5);
        var loadout = Loadout(lever: true);
        var pig1 = new PigResourceState(10f, 80f);
        var pig2 = new PigResourceState(10f, 80f);

        var latch1 = new SnoutLatchInteraction(false, config);
        HoldWithoutOpening(latch1, loadout, pig1, 10, useLever: true);
        Assert.Null(latch1.Tick(true, hasValidContact: false, true, loadout, pig1, useLever: true));
        Assert.Equal(1, latch1.MissedContactTicks);
        Assert.True(latch1.CancelHold(pig1));
        Assert.Equal(0, latch1.HeldTicks);
        Assert.Equal(0, latch1.MissedContactTicks);
        Assert.Equal(10f, pig1.WeightKg);

        var latch2 = new SnoutLatchInteraction(false, config);
        HoldWithoutOpening(latch2, loadout, pig1, 10, useLever: true);
        Assert.Null(latch2.Tick(true, hasValidContact: false, true, loadout, pig1, useLever: true));
        Assert.Null(Tick(latch2, loadout, pig2, useLever: true));
        Assert.Equal(1, latch2.HeldTicks);
        Assert.Equal(0, latch2.MissedContactTicks);

        Assert.Null(latch2.Tick(true, hasValidContact: false, true, loadout, pig2, useLever: true));
        Assert.Null(Tick(latch2, loadout, pig2, useLever: false));
        Assert.Equal(1, latch2.HeldTicks);
        Assert.Equal(0, latch2.MissedContactTicks);
    }

    [Fact]
    public void LeverCompletionFailsCleanlyIfResourcesBecomeUnavailableDuringHold()
    {
        var body = new BodyResources(10.0, staminaRegenPerSecond: 0.0);
        var binding = new AbilityResourceBinding(body, costMultiplier: 1.0);
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout(lever: true);

        HoldWithoutOpening(latch, loadout, binding.Resources, 239, useLever: true);
        Assert.Equal(10.0, body.Weight, 12);
        Assert.Equal(100.0, body.Stamina, 12);

        // Drain stamina so lever can no longer be paid at completion.
        Assert.Equal(BodyActionResult.Started, body.TryBeginAction(90.0, 1.0, actionTicks: 0));
        Assert.Equal(10.0, body.Stamina, 12);

        Assert.Null(Tick(latch, loadout, binding.Resources, useLever: true));
        Assert.False(latch.IsOpen);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(10.0, body.Weight, 12);
        Assert.Equal(10.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);
    }

    [Theory]
    [InlineData(0f, 20f, 12f, 20f, 9)]
    [InlineData(-1f, 20f, 12f, 20f, 9)]
    [InlineData(float.NaN, 20f, 12f, 20f, 9)]
    [InlineData(float.PositiveInfinity, 20f, 12f, 20f, 9)]
    [InlineData(12f, -1f, 12f, 20f, 9)]
    [InlineData(12f, float.NaN, 12f, 20f, 9)]
    [InlineData(12f, 20f, 0f, 20f, 9)]
    [InlineData(12f, 20f, -2f, 20f, 9)]
    [InlineData(12f, 20f, 1e9f, 20f, 9)]
    [InlineData(12f, 20f, 12f, -1f, 9)]
    [InlineData(12f, 20f, 12f, 20f, -1)]
    public void ConfigRejectsInvalidParameters(
        float baseSeconds, float baseNoise, float prepSeconds, float prepNoise, int graceTicks)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SnoutLatchConfig(baseSeconds, baseNoise, prepSeconds, prepNoise, graceTicks));
    }

    private static ResolvedLoadout Loadout(bool lever = false, bool broadSnout = false) =>
        new("large_white", lever || broadSnout ? 2 : 1, MetaProgressionMode.Full,
            new[] { broadSnout ? BroadSnout : TraitDefinition.Neutral() }, lever ? Lever : null, null);

    private static SnoutLatchOpening? Tick(
        SnoutLatchInteraction latch, ResolvedLoadout loadout, PigResourceState pig,
        bool useLever = false, bool held = true, bool freeTravel = true) =>
        latch.Tick(held, hasValidContact: true, freeTravel, loadout, pig, useLever);

    private static void HoldWithoutOpening(
        SnoutLatchInteraction latch, ResolvedLoadout loadout, PigResourceState pig,
        int ticks, bool useLever = false)
    {
        for (int tick = 0; tick < ticks; tick++)
            Assert.Null(Tick(latch, loadout, pig, useLever));

        Assert.False(latch.IsOpen);
    }
}
