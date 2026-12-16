using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Security.Cryptography;
using System.Text;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M4 full-snapshot hash determinism and mutation sensitivity oracles
/// (pig-game-base/architecture/m4-snapshot-hash-oracles.md, issue #1220):
/// - Layer B: canonical ksnap-canon/1 SHA-256 vectors (S0, groups A, C, E, B, H, D, R) and Sim.Core RngStreams vectors.
/// - Layer A: Sim.Core runtime determinism (SimWorldState / SimSnapshot.ComputeWorldHash, T0World.StateHash,
///   CommandQueue canonical ordering, ContentVersion sensitivity, save/load roundtrip).
/// </summary>
public sealed class SnapshotHashOraclesTests
{
    private const string H0 = "4d59d731894e149a816d9ff0843e7f37050f634343568795648610861cce949c";
    private const string PublicProjectionSha = "9c66ffb6471db18172f5cf8dbf4bfcf36a7102ce8eab6d966d47036400b4855a";
    private const string H01bSha = "ea0288188f5b6831adbb72a76dcb680ada48fae5690cad6152112a8097b969bf";
    private const string H02bSha = "26fcfa2b16c07e2a386e357a445223456b0989b409aa280093905ded00f99ae3";
    private const string D01bSha = "04040a6fdde56824e10c9022c596bd0b34137e4b1bf02d2764b54365b58716fb";

    private const string ExpectedS0Canonical =
        "{\"domain\":\"sim.snapshot.full/1\",\"events\":[{\"detailId\":\"qa.door.open\",\"kind\":2,\"subjectId\":3}," +
        "{\"detailId\":\"qa.alarm.active\",\"kind\":3,\"subjectId\":4}],\"pigs\":[{\"controllerPeerId\":7,\"id\":11," +
        "\"position\":{\"x\":\"0x3fa00000\",\"y\":\"0x3f000000\",\"z\":\"0xc0300000\"},\"velocity\":{\"x\":\"0x3e000000\"," +
        "\"y\":\"0xbe800000\",\"z\":\"0x3f000000\"}},{\"controllerPeerId\":0,\"id\":22,\"position\":{\"x\":\"0xc0900000\"," +
        "\"y\":\"0x3fe00000\",\"z\":\"0x41040000\"},\"velocity\":{\"x\":\"0xbf000000\",\"y\":\"0x3e800000\",\"z\":\"0xbe000000\"}}]," +
        "\"privateWorld\":{\"alarmStates\":[{\"id\":4,\"state\":\"active\"}],\"doorStates\":[{\"id\":3,\"state\":\"open\"}]," +
        "\"vote\":{\"ballots\":[{\"option\":\"qa.left\",\"peerId\":7},{\"option\":\"qa.right\",\"peerId\":9}]," +
        "\"countdownEndTick\":130,\"kind\":\"qa.route\",\"options\":[\"qa.left\",\"qa.right\"],\"voteId\":5}}," +
        "\"sharedRng\":{\"runSeed\":439,\"streams\":[{\"draws\":5,\"inc\":\"0x0d7cdc8e6eee2fd7\",\"name\":\"ai.humans\"," +
        "\"state\":\"0x0015557bec772888\"},{\"draws\":3,\"inc\":\"0xfcad1179e5099051\",\"name\":\"herd\"," +
        "\"state\":\"0xd8d84ff5e1ab9982\"},{\"draws\":2,\"inc\":\"0x8bccf7f6890b172d\",\"name\":\"levelgen\"," +
        "\"state\":\"0xd7e0c28559caf1f5\"}]},\"tick\":120,\"tickHz\":30}";

    // -------------------------------------------------------------------------
    // Part 1: Layer B — RngStreams PCG32 & ksnap-canon/1 SHA-256 oracles
    // -------------------------------------------------------------------------

    public static IEnumerable<object[]> RngOracleCases()
    {
        yield return [439UL, "herd", 0, 0xec0e7cc354a7376fUL, 0xfcad1179e5099051UL];
        yield return [439UL, "ai.humans", 0, 0xac81ea7e1d35ccf1UL, 0x0d7cdc8e6eee2fd7UL];
        yield return [439UL, "levelgen", 0, 0xf9543a10f5076787UL, 0x8bccf7f6890b172dUL];
        yield return [439UL, "herd", 3, 0xd8d84ff5e1ab9982UL, 0xfcad1179e5099051UL];
        yield return [439UL, "ai.humans", 5, 0x0015557bec772888UL, 0x0d7cdc8e6eee2fd7UL];
        yield return [439UL, "levelgen", 2, 0xd7e0c28559caf1f5UL, 0x8bccf7f6890b172dUL];
        yield return [439UL, "herd", 4, 0x6f1548f3a2050a2bUL, 0xfcad1179e5099051UL];
        yield return [439UL, "ai.humans", 6, 0xe8951ef11423c7bfUL, 0x0d7cdc8e6eee2fd7UL];
        yield return [439UL, "ai.raiders", 0, 0xf144c4b3c3a0d46cUL, 0x6c14ecd6ee07fc41UL];
        yield return [440UL, "herd", 3, 0x2c2c2e5fed0e2387UL, 0xab87ed04f0769c9bUL];
        yield return [440UL, "ai.humans", 5, 0x86fb5863dfcf05e8UL, 0x19de11fe553e4211UL];
        yield return [440UL, "levelgen", 2, 0x8009e65fd7b6dd5dUL, 0x3bb5d7deeea7a6e3UL];
    }

    [Theory]
    [MemberData(nameof(RngOracleCases))]
    public void RngOracles_MatchSimCorePcg32StateAndIncrement(
        ulong runSeed, string streamName, int draws, ulong expectedState, ulong expectedInc)
    {
        Pcg32 gen = RngStreams.Create(runSeed, streamName);
        for (int i = 0; i < draws; i++)
            gen.NextUInt();

        ulong streamSeed = StableHash.StreamSeed(runSeed, streamName);
        ulong derivedInc = (StableHash.Mix64(streamSeed ^ 0x9E3779B97F4A7C15UL) << 1) | 1UL;

        Assert.Equal(expectedState, gen.State);
        Assert.Equal(expectedInc, derivedInc);
    }

    [Fact]
    public void CanonicalForm_S0_MatchesPinnedBytesAndSha256()
    {
        string s0Json = BuildS0Json();
        byte[] canonicalBytes = KSnapCanon.CanonicalBytes(KSnapCanon.ParseStrict(s0Json));

        Assert.Equal(1062, canonicalBytes.Length);
        Assert.Equal(ExpectedS0Canonical, Encoding.UTF8.GetString(canonicalBytes));
        Assert.Equal(H0, KSnapCanon.Sha256Hex(canonicalBytes));
    }

    private static readonly IReadOnlyDictionary<string, Func<JsonNode>> EquivalentBuilders =
        new Dictionary<string, Func<JsonNode>>(StringComparer.Ordinal)
        {
            ["A01"] = () => ReverseKeys(KSnapCanon.ParseStrict(BuildS0Json())),
            ["A02"] = () => KSnapCanon.ParseStrict(SerializeJson(KSnapCanon.ParseStrict(BuildS0Json()), prettyCrlf: true)),
            ["A03"] = () => ReverseArray(KSnapCanon.ParseStrict(BuildS0Json()), "pigs"),
            ["A04"] = () => ReverseArray(KSnapCanon.ParseStrict(BuildS0Json()), "sharedRng", "streams"),
            ["A05"] = () => KSnapCanon.ParseStrict(
                BuildS0Json()
                    .Replace("\"x\":1.25,", "\"x\":1.2500,", StringComparison.Ordinal)
                    .Replace("\"z\":-2.75}", "\"z\":-27.5e-1}", StringComparison.Ordinal)
                    .Replace("\"x\":0.125,", "\"x\":12.5e-2,", StringComparison.Ordinal)),
            ["A06"] = () => KSnapCanon.ParseStrict(
                BuildS0Json().Replace("\"qa.door.open\"", "\"qa\\u002edoor\\u002eopen\"", StringComparison.Ordinal)),
            ["A07"] = () => ReverseArray(KSnapCanon.ParseStrict(BuildS0Json()), "privateWorld", "vote", "ballots"),
            ["C01"] = () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), "2026-12-13T10:07:31Z", "ephemeral", "capturedAtUtc"),
            ["C02"] = () =>
            {
                var doc = KSnapCanon.ParseStrict(BuildS0Json());
                SetField(doc, 5L, "ephemeral", "net", "rttMs");
                SetField(doc, 9L, "ephemeral", "net", "lossPercent");
                return doc;
            },
            ["C03"] = () => SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "0.125", "ephemeral", "net", "quantizationStep"),
            ["C04"] = () =>
            {
                var doc = KSnapCanon.ParseStrict(BuildS0Json());
                SetField(doc, 250L, "ephemeral", "render", "interpolationDelayMs");
                SetField(doc, 1L, "ephemeral", "render", "frameIndex");
                return doc;
            },
            ["C05"] = () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), 37L, "ephemeral", "guest", "localPredictionOffsetCm"),
            ["C06"] = () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), "synthetic-build-b", "ephemeral", "provenance", "buildSha"),
            ["E01"] = () => KSnapCanon.ParseStrict(ExpectedS0Canonical),
            ["E02"] = () =>
            {
                var doc = KSnapCanon.ParseStrict(BuildS0Json());
                SetField(doc, "2026-12-13T11:59:59Z", "ephemeral", "capturedAtUtc");
                SetField(doc, 0L, "ephemeral", "net", "rttMs");
                SetField(doc, 0L, "ephemeral", "net", "lossPercent");
                SetField(doc, 424242L, "ephemeral", "render", "frameIndex");
                SetField(doc, "synthetic-build-c", "ephemeral", "provenance", "buildSha");
                return KSnapCanon.ParseStrict(SerializeJson(doc, prettyCrlf: false));
            },
        };

    public static IEnumerable<object[]> EquivalentOracleCases() =>
        EquivalentBuilders.Keys.Select(id => new object[] { id });

    [Theory]
    [MemberData(nameof(EquivalentOracleCases))]
    public void GroupsACE_EquivalentCanonicalInputs_MatchH0(string caseId)
    {
        string hash = KSnapCanon.FullHash(EquivalentBuilders[caseId]());
        Assert.True(hash == H0, $"{caseId}: expected H0 ({H0}), got {hash}");
    }

    private static readonly IReadOnlyDictionary<string, (string ExpectedSha, Func<JsonNode> Build)> SensitiveBuilders =
        new Dictionary<string, (string, Func<JsonNode>)>(StringComparer.Ordinal)
        {
            ["B01"] = ("ae00914a629f560529cf240e49a833577cacaa5716bf14d53ecfd6179a2dbe7b",
                () => SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "1.5", "pigs", 0, "position", "x")),
            ["B02"] = ("05c6f64735620d462f1713d56f802595eb6d47a3aaefb84afd85ee5f87aa3731",
                () => SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "0.125", "pigs", 1, "velocity", "z")),
            ["B03"] = ("87c516e67a76dde1849625e09b1658e18749c16796ce679855d6f26433e4376c",
                () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), 8L, "pigs", 0, "controllerPeerId")),
            ["B04"] = ("9a1008ff28bde6d197f6f9a756370c1c5523695f65d3f92673885a7e44aa9031",
                () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), 23L, "pigs", 1, "id")),
            ["B05"] = ("20c0d10afcf9cd6c1363581b7bc95e616ef9449fd0ce07881470653ee088f635",
                () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), "closed", "privateWorld", "doorStates", 0, "state")),
            ["B06"] = ("be1b2a5c537f994a1ca2388d8cd612cbe44315d82f769b0c67a3c2915f4d74e3",
                () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), "qa.right", "privateWorld", "vote", "ballots", 1, "option")),
            ["B07"] = ("07fe1b741986ef9af2019ab84fe60f95ae2b28f075272794923f8c80cb9a1b40",
                () => SetField(KSnapCanon.ParseStrict(BuildS0Json()), 131L, "privateWorld", "vote", "countdownEndTick")),
            ["B08"] = ("4193846d052271c3951a2950f1832944a2a1cfdacd907fee418fae30ce4bbae2",
                () => KSnapCanon.ParseStrict(BuildS0Json(herdDraws: 4))),
            ["B09"] = ("9df3233cc9ea2d9fd0ebc1b29340c0ce5a5c9c366e6807888aebe1d8e0387201",
                () => KSnapCanon.ParseStrict(BuildS0Json(runSeed: 440))),
            ["B10"] = ("e131b9d2ccb452015ff424f076241275a6ef5bcb5f616fc9b4f1344571a1077d",
                () => AppendArray(KSnapCanon.ParseStrict(BuildS0Json()),
                    KSnapCanon.ParseStrict("{\"kind\":1,\"subjectId\":11,\"detailId\":\"qa.caught\"}"), "events")),
            ["B11"] = ("ebf55b48617457403b5dbb7b9e21c6a58a7ff6d5ebc5bcaf9b5b8a5927c3b5b9",
                () => ReverseArray(KSnapCanon.ParseStrict(BuildS0Json()), "events")),
            ["B12"] = ("0d9961f30ab796ae3f620bb7c4dd648c7fd090e2c1624e0584f3a135c91e6e0b",
                () => KSnapCanon.ParseStrict(BuildS0Json(tick: 121))),
            ["B13"] = ("03525905926f75735147efe73cf64cd33b2a97805e27de63422ea587364aa00d",
                () => KSnapCanon.ParseStrict(BuildS0Json(extraStream: "ai.raiders"))),
            ["B14"] = ("2b31d1e9f41602e673d1e5f5033c2d2abd9c0811edad8d9c06ea2e2a048dc95c",
                () => AppendArray(KSnapCanon.ParseStrict(BuildS0Json()),
                    KSnapCanon.ParseStrict("{\"id\":33,\"position\":{\"x\":0.0,\"y\":0.0,\"z\":0.0},\"velocity\":{\"x\":0.0,\"y\":0.0,\"z\":0.0},\"controllerPeerId\":0}"),
                    "pigs")),
            ["B15"] = ("3afb5edeea81bdb5ebd6b408858cb1a1e1125494a8967caf02ef3b6f932d3411",
                () => AppendArray(KSnapCanon.ParseStrict(BuildS0Json()),
                    KSnapCanon.ParseStrict("{\"id\":6,\"state\":\"open\"}"), "privateWorld", "doorStates")),
        };

    public static IEnumerable<object[]> SensitiveOracleCases() =>
        SensitiveBuilders.Select(kv => new object[] { kv.Key, kv.Value.ExpectedSha });

    [Theory]
    [MemberData(nameof(SensitiveOracleCases))]
    public void GroupB_SingleStateMutation_ChangesHashAndMatchesOracle(string caseId, string expectedSha)
    {
        string actual = KSnapCanon.FullHash(SensitiveBuilders[caseId].Build());
        Assert.NotEqual(H0, actual);
        Assert.True(actual == expectedSha, $"{caseId}: expected {expectedSha}, got {actual}");
    }

    [Fact]
    public void GroupB_AllFifteenMutantHashesAreDistinct()
    {
        var hashes = SensitiveBuilders.Values
            .Select(entry => KSnapCanon.FullHash(entry.Build()))
            .Append(H0)
            .ToArray();
        Assert.Equal(16, hashes.Distinct(StringComparer.Ordinal).Count());
    }

    [Fact]
    public void GroupH_HiddenWorldAndSharedPrngMutations_DivergeOnSameTickWhilePublicProjectionIsBlind()
    {
        JsonNode s0 = KSnapCanon.ParseStrict(BuildS0Json());
        JsonNode h01b = KSnapCanon.ParseStrict(BuildS0Json(humanDraws: 6));
        JsonNode h02b = SetField(KSnapCanon.ParseStrict(BuildS0Json()), "resolved", "privateWorld", "alarmStates", 0, "state");

        Assert.Equal(H0, KSnapCanon.FullHash(s0));
        Assert.Equal(H01bSha, KSnapCanon.FullHash(h01b));
        Assert.Equal(H02bSha, KSnapCanon.FullHash(h02b));
        Assert.NotEqual(H0, KSnapCanon.FullHash(h01b));
        Assert.NotEqual(H0, KSnapCanon.FullHash(h02b));

        // H03 negative control: rounded public projection matches across all three.
        Assert.Equal(PublicProjectionSha, KSnapCanon.PublicProjectionHash(s0));
        Assert.Equal(PublicProjectionSha, KSnapCanon.PublicProjectionHash(h01b));
        Assert.Equal(PublicProjectionSha, KSnapCanon.PublicProjectionHash(h02b));
    }

    [Fact]
    public void GroupD_SubQuantizationChange_SeparatesFullHashesWhilePublicProjectionCoincides()
    {
        JsonNode s0 = KSnapCanon.ParseStrict(BuildS0Json());
        JsonNode d01b = SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "1.28125", "pigs", 0, "position", "x");

        Assert.Equal(H0, KSnapCanon.FullHash(s0));
        Assert.Equal(D01bSha, KSnapCanon.FullHash(d01b));
        Assert.NotEqual(KSnapCanon.FullHash(s0), KSnapCanon.FullHash(d01b));

        Assert.Equal(PublicProjectionSha, KSnapCanon.PublicProjectionHash(s0));
        Assert.Equal(PublicProjectionSha, KSnapCanon.PublicProjectionHash(d01b));
    }

    [Fact]
    public void GroupR_MalformedAndNonExactInputs_AreRejected()
    {
        // R01: duplicate keys (direct, reversed, escaped, nested)
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"domain\":\"sim.snapshot.full/1\",\"domain\":\"x\"}"));
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"x\":1,\"\\u0078\":1}"));
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"ephemeral\":{\"x\":1,\"x\":2}}"));

        // R02: unexpected key pigs[0].position.w
        var r02 = KSnapCanon.ParseStrict(BuildS0Json());
        SetFloat(r02, "0.0", "pigs", 0, "position", "w");
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(r02));

        // R03: non-binary32 float (1.1 and high-precision non-exact decimal that rounds in binary64)
        var r03 = SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "1.1", "pigs", 0, "position", "x");
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(r03));
        var r03Precision = SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "1.25000000000000000000000000001", "pigs", 0, "position", "x");
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(r03Precision));

        // R04: duplicate pig id
        var r04 = SetField(KSnapCanon.ParseStrict(BuildS0Json()), 11L, "pigs", 1, "id");
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(r04));

        // R05: disallowed stream name in v1
        var r05 = KSnapCanon.ParseStrict(BuildS0Json(extraStream: "Herd Stream"));
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(r05));

        // Reject float in integer field, invalid JSON constants, leading zeros, unpaired surrogates
        var badTickHz = SetFloat(KSnapCanon.ParseStrict(BuildS0Json()), "30.0", "tickHz");
        Assert.Throws<CanonException>(() => KSnapCanon.FullHash(badTickHz));
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"a\":NaN}"));
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"a\":01}"));
        Assert.Throws<CanonException>(() => KSnapCanon.ParseStrict("{\"a\":\"\\ud800\"}"));
    }

    // -------------------------------------------------------------------------
    // Part 2: Layer A — Sim.Core runtime determinism, save/load, entity, content & command-order oracles
    // -------------------------------------------------------------------------

    [Fact]
    public void LayerA_IdenticalRunsAndSaveLoadRoundtrip_ProduceIdenticalWorldHash()
    {
        SimWorldState runA = BuildS0World();
        SimWorldState runB = BuildS0World(reverseInsertOrder: true);

        ulong hashA = runA.Capture().ComputeWorldHash();
        ulong hashB = runB.Capture().ComputeWorldHash();
        Assert.Equal(hashA, hashB);

        // Serializer roundtrip into a dirty world restores identical world hash and future trajectory.
        byte[] wire = SimSnapshotSerializer.Serialize(runA.Capture());
        var restoredFromWire = new SimWorldState(tick: 999, rng: new RngStreams(439));
        restoredFromWire.AddPig(new PigSnapshot(99, Vector3.One, Vector3.One, 1));
        restoredFromWire.SetPrivateState("stale", [1, 2, 3]);
        restoredFromWire.Apply(SimSnapshotSerializer.Deserialize(wire));
        Assert.Equal(hashA, restoredFromWire.Capture().ComputeWorldHash());

        // RunSaveSnapshot roundtrip with different ephemeral CreatedUtc keeps identical world hash.
        string layout = "{\"stage\":\"s1\"}";
        string cv = new('a', 64);
        SaveEnvelope save1 = RunSaveSnapshot.Create(runA, layout, cv, "0.4.0", "2026-12-15T10:00:00Z");
        SaveEnvelope save2 = RunSaveSnapshot.Create(runB, layout, cv, "0.4.0", "2026-12-15T11:30:00Z");
        var restored1 = new SimWorldState(rng: new RngStreams(439));
        var restored2 = new SimWorldState(rng: new RngStreams(439));
        Assert.True(RunSaveSnapshot.Restore(save1, restored1).IsSuccess);
        Assert.True(RunSaveSnapshot.Restore(save2, restored2).IsSuccess);
        Assert.Equal(hashA, restored1.Capture().ComputeWorldHash());
        Assert.Equal(hashA, restored2.Capture().ComputeWorldHash());

        // Continuing both worlds identically after restore keeps hashes equal.
        foreach (var w in new[] { runA, restored1 })
        {
            long t = w.BeginTick();
            uint draw = w.Rng!.Get("herd").NextUInt();
            w.SetKinematics(11, new Vector3(1.25f + (draw & 3), 0.5f, -2.75f), new Vector3(0.25f, 0f, 0f));
            w.ConfirmInput(11, t);
            w.Emit(new SimEvent(SimEventKind.DoorChanged, 3, "qa.door.closed"));
        }
        Assert.Equal(runA.Capture().ComputeWorldHash(), restored1.Capture().ComputeWorldHash());
    }

    [Fact]
    public void LayerA_SingleMutationOfAnyEntityEventPrivateOrRngState_ChangesWorldHashOnSameTick()
    {
        ulong baseline = BuildS0World().Capture().ComputeWorldHash();

        var variants = new (string Id, Func<SimWorldState> Build)[]
        {
            ("B01_posX", () =>
            {
                var w = BuildS0World();
                w.TryGetPig(11, out var p);
                w.SetKinematics(11, new Vector3(1.5f, p.Position.Y, p.Position.Z), p.Velocity);
                return w;
            }),
            ("B02_velZ", () =>
            {
                var w = BuildS0World();
                w.TryGetPig(22, out var p);
                w.SetKinematics(22, p.Position, new Vector3(p.Velocity.X, p.Velocity.Y, 0.125f));
                return w;
            }),
            ("B03_controllerPeer", () =>
            {
                var w = BuildS0World();
                w.ChangeController(11, 8UL);
                return w;
            }),
            ("B04_pigId", () => BuildS0World(secondPigId: 23)),
            ("B05_doorState", () => BuildS0World(doorState: "closed")),
            ("B06_voteBallot", () => BuildS0World(peer7Ballot: "qa.right")),
            ("B07_voteCountdown", () => BuildS0World(countdownEndTick: 131)),
            ("B08_herdDraw", () => BuildS0World(herdDraws: 4)),
            ("B09_runSeed", () => BuildS0World(runSeed: 440UL)),
            ("B10_addedEvent", () =>
            {
                var w = BuildS0World();
                w.Emit(new SimEvent(SimEventKind.PigCaught, 11, "qa.caught"));
                return w;
            }),
            ("B11_swappedEvents", () => BuildS0World(swapEvents: true)),
            ("B12_tick", () => BuildS0World(tick: 121)),
            ("B13_addedDrawnStream", () =>
            {
                var w = BuildS0World();
                w.Rng!.Get("ai.raiders").NextUInt();
                return w;
            }),
            ("B14_addedPig", () =>
            {
                var w = BuildS0World();
                w.AddPig(new PigSnapshot(33, Vector3.Zero, Vector3.Zero, 0));
                return w;
            }),
            ("B15_addedDoor", () => BuildS0World(extraDoor: true)),
            ("H01_humansDrawSamePigs", () => BuildS0World(humanDraws: 6)),
            ("H02_alarmStateSamePigs", () => BuildS0World(alarmState: "resolved")),
            ("D01_subQuantizationPos", () =>
            {
                var w = BuildS0World();
                w.TryGetPig(11, out var p);
                w.SetKinematics(11, new Vector3(1.28125f, p.Position.Y, p.Position.Z), p.Velocity);
                return w;
            }),
            ("ConfirmedInputTick", () =>
            {
                var w = BuildS0World();
                w.ConfirmInput(11, 120);
                return w;
            }),
        };

        var seen = new HashSet<ulong> { baseline };
        foreach (var (id, build) in variants)
        {
            ulong hash = build().Capture().ComputeWorldHash();
            Assert.True(hash != baseline, $"{id}: ComputeWorldHash did not change on mutation.");
            Assert.True(seen.Add(hash), $"{id}: hash collided with another variant ({hash:x16}).");
        }

        // Contract detail: creating an untouched stream in RngStreams without drawing preserves ExportState.
        var untouchedWorld = BuildS0World();
        untouchedWorld.Rng!.Get("ai.raiders");
        Assert.Equal(baseline, untouchedWorld.Capture().ComputeWorldHash());
    }

    [Fact]
    public void LayerA_ContentVersionMutation_ChangesWorldStateHashAndRejectsMismatchedLoad()
    {
        T0Stage stage = T0Content.Stage;
        const ulong seed = 42UL;

        string versionA = ContentVersion.Compute([KeyValuePair.Create("data/tunables.json", "{\"speed\":1.0}"u8.ToArray())]);
        string versionB = ContentVersion.Compute([KeyValuePair.Create("data/tunables.json", "{\"speed\":1.1}"u8.ToArray())]);
        Assert.NotEqual(versionA, versionB);

        LayoutDescriptor generated = stage.Generate(seed).Layout;
        var layoutA = new LayoutDescriptor(seed, stage.StageId, versionA, generated.GenerationContextHash, generated.Slots.ToArray(), generated.RainIntensity);
        var layoutB = new LayoutDescriptor(seed, stage.StageId, versionB, generated.GenerationContextHash, generated.Slots.ToArray(), generated.RainIntensity);

        // Same seed, same placements, same T0Map geometry — only ContentVersion differs.
        T0Map mapA = stage.BuildMap(layoutA);
        T0Map mapB = stage.BuildMap(layoutB);
        Assert.NotEqual(mapA.LayoutHash, mapB.LayoutHash);

        var config = new T0Config(players: 1, siblings: 3, model: SiblingModel.Accumulator);
        var worldA1 = new T0World(mapA, seed, config);
        var worldA2 = new T0World(mapA, seed, config);
        var worldB = new T0World(mapB, seed, config);

        Assert.Equal(worldA1.StateHash(), worldA2.StateHash());
        Assert.NotEqual(worldA1.StateHash(), worldB.StateHash());

        worldA1.Step(30);
        worldA2.Step(30);
        worldB.Step(30);
        Assert.Equal(worldA1.StateHash(), worldA2.StateHash());
        Assert.NotEqual(worldA1.StateHash(), worldB.StateHash());

        // T0Session refuses to load a layout whose ContentVersion mismatches the stage catalog.
        var session = new T0Session([stage], config);
        Assert.Throws<ArgumentException>(() => session.Load(layoutB));
    }

    [Fact]
    public void LayerA_CommandArrivalOrderIsInvariant_WhileCommandExecutionOrderChangesHash()
    {
        T0Stage stage = T0Content.Stage;
        const ulong seed = 42UL;
        var config = new T0Config(players: 2, siblings: 3, model: SiblingModel.Accumulator);
        T0Session source = T0Content.Session(seed, config);
        T0World initial = source.Load(T0Content.StageId);
        T0KeyPoint feeder = initial.Map.Feeders[0];
        T0KeyPoint exit = initial.Map.Exits[0];
        LayoutDescriptor descriptor = source.Layout!;

        // 1. Same commands enqueued in opposite arrival order on CommandQueue produce identical hashes.
        var commands = new (int Slot, long Tick, int Kind, int Arg0, int Arg1)[]
        {
            (1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z),
            (2, 10, T0CommandKind.MoveTo, exit.X, exit.Z),
            (1, 12, T0CommandKind.Stop, 0, 0),
            (1, 15, T0CommandKind.MoveTo, exit.X, exit.Z),
        };
        ulong forwardRun = RunCommandsOnWorld(commands);
        ulong reverseArrivalRun = RunCommandsOnWorld(commands.Reverse());
        Assert.Equal(forwardRun, reverseArrivalRun);

        // 2. Swapping execution order of two non-commutative commands on the same tick changes T0World.StateHash.
        var orderMoveThenStop = new (int Slot, long Tick, int Kind, int Arg0, int Arg1)[]
        {
            (1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z),
            (1, 10, T0CommandKind.Stop, 0, 0),
        };
        var orderStopThenMove = new (int Slot, long Tick, int Kind, int Arg0, int Arg1)[]
        {
            (1, 10, T0CommandKind.Stop, 0, 0),
            (1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z),
        };
        Assert.NotEqual(RunCommandsOnWorld(orderMoveThenStop), RunCommandsOnWorld(orderStopThenMove));

        // 3. Same arrival-invariance and order-sensitivity check on SimWorldState + CommandQueue + ComputeWorldHash.
        var simOrderAB = new SimCommand[]
        {
            new(1, 0, 0, 1, 2, 0),
            new(1, 0, 1, 1, 5, 0),
        };
        var simOrderBA = new SimCommand[]
        {
            new(1, 0, 0, 1, 5, 0),
            new(1, 0, 1, 1, 2, 0),
        };
        ulong simForward = RunCommandsOnSimWorld(simOrderAB);
        ulong simReversedArrival = RunCommandsOnSimWorld(simOrderAB.Reverse());
        ulong simSwappedExecution = RunCommandsOnSimWorld(simOrderBA);

        Assert.Equal(simForward, simReversedArrival);
        Assert.NotEqual(simForward, simSwappedExecution);

        ulong RunCommandsOnWorld(IEnumerable<(int Slot, long Tick, int Kind, int Arg0, int Arg1)> input)
        {
            var session = new T0Session([stage], config);
            T0World world = session.Load(descriptor);
            foreach (var cmd in input)
                Assert.True(world.TryEnqueueInput(cmd.Slot, cmd.Tick, cmd.Kind, cmd.Arg0, cmd.Arg1));
            world.Step(25);
            return world.StateHash();
        }

        static ulong RunCommandsOnSimWorld(IEnumerable<SimCommand> input)
        {
            var world = new SimWorldState(tick: 0, rng: new RngStreams(439));
            world.AddPig(new PigSnapshot(11, Vector3.Zero, Vector3.Zero, 7));
            var queue = new CommandQueue();
            foreach (var cmd in input)
                Assert.True(queue.TryEnqueue(cmd));

            long tick = world.BeginTick();
            var drained = new List<SimCommand>();
            queue.DrainThrough(tick, drained);
            foreach (var cmd in drained)
            {
                world.TryGetPig(11, out var pig);
                var vel = new Vector3(cmd.Arg0, 0f, 0f);
                world.SetKinematics(11, pig.Position + vel, vel);
                world.ConfirmInput(11, cmd.Tick);
                world.Emit(new SimEvent(SimEventKind.DoorChanged, cmd.Arg0, "cmd.applied"));
            }
            return world.Capture().ComputeWorldHash();
        }
    }

    // -------------------------------------------------------------------------
    // Helpers: S0 builders for Layer A (SimWorldState) and Layer B (JSON)
    // -------------------------------------------------------------------------

    private static SimWorldState BuildS0World(
        long tick = 120,
        ulong runSeed = 439UL,
        int herdDraws = 3,
        int humanDraws = 5,
        int levelgenDraws = 2,
        int secondPigId = 22,
        string doorState = "open",
        string alarmState = "active",
        string peer7Ballot = "qa.left",
        long countdownEndTick = 130,
        bool swapEvents = false,
        bool extraDoor = false,
        bool reverseInsertOrder = false)
    {
        var rng = new RngStreams(runSeed);
        Advance(rng.Get("herd"), herdDraws);
        Advance(rng.Get("ai.humans"), humanDraws);
        Advance(rng.Get("levelgen"), levelgenDraws);

        var world = new SimWorldState(tick, rng);
        var pig11 = new PigSnapshot(11, new Vector3(1.25f, 0.5f, -2.75f), new Vector3(0.125f, -0.25f, 0.5f), 7);
        var pig2 = new PigSnapshot(secondPigId, new Vector3(-4.5f, 1.75f, 8.25f), new Vector3(-0.5f, 0.25f, -0.125f), 0);
        if (reverseInsertOrder)
        {
            world.AddPig(pig2);
            world.AddPig(pig11);
        }
        else
        {
            world.AddPig(pig11);
            world.AddPig(pig2);
        }

        var ev1 = new SimEvent(SimEventKind.DoorChanged, 3, "qa.door.open");
        var ev2 = new SimEvent(SimEventKind.AlarmChanged, 4, "qa.alarm.active");
        if (swapEvents)
        {
            world.Emit(ev2);
            world.Emit(ev1);
        }
        else
        {
            world.Emit(ev1);
            world.Emit(ev2);
        }

        string doorBytes = extraDoor ? $"3:{doorState};6:open" : $"3:{doorState}";
        var sections = new (string Key, string Value)[]
        {
            ("private.doors", doorBytes),
            ("private.alarms", $"4:{alarmState}"),
            ("private.vote", $"5:qa.route:7={peer7Ballot};9=qa.right:{countdownEndTick}"),
        };
        foreach (var (key, val) in reverseInsertOrder ? sections.Reverse() : sections)
            world.SetPrivateState(key, Encoding.UTF8.GetBytes(val));

        return world;

        static void Advance(Pcg32 gen, int draws)
        {
            for (int i = 0; i < draws; i++)
                gen.NextUInt();
        }
    }

    private static string BuildS0Json(
        long tick = 120,
        ulong runSeed = 439,
        int herdDraws = 3,
        int humanDraws = 5,
        int levelgenDraws = 2,
        string? extraStream = null)
    {
        var streamEntries = new List<string>
        {
            StreamJson(runSeed, "herd", herdDraws),
            StreamJson(runSeed, "ai.humans", humanDraws),
            StreamJson(runSeed, "levelgen", levelgenDraws),
        };
        if (extraStream != null)
            streamEntries.Add(StreamJson(runSeed, extraStream, 0));

        return "{" +
            "\"domain\":\"sim.snapshot.full/1\"," +
            $"\"tick\":{tick}," +
            "\"tickHz\":30," +
            "\"pigs\":[" +
                "{\"id\":11,\"position\":{\"x\":1.25,\"y\":0.5,\"z\":-2.75}," +
                 "\"velocity\":{\"x\":0.125,\"y\":-0.25,\"z\":0.5},\"controllerPeerId\":7}," +
                "{\"id\":22,\"position\":{\"x\":-4.5,\"y\":1.75,\"z\":8.25}," +
                 "\"velocity\":{\"x\":-0.5,\"y\":0.25,\"z\":-0.125},\"controllerPeerId\":0}" +
            "]," +
            "\"events\":[" +
                "{\"kind\":2,\"subjectId\":3,\"detailId\":\"qa.door.open\"}," +
                "{\"kind\":3,\"subjectId\":4,\"detailId\":\"qa.alarm.active\"}" +
            "]," +
            "\"privateWorld\":{" +
                "\"doorStates\":[{\"id\":3,\"state\":\"open\"}]," +
                "\"alarmStates\":[{\"id\":4,\"state\":\"active\"}]," +
                "\"vote\":{" +
                    "\"voteId\":5,\"kind\":\"qa.route\"," +
                    "\"options\":[\"qa.left\",\"qa.right\"]," +
                    "\"ballots\":[{\"peerId\":9,\"option\":\"qa.right\"},{\"peerId\":7,\"option\":\"qa.left\"}]," +
                    "\"countdownEndTick\":130" +
                "}" +
            "}," +
            $"\"sharedRng\":{{\"runSeed\":{runSeed},\"streams\":[{string.Join(",", streamEntries)}]}}," +
            "\"ephemeral\":{" +
                "\"capturedAtUtc\":\"2026-12-13T10:00:00Z\"," +
                "\"net\":{\"rttMs\":42,\"lossPercent\":2,\"quantizationStep\":0.25}," +
                "\"render\":{\"interpolationDelayMs\":100,\"frameIndex\":987654}," +
                "\"guest\":{\"localPredictionOffsetCm\":0}," +
                "\"provenance\":{\"buildSha\":\"synthetic-build-a\",\"runtime\":\"synthetic\"}" +
            "}" +
        "}";

        static string StreamJson(ulong seed, string name, int draws)
        {
            Pcg32 gen = RngStreams.Create(seed, name);
            for (int i = 0; i < draws; i++)
                gen.NextUInt();
            ulong streamSeed = StableHash.StreamSeed(seed, name);
            ulong inc = (StableHash.Mix64(streamSeed ^ 0x9E3779B97F4A7C15UL) << 1) | 1UL;
            return $"{{\"name\":\"{name}\",\"state\":\"0x{gen.State:x16}\",\"inc\":\"0x{inc:x16}\",\"draws\":{draws}}}";
        }
    }

    private static string SerializeJson(JsonNode root, bool prettyCrlf)
    {
        var sb = new StringBuilder();
        WriteNode(root, 0, sb, prettyCrlf);
        return sb.ToString();

        static void WriteNode(JsonNode node, int indent, StringBuilder sb, bool pretty)
        {
            switch (node)
            {
                case JsonObj obj:
                    sb.Append('{');
                    if (pretty && obj.Entries.Count > 0) sb.Append("\r\n");
                    int i = 0;
                    foreach (var kv in obj.Entries)
                    {
                        if (pretty) sb.Append(' ', (indent + 1) * 4);
                        KSnapCanon.WriteQuoted(kv.Key, sb);
                        sb.Append(pretty ? ": " : ":");
                        WriteNode(kv.Value, indent + 1, sb, pretty);
                        if (++i < obj.Entries.Count) sb.Append(',');
                        if (pretty) sb.Append("\r\n");
                    }
                    if (pretty && obj.Entries.Count > 0) sb.Append(' ', indent * 4);
                    sb.Append('}');
                    break;
                case JsonArr arr:
                    sb.Append('[');
                    if (pretty && arr.Items.Count > 0) sb.Append("\r\n");
                    for (int j = 0; j < arr.Items.Count; j++)
                    {
                        if (pretty) sb.Append(' ', (indent + 1) * 4);
                        WriteNode(arr.Items[j], indent + 1, sb, pretty);
                        if (j + 1 < arr.Items.Count) sb.Append(',');
                        if (pretty) sb.Append("\r\n");
                    }
                    if (pretty && arr.Items.Count > 0) sb.Append(' ', indent * 4);
                    sb.Append(']');
                    break;
                case JsonStr s:
                    KSnapCanon.WriteQuoted(s.Value, sb);
                    break;
                case JsonNum n:
                    sb.Append(n.Raw);
                    break;
                case JsonLiteral lit:
                    sb.Append(lit.Kind);
                    break;
                default:
                    throw new InvalidOperationException();
            }
        }
    }

    private static JsonNode ReverseKeys(JsonNode node) => node switch
    {
        JsonObj obj => new JsonObj(obj.Entries.AsEnumerable().Reverse()
            .Select(kv => new KeyValuePair<string, JsonNode>(kv.Key, ReverseKeys(kv.Value))).ToList()),
        JsonArr arr => new JsonArr(arr.Items.Select(ReverseKeys).ToList()),
        _ => node,
    };

    private static JsonNode Navigate(JsonNode root, params object[] path)
    {
        JsonNode cur = root;
        foreach (object step in path)
        {
            cur = step switch
            {
                string key when cur is JsonObj obj => obj[key],
                int idx when cur is JsonArr arr => arr.Items[idx],
                _ => throw new InvalidOperationException($"Invalid path step {step}"),
            };
        }
        return cur;
    }

    private static JsonNode ReverseArray(JsonNode root, params object[] path)
    {
        var arr = (JsonArr)Navigate(root, path);
        arr.Items.Reverse();
        return root;
    }

    private static JsonNode AppendArray(JsonNode root, JsonNode item, params object[] path)
    {
        var arr = (JsonArr)Navigate(root, path);
        arr.Items.Add(item);
        return root;
    }

    private static JsonNode SetField(JsonNode root, string value, params object[] path) =>
        SetNode(root, new JsonStr(value), path);

    private static JsonNode SetField(JsonNode root, long value, params object[] path) =>
        SetNode(root, new JsonNum(value.ToString(CultureInfo.InvariantCulture), isInt: true, value), path);

    private static JsonNode SetFloat(JsonNode root, string rawNumber, params object[] path) =>
        SetNode(root, new JsonNum(rawNumber, isInt: false, null), path);

    private static JsonNode SetNode(JsonNode root, JsonNode replacement, params object[] path)
    {
        JsonNode parent = Navigate(root, path[..^1]);
        object last = path[^1];
        if (last is string key && parent is JsonObj obj)
            obj.Set(key, replacement);
        else if (last is int idx && parent is JsonArr arr)
            arr.Items[idx] = replacement;
        else
            throw new InvalidOperationException();
        return root;
    }

    // -------------------------------------------------------------------------
    // Test-local ksnap-canon/1 parser, validator & canonical encoder
    // -------------------------------------------------------------------------

    private sealed class CanonException(string message) : Exception(message);

    private abstract class JsonNode;

    private sealed class JsonObj(List<KeyValuePair<string, JsonNode>> entries) : JsonNode
    {
        public List<KeyValuePair<string, JsonNode>> Entries { get; } = entries;

        public JsonNode this[string key]
        {
            get
            {
                foreach (var kv in Entries)
                    if (kv.Key == key) return kv.Value;
                throw new CanonException($"Missing key '{key}'.");
            }
        }

        public bool ContainsKey(string key) => Entries.Any(kv => kv.Key == key);

        public void Set(string key, JsonNode value)
        {
            for (int i = 0; i < Entries.Count; i++)
            {
                if (Entries[i].Key == key)
                {
                    Entries[i] = new KeyValuePair<string, JsonNode>(key, value);
                    return;
                }
            }
            Entries.Add(new KeyValuePair<string, JsonNode>(key, value));
        }
    }

    private sealed class JsonArr(List<JsonNode> items) : JsonNode
    {
        public List<JsonNode> Items { get; } = items;
    }

    private sealed class JsonStr(string value) : JsonNode
    {
        public string Value { get; } = value;
    }

    private sealed class JsonNum(string raw, bool isInt, long? intValue) : JsonNode
    {
        public string Raw { get; } = raw;
        public bool IsInt { get; } = isInt;
        public long? IntValue { get; } = intValue;
    }

    private sealed class JsonLiteral(string kind) : JsonNode
    {
        public string Kind { get; } = kind;
    }

    private static class KSnapCanon
    {
        public static JsonNode ParseStrict(string text)
        {
            var parser = new StrictJsonParser(text);
            return parser.ParseDocument();
        }

        public static string FullHash(JsonNode doc) => Sha256Hex(CanonicalBytes(doc));

        public static byte[] CanonicalBytes(JsonNode doc) => Encoding.UTF8.GetBytes(Encode(Canonicalize(doc)));

        public static string PublicProjectionHash(JsonNode doc, double step = 0.25)
        {
            JsonObj canon = Canonicalize(doc);
            if (double.IsNaN(step) || double.IsInfinity(step) || step <= 0)
                throw new CanonException("Projection step must be positive and finite.");

            string Quantize(JsonNode node)
            {
                string hex = ((JsonStr)node).Value;
                uint bits = uint.Parse(hex.AsSpan(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                float f = BitConverter.UInt32BitsToSingle(bits);
                double rounded = Math.Round(f / step, MidpointRounding.ToEven) * step;
                float qf = (float)rounded;
                if (qf == 0f) qf = 0f; // normalize -0f to +0f matching round(0) * step
                return $"0x{BitConverter.SingleToUInt32Bits(qf):x8}";
            }

            var pigsOut = new List<JsonNode>();
            foreach (JsonObj pig in ((JsonArr)canon["pigs"]).Items.Cast<JsonObj>())
            {
                var pos = (JsonObj)pig["position"];
                var vel = (JsonObj)pig["velocity"];
                pigsOut.Add(MakeObj(
                    ("controllerPeerId", pig["controllerPeerId"]),
                    ("id", pig["id"]),
                    ("position", MakeObj(("x", new JsonStr(Quantize(pos["x"]))), ("y", new JsonStr(Quantize(pos["y"]))), ("z", new JsonStr(Quantize(pos["z"]))))),
                    ("velocity", MakeObj(("x", new JsonStr(Quantize(vel["x"]))), ("y", new JsonStr(Quantize(vel["y"]))), ("z", new JsonStr(Quantize(vel["z"])))))));
            }

            var proj = MakeObj(
                ("domain", new JsonStr("sim.snapshot.public/1")),
                ("pigs", new JsonArr(pigsOut)),
                ("quantizationStep", new JsonStr($"0x{BitConverter.SingleToUInt32Bits((float)step):x8}")),
                ("tick", canon["tick"]));
            return Sha256Hex(Encoding.UTF8.GetBytes(Encode(proj)));
        }

        public static string Encode(JsonNode node)
        {
            var sb = new StringBuilder();
            WriteCanonical(node, sb);
            return sb.ToString();
        }

        public static string Sha256Hex(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

        public static void WriteQuoted(string value, StringBuilder sb)
        {
            sb.Append('"');
            foreach (char ch in value)
            {
                if (ch == '"') sb.Append("\\\"");
                else if (ch == '\\') sb.Append("\\\\");
                else if (ch < 0x20) sb.Append($"\\u{(int)ch:x4}");
                else sb.Append(ch);
            }
            sb.Append('"');
        }

        private static JsonObj Canonicalize(JsonNode node)
        {
            var doc = RequireObj(node, "/");
            RequireKeys(doc, "/", ["domain", "tick", "tickHz", "pigs", "events", "privateWorld", "sharedRng"], optional: ["ephemeral"]);
            if (RequireNonEmptyStr(doc["domain"], "/domain") != "sim.snapshot.full/1")
                throw new CanonException("/domain: expected 'sim.snapshot.full/1'.");

            var world = RequireObj(doc["privateWorld"], "/privateWorld");
            RequireKeys(world, "/privateWorld", ["doorStates", "alarmStates", "vote"]);

            return MakeObj(
                ("domain", new JsonStr("sim.snapshot.full/1")),
                ("events", CanonicalizeEvents(doc["events"], "/events")),
                ("pigs", CanonicalizePigs(doc["pigs"], "/pigs")),
                ("privateWorld", MakeObj(
                    ("alarmStates", CanonicalizeNamedStates(world["alarmStates"], "/privateWorld/alarmStates")),
                    ("doorStates", CanonicalizeNamedStates(world["doorStates"], "/privateWorld/doorStates")),
                    ("vote", CanonicalizeVote(world["vote"], "/privateWorld/vote")))),
                ("sharedRng", CanonicalizeSharedRng(doc["sharedRng"], "/sharedRng")),
                ("tick", IntNode(RequireInt(doc["tick"], "/tick"))),
                ("tickHz", IntNode(RequireInt(doc["tickHz"], "/tickHz"))));
        }

        private static JsonArr CanonicalizePigs(JsonNode node, string path)
        {
            var arr = RequireArr(node, path);
            if (arr.Items.Count == 0) throw new CanonException($"{path}: non-empty array required.");
            var sorted = new List<(long Id, JsonObj Obj)>();
            var seen = new HashSet<long>();
            for (int i = 0; i < arr.Items.Count; i++)
            {
                string p = $"{path}/{i}";
                var pig = RequireObj(arr.Items[i], p);
                RequireKeys(pig, p, ["id", "position", "velocity", "controllerPeerId"]);
                long id = RequireInt(pig["id"], p + "/id");
                if (!seen.Add(id)) throw new CanonException($"{p}/id: duplicate pig id.");
                sorted.Add((id, MakeObj(
                    ("controllerPeerId", IntNode(RequireInt(pig["controllerPeerId"], p + "/controllerPeerId"))),
                    ("id", IntNode(id)),
                    ("position", CanonicalizeVec(pig["position"], p + "/position")),
                    ("velocity", CanonicalizeVec(pig["velocity"], p + "/velocity")))));
            }
            sorted.Sort((a, b) => a.Id.CompareTo(b.Id));
            return new JsonArr(sorted.Select(x => (JsonNode)x.Obj).ToList());
        }

        private static JsonObj CanonicalizeVec(JsonNode node, string path)
        {
            var vec = RequireObj(node, path);
            RequireKeys(vec, path, ["x", "y", "z"]);
            return MakeObj(
                ("x", new JsonStr(RequireBinary32Hex(vec["x"], path + "/x"))),
                ("y", new JsonStr(RequireBinary32Hex(vec["y"], path + "/y"))),
                ("z", new JsonStr(RequireBinary32Hex(vec["z"], path + "/z"))));
        }

        private static JsonArr CanonicalizeEvents(JsonNode node, string path)
        {
            var arr = RequireArr(node, path);
            var list = new List<JsonNode>(arr.Items.Count);
            for (int i = 0; i < arr.Items.Count; i++)
            {
                string p = $"{path}/{i}";
                var ev = RequireObj(arr.Items[i], p);
                RequireKeys(ev, p, ["kind", "subjectId", "detailId"]);
                list.Add(MakeObj(
                    ("detailId", new JsonStr(RequireNonEmptyStr(ev["detailId"], p + "/detailId"))),
                    ("kind", IntNode(RequireInt(ev["kind"], p + "/kind"))),
                    ("subjectId", IntNode(RequireInt(ev["subjectId"], p + "/subjectId")))));
            }
            return new JsonArr(list);
        }

        private static JsonArr CanonicalizeNamedStates(JsonNode node, string path)
        {
            var arr = RequireArr(node, path);
            var sorted = new List<(long Id, JsonObj Obj)>();
            var seen = new HashSet<long>();
            for (int i = 0; i < arr.Items.Count; i++)
            {
                string p = $"{path}/{i}";
                var item = RequireObj(arr.Items[i], p);
                RequireKeys(item, p, ["id", "state"]);
                long id = RequireInt(item["id"], p + "/id");
                if (!seen.Add(id)) throw new CanonException($"{p}/id: duplicate id.");
                sorted.Add((id, MakeObj(
                    ("id", IntNode(id)),
                    ("state", new JsonStr(RequireNonEmptyStr(item["state"], p + "/state"))))));
            }
            sorted.Sort((a, b) => a.Id.CompareTo(b.Id));
            return new JsonArr(sorted.Select(x => (JsonNode)x.Obj).ToList());
        }

        private static JsonObj CanonicalizeVote(JsonNode node, string path)
        {
            var v = RequireObj(node, path);
            RequireKeys(v, path, ["voteId", "kind", "options", "ballots", "countdownEndTick"]);

            var optsArr = RequireArr(v["options"], path + "/options");
            if (optsArr.Items.Count == 0) throw new CanonException($"{path}/options: non-empty array required.");
            var options = new List<string>(optsArr.Items.Count);
            var optionSet = new HashSet<string>(StringComparer.Ordinal);
            foreach (JsonNode opt in optsArr.Items)
            {
                string s = RequireNonEmptyStr(opt, path + "/options");
                if (!optionSet.Add(s)) throw new CanonException($"{path}/options: duplicate option.");
                options.Add(s);
            }

            var ballotsArr = RequireArr(v["ballots"], path + "/ballots");
            var ballots = new List<(long PeerId, JsonObj Obj)>();
            var seenPeers = new HashSet<long>();
            for (int i = 0; i < ballotsArr.Items.Count; i++)
            {
                string p = $"{path}/ballots/{i}";
                var b = RequireObj(ballotsArr.Items[i], p);
                RequireKeys(b, p, ["peerId", "option"]);
                long peerId = RequireInt(b["peerId"], p + "/peerId");
                string option = RequireNonEmptyStr(b["option"], p + "/option");
                if (!seenPeers.Add(peerId) || !optionSet.Contains(option))
                    throw new CanonException($"{p}: duplicate peer or option outside options.");
                ballots.Add((peerId, MakeObj(("option", new JsonStr(option)), ("peerId", IntNode(peerId)))));
            }
            ballots.Sort((a, b) => a.PeerId.CompareTo(b.PeerId));

            return MakeObj(
                ("ballots", new JsonArr(ballots.Select(x => (JsonNode)x.Obj).ToList())),
                ("countdownEndTick", IntNode(RequireInt(v["countdownEndTick"], path + "/countdownEndTick"))),
                ("kind", new JsonStr(RequireNonEmptyStr(v["kind"], path + "/kind"))),
                ("options", new JsonArr(options.Select(o => (JsonNode)new JsonStr(o)).ToList())),
                ("voteId", IntNode(RequireInt(v["voteId"], path + "/voteId"))));
        }

        private static JsonObj CanonicalizeSharedRng(JsonNode node, string path)
        {
            var rng = RequireObj(node, path);
            RequireKeys(rng, path, ["runSeed", "streams"]);
            long runSeed = RequireInt(rng["runSeed"], path + "/runSeed");
            var arr = RequireArr(rng["streams"], path + "/streams");
            var streams = new List<(string Name, JsonObj Obj)>();
            var seenNames = new HashSet<string>(StringComparer.Ordinal);

            for (int i = 0; i < arr.Items.Count; i++)
            {
                string p = $"{path}/streams/{i}";
                var s = RequireObj(arr.Items[i], p);
                RequireKeys(s, p, ["name", "state", "inc", "draws"]);
                string name = RequireNonEmptyStr(s["name"], p + "/name");
                if (!IsValidV1Name(name) || !seenNames.Add(name))
                    throw new CanonException($"{p}/name: only [a-z0-9._] and unique allowed in v1.");
                string state = RequireHex64(s["state"], p + "/state");
                string inc = RequireHex64(s["inc"], p + "/inc");
                long draws = RequireInt(s["draws"], p + "/draws");
                if (draws < 0) throw new CanonException($"{p}/draws: must be non-negative.");

                streams.Add((name, MakeObj(
                    ("draws", IntNode(draws)),
                    ("inc", new JsonStr(inc)),
                    ("name", new JsonStr(name)),
                    ("state", new JsonStr(state)))));
            }
            streams.Sort((a, b) => string.CompareOrdinal(a.Name, b.Name));
            return MakeObj(
                ("runSeed", IntNode(runSeed)),
                ("streams", new JsonArr(streams.Select(x => (JsonNode)x.Obj).ToList())));
        }

        private static void WriteCanonical(JsonNode node, StringBuilder sb)
        {
            switch (node)
            {
                case JsonObj obj:
                    sb.Append('{');
                    bool first = true;
                    foreach (var kv in obj.Entries.OrderBy(e => e.Key, StringComparer.Ordinal))
                    {
                        if (!first) sb.Append(',');
                        first = false;
                        WriteQuoted(kv.Key, sb);
                        sb.Append(':');
                        WriteCanonical(kv.Value, sb);
                    }
                    sb.Append('}');
                    break;
                case JsonArr arr:
                    sb.Append('[');
                    for (int i = 0; i < arr.Items.Count; i++)
                    {
                        if (i > 0) sb.Append(',');
                        WriteCanonical(arr.Items[i], sb);
                    }
                    sb.Append(']');
                    break;
                case JsonStr s:
                    WriteQuoted(s.Value, sb);
                    break;
                case JsonNum n when n.IsInt && n.IntValue.HasValue:
                    sb.Append(n.IntValue.Value.ToString(CultureInfo.InvariantCulture));
                    break;
                default:
                    throw new CanonException("Canonical domain contains invalid node.");
            }
        }

        private static JsonObj MakeObj(params (string Key, JsonNode Value)[] pairs) =>
            new(pairs.Select(p => new KeyValuePair<string, JsonNode>(p.Key, p.Value)).ToList());

        private static JsonNum IntNode(long v) => new(v.ToString(CultureInfo.InvariantCulture), isInt: true, v);

        private static JsonObj RequireObj(JsonNode node, string path) =>
            node as JsonObj ?? throw new CanonException($"{path}: object required.");

        private static JsonArr RequireArr(JsonNode node, string path) =>
            node as JsonArr ?? throw new CanonException($"{path}: array required.");

        private static void RequireKeys(JsonObj obj, string path, string[] required, string[]? optional = null)
        {
            var allowed = new HashSet<string>(required, StringComparer.Ordinal);
            if (optional != null)
                foreach (string opt in optional) allowed.Add(opt);

            var present = new HashSet<string>(obj.Entries.Select(e => e.Key), StringComparer.Ordinal);
            var extra = present.Where(k => !allowed.Contains(k)).OrderBy(k => k, StringComparer.Ordinal).ToArray();
            var missing = required.Where(k => !present.Contains(k)).OrderBy(k => k, StringComparer.Ordinal).ToArray();
            if (extra.Length > 0 || missing.Length > 0)
                throw new CanonException($"{path}: unexpected [{string.Join(",", extra)}] missing [{string.Join(",", missing)}].");
        }

        private static long RequireInt(JsonNode node, string path)
        {
            if (node is JsonNum num && num.IsInt && num.IntValue.HasValue)
                return num.IntValue.Value;
            throw new CanonException($"{path}: integer required.");
        }

        private static string RequireNonEmptyStr(JsonNode node, string path)
        {
            if (node is not JsonStr s || s.Value.Length == 0)
                throw new CanonException($"{path}: non-empty string required.");
            foreach (char ch in s.Value)
                if (char.IsSurrogate(ch)) throw new CanonException($"{path}: unpaired surrogate.");
            return s.Value;
        }

        private static string RequireHex64(JsonNode node, string path)
        {
            string s = RequireNonEmptyStr(node, path);
            if (!IsHexPrefixed(s, 16))
                throw new CanonException($"{path}: 0x + 16 hex digits required.");
            return s.ToLowerInvariant();
        }

        private static string RequireBinary32Hex(JsonNode node, string path)
        {
            if (node is JsonStr str)
            {
                if (!IsHexPrefixed(str.Value, 8))
                    throw new CanonException($"{path}: float must be number or 0xHHHHHHHH.");
                return str.Value.ToLowerInvariant();
            }
            if (node is not JsonNum num)
                throw new CanonException($"{path}: float must be number or 0xHHHHHHHH.");
            if (!float.TryParse(num.Raw, NumberStyles.Float, CultureInfo.InvariantCulture, out float f) || !float.IsFinite(f))
                throw new CanonException($"{path}: does not fit binary32.");
            if (!IsExactDecimalForBinary32(num.Raw, f))
                throw new CanonException($"{path}: {num.Raw} is not exactly representable in binary32.");
            return $"0x{BitConverter.SingleToUInt32Bits(f):x8}";
        }

        private static bool IsExactDecimalForBinary32(string raw, float f)
        {
            // Parse exact rational m * 10^e10 from raw JSON decimal literal and compare to f = sig * 2^e2.
            ReadOnlySpan<char> s = raw.AsSpan();
            bool neg = s[0] == '-';
            if (neg) s = s[1..];
            int expIdx = s.IndexOfAny('e', 'E');
            int exp10 = 0;
            if (expIdx >= 0)
            {
                if (!int.TryParse(s[(expIdx + 1)..], NumberStyles.Integer, CultureInfo.InvariantCulture, out exp10))
                    return false;
                s = s[..expIdx];
            }
            int dotIdx = s.IndexOf('.');
            string digits;
            if (dotIdx >= 0)
            {
                ReadOnlySpan<char> frac = s[(dotIdx + 1)..];
                exp10 -= frac.Length;
                digits = string.Concat(s[..dotIdx], frac);
            }
            else
            {
                digits = s.ToString();
            }

            BigInteger decMant = BigInteger.Parse(digits, CultureInfo.InvariantCulture);
            if (neg) decMant = -decMant;
            if (decMant.IsZero) return f == 0f;

            uint bits = BitConverter.SingleToUInt32Bits(f);
            bool fNeg = (bits >> 31) != 0;
            int biasedExp = (int)((bits >> 23) & 0xFF);
            uint fracBits = bits & 0x7FFFFFU;
            BigInteger binMant = biasedExp == 0 ? fracBits : (1U << 23) | fracBits;
            if (fNeg) binMant = -binMant;
            int exp2 = biasedExp == 0 ? -149 : biasedExp - 150;

            BigInteger lhs = decMant;
            BigInteger rhs = binMant;
            if (exp10 >= 0) lhs *= BigInteger.Pow(10, exp10);
            else rhs *= BigInteger.Pow(10, -exp10);
            if (exp2 >= 0) rhs *= BigInteger.Pow(2, exp2);
            else lhs *= BigInteger.Pow(2, -exp2);
            return lhs == rhs;
        }

        private static bool IsHexPrefixed(string s, int hexDigits)
        {
            if (s.Length != 2 + hexDigits || s[0] != '0' || (s[1] != 'x' && s[1] != 'X'))
                return false;
            for (int i = 2; i < s.Length; i++)
            {
                char c = s[i];
                bool ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
                if (!ok) return false;
            }
            return true;
        }

        private static bool IsValidV1Name(string name)
        {
            foreach (char c in name)
            {
                bool ok = (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' || c == '_';
                if (!ok) return false;
            }
            return name.Length > 0;
        }
    }

    private ref struct StrictJsonParser(string source)
    {
        private readonly string _src = source;
        private int _pos = 0;

        public JsonNode ParseDocument()
        {
            SkipWs();
            JsonNode value = ParseValue();
            SkipWs();
            if (_pos != _src.Length)
                throw new CanonException($"Trailing content at position {_pos}.");
            return value;
        }

        private JsonNode ParseValue()
        {
            SkipWs();
            if (_pos >= _src.Length) throw new CanonException("Unexpected end of JSON.");
            return _src[_pos] switch
            {
                '{' => ParseObject(),
                '[' => ParseArray(),
                '"' => new JsonStr(ParseString()),
                't' => ParseLiteral("true"),
                'f' => ParseLiteral("false"),
                'n' => ParseLiteral("null"),
                '-' or >= '0' and <= '9' => ParseNumber(),
                _ => throw new CanonException($"Unexpected character '{_src[_pos]}' at {_pos}."),
            };
        }

        private JsonObj ParseObject()
        {
            _pos++; // '{'
            SkipWs();
            var entries = new List<KeyValuePair<string, JsonNode>>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            if (_pos < _src.Length && _src[_pos] == '}') { _pos++; return new JsonObj(entries); }

            while (true)
            {
                SkipWs();
                if (_pos >= _src.Length || _src[_pos] != '"')
                    throw new CanonException($"Expected object key at {_pos}.");
                string key = ParseString();
                if (!seen.Add(key))
                    throw new CanonException($"Duplicate object key '{key}'.");
                SkipWs();
                Expect(':');
                JsonNode value = ParseValue();
                entries.Add(new KeyValuePair<string, JsonNode>(key, value));
                SkipWs();
                if (_pos < _src.Length && _src[_pos] == ',') { _pos++; continue; }
                if (_pos < _src.Length && _src[_pos] == '}') { _pos++; break; }
                throw new CanonException($"Expected ',' or '}}' at {_pos}.");
            }
            return new JsonObj(entries);
        }

        private JsonArr ParseArray()
        {
            _pos++; // '['
            SkipWs();
            var items = new List<JsonNode>();
            if (_pos < _src.Length && _src[_pos] == ']') { _pos++; return new JsonArr(items); }

            while (true)
            {
                items.Add(ParseValue());
                SkipWs();
                if (_pos < _src.Length && _src[_pos] == ',') { _pos++; continue; }
                if (_pos < _src.Length && _src[_pos] == ']') { _pos++; break; }
                throw new CanonException($"Expected ',' or ']' at {_pos}.");
            }
            return new JsonArr(items);
        }

        private string ParseString()
        {
            Expect('"');
            var sb = new StringBuilder();
            while (_pos < _src.Length)
            {
                char ch = _src[_pos++];
                if (ch == '"') return sb.ToString();
                if (ch < 0x20) throw new CanonException("Unescaped control character in string.");
                if (ch != '\\') { sb.Append(ch); continue; }
                if (_pos >= _src.Length) throw new CanonException("Unterminated escape sequence.");
                char esc = _src[_pos++];
                switch (esc)
                {
                    case '"': sb.Append('"'); break;
                    case '\\': sb.Append('\\'); break;
                    case '/': sb.Append('/'); break;
                    case 'b': sb.Append('\b'); break;
                    case 'f': sb.Append('\f'); break;
                    case 'n': sb.Append('\n'); break;
                    case 'r': sb.Append('\r'); break;
                    case 't': sb.Append('\t'); break;
                    case 'u':
                        int code = ParseHex4();
                        if (code is >= 0xD800 and <= 0xDBFF)
                        {
                            if (_pos + 6 > _src.Length || _src[_pos] != '\\' || _src[_pos + 1] != 'u')
                                throw new CanonException("Unpaired high surrogate.");
                            _pos += 2;
                            int low = ParseHex4();
                            if (low is < 0xDC00 or > 0xDFFF)
                                throw new CanonException("Invalid low surrogate.");
                            sb.Append((char)code);
                            sb.Append((char)low);
                        }
                        else if (code is >= 0xDC00 and <= 0xDFFF)
                        {
                            throw new CanonException("Unpaired low surrogate.");
                        }
                        else
                        {
                            sb.Append((char)code);
                        }
                        break;
                    default:
                        throw new CanonException($"Invalid escape '\\{esc}'.");
                }
            }
            throw new CanonException("Unterminated string.");
        }

        private int ParseHex4()
        {
            if (_pos + 4 > _src.Length) throw new CanonException("Incomplete \\u escape.");
            if (!int.TryParse(_src.AsSpan(_pos, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out int code))
                throw new CanonException("Invalid \\u hex escape.");
            _pos += 4;
            return code;
        }

        private JsonNum ParseNumber()
        {
            int start = _pos;
            if (_src[_pos] == '-') _pos++;
            if (_pos >= _src.Length) throw new CanonException("Invalid number.");
            if (_src[_pos] == '0')
            {
                _pos++;
                if (_pos < _src.Length && char.IsAsciiDigit(_src[_pos]))
                    throw new CanonException("Leading zero in JSON number.");
            }
            else if (char.IsAsciiDigit(_src[_pos]))
            {
                while (_pos < _src.Length && char.IsAsciiDigit(_src[_pos])) _pos++;
            }
            else
            {
                throw new CanonException("Invalid number.");
            }

            bool isInt = true;
            if (_pos < _src.Length && _src[_pos] == '.')
            {
                isInt = false;
                _pos++;
                if (_pos >= _src.Length || !char.IsAsciiDigit(_src[_pos]))
                    throw new CanonException("Invalid fraction in number.");
                while (_pos < _src.Length && char.IsAsciiDigit(_src[_pos])) _pos++;
            }
            if (_pos < _src.Length && (_src[_pos] == 'e' || _src[_pos] == 'E'))
            {
                isInt = false;
                _pos++;
                if (_pos < _src.Length && (_src[_pos] == '+' || _src[_pos] == '-')) _pos++;
                if (_pos >= _src.Length || !char.IsAsciiDigit(_src[_pos]))
                    throw new CanonException("Invalid exponent in number.");
                while (_pos < _src.Length && char.IsAsciiDigit(_src[_pos])) _pos++;
            }

            string raw = _src[start.._pos];
            long? intVal = null;
            if (isInt)
            {
                if (!long.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out long parsed))
                    throw new CanonException($"Integer '{raw}' out of Int64 range.");
                intVal = parsed;
            }
            return new JsonNum(raw, isInt, intVal);
        }

        private JsonLiteral ParseLiteral(string literal)
        {
            if (_pos + literal.Length > _src.Length || !_src.AsSpan(_pos, literal.Length).SequenceEqual(literal))
                throw new CanonException($"Invalid token at {_pos}.");
            _pos += literal.Length;
            return new JsonLiteral(literal);
        }

        private void Expect(char expected)
        {
            if (_pos >= _src.Length || _src[_pos] != expected)
                throw new CanonException($"Expected '{expected}' at {_pos}.");
            _pos++;
        }

        private void SkipWs()
        {
            while (_pos < _src.Length && _src[_pos] is ' ' or '\t' or '\r' or '\n') _pos++;
        }
    }
}
