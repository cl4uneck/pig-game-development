using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text.Json;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// M3-SIM-LITTER-START (#1451): run-start litter creation via LitterSpawn.Spawn (R8, R20, R21),
/// live lobby free slots from LitterSpawn.LobbyFreeSlots, deterministic composition/hash by seed,
/// and idempotency against doubling on repeated calls.
/// </summary>
public class LitterStartCommitTests
{
    private const ulong Seed = 0x180DA75UL;
    private const float StartWeightKg = 1.3f;
    private static readonly string[] Breeds = { "breed.large_white", "breed.pot_bellied" };

    private readonly ITestOutputHelper _output;

    public LitterStartCommitTests(ITestOutputHelper output) => _output = output;

    private static int LitterSizeFromContent()
    {
        string path = Path.Combine(RepoPaths.Content, "tunables", "litter", "size.json");
        JsonElement json = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(path));
        return json.GetProperty("value").GetInt32();
    }

    private static ulong[] Peers(int count) => Enumerable.Range(1, count).Select(i => (ulong)(100 + i)).ToArray();

    [Theory]
    [InlineData(1, 7)]
    [InlineData(2, 6)]
    [InlineData(4, 4)]
    public void RunStartCreatesSingleBreedLitterAndAssignsActiveAndFreeSiblings(int playerCount, int expectedFreeSlots)
    {
        int litterSize = LitterSizeFromContent();
        ulong[] peers = Peers(playerCount);
        var commit = new LitterStartCommit();
        var streams = new RngStreams(Seed);

        LitterStartCommitResult result = commit.Commit(streams, Breeds, peers, StartWeightKg, litterSize);

        Assert.Equal(LitterStartCommitStatus.Committed, result.Status);
        Assert.Equal(LitterSpawnStatus.Spawned, result.SpawnStatus);
        Assert.True(result.IsCommitted);
        Assert.False(result.IsDuplicate);
        Assert.True(result.IsReady);
        Assert.Null(result.Reason);

        Assert.True(commit.HasCommitted);
        Assert.Equal(litterSize, result.LitterSize);
        Assert.Equal(litterSize, commit.LitterSize);
        Assert.Equal(litterSize, commit.PoolCount);
        Assert.Equal(playerCount, result.PlayerCount);
        Assert.Contains(result.BreedId, Breeds);

        LitterRelayState relay = Assert.IsType<LitterRelayState>(result.Relay);
        Assert.Equal(litterSize, relay.Siblings.Count);
        Assert.Equal(playerCount, result.ActivePigIds.Count);
        Assert.Equal(expectedFreeSlots, result.FreePigIds.Count);
        Assert.Equal(expectedFreeSlots, relay.FreeSiblingCount);
        Assert.Equal(result.SpawnResult!.LobbyFreeSlots, result.LobbyFreeSlots);
        Assert.Equal(expectedFreeSlots, commit.LobbyFreeSlots);

        Assert.Empty(result.ActivePigIds.Intersect(result.FreePigIds));
        Assert.Equal(Enumerable.Range(1, litterSize), result.ActivePigIds.Concat(result.FreePigIds).OrderBy(id => id));

        Assert.Equal(playerCount, result.ActiveAssignments.Count);
        for (int i = 0; i < playerCount; i++)
        {
            Assert.Equal(peers[i], result.ActiveAssignments[i].PeerId);
            Assert.Equal(result.ActivePigIds[i], result.ActiveAssignments[i].PigId);
            Assert.Equal(result.ActivePigIds[i], relay.GetControlledPigId(peers[i]));
            Assert.True(commit.TryGetAssignedPigId(peers[i], out int assignedPigId));
            Assert.Equal(result.ActivePigIds[i], assignedPigId);
        }

        Assert.All(result.FreePigIds, pigId =>
        {
            SiblingState? sibling = relay.GetSibling(pigId);
            Assert.NotNull(sibling);
            Assert.True(sibling!.IsAlive);
            Assert.Equal(0UL, sibling.ControllerPeerId);
        });
        Assert.NotEqual(0UL, result.StateHash);
        Assert.Equal(result.StateHash, commit.ComputeStateHash());

        _output.WriteLine(
            $"players={playerCount} litter={litterSize} breed={result.BreedId} " +
            $"active=[{string.Join(",", result.ActivePigIds)}] freeSlots={commit.LobbyFreeSlots} hash=0x{result.StateHash:X16}");
    }

    [Theory]
    [InlineData(1, 7)]
    [InlineData(2, 6)]
    [InlineData(3, 5)]
    [InlineData(4, 4)]
    public void LobbyShowsFreeSiblingsButAdmitsOnlyUpToCoopLimit(int playerCount, int expectedFreeAtStart)
    {
        int litterSize = LitterSizeFromContent();
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();

        // Before commit there is no litter and no lobby capacity.
        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(0, commit.PoolCount);
        SafeJoinDecision beforeStart = commit.RequestLobbyJoin(gate, peerId: 900, requestTick: 0, returningToLiveNpc: true);
        Assert.Equal(SafeJoinStatus.Rejected, beforeStart.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, beforeStart.Reason);

        LitterStartCommitResult started = commit.Commit(new RngStreams(Seed), Breeds, playerCount, StartWeightKg, litterSize);
        Assert.True(started.IsCommitted);
        Assert.Equal(expectedFreeAtStart, commit.LobbyFreeSlots); // R21 display: free siblings
        Assert.Equal(started.SpawnResult!.LobbyFreeSlots, commit.LobbyFreeSlots);
        Assert.True(commit.PoolCount <= litterSize);
        int seatsLeft = LitterSpawn.MaxPlayers - playerCount;
        Assert.Equal(playerCount, commit.OccupiedSeats);
        Assert.Equal(seatsLeft, commit.JoinableSlots);

        LitterRelayState relay = commit.Relay!;
        long tick = 1;
        for (int taken = 0; taken < seatsLeft; taken++)
        {
            ulong guestPeer = 500UL + (ulong)taken;
            Assert.Equal(seatsLeft - taken, commit.JoinableSlots);

            SafeJoinDecision decision = commit.RequestLobbyJoin(gate, guestPeer, tick++);
            Assert.Equal(SafeJoinStatus.Waiting, decision.Status);

            IReadOnlyList<SafeJoinResolution> admitted = gate.Tick(tick++, JoinUnsafeFlags.None, commit.JoinableSlots);
            Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(admitted).Decision.Status);

            Assert.True(commit.Relay!.IsAwaitingChoice(guestPeer));
            Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(guestPeer, tick).Outcome);
            int freePigId = relay.Siblings.First(s => s.IsAlive && s.ControllerPeerId == 0).Id;
            Assert.True(relay.TrySelectSibling(guestPeer, freePigId));
            Assert.Equal(litterSize, commit.PoolCount);
        }

        // Four seats taken: free siblings are still shown (R21) but no fifth player is admitted.
        Assert.Equal(LitterSpawn.MaxPlayers, commit.OccupiedSeats);
        Assert.Equal(litterSize - LitterSpawn.MaxPlayers, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.JoinableSlots);
        SafeJoinDecision fifth = commit.RequestLobbyJoin(gate, peerId: 999, requestTick: tick);
        Assert.Equal(SafeJoinStatus.Rejected, fifth.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, fifth.Reason);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(999, tick).Outcome);
        Assert.False(gate.IsPending(999));
        Assert.Equal(litterSize, commit.PoolCount);
    }

    [Fact]
    public void FourPlayersEightPigsRejectFifthPlayerWithFourFreeSiblingsShown()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8);

        Assert.Equal(4, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.JoinableSlots);
        SafeJoinDecision decision = commit.RequestLobbyJoin(gate, 700, 1);
        Assert.Equal(SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, decision.Reason);
        Assert.Empty(gate.Tick(2, JoinUnsafeFlags.None, commit.JoinableSlots));
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(700, 2).Outcome);
        Assert.Equal(4, commit.Relay!.FreeSiblingCount);
    }

    [Fact]
    public void TwoSimultaneousRequestsWithThreePlayersAdmitOnlyOne()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        commit.Commit(new RngStreams(Seed), Breeds, 3, StartWeightKg, 8);
        Assert.Equal(5, commit.LobbyFreeSlots);
        Assert.Equal(1, commit.JoinableSlots);

        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 801, 1).Status);
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 802, 1).Status);

        IReadOnlyList<SafeJoinResolution> resolved = gate.Tick(2, JoinUnsafeFlags.None, commit.JoinableSlots);
        Assert.Equal(2, resolved.Count);
        Assert.Equal(SafeJoinStatus.Admitted, resolved[0].Decision.Status);
        Assert.Equal(801UL, resolved[0].PeerId);
        Assert.Equal(SafeJoinStatus.Rejected, resolved[1].Decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, resolved[1].Decision.Reason);

        Assert.True(commit.Relay!.IsAwaitingChoice(801));
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(801, 2).Outcome);
        // Seat is reserved while the admitted guest is still choosing a sibling.
        Assert.Equal(4, commit.OccupiedSeats);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(802, 2).Outcome);
    }

    [Fact]
    public void DeadNpcsExhaustPoolEvenWhenSeatsRemain()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        commit.Commit(new RngStreams(Seed), Breeds, 2, StartWeightKg, 8);
        Assert.Equal(2, commit.JoinableSlots);

        foreach (int pigId in commit.FreePigIds.ToArray())
            commit.Relay!.ReportPigDeath(pigId, 1);

        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, commit.RequestLobbyJoin(gate, 900, 2).Reason);
    }

    [Fact]
    public void SeatsFreeAfterGuestDisconnectsAndStayWithinLimit()
    {
        var commit = new LitterStartCommit();
        commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8);
        Assert.Equal(0, commit.JoinableSlots);

        Assert.True(commit.Relay!.DisconnectPlayer(4UL));
        Assert.Equal(3, commit.OccupiedSeats);
        Assert.Equal(1, commit.JoinableSlots);
    }

    [Fact]
    public void ReturningPlayerCannotTakeFifthSeatButKeepsOwnReservedSeat()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8);
        LitterRelayState relay = commit.Relay!;

        // Peer 4 leaves, a guest takes the last seat while the pig of peer 4 lives on as an NPC.
        Assert.True(relay.DisconnectPlayer(4UL));
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(500, 1).Outcome);
        Assert.Equal(0, commit.JoinableSlots);

        // The guest already holds a reserved seat, so its own reconnect is not a fifth player.
        Assert.Equal(SafeJoinReason.ReturningToOwnPig,
            commit.RequestLobbyJoin(gate, 500, 2, returningToLiveNpc: true).Reason);

        SafeJoinDecision refused = commit.RequestLobbyJoin(gate, 4, 3, returningToLiveNpc: true);
        Assert.Equal(SafeJoinStatus.Rejected, refused.Status);
        Assert.False(gate.IsPending(4));
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(4, 3).Outcome);
        Assert.Equal(LitterSpawn.MaxPlayers, commit.OccupiedSeats);

        // Once a seat frees up the player returns at once.
        Assert.True(relay.DisconnectPlayer(3UL));
        Assert.Equal(SafeJoinReason.ReturningToOwnPig,
            commit.RequestLobbyJoin(gate, 4, 4, returningToLiveNpc: true).Reason);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void TwoReturningGuestsCannotBothTakeTheLastSeatBeforeJoinGuest(bool guestChoseSibling)
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        var start = commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        Assert.True(relay.DisconnectPlayer(3));
        Assert.True(relay.DisconnectPlayer(4));
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(5, 1).Outcome);
        if (guestChoseSibling)
            Assert.True(relay.TrySelectSibling(5, start.FreePigIds[0]));
        Assert.Equal(3, commit.OccupiedSeats);
        Assert.Equal(1, commit.JoinableSlots);

        SafeJoinDecision first = commit.RequestLobbyJoin(gate, 3, 2, returningToLiveNpc: true);
        SafeJoinDecision second = commit.RequestLobbyJoin(gate, 4, 2, returningToLiveNpc: true);

        Assert.Equal(SafeJoinStatus.Admitted, first.Status);
        Assert.False(first.RequiresSiblingChoice);
        Assert.Equal(SafeJoinStatus.Rejected, second.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, second.Reason);
        Assert.Equal(0, gate.PendingCount);
        Assert.Equal(LitterSpawn.MaxPlayers, commit.OccupiedSeats);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(start.ActivePigIds[2], relay.GetControlledPigId(3));
        Assert.Null(relay.GetControlledPigId(4));

        // Retrying or confirming the immediate admission must not consume another seat.
        Assert.Equal(SafeJoinStatus.Admitted, commit.RequestLobbyJoin(gate, 3, 2, true).Status);
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(3, 2).Outcome);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(4, 2).Outcome);
        Assert.True(relay.DisconnectPlayer(3));
        Assert.Equal(SafeJoinStatus.Admitted, commit.RequestLobbyJoin(gate, 4, 3, true).Status);
        Assert.Equal(start.ActivePigIds[3], relay.GetControlledPigId(4));
    }

    [Fact]
    public void StaleReturnHintWaitsForSafeMomentWithoutReservingAChoice()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        var start = commit.Commit(new RngStreams(Seed), Breeds, 3, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        Assert.True(relay.DisconnectPlayer(3));
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(4, 1).Outcome);
        Assert.True(relay.TrySelectSibling(4, start.ActivePigIds[2]));

        SafeJoinDecision decision = commit.RequestLobbyJoin(gate, 3, 2, returningToLiveNpc: true);
        Assert.Equal(SafeJoinStatus.Waiting, decision.Status);
        Assert.False(relay.IsAwaitingChoice(3));
        Assert.Equal(1, commit.JoinableSlots);
        Assert.Empty(gate.Tick(3, JoinUnsafeFlags.Chase, commit.JoinableSlots));
        Assert.True(Assert.Single(gate.Tick(4, JoinUnsafeFlags.None, commit.JoinableSlots)).Decision.RequiresSiblingChoice);
        Assert.True(commit.Relay!.IsAwaitingChoice(3));
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(3, 4).Outcome);
    }

    [Theory]
    [InlineData(JoinUnsafeFlags.None, SafeJoinReason.SafeMoment)]
    [InlineData(JoinUnsafeFlags.Chase, SafeJoinReason.Timeout)]
    public void QueuedReturnOwnsLastSeatBeforeAnotherReturnOrConfirmation(
        JoinUnsafeFlags flags, SafeJoinReason reason)
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate(maxWaitTicks: flags == JoinUnsafeFlags.None ? 10 : 1);
        var start = commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        Assert.True(relay.DisconnectPlayer(3));
        Assert.True(relay.DisconnectPlayer(4));
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(5, 1).Outcome);
        Assert.True(relay.TrySelectSibling(5, start.ActivePigIds[2]));
        Assert.Equal(1, commit.JoinableSlots);

        // Peer 3's old pig is taken. Admission from the queue competes with peer 4's live NPC.
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 3, 2, true).Status);
        SafeJoinDecision first = Assert.Single(gate.Tick(3, flags, commit.JoinableSlots)).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, first.Status);
        Assert.Equal(reason, first.Reason);
        Assert.True(first.RequiresSiblingChoice);
        Assert.Equal(SafeJoinStatus.Rejected, commit.RequestLobbyJoin(gate, 4, 3, true).Status);
        Assert.True(relay.IsAwaitingChoice(3));
        Assert.Equal(4, commit.OccupiedSeats);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(4, 3).Outcome);

        foreach (bool hint in new[] { false, true })
        {
            SafeJoinDecision repeat = commit.RequestLobbyJoin(gate, 3, 3, hint);
            Assert.Equal(SafeJoinStatus.Admitted, repeat.Status);
            Assert.True(repeat.RequiresSiblingChoice);
            Assert.Empty(gate.Tick(3, flags, commit.JoinableSlots));
            Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(3, 3).Outcome);
        }

        Assert.True(relay.DisconnectPlayer(3));
        Assert.False(relay.DisconnectPlayer(3));
        Assert.Equal(1, commit.JoinableSlots);
        Assert.Equal(SafeJoinStatus.Admitted, commit.RequestLobbyJoin(gate, 4, 4, true).Status);
        Assert.Equal(start.ActivePigIds[3], relay.GetControlledPigId(4));
        Assert.Equal(SafeJoinStatus.Rejected, commit.RequestLobbyJoin(gate, 3, 4, true).Status);
        Assert.Equal(0, commit.JoinableSlots);
    }

    [Fact]
    public void SuccessiveTicksReserveInFifoOrderAndReleaseOnDisconnectDeterministically()
    {
        static ulong Replay()
        {
            var commit = new LitterStartCommit();
            var gate = new SafeJoinGate(maxWaitTicks: 2);
            var rng = new RngStreams(Seed);
            var start = commit.Commit(rng, Breeds, 2, StartWeightKg, 8);
            var state = rng.ExportState();
            LitterRelayState relay = start.Relay!;
            Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 9, 1).Status);
            Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 7, 2).Status);
            Assert.Equal(1, commit.RequestLobbyJoin(gate, 9, 2).WaitedTicks);
            Assert.Equal(9UL, Assert.Single(gate.Tick(3, JoinUnsafeFlags.Vote, commit.JoinableSlots)).PeerId);
            Assert.Equal(1, commit.JoinableSlots);
            Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 8, 3).Status);
            var batch = gate.Tick(3, JoinUnsafeFlags.None, commit.JoinableSlots);
            Assert.Equal(2, batch.Count);
            Assert.Equal(7UL, batch[0].PeerId);
            Assert.Equal(SafeJoinStatus.Admitted, batch[0].Decision.Status);
            Assert.Equal(SafeJoinStatus.Rejected, batch[1].Decision.Status);
            Assert.True(relay.DisconnectPlayer(9)); // Lost before confirmation.
            Assert.True(relay.TrySelectSibling(7, start.FreePigIds[0]));
            Assert.Equal(1, commit.JoinableSlots);
            Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 8, 4).Status);
            Assert.True(gate.Cancel(8));
            Assert.Empty(gate.Tick(5, JoinUnsafeFlags.None, commit.JoinableSlots));
            Assert.Equal(1, commit.JoinableSlots);
            Assert.Equal(state, rng.ExportState());
            return commit.ComputeStateHash();
        }

        Assert.Equal(Replay(), Replay());
    }

    [Fact]
    public void QueuedReturnReclaimsPigReleasedDuringWaitAndTimeoutRejectionTakesNoSeat()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate(2, SafeJoinTimeoutPolicy.Reject);
        var start = commit.Commit(new RngStreams(Seed), Breeds, 3, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        Assert.True(relay.DisconnectPlayer(3));
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(5, 1).Outcome);
        Assert.True(relay.TrySelectSibling(5, start.ActivePigIds[2]));
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 6, 1).Status);
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 3, 2, true).Status);
        Assert.True(relay.DisconnectPlayer(5));
        var batch = gate.Tick(3, JoinUnsafeFlags.None, commit.JoinableSlots);
        Assert.Equal(SafeJoinStatus.Rejected, batch[0].Decision.Status);
        Assert.False(relay.IsAwaitingChoice(6));
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, batch[1].Decision.Reason);
        Assert.False(batch[1].Decision.RequiresSiblingChoice);
        Assert.Equal(start.ActivePigIds[2], relay.GetControlledPigId(3));
        Assert.Equal(1, commit.JoinableSlots);
    }

    [Fact]
    public void StaleCapacityCannotOverbookAndRetriesDoNotExtendSelectionDeadline()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        var start = commit.Commit(new RngStreams(Seed), Breeds, 4, StartWeightKg, 8, choiceTimeoutTicks: 2);
        LitterRelayState relay = start.Relay!;
        Assert.True(relay.DisconnectPlayer(4));
        int staleSlots = commit.JoinableSlots;
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 5, 1).Status);
        Assert.Equal(SafeJoinStatus.Admitted, commit.RequestLobbyJoin(gate, 4, 1, true).Status);
        Assert.Equal(SafeJoinStatus.Rejected, Assert.Single(gate.Tick(2, JoinUnsafeFlags.None, staleSlots)).Decision.Status);
        Assert.False(relay.IsAwaitingChoice(5));

        Assert.True(relay.DisconnectPlayer(4));
        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 5, 2).Status);
        Assert.True(Assert.Single(gate.Tick(2, JoinUnsafeFlags.None, commit.JoinableSlots)).Decision.RequiresSiblingChoice);
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(5, 3).Outcome);
        Assert.True(commit.RequestLobbyJoin(gate, 5, 3).RequiresSiblingChoice);
        var positions = relay.Siblings.ToDictionary(p => p.Id, _ => Vector3.Zero);
        Assert.Empty(relay.AdvanceTick(3, positions));
        Assert.Single(relay.AdvanceTick(4, positions));
        Assert.NotNull(relay.GetControlledPigId(5));
        Assert.Equal(4, commit.OccupiedSeats);
    }

    [Fact]
    public void PendingChoiceReservesLastFreeSibling()
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        commit.Commit(new RngStreams(Seed), Breeds, 2, StartWeightKg, 8);
        LitterRelayState relay = commit.Relay!;
        foreach (int pigId in commit.FreePigIds.Skip(1).ToArray())
            relay.ReportPigDeath(pigId, 1);
        Assert.Equal(1, commit.JoinableSlots);

        // Two requests in a row, both before the first guest has picked a sibling.
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(601, 2).Outcome);
        Assert.Equal(1, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.JoinableSlots);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, commit.RequestLobbyJoin(gate, 602, 3).Reason);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(602, 3).Outcome);
        Assert.False(relay.IsAwaitingChoice(602));

        // A repeated request from the first guest keeps its reservation.
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(601, 3).Outcome);

        // Leaving without a choice releases the reserved sibling.
        Assert.True(relay.DisconnectPlayer(601UL));
        Assert.Equal(1, commit.JoinableSlots);
        Assert.Equal(JoinOutcome.AwaitingChoice, commit.JoinGuest(602, 4).Outcome);
    }

    [Fact]
    public void RepeatedStartPreservesLastSiblingReservedAfterPlayerDeath()
    {
        var commit = new LitterStartCommit();
        var streams = new RngStreams(Seed);
        var gate = new SafeJoinGate();
        var start = commit.Commit(streams, Breeds, 3, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        int returningPig = start.ActivePigIds[2];
        foreach (int pigId in start.FreePigIds)
            relay.ReportPigDeath(pigId, 1);
        Assert.True(relay.DisconnectPlayer(3));
        Assert.Equal(1, commit.JoinableSlots);

        // The only living NPC is peer 3's former pig. Peer 2 now needs it to continue.
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, relay.ReportPigDeath(start.ActivePigIds[1], 2).Outcome);
        ulong liveHash = commit.ComputeStateHash();
        Assert.NotEqual(start.StateHash, liveHash);
        byte[] rng = streams.ExportState();
        var duplicate = commit.Commit(streams, Breeds, 3, StartWeightKg, 8);
        Assert.True(duplicate.IsDuplicate);
        Assert.Same(relay, duplicate.Relay);
        Assert.Equal(liveHash, duplicate.StateHash);
        Assert.Equal(rng, streams.ExportState());
        Assert.Equal(1, duplicate.LobbyFreeSlots);
        Assert.Equal(2, commit.OccupiedSeats);
        Assert.Equal(0, commit.JoinableSlots);

        // A free coop seat alone must not allow a reconnect to claim the reserved sibling.
        Assert.Equal(SafeJoinStatus.Rejected, commit.RequestLobbyJoin(gate, 3, 3, returningToLiveNpc: true).Status);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(3, 3).Outcome);
        Assert.True(relay.TrySelectSibling(2, returningPig));
        Assert.Equal(returningPig, relay.GetControlledPigId(2));
        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(2, commit.OccupiedSeats);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void EliminatedPlayerCannotConsumeSeatFreedByDisconnect(bool returningToLiveNpc)
    {
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();
        var start = commit.Commit(new RngStreams(Seed), Breeds, 3, StartWeightKg, 8);
        LitterRelayState relay = start.Relay!;
        foreach (int pigId in start.FreePigIds)
            relay.ReportPigDeath(pigId, 1);
        Assert.Equal(DeathOutcome.PlayerEliminated, relay.ReportPigDeath(start.ActivePigIds[1], 2).Outcome);

        // Peer 3 leaves a live NPC, but peer 2 is out for the rest of this run (R21).
        Assert.True(relay.DisconnectPlayer(3));
        Assert.Equal(1, commit.JoinableSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, commit.JoinGuest(2, 3).Outcome);
        Assert.Equal(SafeJoinStatus.Rejected, commit.RequestLobbyJoin(gate, 2, 3, returningToLiveNpc).Status);
        Assert.False(gate.IsPending(2));

        Assert.Equal(SafeJoinStatus.Waiting, commit.RequestLobbyJoin(gate, 4, 3).Status);
        var admitted = Assert.Single(gate.Tick(4, JoinUnsafeFlags.None, commit.JoinableSlots));
        Assert.Equal(4UL, admitted.PeerId);
        Assert.Equal(SafeJoinStatus.Admitted, admitted.Decision.Status);
        Assert.True(commit.Relay!.IsAwaitingChoice(4));
        Assert.Equal(JoinOutcome.AlreadyActive, commit.JoinGuest(4, 4).Outcome);
    }

    [Fact]
    public void LitterSizeTenKeepsPoolAndCoopLimit()
    {
        var commit = new LitterStartCommit();
        LitterStartCommitResult result = commit.Commit(new RngStreams(Seed), Breeds, 2, StartWeightKg, 10);
        Assert.True(result.IsCommitted);
        Assert.Equal(10, commit.PoolCount);
        Assert.Equal(8, commit.LobbyFreeSlots);
        Assert.Equal(2, commit.JoinableSlots);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(4)]
    public void SameSeedProducesIdenticalCompositionAndHashAcrossRestarts(int playerCount)
    {
        int litterSize = LitterSizeFromContent();
        ulong[] peers = Peers(playerCount);

        var streamsA = new RngStreams(Seed);
        var streamsB = new RngStreams(Seed);
        var streamsOther = new RngStreams(Seed + 1);

        var commitA = new LitterStartCommit();
        var commitB = new LitterStartCommit();
        var commitOther = new LitterStartCommit();

        LitterStartCommitResult a = commitA.Commit(streamsA, Breeds, peers, StartWeightKg, litterSize);
        LitterStartCommitResult b = commitB.Commit(streamsB, Breeds, peers, StartWeightKg, litterSize);
        LitterStartCommitResult other = commitOther.Commit(streamsOther, Breeds, peers, StartWeightKg, litterSize);

        Assert.Equal(a.BreedId, b.BreedId);
        Assert.Equal(a.ActiveAssignments, b.ActiveAssignments);
        Assert.Equal(a.ActivePigIds, b.ActivePigIds);
        Assert.Equal(a.FreePigIds, b.FreePigIds);
        Assert.Equal(a.LobbyFreeSlots, b.LobbyFreeSlots);
        Assert.Equal(a.StateHash, b.StateHash);
        Assert.Equal(commitA.ComputeStateHash(), commitB.ComputeStateHash());
        Assert.Equal(streamsA.ExportState(), streamsB.ExportState());

        Assert.NotEqual(a.StateHash, other.StateHash);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(4)]
    public void RepeatedCommitCallDoesNotDoubleLitterOrAdvanceRng(int playerCount)
    {
        int litterSize = LitterSizeFromContent();
        ulong[] peers = Peers(playerCount);
        var streams = new RngStreams(Seed);
        var commit = new LitterStartCommit();

        LitterStartCommitResult first = commit.Commit(streams, Breeds, peers, StartWeightKg, litterSize);
        byte[] rngAfterFirst = streams.ExportState();
        int initialFreeSlots = commit.LobbyFreeSlots;
        ulong initialHash = commit.ComputeStateHash();

        LitterStartCommitResult second = commit.Commit(
            new RngStreams(Seed + 99),
            new[] { "breed.landrace" },
            Peers(1),
            StartWeightKg + 2f,
            litterSize + 4);

        Assert.Equal(LitterStartCommitStatus.Duplicate, second.Status);
        Assert.False(second.IsCommitted);
        Assert.True(second.IsDuplicate);
        Assert.True(second.IsReady);

        // Also verify calling again with the same streams does not advance RNG state.
        LitterStartCommitResult third = commit.Commit(streams, Breeds, peers, StartWeightKg, litterSize);
        Assert.Equal(LitterStartCommitStatus.Duplicate, third.Status);
        Assert.Equal(rngAfterFirst, streams.ExportState());

        Assert.Equal(litterSize, commit.PoolCount);
        Assert.Equal(litterSize, commit.Relay!.Siblings.Count);
        Assert.Equal(first.BreedId, second.BreedId);
        Assert.Equal(first.ActiveAssignments, second.ActiveAssignments);
        Assert.Equal(first.ActivePigIds, second.ActivePigIds);
        Assert.Equal(first.FreePigIds, second.FreePigIds);
        Assert.Equal(initialFreeSlots, commit.LobbyFreeSlots);
        Assert.Equal(initialFreeSlots, second.LobbyFreeSlots);
        Assert.Equal(initialHash, second.StateHash);
        Assert.Equal(initialHash, commit.ComputeStateHash());
    }

    [Fact]
    public void RefusedSpawnLeavesCommitUncommittedAndAllowsSubsequentValidStart()
    {
        var streams = new RngStreams(Seed);
        byte[] before = streams.ExportState();
        var commit = new LitterStartCommit();

        LitterStartCommitResult tooSmall = commit.Commit(streams, Breeds, Peers(4), StartWeightKg, litterSize: 7);
        Assert.Equal(LitterStartCommitStatus.Rejected, tooSmall.Status);
        Assert.Equal(LitterSpawnStatus.LitterTooSmall, tooSmall.SpawnStatus);
        Assert.False(tooSmall.IsReady);
        Assert.False(commit.HasCommitted);
        Assert.Equal(0, commit.PoolCount);
        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(0UL, tooSmall.StateHash);
        Assert.Equal(0UL, commit.ComputeStateHash());
        Assert.Equal(before, streams.ExportState());

        Assert.Equal(LitterSpawnStatus.InvalidPlayerCount, commit.Commit(streams, Breeds, 0, StartWeightKg, 8).SpawnStatus);
        Assert.Equal(LitterSpawnStatus.InvalidPlayerCount, commit.Commit(streams, Breeds, 5, StartWeightKg, 10).SpawnStatus);
        Assert.Equal(LitterSpawnStatus.InvalidPeerId, commit.Commit(streams, Breeds, new ulong[] { 1, 1 }, StartWeightKg, 8).SpawnStatus);
        Assert.Equal(LitterSpawnStatus.InvalidBreed, commit.Commit(streams, new[] { " " }, Peers(1), StartWeightKg, 8).SpawnStatus);
        Assert.Equal(LitterSpawnStatus.InvalidInitialWeight, commit.Commit(streams, Breeds, Peers(1), 0f, 8).SpawnStatus);
        Assert.Equal(before, streams.ExportState());

        LitterStartCommitResult valid = commit.Commit(streams, Breeds, Peers(4), StartWeightKg, LitterSizeFromContent());
        Assert.Equal(LitterStartCommitStatus.Committed, valid.Status);
        Assert.True(commit.HasCommitted);
        Assert.Equal(8, commit.PoolCount);
        Assert.Equal(4, commit.LobbyFreeSlots);
    }
}
