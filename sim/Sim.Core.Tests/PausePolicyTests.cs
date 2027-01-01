using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class PausePolicyTests
{
    [Fact]
    public void Solo_PauseStopsTick_ResumeAdvances()
    {
        Assert.False(PausePolicy.ShouldAdvanceTick(PlayMode.Solo, true));
        Assert.True(PausePolicy.ShouldAdvanceTick(PlayMode.Solo, false));
    }

    [Fact]
    public void Solo_PausedTicksAreNotAccumulatedOrReplayed()
    {
        var clock = new SimTick();
        for (int i = 0; i < 100; i++)
        {
            var d = PausePolicy.Decide(new PauseInput(i, PlayMode.Solo, true));
            if (d.ShouldAdvanceTick) clock.Advance();
        }
        Assert.Equal(0, clock.Current);

        // After unpause exactly one tick advances per decision, no catch-up batch.
        for (int i = 100; i < 103; i++)
        {
            if (PausePolicy.Decide(new PauseInput(i, PlayMode.Solo, false)).ShouldAdvanceTick) clock.Advance();
        }
        Assert.Equal(3, clock.Current);
    }

    [Theory]
    [InlineData(PlayMode.OnlineHost)]
    [InlineData(PlayMode.OnlineGuest)]
    public void Online_OverlayNeverStopsTickNorCountsAsVote(PlayMode mode)
    {
        foreach (bool open in new[] { true, false })
        {
            var d = PausePolicy.Decide(new PauseInput(5, mode, open));
            Assert.True(d.ShouldAdvanceTick);
            Assert.False(d.OverlayCountsAsVote);
            Assert.Equal(open, d.OverlayVisible);
        }
    }

    [Fact]
    public void Solo_OverlayDoesNotCountAsVote()
    {
        Assert.False(PausePolicy.Decide(new PauseInput(0, PlayMode.Solo, true)).OverlayCountsAsVote);
    }

    [Fact]
    public void ModeSwitchWhilePaused_TakesEffectOnNextTick_WithoutLosingPauseState()
    {
        var seq = new[]
        {
            new PauseInput(0, PlayMode.Solo, true),
            new PauseInput(1, PlayMode.Solo, true),
            new PauseInput(2, PlayMode.OnlineHost, true),   // guest joined
            new PauseInput(3, PlayMode.OnlineHost, true),
            new PauseInput(4, PlayMode.Solo, true),         // guest left
        };
        bool[] expected = { false, false, true, true, false };
        for (int i = 0; i < seq.Length; i++)
            Assert.Equal(expected[i], PausePolicy.Decide(seq[i]).ShouldAdvanceTick);
    }

    private static PauseInput[] Sequence()
    {
        var list = new List<PauseInput>();
        var modes = new[] { PlayMode.Solo, PlayMode.OnlineHost, PlayMode.OnlineGuest };
        for (int t = 0; t < 300; t++)
            list.Add(new PauseInput(t, modes[(t / 7) % 3], (t / 5) % 2 == 0));
        return list.ToArray();
    }

    [Fact]
    public void Determinism_SameSequenceSameDecisionsAndHash()
    {
        var a = Sequence();
        var b = Sequence();
        for (int i = 0; i < a.Length; i++)
            Assert.Equal(PausePolicy.Decide(a[i]), PausePolicy.Decide(b[i]));
        var hashA = PausePolicy.HashDecisions(a);
        var hashB = PausePolicy.HashDecisions(b);
        var hashARepeat = PausePolicy.HashDecisions(a);
        Assert.Equal(hashA, hashB);
        Assert.Equal(hashA, hashARepeat);
    }

    [Fact]
    public void Hash_ChangesWhenSequenceChanges()
    {
        var a = Sequence();
        var b = Sequence();
        b[10] = new PauseInput(10, PlayMode.Solo, !b[10].OverlayOpen);
        Assert.NotEqual(PausePolicy.HashDecisions(a), PausePolicy.HashDecisions(b));
    }
}
