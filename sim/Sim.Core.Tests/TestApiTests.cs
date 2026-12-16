using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit.Abstractions;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>Stage 1 base pool from content/ with the L1 traversal profiles used by the gate.</summary>
internal static class T0Content
{
    public const string StageId = "stage.farm_1";
    private static readonly Lazy<T0Stage> Cached = new(() => Build());

    public static T0Stage Stage => Cached.Value;

    public static T0Stage Build(ILayoutValidator? validator = null)
    {
        string dir = Path.Combine(RepoPaths.Content, "data", "modules");
        JsonElement Read(string name) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(dir, name)));
        JsonElement skeleton = Read("stage1.skeleton.json");
        var slots = skeleton.GetProperty("slots").EnumerateArray().Select(s => (
            SlotId: s.GetProperty("slotId").GetString()!, Rotation: s.GetProperty("rotation").GetInt32(),
            Allowed: s.GetProperty("allowedModuleIds").Deserialize<string[]>()!, Origin: s.GetProperty("originMm").Deserialize<int[]>()!)).ToArray();
        var modules = new Dictionary<string, (string VariationId, int[] AllowedRotations)[]>(StringComparer.Ordinal);
        var graphs = new Dictionary<(string ModuleId, string VariationId), ModuleGraph>();
        foreach (string file in Directory.GetFiles(dir, "*.module.json").Order(StringComparer.Ordinal))
        {
            JsonElement m = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(file));
            string id = m.GetProperty("id").GetString()!;
            int[] min = m.GetProperty("footprint").GetProperty("minMm").Deserialize<int[]>()!;
            int[] max = m.GetProperty("footprint").GetProperty("maxMm").Deserialize<int[]>()!;
            var variations = new List<(string, int[])>();
            foreach (JsonElement v in m.GetProperty("variations").EnumerateArray())
            {
                string variation = v.GetProperty("variationId").GetString()!;
                variations.Add((variation, v.GetProperty("allowedRotations").Deserialize<int[]>()!));
                JsonElement g = v.GetProperty("graph");
                graphs.Add((id, variation), new ModuleGraph(id, variation, min[0], min[2], max[0], max[2],
                    g.GetProperty("nodes").EnumerateArray().Select(n =>
                    {
                        int[] p = n.GetProperty("positionMm").Deserialize<int[]>()!;
                        return new ModuleGraphNode(n.GetProperty("id").GetString()!, p[0], p[2]);
                    }),
                    g.GetProperty("edges").EnumerateArray().Select(e => new ModuleGraphEdge(e.GetProperty("from").GetString()!,
                        e.GetProperty("to").GetString()!, e.GetProperty("clearanceMm").GetProperty("width").GetInt32())),
                    v.GetProperty("keyPoints").EnumerateArray().Select(k => new ModuleKeyPoint(k.GetProperty("id").GetString()!,
                        k.GetProperty("nodeId").GetString()!, k.GetProperty("type").GetString()!))));
            }
            modules.Add(id, variations.ToArray());
        }
        var reserve = Read("stage1-skeleton-example.layout.json").GetProperty("slots").EnumerateArray().Select(s => new SlotPlacement(
            s.GetProperty("slotId").GetString()!, s.GetProperty("moduleId").GetString()!,
            s.GetProperty("variationId").GetString()!, s.GetProperty("rotation").GetInt32())).ToArray();
        string version = ContentVersion.Compute(Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories)
            .Select(p => KeyValuePair.Create(Path.GetRelativePath(RepoPaths.Content, p), File.ReadAllBytes(p))));
        string context = Convert.ToHexStringLower(SHA256.HashData("{\"players\":1}"u8));
        var skeletonSlots = slots.Select(s => (s.SlotId, s.Rotation, s.Allowed)).ToArray();
        return new T0Stage(StageId, version, context, LayoutGenerator.FromSkeleton(StageId, version, skeletonSlots, modules, reserve,
            excludedFromBasePool: LayoutGeneratorTests.CountermeasureReplacements()),
            validator ?? ValidatorL1Tests.StageOneValidator(),
            slots.ToDictionary(s => s.SlotId, s => (s.Origin[0], s.Origin[2]), StringComparer.Ordinal), graphs,
            skeleton.GetProperty("entrySlotId").GetString()!, skeleton.GetProperty("exitSlotId").GetString()!);
    }

    public static T0Session Session(ulong seed, T0Config? config = null)
    {
        var session = new T0Session([Stage], config);
        session.SetSeed(seed);
        return session;
    }

    /// <summary>Rewind with a forage bot on every player slot; returns the minute checkpoint hashes.</summary>
    public static ulong[] Rewind(ulong seed, T0Config config, int minutes = 15, string policy = T0Bot.Forage)
    {
        T0Session session = Session(seed, config);
        T0World world = session.Load(StageId);
        for (int slot = 1; slot <= config.Players; slot++) session.Bot(slot, policy);
        var hashes = new List<ulong> { world.StateHash() };
        for (int minute = 0; minute < minutes; minute++)
        {
            world.Step(60 * SimTick.Hz);
            hashes.Add(world.StateHash());
        }
        Assert.Equal(0, world.UnreachableGoals);
        return hashes.ToArray();
    }
}

public class TestApiTests(ITestOutputHelper output)
{
    [Fact]
    public void StageOneGateRunsValidatedBotSessionsOnThousandSeeds()
    {
        const int ticks = 15 * 60 * SimTick.Hz;
        var excluded = LayoutGeneratorTests.CountermeasureReplacements();
        var hashes = new ulong[1000];
        var watch = Stopwatch.StartNew();
        Parallel.For(0, hashes.Length, new ParallelOptions { MaxDegreeOfParallelism = 8 }, index =>
        {
            ulong seed = (ulong)index + 1;
            var session = T0Content.Session(seed);
            T0World world = session.Load(T0Content.StageId);
            Assert.Equal(seed, world.Seed);
            Assert.DoesNotContain(session.Layout!.Slots, slot => excluded.Contains((slot.ModuleId, slot.VariationId)));
            var verdict = session.Validate();
            Assert.Equal(ValidationReport.ValidatorVersion, verdict.Validator);
            Assert.Null(verdict.Rejection);
            session.Bot(1, T0Bot.Forage);
            Assert.Equal(ticks, session.Step(ticks));
            Assert.Equal(0, world.UnreachableGoals);
            Assert.True(world.Pigs[0].Meals > 0, $"No meals for seed {seed}");
            hashes[index] = world.StateHash();
        });
        watch.Stop();
        string digest = Convert.ToHexStringLower(SHA256.HashData(Encoding.ASCII.GetBytes(
            string.Concat(hashes.Select(h => h.ToString("x16"))))));
        output.WriteLine($"seeds={hashes.Length} jobs=8 ticks={ticks} ms={watch.ElapsedMilliseconds} sha256={digest}");
        Assert.True(watch.Elapsed <= TimeSpan.FromSeconds(60));
    }

    [Theory]
    [InlineData(SiblingModel.Accumulator)]
    [InlineData(SiblingModel.FullSimulation)]
    public void FifteenMinuteRewindTenRepeatsGiveOneHash(SiblingModel model)
    {
        var config = new T0Config(siblings: 7, model: model);
        for (ulong seed = 1; seed <= 4; seed++)
        {
            ulong[] baseline = T0Content.Rewind(seed, config);
            Assert.Equal(16, baseline.Length);
            var repeats = new ulong[9][];
            Parallel.For(0, repeats.Length, i => repeats[i] = T0Content.Rewind(seed, config));
            foreach (ulong[] repeat in repeats) Assert.Equal(baseline, repeat);
        }
    }

    [Fact]
    public void HashIsSensitiveToSeedConfigInputAndModel()
    {
        var config = new T0Config();
        ulong Hash(ulong seed, T0Config c, Action<T0World>? act = null, int ticks = 600)
        {
            T0World world = T0Content.Session(seed, c).Load(T0Content.StageId);
            act?.Invoke(world);
            world.Step(ticks);
            return world.StateHash();
        }

        ulong reference = Hash(7, config);
        Assert.Equal(reference, Hash(7, config));
        Assert.NotEqual(reference, Hash(8, config));
        Assert.NotEqual(reference, Hash(7, config.With(model: SiblingModel.FullSimulation)));
        Assert.NotEqual(reference, Hash(7, config.With(siblings: 6)));
        Assert.NotEqual(reference, Hash(7, new T0Config(feedGainKg: 1.0001f)));
        Assert.NotEqual(reference, Hash(7, new T0Config(eatCooldownTicks: 901)));
        Assert.NotEqual(reference, Hash(7, config, ticks: 601));

        // An applied command and a command still pending in the queue both change the hash.
        T0KeyPoint feeder = T0Content.Session(7).Load(T0Content.StageId).Map.Feeders[0];
        ulong moved = Hash(7, config, w => w.TryEnqueueInput(1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z));
        Assert.NotEqual(reference, moved);
        Assert.Equal(moved, Hash(7, config, w => w.TryEnqueueInput(1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z)));
        // While pending, the exact arguments count; once applied, both snap to the same feeder cell and path.
        Assert.NotEqual(Hash(7, config, w => w.TryEnqueueInput(1, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z), 5),
            Hash(7, config, w => w.TryEnqueueInput(1, 10, T0CommandKind.MoveTo, feeder.X - 1, feeder.Z), 5));
        Assert.Equal(moved, Hash(7, config, w => w.TryEnqueueInput(1, 10, T0CommandKind.MoveTo, feeder.X - 1, feeder.Z)));
        Assert.NotEqual(reference, Hash(7, config, w => w.TryEnqueueInput(1, 5000, T0CommandKind.Stop)));

        // A bot is controller state: the same pig position with another policy is another state.
        Assert.NotEqual(Hash(7, config, w => w.SetController(1, new T0Bot(w, 1, T0Bot.Idle, null)), 0),
            Hash(7, config, w => w.SetController(1, new T0Bot(w, 1, T0Bot.Wander, null)), 0));
    }

    [Fact]
    public void AppliedInputSequenceRemainsVisibleToTheNextInput()
    {
        static (ulong AfterStep, ulong Pending) Run(bool stop)
        {
            T0Session session = T0Content.Session(1);
            T0World world = session.Load(T0Content.StageId);
            if (stop) Assert.True(session.Input(1, 1, [(T0CommandKind.Stop, 0, 0)]));
            session.Step(1);
            ulong afterStep = world.StateHash();
            Assert.True(session.Input(1, 2, [(T0CommandKind.Eat, 0, 0)]));
            return (afterStep, world.StateHash());
        }

        var stopped = Run(true);
        var idle = Run(false);
        Assert.Equal(stopped, Run(true));
        Assert.Equal(idle, Run(false));
        Assert.NotEqual(stopped.AfterStep, idle.AfterStep);
        Assert.NotEqual(stopped.Pending, idle.Pending);
    }

    [Fact]
    public void InputSequencesArePerSlotAndIndependentOfSlotInsertionOrder()
    {
        static T0World Run(params int[] slots)
        {
            T0World world = T0Content.Session(1, new T0Config(players: 2)).Load(T0Content.StageId);
            foreach (int slot in slots) Assert.True(world.TryEnqueueInput(slot, 1, T0CommandKind.Stop));
            world.Step(2);
            return world;
        }

        T0World first = Run(1, 2, 1);
        T0World second = Run(2, 1, 1);
        Assert.Equal(first.StateHash(), second.StateHash());
        Assert.NotEqual(first.StateHash(), Run(1, 2, 2).StateHash());
        Assert.NotEqual(Run(1).StateHash(), Run(2).StateHash());

        Assert.False(first.TryEnqueueInput(1, 1, T0CommandKind.Stop));
        Assert.Equal(first.StateHash(), second.StateHash());
        Assert.True(first.TryEnqueueInput(1, 3, T0CommandKind.Eat));
        Assert.True(first.TryEnqueueInput(2, 3, T0CommandKind.Stop));
        Assert.True(second.TryEnqueueInput(2, 3, T0CommandKind.Stop));
        Assert.True(second.TryEnqueueInput(1, 3, T0CommandKind.Eat));
        Assert.Equal(first.StateHash(), second.StateHash());
        first.Step();
        second.Step();
        Assert.Equal(first.StateHash(), second.StateHash());
    }

    [Fact]
    public void SameTickInputOrderAffectsBothQueueHashAndMovement()
    {
        T0World stopped = T0Content.Session(1).Load(T0Content.StageId);
        T0World moving = T0Content.Session(1).Load(T0Content.StageId);
        T0KeyPoint feeder = stopped.Map.Feeders[0];
        Assert.True(stopped.TryEnqueueInput(1, 1, T0CommandKind.MoveTo, feeder.X, feeder.Z));
        Assert.True(stopped.TryEnqueueInput(1, 1, T0CommandKind.Stop));
        Assert.True(moving.TryEnqueueInput(1, 1, T0CommandKind.Stop));
        Assert.True(moving.TryEnqueueInput(1, 1, T0CommandKind.MoveTo, feeder.X, feeder.Z));
        Assert.NotEqual(stopped.StateHash(), moving.StateHash());
        stopped.Step();
        moving.Step();
        Assert.False(stopped.Pigs[0].IsMoving);
        Assert.True(moving.Pigs[0].IsMoving);
    }

    [Fact]
    public void InputIsAppliedAtItsTickAndPastOrUnknownSlotsAreRejected()
    {
        T0Session session = T0Content.Session(3);
        T0World world = session.Load(T0Content.StageId);
        T0KeyPoint feeder = world.Map.Feeders[0];
        Assert.True(session.Input(1, 5, [(T0CommandKind.MoveTo, feeder.X, feeder.Z)]));
        session.Step(4);
        Assert.False(world.Pigs[0].IsMoving);
        session.Step(1);
        Assert.True(world.Pigs[0].IsMoving);

        Assert.False(session.Input(1, 5, [(T0CommandKind.Stop, 0, 0)]));
        Assert.False(session.Input(42, 10, [(T0CommandKind.Stop, 0, 0)]));
        Assert.False(world.TryEnqueueInput(1, 10, 99));

        session.Step(30 * 60);
        T0Pig pig = world.Pigs[0];
        Assert.Equal((feeder.X, feeder.Z), (pig.X, pig.Z));
        float before = pig.WeightKg;
        Assert.True(session.Input(1, world.Tick + 1, [(T0CommandKind.Eat, 0, 0)]));
        session.Step(1);
        Assert.Equal(before + 1f, pig.WeightKg);
        Assert.Contains("feeder.feeder", world.Route);

        // The cooldown rejects a second meal right away.
        Assert.True(session.Input(1, world.Tick + 1, [(T0CommandKind.Eat, 0, 0)]));
        session.Step(1);
        Assert.Equal(before + 1f, pig.WeightKg);
        Assert.Equal(1, world.RejectedCommands);
    }

    [Fact]
    public void LoadValidatesLayoutAndValidatorIsReplaceable()
    {
        T0Session session = T0Content.Session(11);
        T0World generated = session.Load(T0Content.StageId);
        LayoutDescriptor layout = session.Layout!;
        Assert.Null(session.Validate().Rejection);
        Assert.Equal(ValidationReport.ValidatorVersion, session.Validate().Validator);

        // Loading the same descriptor gives the same world.
        T0World reloaded = session.Load(layout);
        Assert.Equal(generated.StateHash(), reloaded.StateHash());

        // A wrong rotation fails L1 and load refuses the layout.
        var slots = layout.Slots.Select(s => s.SlotId == "lane_a" ? new SlotPlacement(s.SlotId, s.ModuleId, s.VariationId, 2) : s).ToArray();
        LayoutDescriptor rotated = new LayoutGenerator(layout.StageId, layout.ContentVersion, slots, slots)
            .Generate(layout.RunSeed, layout.GenerationContextHash, _ => null).Layout;
        var rejection = session.Validate(rotated).Rejection;
        Assert.NotNull(rejection);
        Assert.Equal("lane_a", rejection!.SlotId);
        Assert.Throws<ArgumentException>(() => session.Load(rotated));
        Assert.Same(reloaded, session.World);

        // A stricter validator can still replace L1.
        var stage = T0Content.Build(new RejectAll());
        var strict = new T0Session([stage]);
        Assert.Equal("reject-all", strict.Validate(layout).Validator);
        Assert.Throws<LayoutGenerationException>(() => strict.Load(T0Content.StageId));
    }

    [Fact]
    public void SavedDescriptorReplaysItsRunInAFreshSession()
    {
        T0Session original = T0Content.Session(42);
        T0World run = original.Load(T0Content.StageId);
        LayoutDescriptor saved = original.Layout!;
        run.Step(600);

        // A fresh session keeps its default seed 1; loading the descriptor takes the run seed from it.
        var fresh = new T0Session([T0Content.Stage]);
        T0World replay = fresh.Load(saved);
        Assert.Equal(42UL, fresh.Seed);
        Assert.Equal(42UL, replay.Seed);
        replay.Step(600);
        Assert.Equal(run.StateHash(), replay.StateHash());
    }

    [Fact]
    public void LayoutOfAnotherCatalogIsRejectedByValidateAndLoad()
    {
        T0Session session = T0Content.Session(5);
        T0World world = session.Load(T0Content.StageId);
        LayoutDescriptor layout = session.Layout!;
        var slots = layout.Slots.ToArray();
        LayoutDescriptor stale = new LayoutGenerator(layout.StageId, new string('0', 64), slots, slots)
            .Generate(layout.RunSeed, layout.GenerationContextHash, _ => null).Layout;

        var rejection = session.Validate(stale).Rejection;
        Assert.NotNull(rejection);
        Assert.Contains("Content version", rejection!.Reason);
        Assert.Throws<ArgumentException>(() => session.Load(stale));
        Assert.Same(world, session.World);
    }

    [Fact]
    public void AccumulatorSiblingsTakeNoInputWhileFullSiblingsDo()
    {
        T0World accumulator = T0Content.Session(9, new T0Config(model: SiblingModel.Accumulator)).Load(T0Content.StageId);
        T0KeyPoint feeder = accumulator.Map.Feeders[0];
        ulong before = accumulator.StateHash();
        Assert.False(accumulator.TryEnqueueInput(T0World.FirstSiblingSlot, 10, T0CommandKind.MoveTo, feeder.X, feeder.Z));
        Assert.False(accumulator.TryEnqueueInput(T0World.FirstSiblingSlot, 10, T0CommandKind.Stop));
        Assert.False(accumulator.TryEnqueueInput(T0World.FirstSiblingSlot, 10, T0CommandKind.Eat));
        Assert.Equal(before, accumulator.StateHash());
        accumulator.Step(100);
        T0Pig sibling = accumulator.GetPigBySlot(T0World.FirstSiblingSlot)!;
        Assert.False(sibling.IsMoving);
        Assert.Equal(0, sibling.PathRemaining);

        T0World full = T0Content.Session(9, new T0Config(model: SiblingModel.FullSimulation)).Load(T0Content.StageId);
        Assert.True(full.TryEnqueueInput(T0World.FirstSiblingSlot, 10, T0CommandKind.Stop));
    }

    [Fact]
    public void UnknownCommandsPoliciesAndStagesFail()
    {
        T0Session session = T0Content.Session(1);
        Assert.Throws<InvalidOperationException>(() => session.Step(1));
        Assert.Throws<ArgumentException>(() => session.Load("stage.unknown"));
        session.Load(T0Content.StageId);
        Assert.Throws<ArgumentException>(() => session.Bot(1, "teleport"));
        Assert.Throws<ArgumentException>(() => session.Bot(100, T0Bot.Forage));
        Assert.Throws<ArgumentException>(() => session.Bot(1, T0Bot.Forage, new Dictionary<string, string> { ["speed"] = "2" }));
        Assert.Throws<ArgumentOutOfRangeException>(() => new T0Config(players: 5));
    }

    private sealed class RejectAll : ILayoutValidator
    {
        public string Name => "reject-all";
        public LayoutRejection? Validate(LayoutDescriptor layout) => new("rejected by test");
    }
}

/// <summary>
/// Sim.Runner end to end in a separate process: the --lobby-key value never reaches a summary, stdout or stderr
/// (ADR-008), whatever form the option takes and whatever the key equals (review of PR #687).
/// </summary>
public class RunnerLobbyKeyTests
{
    private const string SyntheticKey = "SYNTH-PR687-equals";
    internal static readonly Lazy<string> RunnerDll = new(LocateRunner);

    private static string Hash(string key) =>
        "sha256:" + Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(key)));

    [Theory]
    [InlineData("levelgen")]
    [InlineData("rewind")]
    [InlineData("siblings")]
    public void KeyEqualToFieldNameIsHashedInArguments(string mode)
    {
        using var dir = new TempDir();
        string summary = Path.Combine(dir.Path, "t0.json");
        var (code, stdout, stderr) = Run("--mode", mode, "--seeds", "1", "--minutes", "1", "--summary", summary, "--lobby-key", "mode");

        Assert.True(code == 0, stderr);
        string[] arguments = Arguments(summary);
        Assert.Equal(Hash("mode"), arguments[Array.IndexOf(arguments, "--lobby-key") + 1]);
        Assert.Equal(2, arguments.Count(a => a == "--mode" || a == "--lobby-key"));
    }

    [Fact]
    public void InlineKeyFormIsParsedAndHashed()
    {
        using var dir = new TempDir();
        string summary = Path.Combine(dir.Path, "t0.json");
        var (code, stdout, stderr) = Run("--mode", "levelgen", "--summary", summary, "--lobby-key=" + SyntheticKey);

        Assert.True(code == 0, stderr);
        string json = File.ReadAllText(summary);
        Assert.DoesNotContain(SyntheticKey, json + stdout + stderr, StringComparison.Ordinal);
        string[] arguments = Arguments(summary);
        Assert.Equal(["--mode", "levelgen", "--summary", summary, "--lobby-key", Hash(SyntheticKey)], arguments);
    }

    [Theory]
    [InlineData("--mode", "levelgen", "--lobby-key=" + SyntheticKey, "--lobby-key=" + SyntheticKey)]
    [InlineData("--mode", "levelgen", "--lobby-key", SyntheticKey, "--lobby-key", SyntheticKey)]
    [InlineData("--mode", "levelgen", "--bench=" + SyntheticKey)]
    [InlineData("--mode", "levelgen", "--" + SyntheticKey + "=x")]
    [InlineData("--mode", "levelgen", SyntheticKey)]
    [InlineData("--lobby-key=" + SyntheticKey, "--mode")]
    public void RejectedCommandLineDoesNotEchoKey(params string[] args)
    {
        var (code, stdout, stderr) = Run(args);

        Assert.Equal(2, code);
        Assert.DoesNotContain("SYNTH-PR687", stdout + stderr, StringComparison.Ordinal);
    }

    private static string[] Arguments(string summary)
    {
        using JsonDocument doc = JsonDocument.Parse(File.ReadAllBytes(summary));
        return doc.RootElement.GetProperty("environment").GetProperty("arguments").Deserialize<string[]>()!;
    }

    private static (int Code, string Stdout, string Stderr) Run(params string[] args)
    {
        var start = new ProcessStartInfo(DotnetHost()) { RedirectStandardOutput = true, RedirectStandardError = true };
        start.ArgumentList.Add(RunnerDll.Value);
        foreach (string arg in args) start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        Task<string> stderr = process.StandardError.ReadToEndAsync();
        string stdout = process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        return (process.ExitCode, stdout, stderr.Result);
    }

    internal static string DotnetHost() => Environment.GetEnvironmentVariable("DOTNET_HOST_PATH") is { Length: > 0 } host ? host : "dotnet";

    /// <summary>Sim.Runner of the same configuration as this test assembly (sim/.artifacts/bin/&lt;project&gt;/&lt;config&gt;/).</summary>
    private static string LocateRunner()
    {
        var testDir = new DirectoryInfo(AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar));
        string config = testDir.Name;
        string dll = Path.Combine(testDir.Parent!.Parent!.FullName, "Sim.Runner", config, "Sim.Runner.dll");
        // The test project references Sim.Runner for build order, so the same configuration is always built.
        return File.Exists(dll) ? dll : throw new InvalidOperationException($"Sim.Runner is not built: {dll}");
    }

    private sealed class TempDir : IDisposable
    {
        public string Path { get; } = Directory.CreateTempSubdirectory("sim-runner-key-").FullName;
        public void Dispose() => Directory.Delete(Path, recursive: true);
    }
}
