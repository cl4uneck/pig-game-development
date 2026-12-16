using System;
using System.Collections.Generic;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class SiblingCardProjectionTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void Capture_UsesPigIdForEachFreeLivingSibling(bool reverse)
    {
        var state = new LitterRelayState(new[]
        {
            new SiblingSeed(51, 9f, new[] { "dig", "sprint" }),
            new SiblingSeed(12, 4f),
            new SiblingSeed(37, 6f, new[] { "sniffer" }),
            new SiblingSeed(24, 5f),
        }, 42);
        state.JoinPlayer(1, 0);
        Assert.True(state.TrySelectSibling(1, 24));
        state.JoinPlayer(2, 0);
        Assert.True(state.TrySelectSibling(2, 12));
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, state.ReportPigDeath(12, 1).Outcome);

        var positions = new Dictionary<int, Vector3> { [12] = Vector3.UnitX };
        positions.Add(reverse ? 51 : 37, reverse ? Vector3.UnitY : Vector3.UnitZ);
        positions.Add(reverse ? 37 : 51, reverse ? Vector3.UnitZ : Vector3.UnitY);

        var cards = SiblingCardProjection.Capture(state, positions);

        Assert.Collection(cards,
            card => Check(card, 37, 6f, Vector3.UnitZ, "sniffer"),
            card => Check(card, 51, 9f, Vector3.UnitY, "dig", "sprint"));
        Assert.Equal(24, state.GetControlledPigId(1));
        Assert.True(state.IsAwaitingChoice(2));
        Assert.Equal(2, state.FreeSiblingCount);
    }

    [Fact]
    public void Capture_EmptyUntilGuestLeaves_MissingPositionIsUnknown()
    {
        var state = new LitterRelayState(new[] { new SiblingSeed(7, 5f) }, 42);
        var positions = new Dictionary<int, Vector3> { [8] = Vector3.One };
        state.JoinPlayer(1, 0);
        Assert.True(state.TrySelectSibling(1, 7));
        Assert.Empty(SiblingCardProjection.Capture(state, positions));

        Assert.True(state.DisconnectPlayer(1));
        Check(Assert.Single(SiblingCardProjection.Capture(state, positions)), 7, 5f, null);
        Assert.Equal(0UL, state.GetSibling(7)!.ControllerPeerId);
    }

    [Fact]
    public void Capture_IsReadOnlyAndIndependentOfLaterProgressAndMovement()
    {
        var state = new LitterRelayState(new[] { new SiblingSeed(7, 5f, new[] { "dig" }) }, 42);
        var positions = new Dictionary<int, Vector3> { [7] = Vector3.Zero };
        var cards = SiblingCardProjection.Capture(state, positions);
        state.JoinPlayer(1, 0);
        Assert.True(state.TrySelectSibling(1, 7));
        Assert.True(state.TryAddControlledPigWeight(7, 2f));
        Assert.True(state.TryAddControlledPigSkill(7, "sprint"));
        Assert.True(state.DisconnectPlayer(1));
        positions[7] = Vector3.One;

        var old = Assert.Single(cards);
        Check(old, 7, 5f, Vector3.Zero, "dig");
        Check(Assert.Single(SiblingCardProjection.Capture(state, positions)), 7, 7f, Vector3.One, "dig", "sprint");
        Assert.Throws<NotSupportedException>(() => ((IList<string>)old.Skills).Clear());
        Assert.Throws<NotSupportedException>(() => ((IList<SiblingCard>)cards).Clear());
    }

    private static void Check(SiblingCard card, int id, float weight, Vector3? position, params string[] skills)
    {
        Assert.Equal(id, card.PigId);
        Assert.Equal(weight, card.WeightKg);
        Assert.Equal(position, card.Position);
        Assert.Equal(skills, card.Skills);
    }
}
