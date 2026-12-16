using System;
using Xunit;

namespace Sim.Core.Tests;

public class SafeJoinGateTests
{
    private const ulong GuestA = 100UL;
    private const ulong GuestB = 200UL;
    private const ulong GuestC = 300UL;

    [Fact]
    public void Defaults_MatchKilltestSpecAndContract()
    {
        // killtest-spec section 6: coop.safe_join_wait_max_s = 10;
        // netcode-contract-v1.json: connection.safeJoinWaitMaxSeconds = 10.
        Assert.Equal(10, SafeJoinGate.DefaultSafeJoinWaitMaxSeconds);
        Assert.Equal(300L, SafeJoinGate.DefaultMaxWaitTicks);

        var gate = new SafeJoinGate();
        Assert.Equal(300L, gate.MaxWaitTicks);
        Assert.Equal(SafeJoinTimeoutPolicy.Admit, gate.TimeoutPolicy);
        Assert.Equal(0, gate.PendingCount);
    }

    [Theory]
    [InlineData(JoinUnsafeFlags.Chase)]
    [InlineData(JoinUnsafeFlags.DeathClip)]
    [InlineData(JoinUnsafeFlags.Vote)]
    [InlineData(JoinUnsafeFlags.NightSave)]
    [InlineData(JoinUnsafeFlags.StageTransition)]
    [InlineData(JoinUnsafeFlags.Chase | JoinUnsafeFlags.Vote)]
    public void UnsafeState_DefersJoin_FirstSafeTickAdmits(JoinUnsafeFlags unsafeFlags)
    {
        var gate = new SafeJoinGate();

        var requested = gate.Request(GuestA, requestTick: 1000, freeSiblingCount: 3);
        Assert.Equal(SafeJoinStatus.Waiting, requested.Status);
        Assert.Equal(SafeJoinReason.None, requested.Reason);
        Assert.Equal(3, requested.FreeSlots);

        for (long tick = 1000; tick < 1050; tick++)
        {
            Assert.Empty(gate.Tick(tick, unsafeFlags, freeSiblingCount: 3));
            Assert.True(gate.IsPending(GuestA));
        }

        var resolved = gate.Tick(1050, JoinUnsafeFlags.None, freeSiblingCount: 3);
        var only = Assert.Single(resolved);
        Assert.Equal(GuestA, only.PeerId);
        Assert.Equal(SafeJoinStatus.Admitted, only.Decision.Status);
        Assert.Equal(SafeJoinReason.SafeMoment, only.Decision.Reason);
        Assert.True(only.Decision.RequiresSiblingChoice);
        Assert.Equal(50L, only.Decision.WaitedTicks);
        Assert.False(gate.IsPending(GuestA));
        Assert.Equal(0, gate.PendingCount);
    }

    [Fact]
    public void SafeStateOnRequestTick_AdmitsOnSameTick()
    {
        var gate = new SafeJoinGate();
        gate.Request(GuestA, requestTick: 7, freeSiblingCount: 2);

        var only = Assert.Single(gate.Tick(7, JoinUnsafeFlags.None, freeSiblingCount: 2));
        Assert.Equal(SafeJoinStatus.Admitted, only.Decision.Status);
        Assert.Equal(SafeJoinReason.SafeMoment, only.Decision.Reason);
        Assert.Equal(0L, only.Decision.WaitedTicks);
    }

    [Theory]
    [InlineData(SafeJoinTimeoutPolicy.Admit, SafeJoinStatus.Admitted)]
    [InlineData(SafeJoinTimeoutPolicy.Reject, SafeJoinStatus.Rejected)]
    public void Wait300Ticks_EndsExactlyAtThreshold_WithTimeoutPolicy(
        SafeJoinTimeoutPolicy policy, SafeJoinStatus expectedStatus)
    {
        var gate = new SafeJoinGate(SafeJoinGate.DefaultMaxWaitTicks, policy);
        const long start = 500;
        gate.Request(GuestA, start, freeSiblingCount: 3);

        for (long tick = start; tick < start + 300; tick++)
            Assert.Empty(gate.Tick(tick, JoinUnsafeFlags.Chase, freeSiblingCount: 3));
        Assert.True(gate.IsPending(GuestA));

        var only = Assert.Single(gate.Tick(start + 300, JoinUnsafeFlags.Chase, freeSiblingCount: 3));
        Assert.Equal(GuestA, only.PeerId);
        Assert.Equal(expectedStatus, only.Decision.Status);
        Assert.Equal(SafeJoinReason.Timeout, only.Decision.Reason);
        Assert.Equal(300L, only.Decision.WaitedTicks);
        Assert.Equal(policy == SafeJoinTimeoutPolicy.Admit, only.Decision.RequiresSiblingChoice);
        Assert.False(gate.IsPending(GuestA));
    }

    [Fact]
    public void EmptyPool_RejectsImmediatelyWithNoFreeSiblings()
    {
        var gate = new SafeJoinGate();

        var decision = gate.Request(GuestA, requestTick: 10, freeSiblingCount: 0);

        Assert.Equal(SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, decision.Reason);
        Assert.Equal(0, decision.FreeSlots);
        Assert.Equal(0L, decision.WaitedTicks);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.False(gate.IsPending(GuestA));
        Assert.Equal(0, gate.PendingCount);
    }

    [Fact]
    public void PoolDrainedWhileWaiting_RejectsWithNoFreeSiblings()
    {
        var gate = new SafeJoinGate();
        gate.Request(GuestA, 0, freeSiblingCount: 1);
        Assert.Empty(gate.Tick(0, JoinUnsafeFlags.DeathClip, freeSiblingCount: 1));

        var only = Assert.Single(gate.Tick(1, JoinUnsafeFlags.None, freeSiblingCount: 0));
        Assert.Equal(SafeJoinStatus.Rejected, only.Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, only.Decision.Reason);
    }

    [Theory]
    [InlineData(SafeJoinTimeoutPolicy.Admit, SafeJoinStatus.Admitted)]
    [InlineData(SafeJoinTimeoutPolicy.Reject, SafeJoinStatus.Rejected)]
    public void FlagsClearedExactlyOnThresholdTick_TimeoutWinsOverSafeMoment(
        SafeJoinTimeoutPolicy policy, SafeJoinStatus expectedStatus)
    {
        var gate = new SafeJoinGate(300, policy);
        gate.Request(GuestA, 0, freeSiblingCount: 2);

        for (long tick = 0; tick < 300; tick++)
            Assert.Empty(gate.Tick(tick, JoinUnsafeFlags.Chase, freeSiblingCount: 2));

        var only = Assert.Single(gate.Tick(300, JoinUnsafeFlags.None, freeSiblingCount: 2));
        Assert.Equal(expectedStatus, only.Decision.Status);
        Assert.Equal(SafeJoinReason.Timeout, only.Decision.Reason);
        Assert.Equal(300L, only.Decision.WaitedTicks);
    }

    [Theory]
    [InlineData(SafeJoinTimeoutPolicy.Admit)]
    [InlineData(SafeJoinTimeoutPolicy.Reject)]
    public void PoolDrainedOnUnsafeTick_RejectsWithNoFreeSiblings_NotTimeout(SafeJoinTimeoutPolicy policy)
    {
        var gate = new SafeJoinGate(300, policy);
        gate.Request(GuestA, 0, freeSiblingCount: 1);

        var early = Assert.Single(gate.Tick(5, JoinUnsafeFlags.Chase, freeSiblingCount: 0));
        Assert.Equal(SafeJoinStatus.Rejected, early.Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, early.Decision.Reason);

        gate.Request(GuestB, 10, freeSiblingCount: 1);
        var atThreshold = Assert.Single(gate.Tick(310, JoinUnsafeFlags.Chase, freeSiblingCount: 0));
        Assert.Equal(SafeJoinStatus.Rejected, atThreshold.Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, atThreshold.Decision.Reason);
        Assert.Equal(0, gate.PendingCount);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(3)]
    [InlineData(6)]
    public void FreeSlots_EqualsPoolSize(int poolSize)
    {
        Assert.Equal(poolSize, SafeJoinGate.FreeSlots(poolSize));

        var gate = new SafeJoinGate();
        Assert.Equal(poolSize, gate.Request(GuestA, 0, poolSize).FreeSlots);
    }

    [Fact]
    public void ReturningGuestWithLiveNpc_PassesWithoutWaitAndWithoutChoice()
    {
        var gate = new SafeJoinGate();

        // Even an unsafe moment and an empty pool do not hold back the guest's own living pig.
        var decision = gate.Request(GuestA, requestTick: 42, freeSiblingCount: 0, returningToLiveNpc: true);

        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.Equal(0L, decision.WaitedTicks);
        Assert.False(gate.IsPending(GuestA));
    }

    [Fact]
    public void TwoGuests_ServedInRequestOrder_RepeatRequestIsIdempotent()
    {
        var gate = new SafeJoinGate();

        gate.Request(GuestB, requestTick: 10, freeSiblingCount: 3);
        gate.Request(GuestA, requestTick: 12, freeSiblingCount: 3);
        Assert.Equal(2, gate.PendingCount);

        // Repeat request of B later must not reset its wait or move it in the queue.
        var repeat = gate.Request(GuestB, requestTick: 20, freeSiblingCount: 3);
        Assert.Equal(SafeJoinStatus.Waiting, repeat.Status);
        Assert.Equal(10L, repeat.WaitedTicks);
        Assert.Equal(2, gate.PendingCount);

        var resolved = gate.Tick(25, JoinUnsafeFlags.None, freeSiblingCount: 3);
        Assert.Equal(2, resolved.Count);
        Assert.Equal(GuestB, resolved[0].PeerId);
        Assert.Equal(15L, resolved[0].Decision.WaitedTicks);
        Assert.Equal(GuestA, resolved[1].PeerId);
        Assert.Equal(13L, resolved[1].Decision.WaitedTicks);
        Assert.Equal(3, resolved[0].Decision.FreeSlots);
        Assert.Equal(2, resolved[1].Decision.FreeSlots);
    }

    [Fact]
    public void TwoGuests_OneFreeSibling_FirstAdmittedSecondRejected()
    {
        var gate = new SafeJoinGate();
        gate.Request(GuestA, 0, freeSiblingCount: 1);
        gate.Request(GuestB, 1, freeSiblingCount: 1);

        var resolved = gate.Tick(2, JoinUnsafeFlags.None, freeSiblingCount: 1);
        Assert.Equal(2, resolved.Count);
        Assert.Equal(GuestA, resolved[0].PeerId);
        Assert.Equal(SafeJoinStatus.Admitted, resolved[0].Decision.Status);
        Assert.Equal(GuestB, resolved[1].PeerId);
        Assert.Equal(SafeJoinStatus.Rejected, resolved[1].Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, resolved[1].Decision.Reason);
    }

    [Fact]
    public void TimeoutIsPerGuest_LaterGuestKeepsWaiting()
    {
        var gate = new SafeJoinGate(maxWaitTicks: 300, SafeJoinTimeoutPolicy.Admit);
        gate.Request(GuestA, 0, 3);
        gate.Request(GuestB, 100, 3);

        var first = Assert.Single(gate.Tick(300, JoinUnsafeFlags.Vote, 3));
        Assert.Equal(GuestA, first.PeerId);
        Assert.True(gate.IsPending(GuestB));

        Assert.Empty(gate.Tick(399, JoinUnsafeFlags.Vote, 2));
        var second = Assert.Single(gate.Tick(400, JoinUnsafeFlags.Vote, 2));
        Assert.Equal(GuestB, second.PeerId);
        Assert.Equal(SafeJoinReason.Timeout, second.Decision.Reason);
    }

    [Fact]
    public void Cancel_RemovesWaitingGuest()
    {
        var gate = new SafeJoinGate();
        gate.Request(GuestA, 0, 2);

        Assert.True(gate.Cancel(GuestA));
        Assert.False(gate.Cancel(GuestA));
        Assert.False(gate.IsPending(GuestA));
        Assert.Empty(gate.Tick(1, JoinUnsafeFlags.None, 2));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(4)]
    public void PlayerCounts_AllGuestsAdmittedAtFirstSafeTick(int players)
    {
        // Host plus (players - 1) guests; pool sized by the RA-9 floor (at least the player count).
        int guests = players - 1;
        int pool = players;
        var gate = new SafeJoinGate();
        var peers = new[] { GuestA, GuestB, GuestC };

        for (int i = 0; i < guests; i++)
        {
            var decision = gate.Request(peers[i], requestTick: i, freeSiblingCount: pool);
            Assert.Equal(SafeJoinStatus.Waiting, decision.Status);
            Assert.Equal(pool, decision.FreeSlots);
        }

        Assert.Equal(guests, gate.PendingCount);
        Assert.Empty(gate.Tick(5, JoinUnsafeFlags.NightSave, pool));

        var resolved = gate.Tick(6, JoinUnsafeFlags.None, pool);
        Assert.Equal(guests, resolved.Count);
        for (int i = 0; i < guests; i++)
        {
            Assert.Equal(peers[i], resolved[i].PeerId);
            Assert.Equal(SafeJoinStatus.Admitted, resolved[i].Decision.Status);
            Assert.Equal(pool - i, resolved[i].Decision.FreeSlots);
        }

        Assert.Equal(0, gate.PendingCount);
    }

    [Fact]
    public void Tick_IsDeterministicAcrossRuns()
    {
        string Run()
        {
            var gate = new SafeJoinGate(maxWaitTicks: 30, SafeJoinTimeoutPolicy.Reject);
            var log = new System.Text.StringBuilder();
            gate.Request(GuestC, 0, 2);
            gate.Request(GuestA, 3, 2);
            gate.Request(GuestB, 5, 2);
            for (long t = 5; t < 60; t++)
            {
                var flags = t < 40 ? JoinUnsafeFlags.Chase : JoinUnsafeFlags.None;
                foreach (var r in gate.Tick(t, flags, 2))
                    log.Append($"{t}:{r.PeerId}:{r.Decision.Status}:{r.Decision.Reason};");
            }
            return log.ToString();
        }

        Assert.Equal(Run(), Run());
        Assert.Equal("30:300:Rejected:Timeout;33:100:Rejected:Timeout;35:200:Rejected:Timeout;", Run());
    }

    [Fact]
    public void InvalidArguments_Throw()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new SafeJoinGate(maxWaitTicks: 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SafeJoinGate(maxWaitTicks: 300, (SafeJoinTimeoutPolicy)99));

        var gate = new SafeJoinGate();
        Assert.Throws<ArgumentOutOfRangeException>(() => gate.Request(GuestA, -1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => gate.Request(GuestA, 0, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => SafeJoinGate.FreeSlots(-1));

        gate.Request(GuestA, 10, 1);
        Assert.Throws<ArgumentOutOfRangeException>(() => gate.Tick(9, JoinUnsafeFlags.None, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => gate.Tick(10, JoinUnsafeFlags.None, -1));
    }
}
