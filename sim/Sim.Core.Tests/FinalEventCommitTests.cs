using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class FinalEventCommitTests
{
    private static FinalEventId Id(string pig = "pig-1", string outcome = "escaped") =>
        FinalEventId.Create("farm-1", "run-1", pig, outcome);

    private static Dictionary<string, long> Found(params (string id, long xp)[] items)
    {
        var d = new Dictionary<string, long>();
        foreach (var (id, xp) in items) d[id] = xp;
        return d;
    }

    [Theory]
    [InlineData("", "r", "p", "o")]
    [InlineData("f", " ", "p", "o")]
    [InlineData("f", "r", null, "o")]
    [InlineData("f", "r", "p", "")]
    public void EmptyFieldsAreRejected(string? farm, string? run, string? pig, string? outcome)
    {
        Assert.False(FinalEventId.TryCreate(farm, run, pig, outcome, out var id));
        Assert.Null(id);
        Assert.Throws<ArgumentException>(() => FinalEventId.Create(farm!, run!, pig!, outcome!));
    }

    [Fact]
    public void CanonicalEncodingIsLengthPrefixedAndUnambiguous()
    {
        var a = FinalEventId.Create("ab", "c", "p", "o");
        var b = FinalEventId.Create("a", "bc", "p", "o");
        Assert.NotEqual(a, b);
        Assert.NotEqual(a.ToCanonicalBytes(), b.ToCanonicalBytes());
        Assert.Equal(FinalEventId.Create("ab", "c", "p", "o"), a);
        Assert.Equal(a.GetHashCode(), FinalEventId.Create("ab", "c", "p", "o").GetHashCode());
        var bytes = FinalEventId.Create("f", "r", "p", "é").ToCanonicalBytes();
        Assert.Equal(new byte[] { 1, 0, 0, 0, 1, 0, 0, 0, (byte)'f', 1, 0, 0, 0, (byte)'r', 1, 0, 0, 0, (byte)'p',
            2, 0, 0, 0, 0xC3, 0xA9 }, bytes);
    }

    [Fact]
    public void ReplayIsIdempotentAndReturnsStoredResult()
    {
        var log = new FinalEventCommitLog();
        var first = log.Commit(Id(), 120, Found(("d1", 5), ("d2", 7)));
        Assert.Equal(FinalEventCommitStatus.Committed, first.Status);
        Assert.Equal(120, first.ScoreAdded);
        Assert.Equal(12, first.DeltaXp);
        Assert.Equal(2, first.NewDiscoveryCount);

        var replay = log.Commit(Id(), 999, Found(("d3", 100)));
        Assert.Equal(FinalEventCommitStatus.Duplicate, replay.Status);
        Assert.Equal(0, replay.ScoreAdded);
        Assert.Equal(0, replay.DeltaXp);
        Assert.Equal(0, replay.NewDiscoveryCount);
        Assert.Same(first.Record, replay.Record);
        Assert.Equal(120, log.Profile.Score);
        Assert.Equal(12, log.Profile.Xp);
        Assert.DoesNotContain("d3", log.Profile.Discoveries);
    }

    [Fact]
    public void OtherOutcomeForSamePigConflictsWithoutAward()
    {
        var log = new FinalEventCommitLog();
        log.Commit(Id(), 50);
        var conflict = log.Commit(Id(outcome: "died"), 80, Found(("d9", 4)));
        Assert.Equal(FinalEventCommitStatus.Conflict, conflict.Status);
        Assert.Equal(0, conflict.ScoreAdded);
        Assert.Equal(50, log.Profile.Score);
        Assert.Empty(log.Profile.Discoveries);
    }

    [Fact]
    public void SiblingsArePaidSeparately()
    {
        var log = new FinalEventCommitLog();
        Assert.Equal(FinalEventCommitStatus.Committed, log.Commit(Id("pig-1", "died"), 30).Status);
        Assert.Equal(FinalEventCommitStatus.Committed, log.Commit(Id("pig-2", "died"), 40).Status);
        Assert.Equal(70, log.Profile.Score);
    }

    [Fact]
    public void KnownDiscoveryGivesNoXpButScoreIsPaidOnce()
    {
        var log = new FinalEventCommitLog();
        log.Commit(Id("pig-1"), 10, Found(("d1", 5)));
        var second = log.Commit(Id("pig-2"), 20, Found(("d1", 5), ("d2", 3)));
        Assert.Equal(3, second.DeltaXp);
        Assert.Equal(20, second.ScoreAdded);
        Assert.Equal(8, log.Profile.Xp);
        Assert.Equal(30, log.Profile.Score);
    }

    [Fact]
    public void FailureBeforePublicationRollsBackEverything()
    {
        var log = new FinalEventCommitLog();
        var before = log.Profile;
        var failed = log.Commit(Id(), 100, Found(("d1", 5)), new[] { "guest-a" },
            _ => throw new InvalidOperationException("disk"));
        Assert.Equal(FinalEventCommitStatus.Rejected, failed.Status);
        Assert.Same(before, log.Profile);
        Assert.Equal(0, log.Profile.Score);
        Assert.Equal(0, log.Profile.Xp);
        Assert.Empty(log.Profile.Discoveries);
        Assert.Empty(log.Profile.CommittedEvents);
        Assert.Empty(log.Profile.Deliveries);

        var retry = log.Commit(Id(), 100, Found(("d1", 5)), new[] { "guest-a" });
        Assert.Equal(FinalEventCommitStatus.Committed, retry.Status);
        Assert.Equal(100, log.Profile.Score);
    }

    [Fact]
    public void InvalidInputIsRejectedWithoutChange()
    {
        var log = new FinalEventCommitLog();
        Assert.Equal(FinalEventCommitStatus.Rejected, log.Commit(Id(), -1).Status);
        Assert.Equal(FinalEventCommitStatus.Rejected, log.Commit(Id(), 1, null, new[] { "" }).Status);
        Assert.Empty(log.Profile.CommittedEvents);
    }

    [Fact]
    public void GuestAckIsIdempotentPerEventAndGuest()
    {
        var log = new FinalEventCommitLog();
        var id = Id();
        log.Commit(id, 10, null, new[] { "guest-a", "guest-b", "guest-a" });
        Assert.Equal(2, log.Profile.Deliveries.Count);

        Assert.False(log.AcknowledgeGuest(id, "guest-c"));
        Assert.True(log.AcknowledgeGuest(id, "guest-a"));
        Assert.False(log.AcknowledgeGuest(id, "guest-a"));
        Assert.Single(log.Profile.Deliveries);
        Assert.Equal("guest-b", log.Profile.Deliveries[0].StableGuestProfileId);
        Assert.Equal(10, log.Profile.Score);
    }

    [Fact]
    public void ReplayDoesNotRequeueAckedDeliveries()
    {
        var log = new FinalEventCommitLog();
        var id = Id();
        log.Commit(id, 10, null, new[] { "guest-a" });
        log.AcknowledgeGuest(id, "guest-a");
        log.Commit(id, 10, null, new[] { "guest-a" });
        Assert.Empty(log.Profile.Deliveries);
    }
}
