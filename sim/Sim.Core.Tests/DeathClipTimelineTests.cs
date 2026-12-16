using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

public class DeathClipTimelineTests
{
    private const long Start = 1000;

    [Fact]
    public void DefaultsMatchKilltestSpecInTicks()
    {
        var timeline = new DeathClipTimeline();
        Assert.Equal(105, timeline.TotalMaxTicks);   // 3.5 s
        Assert.Equal(15, timeline.SkipAfterTicks);   // 0.5 s
        Assert.Equal(30, timeline.CardTicks);        // 1.0 s
        Assert.Equal(18, timeline.ImpactMaxTicks);   // 0.6 s
        Assert.Equal(45, timeline.CauseReadableMaxTicks); // 1.5 s
        Assert.Equal(3.5 * SimTick.Hz, timeline.TotalMaxTicks);
    }

    [Fact]
    public void ConstructorRejectsBlocksLongerThanTotal()
    {
        var error = Assert.Throws<ArgumentException>(() =>
            new DeathClipTimeline(totalMaxSeconds: 3.0, cardSeconds: 1.0, impactMaxSeconds: 0.6,
                causeReadableMaxSeconds: 1.5));
        Assert.Contains("impact_max_s + cause_readable_max_s + card_s", error.Message);
        Assert.Contains("total_max_s", error.Message);

        // Exactly at the budget is allowed.
        var exact = new DeathClipTimeline(totalMaxSeconds: 3.1, cardSeconds: 1.0, impactMaxSeconds: 0.6,
            causeReadableMaxSeconds: 1.5);
        Assert.Equal(93, exact.TotalMaxTicks);
    }

    [Theory]
    [InlineData(0.0, 0.5)]       // zero total
    [InlineData(3.5, 3.5)]       // skip not before the end
    [InlineData(3.5, -0.1)]      // negative skip
    [InlineData(double.NaN, 0.5)]
    [InlineData(double.PositiveInfinity, 0.5)]
    public void ConstructorRejectsInvalidTotalsAndSkip(double total, double skip)
    {
        Assert.ThrowsAny<ArgumentException>(() => new DeathClipTimeline(total, skip, 0.1, 0.1, 0.1));
    }

    [Fact]
    public void SkipBeforeSkipAfterIsRejectedAndAfterIsAccepted()
    {
        var playback = new DeathClipTimeline().Start(DeathCause.Crush, Start, isLocalVictim: true);
        Assert.False(playback.CanSkip(Start));
        Assert.Equal(DeathClipEvent.None, playback.Skip(Start));
        Assert.Equal(DeathClipEvent.None, playback.Skip(Start + 14));
        Assert.False(playback.IsFinished);
        Assert.True(playback.CanSkip(Start + 15));
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, playback.Skip(Start + 15));
        Assert.True(playback.IsFinished);
        Assert.True(playback.WasSkipped);
        Assert.Equal(Start + 15, playback.FinishedTick);
        Assert.False(playback.CanSkip(Start + 16));
    }

    [Fact]
    public void ClipWithoutSkipEndsExactlyAtTotalMax()
    {
        var playback = new DeathClipTimeline().Start(DeathCause.ElectricFence, Start, isLocalVictim: true);
        for (long tick = Start; tick < Start + 105; tick++)
            Assert.Equal(DeathClipEvent.None, playback.Update(tick));
        Assert.False(playback.IsFinished);
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, playback.Update(Start + 105));
        Assert.True(playback.IsFinished);
        Assert.False(playback.WasSkipped);
        Assert.Equal(Start + 105, playback.FinishedTick);
        Assert.Equal(Start + 105, playback.EndTick);
    }

    [Fact]
    public void SkipAndEndGiveTheSameSingleEvent()
    {
        var timeline = new DeathClipTimeline();
        var skipped = timeline.Start(DeathCause.Fight, Start, isLocalVictim: true);
        var watched = timeline.Start(DeathCause.Fight, Start, isLocalVictim: true);

        var skipEvents = new[]
        {
            skipped.Skip(Start + 20), skipped.Skip(Start + 21), skipped.Update(Start + 22),
            skipped.Update(Start + 105), skipped.Skip(Start + 200), skipped.Update(Start + 300),
        };
        var endEvents = Enumerable.Range(0, 300)
            .Select(i => watched.Update(Start + i))
            .Concat(new[] { watched.Skip(Start + 300), watched.Skip(Start + 301) })
            .ToArray();

        Assert.Equal(new[] { DeathClipEvent.ProceedToSiblingChoice },
            skipEvents.Where(e => e != DeathClipEvent.None).ToArray());
        Assert.Equal(new[] { DeathClipEvent.ProceedToSiblingChoice },
            endEvents.Where(e => e != DeathClipEvent.None).ToArray());
    }

    [Fact]
    public void SkipAfterEndIsIdempotentAndCountsAsEnd()
    {
        var playback = new DeathClipTimeline().Start(DeathCause.Crush, Start, isLocalVictim: true);
        // The host missed the end tick; the first call past the end still yields exactly one event.
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, playback.Skip(Start + 500));
        Assert.False(playback.WasSkipped);
        Assert.Equal(Start + 105, playback.FinishedTick);
        Assert.Equal(DeathClipEvent.None, playback.Skip(Start + 501));
        Assert.Equal(DeathClipEvent.None, playback.Update(Start + 502));
    }

    [Fact]
    public void SkipIsOnlyForTheDeadPlayerAndDoesNotAffectPartner()
    {
        var timeline = new DeathClipTimeline();
        var victim = timeline.Start(DeathCause.ElectricFence, Start, isLocalVictim: true);
        var partner = timeline.Start(DeathCause.ElectricFence, Start, isLocalVictim: false);

        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, victim.Skip(Start + 15));

        Assert.False(partner.CanSkip(Start + 15));
        Assert.Equal(DeathClipEvent.None, partner.Skip(Start + 15));
        Assert.Equal(DeathClipEvent.None, partner.Skip(Start + 50));
        for (long tick = Start; tick < Start + 105; tick++)
            Assert.Equal(DeathClipEvent.None, partner.Update(tick));
        Assert.False(partner.IsFinished);
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, partner.Update(Start + 105));
        Assert.False(partner.WasSkipped);
    }

    [Fact]
    public void TicksBeforeStartAreRejected()
    {
        var playback = new DeathClipTimeline().Start(DeathCause.Crush, Start, isLocalVictim: true);
        Assert.Throws<ArgumentOutOfRangeException>(() => playback.Update(Start - 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => playback.Skip(Start - 1));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new DeathClipTimeline().Start(DeathCause.Crush, -1, isLocalVictim: true));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new DeathClipTimeline().Start((DeathCause)99, Start, isLocalVictim: true));
    }

    [Fact]
    public void DeathCauseHasExactlyTheThreeM3CausesFromExampleJson()
    {
        Assert.Equal(3, Enum.GetValues(typeof(DeathCause)).Length);
        Assert.Equal(new[] { DeathCause.ElectricFence, DeathCause.Crush, DeathCause.Fight }, DeathCauses.All);

        string path = Path.Combine(RepoPaths.Root, "tools", "anim", "deathclip", "death_causes.example.json");
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        var expected = doc.RootElement.GetProperty("causes").EnumerateArray().Select(e => e.GetString()).ToArray();

        Assert.Equal(expected, DeathCauses.All.Select(DeathCauses.ToId).ToArray());
        foreach (var cause in DeathCauses.All)
        {
            Assert.True(DeathCauses.TryParse(DeathCauses.ToId(cause), out var parsed));
            Assert.Equal(cause, parsed);
        }
        Assert.False(DeathCauses.TryParse("capture", out _));
        Assert.False(DeathCauses.TryParse("Crush", out _));
        Assert.Throws<ArgumentOutOfRangeException>(() => DeathCauses.ToId((DeathCause)3));
    }

    [Fact]
    public void TotalMaxBetweenTicksNeverExceedsLimit()
    {
        var timeline = new DeathClipTimeline(totalMaxSeconds: 3.52);
        Assert.Equal(105, timeline.TotalMaxTicks);
        Assert.True(timeline.TotalMaxTicks * SimTick.SecondsPerTick <= 3.52);
    }

    [Fact]
    public void SkipAfterBetweenTicksIsNotEarlierThanThreshold()
    {
        var timeline = new DeathClipTimeline(skipAfterSeconds: 0.51);
        Assert.Equal(16, timeline.SkipAfterTicks);
        var playback = timeline.Start(DeathCause.Crush, 0, isLocalVictim: true);
        Assert.Equal(DeathClipEvent.None, playback.Skip(15));
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, playback.Skip(16));
    }

    [Fact]
    public void BlocksExceedingTotalInSecondsAreRejectedEvenWhenTicksMatch()
    {
        Assert.Throws<ArgumentException>(() => new DeathClipTimeline(totalMaxSeconds: 3.09));
        // Exactly equal sums are accepted despite floating-point representation.
        var ok = new DeathClipTimeline(totalMaxSeconds: 3.1, cardSeconds: 1.0, impactMaxSeconds: 0.6, causeReadableMaxSeconds: 1.5);
        Assert.Equal(93, ok.TotalMaxTicks);
    }
}
