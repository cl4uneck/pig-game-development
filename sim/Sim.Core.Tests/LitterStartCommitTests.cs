using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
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
    [InlineData(4, 4)]
    public void LobbyTracksLiveFreeSlotsAndRespectsR21PoolBounds(int playerCount, int expectedFreeAtStart)
    {
        int litterSize = LitterSizeFromContent();
        var commit = new LitterStartCommit();
        var gate = new SafeJoinGate();

        // Before commit there is no litter and no lobby capacity.
        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(0, commit.PoolCount);
        SafeJoinDecision beforeStart = commit.RequestLobbyJoin(gate, peerId: 900, requestTick: 0, returningToLiveNpc: true);
        Assert.Equal(SafeJoinStatus.Rejected, beforeStart.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, beforeStart.Reason);
        Assert.Equal(0, beforeStart.FreeSlots);

        LitterStartCommitResult started = commit.Commit(new RngStreams(Seed), Breeds, playerCount, StartWeightKg, litterSize);
        Assert.True(started.IsCommitted);
        Assert.Equal(expectedFreeAtStart, commit.LobbyFreeSlots);
        Assert.Equal(started.SpawnResult!.LobbyFreeSlots, commit.LobbyFreeSlots);
        Assert.True(commit.PoolCount <= litterSize);
        Assert.True(commit.LobbyFreeSlots <= litterSize - playerCount);

        LitterRelayState relay = commit.Relay!;
        ulong guestBase = 500UL;
        long tick = 1;

        // Every guest join consumes one free sibling; lobby free slots drop accordingly and never exceed pool size.
        for (int taken = 0; taken < expectedFreeAtStart; taken++)
        {
            ulong guestPeer = guestBase + (ulong)taken;
            int expectedBefore = expectedFreeAtStart - taken;
            Assert.Equal(expectedBefore, commit.LobbyFreeSlots);
            Assert.Equal(started.SpawnResult.LobbyFreeSlots, commit.LobbyFreeSlots);

            SafeJoinDecision decision = commit.RequestLobbyJoin(gate, guestPeer, tick++);
            Assert.Equal(SafeJoinStatus.Waiting, decision.Status);
            Assert.Equal(expectedBefore, decision.FreeSlots);

            IReadOnlyList<SafeJoinResolution> admitted = gate.Tick(tick++, JoinUnsafeFlags.None, commit.LobbyFreeSlots);
            SafeJoinResolution resolution = Assert.Single(admitted);
            Assert.Equal(SafeJoinStatus.Admitted, resolution.Decision.Status);
            Assert.Equal(expectedBefore, resolution.Decision.FreeSlots);

            Assert.Equal(JoinOutcome.AwaitingChoice, relay.JoinPlayer(guestPeer, tick).Outcome);
            int freePigId = relay.Siblings.First(s => s.IsAlive && s.ControllerPeerId == 0).Id;
            Assert.True(relay.TrySelectSibling(guestPeer, freePigId));

            Assert.Equal(expectedBefore - 1, commit.LobbyFreeSlots);
            Assert.Equal(started.SpawnResult.LobbyFreeSlots, commit.LobbyFreeSlots);
            Assert.Equal(litterSize, commit.PoolCount);
        }

        // Pool is now exhausted (0 free slots): R21 rejects further guests with NoFreeSiblings / RejectedPoolEmpty.
        Assert.Equal(0, commit.LobbyFreeSlots);
        Assert.Equal(0, started.SpawnResult.LobbyFreeSlots);
        SafeJoinDecision rejected = commit.RequestLobbyJoin(gate, peerId: 999, requestTick: tick);
        Assert.Equal(SafeJoinStatus.Rejected, rejected.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, rejected.Reason);
        Assert.Equal(0, rejected.FreeSlots);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, relay.JoinPlayer(999, tick).Outcome);
        Assert.Equal(litterSize, commit.PoolCount);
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
