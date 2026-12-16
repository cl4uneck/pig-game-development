using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// M3-SIM-LITTER-SPAWN: prologue litter from litter.size (Q6 card, base PR #168, sections 3, 7, 8;
/// killtest-spec R8, R19-R21, R24). The litter size comes from content/tunables/litter/size.json.
/// </summary>
public class LitterSpawnTests
{
    private const ulong Seed = 0xC0FFEEUL;
    /// <summary>Test value only (birth weight of tools/cycle_model.py); no sim data source yet.</summary>
    private const float StartWeightKg = 1.3f;
    private static readonly string[] Breeds = { "large_white", "pot_bellied" };

    private readonly ITestOutputHelper _output;

    public LitterSpawnTests(ITestOutputHelper output) => _output = output;

    private static JsonElement TunableJson()
    {
        string path = Path.Combine(RepoPaths.Content, "tunables", "litter", "size.json");
        return JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(path));
    }

    private static int LitterSizeFromContent() => TunableJson().GetProperty("value").GetInt32();

    private static ulong[] Peers(int count) => Enumerable.Range(1, count).Select(i => (ulong)(100 + i)).ToArray();

    private static LitterSpawnResult Spawn(ulong seed, int litterSize, int players, IReadOnlyList<string>? breeds = null) =>
        LitterSpawn.Spawn(new RngStreams(seed), breeds ?? Breeds, litterSize, Peers(players), StartWeightKg);

    [Fact]
    public void TunableFileHoldsLitterSizeEightWithStrictMinimum()
    {
        JsonElement json = TunableJson();

        Assert.Equal(LitterSpawn.LitterSizeKey, json.GetProperty("key").GetString());
        Assert.Equal(LitterSpawn.DefaultLitterSize, json.GetProperty("value").GetInt32());
        Assert.Equal(8, json.GetProperty("value").GetInt32());
        Assert.Equal(LitterSpawn.MinLitterSize, json.GetProperty("min").GetInt32());
        Assert.Equal(LitterSpawn.MinLitterSizeFor(LitterSpawn.MaxPlayers), json.GetProperty("min").GetInt32());
        Assert.Equal(LitterSpawn.MaxLitterSize, json.GetProperty("max").GetInt32());
        Assert.Equal(Bots.T0Config.MaxPlayers, LitterSpawn.MaxPlayers);
        Assert.False(string.IsNullOrWhiteSpace(json.GetProperty("unit").GetString()));
        Assert.Contains("hypothesis", json.GetProperty("source").GetString(), StringComparison.Ordinal);
    }

    /// <summary>Q6 card section 3 for L = 8: F = L - N - k after k handovers; the lobby shows F (R21).</summary>
    [Theory]
    [InlineData(1, 7)]
    [InlineData(2, 6)]
    [InlineData(3, 5)]
    [InlineData(4, 4)]
    public void CapacityTableMatchesCardForLitterOfEight(int players, int expectedFreeAtStart)
    {
        int litterSize = LitterSizeFromContent();
        LitterSpawnResult result = Spawn(Seed, litterSize, players);

        Assert.True(result.IsSpawned, result.Reason);
        LitterRelayState relay = result.Relay!;
        Assert.Equal(expectedFreeAtStart, relay.FreeSiblingCount);
        Assert.Equal(expectedFreeAtStart, result.FreePigIds.Count);
        Assert.Equal(expectedFreeAtStart, SafeJoinGate.FreeSlots(relay.FreeSiblingCount));
        Assert.Equal(expectedFreeAtStart, result.LobbyFreeSlots);

        var row = new List<int> { relay.FreeSiblingCount };
        ulong player = Peers(players)[0];
        long tick = 0;
        for (int k = 1; k <= expectedFreeAtStart; k++)
        {
            int pig = relay.GetControlledPigId(player)!.Value;
            DeathResult death = relay.ReportPigDeath(pig, ++tick);
            Assert.Equal(DeathOutcome.AwaitingSiblingChoice, death.Outcome);
            int next = relay.Siblings.First(s => s.IsAlive && s.ControllerPeerId == 0).Id;
            Assert.True(relay.TrySelectSibling(player, next));

            Assert.Equal(litterSize - players - k, relay.FreeSiblingCount);
            Assert.Equal(relay.FreeSiblingCount, SafeJoinGate.FreeSlots(relay.FreeSiblingCount));
            Assert.Equal(relay.FreeSiblingCount, result.LobbyFreeSlots);
            row.Add(relay.FreeSiblingCount);
        }

        Assert.Equal(0, relay.FreeSiblingCount);
        int lastPig = relay.GetControlledPigId(player)!.Value;
        Assert.Equal(DeathOutcome.PlayerEliminated, relay.ReportPigDeath(lastPig, ++tick).Outcome);
        Assert.Equal(players == 1, relay.IsRunEnded);

        _output.WriteLine(
            $"L={litterSize} N={players} start={row[0]} after k=1..{expectedFreeAtStart}: {string.Join(" ", row.Skip(1))} " +
            $"handovers_to_empty={expectedFreeAtStart} F0>=N={(row[0] >= players ? "yes" : "no")}");
    }

    [Fact]
    public void GuestJoinTakesOneFreeSiblingAndTheLobbyFollows()
    {
        LitterSpawnResult result = Spawn(Seed, 8, 2);
        LitterRelayState relay = result.Relay!;
        var gate = new SafeJoinGate();

        SafeJoinDecision decision = gate.Request(999, 0, relay.FreeSiblingCount);
        Assert.Equal(6, decision.FreeSlots);
        Assert.Equal(JoinOutcome.AwaitingChoice, relay.JoinPlayer(999, 0).Outcome);
        Assert.True(relay.TrySelectSibling(999, result.FreePigIds[0]));

        Assert.Equal(5, relay.FreeSiblingCount);
        Assert.Equal(5, result.LobbyFreeSlots);
    }

    [Theory]
    [InlineData(8, 1)]
    [InlineData(8, 4)]
    [InlineData(12, 3)]
    [InlineData(2, 1)]
    public void LitterIsOneBreedWithActivePigsAndFreePool(int litterSize, int players)
    {
        LitterSpawnResult result = Spawn(Seed, litterSize, players);

        Assert.Equal(LitterSpawnStatus.Spawned, result.Status);
        Assert.Null(result.Reason);
        Assert.Contains(result.BreedId, Breeds);
        LitterRelayState relay = result.Relay!;
        Assert.Equal(Enumerable.Range(1, litterSize), relay.Siblings.Select(s => s.Id));
        Assert.All(relay.Siblings, s => Assert.Equal(StartWeightKg, s.WeightKg));
        Assert.All(relay.Siblings, s => Assert.Empty(s.Skills));

        Assert.Equal(players, result.ActivePigIds.Count);
        Assert.Equal(litterSize - players, result.FreePigIds.Count);
        Assert.Empty(result.ActivePigIds.Intersect(result.FreePigIds));
        Assert.Equal(Enumerable.Range(1, litterSize), result.ActivePigIds.Concat(result.FreePigIds).OrderBy(id => id));
        Assert.Equal(result.FreePigIds.OrderBy(id => id), result.FreePigIds);

        ulong[] peers = Peers(players);
        for (int i = 0; i < players; i++)
        {
            Assert.Equal(result.ActivePigIds[i], relay.GetControlledPigId(peers[i]));
            Assert.False(relay.IsAwaitingChoice(peers[i]));
        }
        Assert.All(result.FreePigIds, id => Assert.Equal(0UL, relay.GetSibling(id)!.ControllerPeerId));
    }

    [Theory]
    [InlineData(7, 4)]
    [InlineData(5, 3)]
    [InlineData(3, 2)]
    [InlineData(1, 1)]
    [InlineData(0, 1)]
    [InlineData(-8, 2)]
    public void LitterSmallerThanTwicePlayersIsRefusedWithoutException(int litterSize, int players)
    {
        var streams = new RngStreams(Seed);
        byte[] before = streams.ExportState();

        LitterSpawnResult result = LitterSpawn.Spawn(streams, Breeds, litterSize, Peers(players), StartWeightKg);

        Assert.Equal(LitterSpawnStatus.LitterTooSmall, result.Status);
        Assert.False(result.IsSpawned);
        Assert.Contains("litter.size", result.Reason, StringComparison.Ordinal);
        Assert.Null(result.Relay);
        Assert.Null(result.BreedId);
        Assert.Empty(result.ActivePigIds);
        Assert.Empty(result.FreePigIds);
        Assert.Equal(0, result.LobbyFreeSlots);
        Assert.Equal(before, streams.ExportState());
    }

    [Fact]
    public void SameSeedGivesSameLitter()
    {
        LitterSpawnResult a = Spawn(Seed, 8, 3);
        LitterSpawnResult b = Spawn(Seed, 8, 3);

        Assert.Equal(a.BreedId, b.BreedId);
        Assert.Equal(a.ActivePigIds, b.ActivePigIds);
        Assert.Equal(a.FreePigIds, b.FreePigIds);

        var sa = new RngStreams(Seed);
        var sb = new RngStreams(Seed);
        LitterSpawn.Spawn(sa, Breeds, 8, Peers(3), StartWeightKg);
        LitterSpawn.Spawn(sb, Breeds, 8, Peers(3), StartWeightKg);
        Assert.Equal(sa.ExportState(), sb.ExportState());
        Assert.NotEqual(new RngStreams(Seed).ExportState(), sa.ExportState());

        _output.WriteLine(
            $"seed=0x{Seed:X} L=8 N=3 breed={a.BreedId} active=[{string.Join(",", a.ActivePigIds)}] " +
            $"free=[{string.Join(",", a.FreePigIds)}] (repeat: breed={b.BreedId} active=[{string.Join(",", b.ActivePigIds)}] " +
            $"free=[{string.Join(",", b.FreePigIds)}])");
    }

    [Fact]
    public void SeedDecidesBreedAndActivePigs()
    {
        var breeds = new HashSet<string>(StringComparer.Ordinal);
        var actives = new HashSet<string>(StringComparer.Ordinal);
        for (ulong seed = 1; seed <= 64; seed++)
        {
            LitterSpawnResult result = Spawn(seed, 8, 2);
            breeds.Add(result.BreedId!);
            actives.Add(string.Join(",", result.ActivePigIds));
        }

        Assert.Equal(Breeds.OrderBy(b => b, StringComparer.Ordinal), breeds.OrderBy(b => b, StringComparer.Ordinal));
        Assert.True(actives.Count > 1);
    }

    [Fact]
    public void BreedCandidateOrderAndDuplicatesDoNotChangeTheLitter()
    {
        LitterSpawnResult a = Spawn(Seed, 8, 2, new[] { "large_white", "pot_bellied" });
        LitterSpawnResult b = Spawn(Seed, 8, 2, new[] { "pot_bellied", " ", "large_white", "pot_bellied" });
        LitterSpawnResult fixedBreed = Spawn(Seed, 8, 2, new[] { "pot_bellied" });

        Assert.Equal(a.BreedId, b.BreedId);
        Assert.Equal(a.ActivePigIds, b.ActivePigIds);
        Assert.Equal("pot_bellied", fixedBreed.BreedId);
    }

    [Fact]
    public void InvalidInputsAreRefusedWithAStatus()
    {
        var weight = StartWeightKg;
        Assert.Equal(LitterSpawnStatus.InvalidPlayerCount,
            LitterSpawn.Spawn(new RngStreams(Seed), Breeds, 8, Array.Empty<ulong>(), weight).Status);
        Assert.Equal(LitterSpawnStatus.InvalidPlayerCount, Spawn(Seed, 10, 5).Status);
        Assert.Equal(LitterSpawnStatus.InvalidPeerId,
            LitterSpawn.Spawn(new RngStreams(Seed), Breeds, 8, new ulong[] { 1, 0 }, weight).Status);
        Assert.Equal(LitterSpawnStatus.InvalidPeerId,
            LitterSpawn.Spawn(new RngStreams(Seed), Breeds, 8, new ulong[] { 7, 7 }, weight).Status);
        Assert.Equal(LitterSpawnStatus.InvalidBreed, Spawn(Seed, 8, 2, new[] { "", " " }).Status);
        Assert.Equal(LitterSpawnStatus.InvalidInitialWeight,
            LitterSpawn.Spawn(new RngStreams(Seed), Breeds, 8, Peers(2), 0f).Status);
        Assert.Equal(LitterSpawnStatus.InvalidInitialWeight,
            LitterSpawn.Spawn(new RngStreams(Seed), Breeds, 8, Peers(2), float.NaN).Status);
    }
}
