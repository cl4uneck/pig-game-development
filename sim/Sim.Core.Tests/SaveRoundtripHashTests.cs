using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using System.Text;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Check A of testing/m3-save-recovery-protocol.md: 200 seeds per body, save -> load must give the same world hash.
/// Differences from the protocol: the cycle runs in-process (no real process exit, no files on disk),
/// and the "body" is modelled by tester body assignment plus body-dependent pig state.
/// </summary>
public sealed class SaveRoundtripHashTests(ITestOutputHelper output)
{
    private const int SeedsPerBody = 200;
    private static readonly string ContentVersion = new('c', 64);
    private const string GameVersion = "0.3.0";
    private const string CreatedUtc = "2026-12-14T00:00:00Z";

    // Save points per protocol 3.3. Each point drives real Sim.Core flow (RunFlow, NightSaveTransition) before the snapshot;
    // the extra ticks only vary world content.
    private static readonly (string Name, int Ticks)[] SavePoints = [("stage-boundary", 12), ("night", 37)];

    private static readonly string[] Bodies =
        [TesterBodyAssignment.ForSlot(1), TesterBodyAssignment.ForSlot(2)];

    public static IEnumerable<object[]> BodyNames() => Bodies.Select(b => new object[] { b });

    private static IReadOnlyList<ulong> SeedSet() => Enumerable.Range(1, SeedsPerBody).Select(i => (ulong)i * 7919UL).ToArray();

    [Fact]
    public void SeedSetIsExactlyTwoHundredPerBodyAndBodiesDiffer()
    {
        Assert.Equal(["large", "small"], Bodies);
        IReadOnlyList<ulong> seeds = SeedSet();
        Assert.Equal(SeedsPerBody, seeds.Count);
        Assert.Equal(SeedsPerBody, seeds.Distinct().Count());
    }

    [Theory]
    [MemberData(nameof(BodyNames))]
    public void SaveThenLoadKeepsWorldHashOnEverySeed(string body)
    {
        int cycles = 0, matched = 0;
        foreach (ulong seed in SeedSet())
        {
            foreach (var point in SavePoints)
            {
                cycles++;
                (ulong h1, ulong h2) = RunCycle(body, seed, point.Ticks, out _, point.Name);
                if (h1 == h2) matched++;
                else output.WriteLine($"MISMATCH body={body} seed={seed} point={point.Name} h1={h1:x16} h2={h2:x16}");
            }
        }

        output.WriteLine($"{body}: {matched}/{cycles} cycles matched ({SeedSet().Count} seeds x {SavePoints.Length} points)");
        Assert.Equal(SeedsPerBody * SavePoints.Length, cycles);
        Assert.Equal(cycles, matched);
    }

    [Fact]
    public void DeterministicExampleRepeatsTheSameHash()
    {
        (ulong a1, ulong a2) = RunCycle("large", 7919UL, 37, out _, "night");
        (ulong b1, ulong b2) = RunCycle("large", 7919UL, 37, out _, "night");
        output.WriteLine($"example large/7919/night: {a1:x16} {a2:x16}");
        Assert.Equal(a1, a2);
        Assert.Equal((a1, a2), (b1, b2));
    }

    [Fact]
    public void SmallAndLargeBodiesGiveDifferentHashes()
    {
        Assert.NotEqual(RunCycle("large", 7919UL, 12, out _, "stage-boundary").Item1, RunCycle("small", 7919UL, 12, out _, "stage-boundary").Item1);
    }

    [Theory]
    [MemberData(nameof(BodyNames))]
    public void CorruptingOneEnvelopeByteTurnsCyclesRed(string body)
    {
        int red = 0;
        foreach (ulong seed in SeedSet())
        {
            _ = RunCycle(body, seed, SavePoints[1].Ticks, out SaveEnvelope envelope, "night");
            SaveEnvelope corrupted = FlipOneByte(envelope);
            SimWorldState target = CreateWorld(body, seed);
            ulong before = target.Capture().ComputeWorldHash();

            SaveOperationResult<string> result = RunSaveSnapshot.Restore(corrupted, target);

            Assert.False(result.IsSuccess);
            Assert.Equal(SaveErrorCode.ChecksumMismatch, result.ErrorCode);
            Assert.Equal(before, target.Capture().ComputeWorldHash());
            red++;
        }

        output.WriteLine($"{body}: {red}/{SeedsPerBody} corrupted cycles rejected");
        Assert.Equal(SeedsPerBody, red);
    }

    [Fact]
    public void CorruptedByteIsNotMaskedByTheRoundtripCheck()
    {
        _ = RunCycle("small", 7919UL, 12, out SaveEnvelope envelope, "stage-boundary");
        SaveEnvelope corrupted = FlipOneByte(envelope);
        var target = CreateWorld("small", 7919UL);
        Assert.False(RunSaveSnapshot.Restore(corrupted, target).IsSuccess);
    }

    [Fact]
    public void SecondSlotPerRunIsRejectedByProductionSlotApi()
    {
        var slots = new RunSaveSlots();
        CaptureAtPoint("large", 7919UL, 12, out SaveEnvelope first, "stage-boundary");
        CaptureAtPoint("large", 7919UL, 37, out SaveEnvelope second, "night");
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);

        var result = slots.Create("farm", 1, second, isHost: true);

        output.WriteLine($"D1: {result.ErrorCode} — {result.ErrorMessage}");
        Assert.Equal(RunSaveSlotError.AlreadyExists, result.ErrorCode);
        Assert.False(result.IsSuccess);
        Assert.False(string.IsNullOrWhiteSpace(result.ErrorMessage));
        Assert.Same(first, slots.Read("farm", 1));
    }

    [Theory]
    [InlineData("night", "stage-boundary")]
    [InlineData("stage-boundary", "night")]
    public void OverwriteRestoresOnlyTheLatestSavePoint(string firstPoint, string lastPoint)
    {
        const ulong seed = 7919UL;
        var slots = new RunSaveSlots();
        ulong firstHash = CaptureAtPoint("large", seed, 12, out SaveEnvelope first, firstPoint);
        ulong lastHash = CaptureAtPoint("large", seed, 37, out SaveEnvelope last, lastPoint);
        Assert.NotEqual(firstHash, lastHash);
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);
        Assert.True(slots.Overwrite("farm", 1, last, isHost: true).IsSuccess);

        SaveEnvelope? saved = slots.Read("farm", 1);
        Assert.NotNull(saved);
        Assert.Same(last, saved);
        var restored = new SimWorldState(rng: new RngStreams(seed));
        var result = RunSaveSnapshot.Restore(saved, restored);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Layout(seed), result.Value);
        ulong restoredHash = restored.Capture().ComputeWorldHash();
        output.WriteLine($"{firstPoint} -> {lastPoint}: {firstHash:x16} -> {lastHash:x16} restored={restoredHash:x16}");
        Assert.Equal(lastHash, restoredHash);
    }

    private static SaveEnvelope FlipOneByte(SaveEnvelope envelope)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(envelope.Payload);
        int index = bytes.Length / 2;
        bytes[index] = (byte)(bytes[index] == (byte)'A' ? 'B' : 'A');
        return new SaveEnvelope(envelope.Format, envelope.Kind, envelope.SchemaVersion, envelope.ContentVersion,
            envelope.GameVersion, envelope.CreatedUtc, Encoding.UTF8.GetString(bytes), envelope.Checksum);
    }

    private static ulong CaptureAtPoint(string body, ulong seed, int ticks, out SaveEnvelope envelope, string point)
    {
        SimWorldState source = CreateWorld(body, seed);
        source.SetPrivateState("runflow", DrivePoint(point));
        for (int i = 0; i < ticks; i++) Step(source);
        ulong hash = source.Capture().ComputeWorldHash();
        envelope = RunSaveSnapshot.Create(source, Layout(seed), ContentVersion, GameVersion, CreatedUtc);
        return hash;
    }

    private static (ulong, ulong) RunCycle(string body, ulong seed, int ticks, out SaveEnvelope envelope, string point)
    {
        ulong h1 = CaptureAtPoint(body, seed, ticks, out envelope, point);
        var restored = new SimWorldState(rng: new RngStreams(seed));
        SaveOperationResult<string> result = RunSaveSnapshot.Restore(envelope, restored);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        return (h1, restored.Capture().ComputeWorldHash());
    }

    /// <summary>
    /// Drives the real flow to the save point, asserts the state was reached and returns the serialized RunFlow snapshot.
    /// </summary>
    private static byte[] DrivePoint(string point)
    {
        RunFlowSnapshot flow = RunFlow.Start();
        flow = Apply(flow, RunFlowInput.LayoutAccepted());
        flow = Apply(flow, RunFlowInput.PrologueCompleted());
        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Inspection));
        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Freedom));
        if (point == "stage-boundary")
        {
            int stageBefore = flow.Stage;
            RunFlowStep step = RunFlow.Apply(flow, RunFlowInput.StageTransition(byVote: true));
            Assert.True(step.Accepted);
            Assert.Contains(RunFlowOutput.StageAdvanced, step.Outputs);
            flow = step.Snapshot;
            Assert.Equal(stageBefore + 1, flow.Stage);
            Assert.Equal(RunFlowState.StageDay, flow.State);
        }
        else
        {
            Assert.Equal("night", point);
            flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Cleaning));
            flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.FreeTime));
            int dayBefore = flow.Day;
            var night = new NightSaveTransition(dayBefore, isCoop: false);
            long afterCleaning = 510L * SimTick.Hz;
            Assert.True(night.TrySleep(afterCleaning, [0.5]));
            Assert.NotNull(night.Pending);
            flow = Apply(flow, RunFlowInput.SleepAccepted());
            Assert.Equal(RunFlowState.NightWrite, flow.State);
            Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
            Assert.NotNull(night.Confirmed);
            RunFlowStep saved = RunFlow.Apply(flow, RunFlowInput.SaveWritten());
            Assert.True(saved.Accepted);
            Assert.Contains(RunFlowOutput.NightSaveConfirmed, saved.Outputs);
            flow = saved.Snapshot;
            Assert.Equal(dayBefore + 1, flow.Day);
            Assert.Equal(night.Confirmed!.Day, flow.Day);
        }
        return flow.Serialize();
    }

    private static RunFlowSnapshot Apply(RunFlowSnapshot flow, RunFlowInput input)
    {
        RunFlowStep step = RunFlow.Apply(flow, input);
        Assert.True(step.Accepted, $"{input.Kind} rejected: {step.Rejection}");
        return step.Snapshot;
    }

    private static SimWorldState CreateWorld(string body, ulong seed)
    {
        var world = new SimWorldState(tick: 0, rng: new RngStreams(seed));
        float scale = body == "large" ? 1.5f : 0.75f;
        world.AddPig(new PigSnapshot(1, new Vector3(scale, 0, 0), Vector3.Zero, (uint)(seed & 0xFFFF)));
        world.SetPrivateState("body", Encoding.ASCII.GetBytes(body));
        return world;
    }

    private static void Step(SimWorldState world)
    {
        long tick = world.BeginTick();
        Assert.True(world.TryGetPig(1, out PigSnapshot pig));
        int herd = (int)(world.Rng!.Get("herd").NextUInt() % 7);
        int humans = (int)(world.Rng.Get("ai.humans").NextUInt() % 5);
        var velocity = new Vector3(herd, (int)(tick % 3), humans);
        world.SetKinematics(pig.Id, pig.Position + velocity, velocity);
        world.ConfirmInput(pig.Id, tick);
        world.Emit(new SimEvent(SimEventKind.DoorChanged, herd, "door.closed"));
    }

    private static string Layout(ulong seed)
    {
        SlotPlacement[] slots = [new SlotPlacement("entry", "module.pen", "main", 2)];
        var generator = new LayoutGenerator("stage.barn", ContentVersion, slots, slots);
        LayoutDescriptor layout = generator.Generate(seed, new string('b', 64), _ => null, rainIntensity: 3).Layout;
        return Encoding.UTF8.GetString(layout.CanonicalBytes());
    }
}
