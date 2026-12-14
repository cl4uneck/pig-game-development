using Sim.Core;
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

    [Theory]
    [InlineData(false, true, true)]
    [InlineData(true, false, true)]
    [InlineData(true, true, false)]
    public void InvalidInputOnTheFinalTickRequiresAnEntireNewHold(
        bool held, bool contact, bool freeTravel)
    {
        var latch = new SnoutLatchInteraction();
        var loadout = Loadout();
        var pig = new PigResourceState(10f, 80f);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Null(latch.Tick(held, contact, freeTravel, loadout, pig));
        Assert.Equal(0, latch.HeldTicks);

        HoldWithoutOpening(latch, loadout, pig, 359);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(Tick(latch, loadout, pig)).Noise);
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

        latch.ConfirmPinPrepared();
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
