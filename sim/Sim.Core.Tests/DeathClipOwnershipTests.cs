using System;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class DeathClipOwnershipTests
{
    private static readonly DeathClipKey A = new DeathClipKey(0, 1);
    private static readonly DeathClipKey B = new DeathClipKey(1, 1);

    private static (DeathClipOwnership own, int skipAt, int total) Setup()
    {
        var t = new DeathClipTimeline();
        return (new DeathClipOwnership(t), (int)t.SkipAfterTicks, (int)t.TotalMaxTicks);
    }

    [Fact]
    public void SkipOfFirstFinishesOnlyFirstSecondRunsToEnd()
    {
        var (own, skipAt, total) = Setup();
        own.Start(A, DeathCause.Crush, 100, true);
        own.Start(B, DeathCause.Crush, 110, true);

        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, own.Skip(A, 100 + skipAt));
        Assert.False(own.IsActive(A));
        Assert.True(own.IsActive(B));
        Assert.Empty(own.Update(110 + total - 1));

        var events = own.Update(110 + total);
        Assert.Single(events);
        Assert.Equal(B, events[0].Key);
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, events[0].Event);
        Assert.Empty(own.Update(110 + total + 50));
        Assert.Equal(0, own.ActiveCount);
    }

    [Fact]
    public void EarlyForeignAndLateSkipsChangeNothing()
    {
        var (own, skipAt, total) = Setup();
        var previous = new DeathClipKey(0, 1);
        var current = new DeathClipKey(0, 2);
        own.Start(previous, DeathCause.Crush, 0, true);
        Assert.Equal(DeathClipEvent.ProceedToSiblingChoice, own.Skip(previous, skipAt));
        own.Start(current, DeathCause.Crush, 200, true);

        // Late skip of the previous episode of the same slot.
        Assert.Equal(DeathClipEvent.None, own.Skip(previous, 200 + skipAt));
        // Early skip of the current episode.
        Assert.Equal(DeathClipEvent.None, own.Skip(current, 200 + skipAt - 1));
        // Foreign slot and unknown episode.
        Assert.Equal(DeathClipEvent.None, own.Skip(new DeathClipKey(1, 2), 200 + skipAt));
        Assert.Equal(DeathClipEvent.None, own.Skip(new DeathClipKey(0, 3), 200 + skipAt));

        Assert.True(own.IsActive(current));
        Assert.Equal(1, own.ActiveCount);
        Assert.Single(own.Update(200 + total));
    }

    [Fact]
    public void NonVictimSkipIsRejectedAndEpisodeIdCannotBeReused()
    {
        var (own, skipAt, _) = Setup();
        own.Start(A, DeathCause.Crush, 0, false);
        Assert.Equal(DeathClipEvent.None, own.Skip(A, skipAt));
        Assert.True(own.IsActive(A));
        Assert.Throws<ArgumentException>(() => own.Start(A, DeathCause.Crush, 5, true));
    }

    [Fact]
    public void ExampleIsDeterministic()
    {
        string Run()
        {
            var (own, skipAt, total) = Setup();
            own.Start(A, DeathCause.Crush, 100, true);
            own.Start(B, DeathCause.Crush, 105, true);
            var log = new System.Collections.Generic.List<string>
            {
                own.Skip(B, 105 + skipAt).ToString(),
                own.Skip(A, 100 + skipAt - 1).ToString(),
            };
            log.AddRange(own.Update(100 + total).Select(e => $"{e.Key.Slot}:{e.Key.EpisodeId}:{e.Event}"));
            log.Add(own.Skip(A, 100 + total + 3).ToString());
            return string.Join("|", log);
        }

        Assert.Equal(Run(), Run());
        Assert.Equal("ProceedToSiblingChoice|None|0:1:ProceedToSiblingChoice|None", Run());
    }

    [Fact]
    public void StartReturnsReadOnlySnapshotAndFinishRemovesEntryWithOneEvent()
    {
        var (own, skipAt, total) = Setup();
        var snapshot = own.Start(A, DeathCause.Crush, 100, true);

        Assert.Equal(100, snapshot.StartTick);
        Assert.Equal(100 + total, snapshot.EndTick);
        Assert.Equal(100 + skipAt, snapshot.SkipAvailableTick);
        Assert.True(snapshot.IsLocalVictim);
        Assert.Equal(DeathCause.Crush, snapshot.Cause);

        // No way to drive the playback from outside: no Update/Skip and no DeathClipPlayback exposed.
        Assert.NotEqual(typeof(DeathClipPlayback), typeof(DeathClipSnapshot));
        Assert.DoesNotContain(typeof(DeathClipSnapshot).GetMethods(), m => m.Name == "Update" || m.Name == "Skip");
        Assert.DoesNotContain(typeof(DeathClipSnapshot).GetProperties(), p => p.PropertyType == typeof(DeathClipPlayback));

        var events = own.Update(100 + total);
        Assert.Single(events);
        Assert.Equal(A, events[0].Key);
        Assert.False(own.IsActive(A));
        Assert.Equal(0, own.ActiveCount);
        Assert.Empty(own.Update(100 + total + 1));
        Assert.Equal(DeathClipEvent.None, own.Skip(A, 100 + total + 1));
    }
}
