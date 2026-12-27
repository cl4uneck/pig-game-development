using System;
using System.Linq;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class LobbyAdmissionTests
{
    private static (LitterStartCommit, LobbyAdmission) Start(int n,
        SafeJoinTimeoutPolicy policy = SafeJoinTimeoutPolicy.Admit)
    {
        var state = new LitterStartCommit();
        state.Commit(new RngStreams(42), new[] { "large_white" }, n, 1.3f, 8, choiceTimeoutTicks: 2);
        return (state, new LobbyAdmission(state, 1, 3, policy));
    }

    private static void Drop(LobbyAdmission lobby, ulong peer)
    {
        Assert.True(lobby.Leave(peer));
        Assert.False(lobby.Leave(peer));
    }

    [Theory]
    [InlineData(1, 7)]
    [InlineData(2, 6)]
    [InlineData(3, 5)]
    [InlineData(4, 4)]
    public void HostCountsAgainstSessionLimitButNpcPoolIsIndependent(int players, int free)
    {
        var (litter, lobby) = Start(players);
        Assert.Equal(players, lobby.ConnectedCount);
        Assert.False(lobby.Leave(1));
        var request = lobby.Request(5, 0);
        Assert.Equal(free, request.Decision.FreeSlots);
        Assert.Equal(players == 4, request.SessionFull);
        Assert.False(request.Decision.RequiresSiblingChoice);
        var results = lobby.Tick(1, JoinUnsafeFlags.None);
        if (players == 4)
        {
            Assert.Equal(SafeJoinStatus.Rejected, request.Decision.Status);
            Assert.Empty(results);
            Assert.Equal(0, lobby.PendingCount);
        }
        else
        {
            Assert.Equal(SafeJoinStatus.Waiting, request.Decision.Status);
            var decision = Assert.Single(results).Decision;
            Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
            Assert.True(decision.RequiresSiblingChoice);
            Assert.Equal(players + 1, lobby.ConnectedCount);
        }
        Assert.Equal(free, litter.LobbyFreeSlots);
    }

    [Fact]
    public void PoolDepletedDuringWaitReleasesSeatAndKeepsGateReason()
    {
        var (litter, lobby) = Start(3);
        lobby.Request(4, 0);
        foreach (int id in litter.FreePigIds)
            litter.Relay!.ReportPigDeath(id, 1);
        var result = Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None));
        Assert.False(result.SessionFull);
        Assert.Equal(0, result.Decision.FreeSlots);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, result.Decision.Reason);
        var next = lobby.Request(5, 2);
        Assert.False(next.SessionFull);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, next.Decision.Reason);
        Assert.Equal(0, lobby.PendingCount);
        Assert.Equal(3, lobby.ConnectedCount);
    }

    [Fact]
    public void EarlyReturnsValidateAndAdvanceRequestTick()
    {
        var (_, fullLobby) = Start(4);
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(1, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(5, -1));

        Assert.Equal(SafeJoinStatus.Admitted, fullLobby.Request(1, 5).Decision.Status);
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(1, 4));
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(5, 4));

        Assert.True(fullLobby.Request(5, 7).SessionFull);
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(1, 6));
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Request(5, 6));
        Assert.Throws<ArgumentOutOfRangeException>(() => fullLobby.Tick(6, JoinUnsafeFlags.None));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void TwoRealReturnsRaceForOneSeat(bool chose)
    {
        var (state, lobby) = Start(4);
        var relay = state.Relay!;
        var old = relay.GetControlledPigId(3);
        Assert.NotNull(old);
        Drop(lobby, 3);
        Drop(lobby, 4);
        lobby.Request(5, 1);
        Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None)).Decision.Status);
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(5, 1).Outcome);
        if (chose) Assert.True(relay.TrySelectSibling(5, state.FreePigIds.First()));
        Assert.Equal(1, state.JoinableSlots);
        var returning = lobby.Request(3, 2, returningToLiveNpc: true).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, returning.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, returning.Reason);
        Assert.False(returning.RequiresSiblingChoice);
        Assert.True(lobby.Request(4, 2, true).SessionFull);
        Assert.Null(relay.GetControlledPigId(4));
        Assert.Equal(old, relay.GetControlledPigId(3)); // Before confirmation.
        Assert.Equal(0, state.JoinableSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, state.JoinGuest(4, 2).Outcome);
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(3, 2).Outcome);
        Drop(lobby, 3);
        Assert.Equal(1, state.JoinableSlots);
        Assert.Equal(SafeJoinStatus.Admitted, lobby.Request(4, 3, true).Decision.Status);
    }

    [Fact]
    public void WaitingRetryCancelAndImmediateReuse()
    {
        var (state, lobby) = Start(3);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(4, 1).Decision.Status);
        Assert.True(lobby.Request(5, 1).SessionFull);
        Assert.Empty(lobby.Tick(2, JoinUnsafeFlags.Vote));
        Assert.Equal(1L, lobby.Request(4, 2).Decision.WaitedTicks);
        Assert.Equal((3, 1, 1), (lobby.ConnectedCount, lobby.PendingCount, state.JoinableSlots));
        Assert.True(lobby.Cancel(4));
        Assert.False(lobby.Cancel(4));
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 2).Decision.Status);
        Assert.Equal(5UL, Assert.Single(lobby.Tick(3, JoinUnsafeFlags.None)).PeerId);
        Assert.Equal((4, 0), (lobby.ConnectedCount, lobby.PendingCount));
    }

    [Fact]
    public void TickClaimsSeatBeforeAnyJoinGuest()
    {
        var (state, lobby) = Start(3);
        Assert.Equal(5, lobby.Request(4, 1).Decision.FreeSlots);
        var decision = Assert.Single(lobby.Tick(2, JoinUnsafeFlags.None)).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(5, decision.FreeSlots);
        Assert.Equal(5, state.LobbyFreeSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, state.JoinGuest(5, 2).Outcome);
        Assert.True(state.Relay!.IsAwaitingChoice(4));
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(4, 2).Outcome);
    }

    [Fact]
    public void RetryAfterAdmissionReflectsExistingChoiceWithoutRestartingIt()
    {
        var (state, lobby) = Start(3);
        lobby.Request(4, 1);
        Assert.True(Assert.Single(lobby.Tick(2, JoinUnsafeFlags.None)).Decision.RequiresSiblingChoice);
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(4, 2).Outcome);
        var retry = lobby.Request(4, 3).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, retry.Status);
        Assert.True(retry.RequiresSiblingChoice);
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(4, 3).Outcome);
        var positions = state.Relay!.Siblings.ToDictionary(p => p.Id, _ => Vector3.Zero);
        Assert.Empty(state.Relay.AdvanceTick(3, positions));
        Assert.Single(state.Relay.AdvanceTick(4, positions));
        Assert.False(lobby.Request(4, 4).Decision.RequiresSiblingChoice);
        Assert.Equal((4, 0, 0), (state.OccupiedSeats, lobby.PendingCount, state.JoinableSlots));
    }

    [Fact]
    public void ReleaseBeforeConfirmationFreesReservation()
    {
        var (state, lobby) = Start(3);
        lobby.Request(4, 1);
        lobby.Tick(1, JoinUnsafeFlags.None);
        Assert.Equal((4, 0), (state.OccupiedSeats, state.JoinableSlots));
        Assert.False(lobby.Cancel(4));
        Drop(lobby, 4);
        Assert.Equal((3, 1), (state.OccupiedSeats, state.JoinableSlots));
        Assert.False(state.Relay!.IsAwaitingChoice(4));
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 2).Decision.Status);
        Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(3, JoinUnsafeFlags.None)).Decision.Status);
    }

    [Theory]
    [InlineData(SafeJoinTimeoutPolicy.Reject)]
    [InlineData(SafeJoinTimeoutPolicy.Admit)]
    public void TimeoutUsesFirstTickAndOnlyAdmissionReserves(SafeJoinTimeoutPolicy policy)
    {
        var (state, lobby) = Start(3, policy);
        lobby.Request(4, 1);
        Assert.Empty(lobby.Tick(3, JoinUnsafeFlags.Chase));
        Assert.Equal(2L, lobby.Request(4, 3).Decision.WaitedTicks);
        var decision = Assert.Single(lobby.Tick(4, JoinUnsafeFlags.Chase)).Decision;
        Assert.Equal((SafeJoinReason.Timeout, 3L), (decision.Reason, decision.WaitedTicks));
        Assert.Equal(0, lobby.PendingCount);
        bool admit = policy == SafeJoinTimeoutPolicy.Admit;
        Assert.Equal(admit ? SafeJoinStatus.Admitted : SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(admit, state.Relay!.IsAwaitingChoice(4));
        Assert.Equal(admit, lobby.Request(5, 4).SessionFull);
        if (!admit) Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(5, JoinUnsafeFlags.None)).Decision.Status);
    }

    [Fact]
    public void LastNpcReservedAcrossTicksIsNotSessionFull()
    {
        var (state, lobby) = Start(2);
        foreach (int id in state.FreePigIds.Skip(1)) state.Relay!.ReportPigDeath(id, 0);
        Assert.Equal(1, state.JoinableSlots);
        lobby.Request(3, 1);
        Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None)).Decision.Status);
        Assert.Equal(JoinOutcome.AlreadyActive, state.JoinGuest(3, 1).Outcome);
        Assert.Equal((1, 0), (state.LobbyFreeSlots, state.JoinableSlots));
        var next = lobby.Request(4, 2);
        Assert.False(next.SessionFull);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, next.Decision.Reason);
        Assert.Equal(1, next.Decision.FreeSlots);
        Drop(lobby, 3);
        Assert.Equal(1, state.JoinableSlots);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(4, 3).Decision.Status);
    }

    [Fact]
    public void StaleReturnHintMustWait()
    {
        var (state, lobby) = Start(3);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 1, true).Decision.Status);
        Assert.False(state.Relay!.IsAwaitingChoice(5));
        Assert.Empty(lobby.Tick(2, JoinUnsafeFlags.Chase));
        Assert.True(Assert.Single(lobby.Tick(3, JoinUnsafeFlags.None)).Decision.RequiresSiblingChoice);
    }

    [Fact]
    public void CapacityTakenDuringWaitNeverReportsPhantomAdmission()
    {
        var (state, lobby) = Start(3);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(4, 1).Decision.Status);
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinGuest(5, 1).Outcome);
        Assert.Equal(0, state.JoinableSlots);
        var result = Assert.Single(lobby.Tick(2, JoinUnsafeFlags.None));
        Assert.Equal(4UL, result.PeerId);
        Assert.Equal(SafeJoinStatus.Rejected, result.Decision.Status);
        Assert.Equal(5, result.Decision.FreeSlots);
        Assert.Equal(SafeJoinReason.None, result.Decision.Reason);
        Assert.True(result.SessionFull);
        Assert.Equal(1L, result.Decision.WaitedTicks);
        Assert.False(result.Decision.RequiresSiblingChoice);
        Assert.True(lobby.Request(4, 2).SessionFull);
        Assert.False(state.Relay!.IsAwaitingChoice(4));
        Assert.Equal(0, lobby.PendingCount);
    }

    [Fact]
    public void FifoAdmissionCanFillTheSessionBeforeTheNextDecision()
    {
        var (state, lobby) = Start(2);
        lobby.Request(9, 1);
        lobby.Request(7, 1);
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinGuest(5, 1).Outcome);

        var batch = lobby.Tick(2, JoinUnsafeFlags.None);
        Assert.Equal(2, batch.Count);
        Assert.Equal((9UL, SafeJoinStatus.Admitted, false),
            (batch[0].PeerId, batch[0].Decision.Status, batch[0].SessionFull));
        Assert.Equal((7UL, SafeJoinStatus.Rejected, true),
            (batch[1].PeerId, batch[1].Decision.Status, batch[1].SessionFull));
        Assert.Equal(SafeJoinReason.None, batch[1].Decision.Reason);
        Assert.All(batch, x => Assert.Equal(6, x.Decision.FreeSlots));
        Assert.Equal((4, 0), (lobby.ConnectedCount, lobby.PendingCount));
    }

    [Fact]
    public void LastSiblingClaimedInBatchIsNotASessionLimit()
    {
        var (state, lobby) = Start(2);
        lobby.Request(9, 1);
        lobby.Request(7, 1);
        foreach (int id in state.FreePigIds.Skip(1))
            state.Relay!.ReportPigDeath(id, 1);

        var batch = lobby.Tick(2, JoinUnsafeFlags.None);
        Assert.Equal(2, batch.Count);
        Assert.Equal(SafeJoinStatus.Admitted, batch[0].Decision.Status);
        Assert.Equal(SafeJoinStatus.Rejected, batch[1].Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, batch[1].Decision.Reason);
        Assert.Equal(1, batch[1].Decision.FreeSlots);
        Assert.False(batch[1].SessionFull);
        Assert.Equal((3, 0), (lobby.ConnectedCount, lobby.PendingCount));
    }

    [Fact]
    public void FifoBatchKeepsRawNpcCountForBothPendingChoices()
    {
        var (state, lobby) = Start(2);
        lobby.Request(9, 1);
        lobby.Request(7, 1);
        Assert.True(lobby.Request(8, 1).SessionFull);
        var batch = lobby.Tick(2, JoinUnsafeFlags.None);
        Assert.Equal(new ulong[] { 9, 7 }, batch.Select(x => x.PeerId));
        Assert.All(batch, x => Assert.Equal(SafeJoinStatus.Admitted, x.Decision.Status));
        Assert.All(batch, x => Assert.Equal(6, x.Decision.FreeSlots));
        Assert.Equal(6, state.LobbyFreeSlots);
        Assert.Equal((4, 0), (state.OccupiedSeats, state.JoinableSlots));
    }

    [Fact]
    public void HostRemainsCountedAfterEliminationAndGuestDeparture()
    {
        var (state, lobby) = Start(4);
        foreach (int id in state.FreePigIds)
            state.Relay!.ReportPigDeath(id, 0);
        state.Relay!.ReportPigDeath(state.Relay.GetControlledPigId(1)!.Value, 0);
        Assert.True(state.Relay.IsPlayerEliminated(1));
        Assert.Equal(4, lobby.ConnectedCount);
        Assert.False(lobby.Leave(1));
        Drop(lobby, 2);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 1).Decision.Status);
        Assert.True(lobby.Request(6, 1).SessionFull);
        Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None)).Decision.Status);
        Assert.Equal(4, lobby.ConnectedCount);
    }

    [Fact]
    public void LeavingQueueAllowsAnotherGuestOnTheSameTick()
    {
        var (state, lobby) = Start(3);
        lobby.Request(4, 1);
        Drop(lobby, 4);
        Assert.Equal(0, lobby.PendingCount);
        Assert.Equal(3, state.OccupiedSeats);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 1).Decision.Status);
        Assert.Equal(5UL, Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None)).PeerId);
    }

    [Fact]
    public void RejectInvalidLitterHostAndPeer()
    {
        Assert.Throws<ArgumentNullException>(() => new LobbyAdmission(null!, 1));
        Assert.Throws<ArgumentException>(() => new LobbyAdmission(new LitterStartCommit(), 1));
        var (state, lobby) = Start(4);
        Assert.Throws<ArgumentException>(() => new LobbyAdmission(state, 5));
        Assert.Throws<ArgumentOutOfRangeException>(() => lobby.Request(0, 1));
    }
}
