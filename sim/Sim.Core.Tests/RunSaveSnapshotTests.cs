using System;
using System.Linq;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class RunSaveSnapshotTests(ITestOutputHelper output)
{
    private const ulong RunSeed = 42;
    private static readonly string ContentVersion = new('a', 64);
    private const string CreatedUtc = "2026-12-14T00:00:00Z";

    [Theory]
    [InlineData(true, "welded_gap", "countermeasure.welded_gap_v1")]
    [InlineData(false, "greybox", null)]
    public void RestoresTheFilteredRunContextWithoutTheHostLedger(bool observeGap, string variation, string? id)
    {
        var (layout, snapshot) = CountermeasureApplicabilityTests.StartSmallRun(observeGap);
        var source = CreateWorld();
        snapshot.StoreIn(source);
        var envelope = RunSaveSnapshot.Create(source, Encoding.UTF8.GetString(layout.CanonicalBytes()),
            ContentVersion, "0.3.0", CreatedUtc);
        var saved = JsonSerializer.Deserialize<SaveEnvelope>(JsonSerializer.SerializeToUtf8Bytes(envelope))!;
        var target = new SimWorldState(rng: new RngStreams(RunSeed));
        var result = RunSaveSnapshot.Restore(saved, target);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        AssertHash(source.Capture(), target.Capture());
        var restored = RunCountermeasureSnapshot.Restore(target.Capture());
        Assert.Equal(2, restored.RunOrdinal);
        Assert.Equal(id, restored.Active?.Id);
        Assert.Equal(snapshot.Active, restored.Active);
        var replay = CountermeasureApplicabilityTests.ReplaySmallRun(restored, target.Rng!.RunSeed);
        Assert.Equal(variation, Assert.Single(replay.Slots).VariationId);
        Assert.Equal(layout.GenerationContextHash, replay.GenerationContextHash);
        Assert.Equal(result.Value, Encoding.UTF8.GetString(replay.CanonicalBytes()));

        var next = GenerateNextStage(restored, target.Rng.RunSeed);
        Assert.Equal(GenerateNextStage(snapshot, RunSeed).CanonicalBytes(), next.CanonicalBytes());
        Assert.Equal("main", Assert.Single(next.Slots).VariationId);
    }

    private static LayoutDescriptor GenerateNextStage(RunCountermeasureSnapshot saved, ulong seed)
    {
        const string stage = "stage.barn";
        SlotPlacement[] slots = [new("entry", "module.pen", "main", 2)];
        var baseline = new LayoutGenerator(stage, ContentVersion, slots, slots).Generate(seed, new string('b', 64), _ => null).Layout;
        var skeleton = new SkeletonDef(stage, "entry", "entry", [new("entry", ["module.pen"], default, 0)], []);
        var litter = new ValidationContext([new("breed.pot_bellied", "small", 300, 0, ["tag.passage.narrow_gap"])]);
        var next = CountermeasureSlotBinder.ReplayForLitter(baseline, saved, [], skeleton, [], litter, _ => null);
        Assert.Null(next.AppliedId);
        Assert.Equal(saved.Active, next.Snapshot.Active);
        return next.Layout;
    }

    [Fact]
    public void RejectsMissingTruncatedExpiredAndOverBudgetRunContexts()
    {
        var world = CreateWorld();
        Assert.Throws<FormatException>(() => RunCountermeasureSnapshot.Restore(world.Capture()));
        CountermeasureApplicabilityTests.StartSmallRun(true).Snapshot.StoreIn(world);
        byte[] bytes = world.Capture().PrivateState.Single(section => section.Key == RunCountermeasureSnapshot.SectionKey)
            .Data.ToArray();
        void Reject(byte[] invalid)
        {
            world.SetPrivateState(RunCountermeasureSnapshot.SectionKey, invalid);
            Assert.Throws<FormatException>(() => RunCountermeasureSnapshot.Restore(world.Capture()));
        }
        Reject(bytes[..^1]);
        Reject([.. bytes, 0]);
        Reject([3, .. bytes[1..]]);
        Reject([.. bytes[..4], 2, .. bytes[5..]]);
    }

    [Fact]
    public void RestoresLayoutAndReplaysTheSameCommandsFromTheSavedTick()
    {
        SimWorldState source = CreateWorld();
        string layout = CreateLayout();
        SimSnapshot before = source.Capture();
        SaveEnvelope envelope = RunSaveSnapshot.Create(source, layout, ContentVersion, "0.3.0", CreatedUtc);
        Assert.Equal(SaveKind.RunSave, envelope.Kind);
        Assert.True(envelope.Validate().IsSuccess);
        Assert.Equal(envelope.Checksum,
            RunSaveSnapshot.Create(source, layout, ContentVersion, "0.3.0", CreatedUtc).Checksum);

        var restored = new SimWorldState(rng: new RngStreams(RunSeed));
        Pcg32 restoredHerd = restored.Rng!.Get("herd");
        SaveOperationResult<string> result = RunSaveSnapshot.Restore(envelope, restored);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(layout, result.Value);
        Assert.Equal(before.Tick, restored.Tick);
        Assert.Equal(source.Rng!.ExportState(), restored.Rng.ExportState());
        Assert.Equal(source.Rng.Get("herd").State, restoredHerd.State);
        AssertHash(before, restored.Capture());

        for (long tick = before.Tick + 1; tick <= before.Tick + 4; tick++)
        {
            var command = new SimCommand(tick, 0, 0, kind: 1, arg0: (int)tick);
            ApplyCommand(source, command);
            ApplyCommand(restored, command);
            AssertHash(source.Capture(), restored.Capture());
        }
    }

    [Theory]
    [InlineData("checksum", SaveErrorCode.ChecksumMismatch, "Checksum mismatch")]
    [InlineData("kind", SaveErrorCode.InvalidFormat, "RunSave")]
    [InlineData("future schema", SaveErrorCode.UnsupportedFutureSchemaVersion, "schema")]
    [InlineData("JSON", SaveErrorCode.InvalidFormat, "payload")]
    [InlineData("trailing JSON", SaveErrorCode.InvalidFormat, "payload")]
    [InlineData("layout", SaveErrorCode.InvalidFormat, "layoutDescriptor")]
    [InlineData("base64", SaveErrorCode.InvalidFormat, "snapshot")]
    [InlineData("binary", SaveErrorCode.InvalidFormat, "K-snapshot")]
    [InlineData("rng section", SaveErrorCode.InvariantViolation, "RNG")]
    [InlineData("run seed", SaveErrorCode.InvariantViolation, "run seed")]
    public void RejectsInvalidSaveWithoutChangingTheWorld(string fault, SaveErrorCode code, string diagnostic)
    {
        const string gameVersion = "0.3.0";
        SimWorldState source = CreateWorld();
        SaveEnvelope valid = RunSaveSnapshot.Create(source, CreateLayout(), ContentVersion, gameVersion, CreatedUtc);
        SaveEnvelope invalid = fault switch
        {
            "checksum" => new SaveEnvelope(valid.Format, valid.Kind, valid.SchemaVersion, ContentVersion,
                gameVersion, CreatedUtc, valid.Payload, "bad"),
            "kind" => new SaveEnvelope(valid.Format, SaveKind.GuestJournal, valid.SchemaVersion, ContentVersion,
                gameVersion, CreatedUtc, valid.Payload).WithComputedChecksum(),
            "future schema" => valid.WithUpdatedState(valid.SchemaVersion + 1, ContentVersion, valid.Payload),
            "JSON" => valid.WithUpdatedState(valid.SchemaVersion, ContentVersion, "{"),
            "trailing JSON" => valid.WithUpdatedState(valid.SchemaVersion, ContentVersion, valid.Payload + "{}"),
            "layout" => ChangePayload(valid, "layoutDescriptor", ""),
            "base64" => ChangePayload(valid, "snapshot", "invalid!"),
            "binary" => ChangePayload(valid, "snapshot", Convert.ToBase64String([1, 2, 3])),
            "rng section" => ChangePayload(valid, "snapshot", Convert.ToBase64String(
                SimSnapshotSerializer.Serialize(new SimSnapshot(source.Tick, source.Capture().Pigs,
                    privateState: [new SimStateSection(SimWorldState.RngSectionKey, [0])])))),
            "run seed" => valid,
            _ => throw new ArgumentOutOfRangeException(nameof(fault))
        };
        SimWorldState target = CreateWorld(fault == "run seed" ? RunSeed + 1 : RunSeed);
        ApplyCommand(target, new SimCommand(target.Tick + 1, 0, 0, kind: 1, arg0: 8));
        SimSnapshot before = target.Capture();

        SaveOperationResult<string> result = RunSaveSnapshot.Restore(invalid, target);

        output.WriteLine($"{fault}: {result.ErrorCode} — {result.ErrorMessage}");
        Assert.False(result.IsSuccess);
        Assert.Equal(code, result.ErrorCode);
        Assert.Contains(diagnostic, result.ErrorMessage);
        Assert.Equal(before.Tick, target.Tick);
        AssertHash(before, target.Capture());
    }

    private void AssertHash(SimSnapshot expected, SimSnapshot actual)
    {
        ulong expectedHash = expected.ComputeWorldHash();
        ulong actualHash = actual.ComputeWorldHash();
        output.WriteLine($"tick {expected.Tick}: {expectedHash:x16} / {actualHash:x16}");
        Assert.Equal(expectedHash, actualHash);
    }

    private static SaveEnvelope ChangePayload(SaveEnvelope envelope, string field, string value)
    {
        JsonNode payload = JsonNode.Parse(envelope.Payload)!;
        payload[field] = value;
        return envelope.WithUpdatedState(envelope.SchemaVersion, envelope.ContentVersion, payload.ToJsonString());
    }

    private static string CreateLayout()
    {
        SlotPlacement[] slots = [new SlotPlacement("entry", "module.pen", "main", 2)];
        var generator = new LayoutGenerator("stage.barn", ContentVersion, slots, slots);
        LayoutDescriptor layout = generator.Generate(RunSeed, new string('b', 64), _ => null, rainIntensity: 3).Layout;
        return Encoding.UTF8.GetString(layout.CanonicalBytes());
    }

    private static SimWorldState CreateWorld(ulong seed = RunSeed)
    {
        var world = new SimWorldState(tick: 15, rng: new RngStreams(seed));
        world.AddPig(new PigSnapshot(1, Vector3.One, Vector3.Zero, 7));
        world.SetPrivateState("run", [1, 2, 3]);
        ApplyCommand(world, new SimCommand(tick: 16, playerSlot: 0, sequence: 0, kind: 1, arg0: 5));
        return world;
    }

    private static void ApplyCommand(SimWorldState world, SimCommand command)
    {
        Assert.Equal(command.Tick, world.BeginTick());
        Assert.True(world.TryGetPig(1, out PigSnapshot pig));
        int herdStep = (int)(world.Rng!.Get("herd").NextUInt() % 3);
        int humanStep = (int)(world.Rng.Get("ai.humans").NextUInt() % 5);
        var velocity = new Vector3(command.Arg0, herdStep, humanStep);
        world.SetKinematics(pig.Id, pig.Position + velocity, velocity);
        world.ConfirmInput(pig.Id, command.Tick);
        world.Emit(new SimEvent(SimEventKind.DoorChanged, 3, "door.closed"));
    }
}
