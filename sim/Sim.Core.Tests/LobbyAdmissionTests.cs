using System;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class LobbyAdmissionTests
{
    private static LitterSpawnResult Spawn(int count) =>
        LitterSpawn.Spawn(new RngStreams(42), new[] { "large_white" }, 8,
            Enumerable.Range(1, count).Select(i => (ulong)i).ToArray(), 1.3f);

    [Theory]
    [InlineData(1, 7)]
    [InlineData(2, 6)]
    [InlineData(3, 5)]
    [InlineData(4, 4)]
    public void HostCountsAgainstSessionLimitButNpcPoolIsIndependent(int players, int free)
    {
        var litter = Spawn(players);
        var lobby = new LobbyAdmission(litter, hostPeerId: 1);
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
    public void LastSeatReservedOnceAcrossRetriesAndUntilDeparture()
    {
        var lobby = new LobbyAdmission(Spawn(3), 1);
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(4, 0).Decision.Status);
        Assert.True(lobby.Request(5, 0).SessionFull);
        Assert.Empty(lobby.Tick(1, JoinUnsafeFlags.Chase));
        Assert.Equal(2L, lobby.Request(4, 2).Decision.WaitedTicks);
        Assert.Equal(1, lobby.PendingCount);
        Assert.Equal(3, lobby.ConnectedCount);
        Assert.Equal(4UL, Assert.Single(lobby.Tick(3, JoinUnsafeFlags.None)).PeerId);
        var retry = lobby.Request(4, 4);
        Assert.Equal(SafeJoinStatus.Admitted, retry.Decision.Status);
        Assert.False(retry.Decision.RequiresSiblingChoice);
        Assert.True(lobby.Request(5, 4, returningToLiveNpc: true).SessionFull);
        Assert.False(lobby.Cancel(4));
        Assert.True(lobby.Leave(4));
        Assert.False(lobby.Leave(4));
        var returning = lobby.Request(5, 5, returningToLiveNpc: true);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, returning.Decision.Reason);
        Assert.Equal(4, lobby.ConnectedCount);
        Assert.True(lobby.Request(6, 5).SessionFull);
    }

    [Fact]
    public void CancellationAndTimeoutRejectionEachReleaseReservation()
    {
        var lobby = new LobbyAdmission(Spawn(3), 1, 5, SafeJoinTimeoutPolicy.Reject);
        lobby.Request(4, 0);
        Assert.True(lobby.Cancel(4));
        Assert.Equal(SafeJoinStatus.Waiting, lobby.Request(5, 1).Decision.Status);
        var expired = Assert.Single(lobby.Tick(6, JoinUnsafeFlags.Vote)).Decision;
        Assert.Equal(SafeJoinStatus.Rejected, expired.Status);
        Assert.Equal(SafeJoinReason.Timeout, expired.Reason);
        lobby.Request(6, 7);
        Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(lobby.Tick(8, JoinUnsafeFlags.None)).Decision.Status);
        Assert.Equal(4, lobby.ConnectedCount);
    }

    [Fact]
    public void PoolDepletedDuringWaitReleasesSeatAndKeepsGateReason()
    {
        var litter = Spawn(3);
        var lobby = new LobbyAdmission(litter, 1);
        lobby.Request(4, 0);
        foreach (int id in litter.FreePigIds)
            litter.Relay!.ReportPigDeath(id, 1);
        var result = Assert.Single(lobby.Tick(1, JoinUnsafeFlags.None));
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
        var fullLobby = new LobbyAdmission(Spawn(4), hostPeerId: 1);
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
}
