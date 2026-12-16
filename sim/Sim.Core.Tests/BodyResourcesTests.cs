using Xunit;

namespace Sim.Core.Tests;

public class BodyResourcesTests
{
    private static BodyResources Make(double weight = 10.0) => new BodyResources(weight, staminaRegenPerSecond: 10.0);

    [Fact]
    public void Feed_AddsOneKilogram()
    {
        var b = Make(10.0);
        b.Feed();
        Assert.Equal(11.0, b.Weight, 9);
    }

    [Fact]
    public void Ability_SpendsWeightAndStamina_StartsCooldown900Ticks()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
        Assert.Equal(9.5, b.Weight, 9);
        Assert.Equal(80.0, b.Stamina, 9);
        Assert.Equal(30 * SimTick.Hz, b.CooldownTicksRemaining);
        Assert.Equal(900, b.CooldownTicksRemaining);
    }

    [Fact]
    public void Ability_RejectedOnCooldown_WithoutStateChange()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        ulong before = b.ComputeStateHash();
        Assert.Equal(BodyActionResult.OnCooldown, b.TryUseAbility(1.0, 0));
        Assert.Equal(before, b.ComputeStateHash());
    }

    [Fact]
    public void Ability_AvailableAfterCooldownElapsed()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        for (int i = 0; i < 899; i++) b.Tick(1.0);
        Assert.Equal(BodyActionResult.OnCooldown, b.TryUseAbility(1.0, 0));
        b.Tick(1.0);
        Assert.Equal(0, b.CooldownTicksRemaining);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
    }

    [Fact]
    public void Ability_RejectedWithoutWeight_WithoutStateChange()
    {
        var b = Make(0.4);
        ulong before = b.ComputeStateHash();
        Assert.Equal(BodyActionResult.NotEnoughWeight, b.TryUseAbility(1.0, 0));
        Assert.Equal(before, b.ComputeStateHash());
        Assert.Equal(0.4, b.Weight, 9);
    }

    [Fact]
    public void Ability_RejectedWithoutStamina_WithoutStateChange()
    {
        var b = Make(10.0);
        // cost multiplier 6 => 120 stamina needed, max is 100
        ulong before = b.ComputeStateHash();
        Assert.Equal(BodyActionResult.NotEnoughStamina, b.TryUseAbility(6.0, 0));
        Assert.Equal(before, b.ComputeStateHash());
    }

    [Fact]
    public void Ability_UsesFatigueCostMultiplier()
    {
        var b = Make(10.0);
        StaminaMultipliers m = PigFatigueModel.GetStaminaMultipliers(80.0, PigWeightClass.Heavy, PigSatietyClass.Normal);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(m.Cost, 0));
        Assert.Equal(100.0 - 20.0 * m.Cost, b.Stamina, 9);
    }

    [Fact]
    public void Weight_NeverBelowZero_AndExactCostAllowed()
    {
        var b = Make(0.5);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 0));
        Assert.Equal(0.0, b.Weight, 9);
        Assert.Equal(BodyActionResult.NotEnoughWeight, new BodyResources(0.0, 1.0).TryUseAbility(1.0, 0));
    }

    [Fact]
    public void Stamina_NeverAboveMax()
    {
        var b = Make(10.0);
        for (int i = 0; i < 100; i++) b.Tick(1.0);
        Assert.Equal(100.0, b.Stamina, 9);
        b.TryUseAbility(1.0, 0);
        for (int i = 0; i < 1000; i++) b.Tick(2.0);
        Assert.Equal(100.0, b.Stamina, 9);
    }

    [Fact]
    public void Stamina_DoesNotRegenDuringAction_ThenRegens()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryUseAbility(1.0, 10));
        Assert.Equal(80.0, b.Stamina, 9);
        for (int i = 0; i < 10; i++)
        {
            b.Tick(1.0);
            Assert.Equal(80.0, b.Stamina, 9);
        }
        b.Tick(1.0);
        Assert.Equal(80.0 + 10.0 / SimTick.Hz, b.Stamina, 9);
    }

    [Fact]
    public void Stamina_RegenScaledByMultiplier()
    {
        var b = Make(10.0);
        b.TryUseAbility(1.0, 0);
        b.Tick(0.5);
        Assert.Equal(80.0 + 5.0 / SimTick.Hz, b.Stamina, 9);
    }

    [Fact]
    public void OrdinaryAction_SpendsNoWeight_AndRejectsWithoutStamina()
    {
        var b = Make(10.0);
        Assert.Equal(BodyActionResult.Started, b.TryBeginAction(5.0, 1.0, 3));
        Assert.Equal(10.0, b.Weight, 9);
        Assert.Equal(95.0, b.Stamina, 9);
        Assert.Equal(BodyActionResult.Busy, b.TryBeginAction(5.0, 1.0, 3));

        var c = Make(10.0);
        ulong before = c.ComputeStateHash();
        Assert.Equal(BodyActionResult.NotEnoughStamina, c.TryBeginAction(101.0, 1.0, 3));
        Assert.Equal(before, c.ComputeStateHash());
    }

    [Fact]
    public void Ability_RejectedWhileActing()
    {
        var b = Make(10.0);
        b.TryBeginAction(5.0, 1.0, 3);
        ulong before = b.ComputeStateHash();
        Assert.Equal(BodyActionResult.Busy, b.TryUseAbility(1.0, 0));
        Assert.Equal(before, b.ComputeStateHash());
    }

    private static ulong Run()
    {
        var b = Make(5.0);
        for (int t = 0; t < 2000; t++)
        {
            if (t % 50 == 0) b.Feed();
            if (t % 7 == 0) b.TryUseAbility(1.1, 4);
            if (t % 11 == 0) b.TryBeginAction(3.0, 1.0, 2);
            b.Tick(t % 2 == 0 ? 1.0 : 0.85);
        }
        return b.ComputeStateHash();
    }

    [Fact]
    public void SameInput_SameStateHash()
    {
        Assert.Equal(Run(), Run());
    }
}
