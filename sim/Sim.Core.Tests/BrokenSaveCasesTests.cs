using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Протокол M3 save recovery, проверка C: битые сейвы C1-C9 разбираются без исключений, ошибка имеет SaveErrorCode.
/// Случаи Validate/Migrate по checksum, формату, версиям и пустому payload уже есть в SaveEnvelopeAndLineageTests,
/// отказы Restore для RunSave - в RunSaveSnapshotTests; здесь они сведены в единую матрицу C1-C9 и прогоняются
/// через один путь загрузки (Validate -> Migrate -> RunSaveSnapshot.Restore).
/// </summary>
public sealed class BrokenSaveCasesTests(ITestOutputHelper output)
{
    private const ulong RunSeed = 42;
    private const string Content = "content-1";
    private const string Game = "0.3.0";
    private const string CreatedUtc = "2026-12-14T00:00:00Z";
    private const string Layout = "{\"layout\":\"barn\"}";

    /// <summary>Единый путь загрузки сейва игрой: никогда не бросает исключение.</summary>
    private static SaveOperationResult<string> Load(SaveEnvelope? envelope, SimWorldState world,
        ContentAliasCatalog? catalog = null)
    {
        if (envelope == null)
            return SaveOperationResult<string>.Failure(SaveErrorCode.EmptyOrNullPayload, "Save is missing.");

        var pipeline = new SaveMigrationPipeline(Content);
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, RunSaveSnapshot.SchemaVersion);
        SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(envelope, catalog);
        if (!migrated.IsSuccess)
            return SaveOperationResult<string>.Failure(migrated.ErrorCode, migrated.ErrorMessage, migrated.Logs);
        return RunSaveSnapshot.Restore(migrated.Value, world);
    }

    [Fact]
    public void Baseline_ValidSave_Loads()
    {
        SimWorldState target = CreateWorld();
        SaveOperationResult<string> result = Load(ValidEnvelope(), target);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Layout, result.Value);
    }

    [Theory]
    [InlineData("tail removed, old checksum", SaveErrorCode.ChecksumMismatch)]
    [InlineData("tail removed, checksum recomputed", SaveErrorCode.InvalidFormat)]
    [InlineData("checksum cut off", SaveErrorCode.ChecksumMismatch)]
    public void C1_TruncatedSave_IsRejectedWithCode(string variant, SaveErrorCode code)
    {
        SaveEnvelope valid = ValidEnvelope();
        string cut = valid.Payload.Substring(0, valid.Payload.Length - 12);
        SaveEnvelope broken = variant switch
        {
            "tail removed, old checksum" => Rebuild(valid, payload: cut, checksum: valid.Checksum),
            "tail removed, checksum recomputed" => valid.WithUpdatedState(valid.SchemaVersion, valid.ContentVersion, cut),
            _ => Rebuild(valid, checksum: valid.Checksum.Substring(0, 5)),
        };

        AssertRejected(broken, code);
    }

    [Theory]
    [InlineData("{")]
    [InlineData("not json at all")]
    [InlineData("{\"layoutDescriptor\": }")]
    [InlineData("[]")]
    public void C2_InvalidJsonPayload_IsRejectedWithFormatError(string payload)
    {
        SaveEnvelope valid = ValidEnvelope();
        SaveEnvelope broken = valid.WithUpdatedState(valid.SchemaVersion, valid.ContentVersion, payload);

        AssertRejected(broken, SaveErrorCode.InvalidFormat);
    }

    [Fact]
    public void C3_WrongChecksumOnIntactJson_IsRejected()
    {
        SaveEnvelope valid = ValidEnvelope();

        AssertRejected(Rebuild(valid, checksum: "0000000000000000"), SaveErrorCode.ChecksumMismatch);
        AssertRejected(Rebuild(valid, checksum: ""), SaveErrorCode.ChecksumMismatch);
        // Тихая правка payload без пересчёта checksum тоже ловится.
        AssertRejected(Rebuild(valid, payload: valid.Payload + " ", checksum: valid.Checksum), SaveErrorCode.ChecksumMismatch);
    }

    [Theory]
    [InlineData(SaveKind.HostMetaSave)]
    [InlineData(SaveKind.GuestJournal)]
    [InlineData((SaveKind)99)]
    [InlineData((SaveKind)(-1))]
    public void C4_UnknownOrWrongKind_IsRejected(SaveKind kind)
    {
        SaveEnvelope valid = ValidEnvelope();
        var broken = new SaveEnvelope(valid.Format, kind, valid.SchemaVersion, valid.ContentVersion,
            valid.GameVersion, valid.CreatedUtc, valid.Payload).WithComputedChecksum();

        // Неизвестный kind (Validate) и kind без RunSave (Restore) дают один код.
        AssertRejected(broken, SaveErrorCode.InvalidFormat);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(99)]
    [InlineData(int.MaxValue)]
    public void C5_FutureSchemaVersion_IsRejectedWithoutGuessing(int schemaVersion)
    {
        SaveEnvelope valid = ValidEnvelope();
        SaveEnvelope broken = valid.WithUpdatedState(schemaVersion, valid.ContentVersion, valid.Payload);

        SaveOperationResult<string> result = AssertRejected(broken, SaveErrorCode.UnsupportedFutureSchemaVersion);
        Assert.Contains(schemaVersion.ToString(), result.ErrorMessage);
        // Файл не переписан: версия в исходном конверте прежняя.
        Assert.Equal(schemaVersion, broken.SchemaVersion);
        // Без Migrate (напрямую Restore) тот же отказ.
        SimWorldState target = CreateWorld();
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, RunSaveSnapshot.Restore(broken, target).ErrorCode);
    }

    [Theory]
    [InlineData("")]
    [InlineData(null)]
    public void C6_EmptyPayload_IsRejected(string? payload)
    {
        SaveEnvelope valid = ValidEnvelope();
        var broken = new SaveEnvelope(valid.Format, valid.Kind, valid.SchemaVersion, valid.ContentVersion,
            valid.GameVersion, valid.CreatedUtc, payload!).WithComputedChecksum();

        AssertRejected(broken, SaveErrorCode.EmptyOrNullPayload);
    }

    [Fact]
    public void C6_EmptyEnvelope_AllFieldsEmpty_IsRejected()
    {
        var empty = new SaveEnvelope("", SaveKind.RunSave, 0, "", "", "", "");

        AssertRejected(empty, SaveErrorCode.InvalidFormat);
    }

    [Fact]
    public void C7_MissingSave_NullEnvelope_ReportsNotFoundWithoutException()
    {
        SimWorldState target = CreateWorld();
        SimSnapshot before = target.Capture();

        SaveOperationResult<string> result = Load(null, target);

        output.WriteLine($"C7: {result.ErrorCode} {result.ErrorMessage}");
        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.EmptyOrNullPayload, result.ErrorCode);
        Assert.Equal(before.ComputeWorldHash(), target.Capture().ComputeWorldHash());
        // Прямой вызов Migrate/Restore с null: Migrate даёт отказ, Restore бросает ArgumentNullException по контракту.
        var pipeline = new SaveMigrationPipeline(Content);
        Assert.Equal(SaveErrorCode.EmptyOrNullPayload, pipeline.Migrate(null!).ErrorCode);
    }

    [Fact]
    public void C7_MissingFile_OnDisk()
    {
        using var slot = new TemporarySaveSlot();
        var result = SaveFileStore.Read(slot.Path);

        output.WriteLine($"C7 disk: {result.ErrorCode} - {result.ErrorMessage}");
        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.FileNotFound, result.ErrorCode);
        Assert.Contains("Save not found", result.ErrorMessage);
        Assert.False(File.Exists(slot.Path));
    }

    [Theory]
    [InlineData("C1", SaveErrorCode.InvalidFormat)]
    [InlineData("C2", SaveErrorCode.InvalidFormat)]
    [InlineData("C6", SaveErrorCode.EmptyOrNullPayload)]
    [InlineData("C8", SaveErrorCode.InvalidFormat)]
    public void C1_C2_C6_C8_FileLevelBytes(string scenario, SaveErrorCode code)
    {
        using var slot = new TemporarySaveSlot();
        if (scenario == "C1")
        {
            Assert.True(SaveFileStore.Write(slot.Path, ValidEnvelope()).IsSuccess);
            using var file = File.OpenWrite(slot.Path);
            file.SetLength(file.Length - 24);
        }
        else
        {
            byte[] bytes = scenario switch
            {
                "C2" => Encoding.UTF8.GetBytes("{\"format\":\"pig-save\",\"kind\":}"),
                "C6" => [],
                "C8" => Encoding.UTF8.GetBytes("not a pig-save"),
                _ => throw new ArgumentOutOfRangeException(nameof(scenario))
            };
            File.WriteAllBytes(slot.Path, bytes);
        }

        byte[] before = File.ReadAllBytes(slot.Path);
        var result = SaveFileStore.Read(slot.Path);
        output.WriteLine($"{scenario} disk: {result.ErrorCode} - {result.ErrorMessage}");
        Assert.False(result.IsSuccess);
        Assert.Equal(code, result.ErrorCode);
        Assert.False(string.IsNullOrWhiteSpace(result.ErrorMessage));
        Assert.Equal(before, File.ReadAllBytes(slot.Path));
    }

    [Theory]
    [InlineData("hello world")]
    [InlineData("pig-save ")]
    [InlineData("PIG-SAVE")]
    [InlineData("")]
    public void C8_ForeignFormat_IsRejected(string format)
    {
        SaveEnvelope valid = ValidEnvelope();
        var foreign = new SaveEnvelope(format, valid.Kind, valid.SchemaVersion, valid.ContentVersion,
            valid.GameVersion, valid.CreatedUtc, "just some foreign text").WithComputedChecksum();

        AssertRejected(foreign, SaveErrorCode.InvalidFormat);
    }

    [Fact]
    public void C9_ContentVersionSwappedWithoutChecksum_IsRejected()
    {
        SaveEnvelope valid = ValidEnvelope();
        SaveEnvelope broken = Rebuild(valid, contentVersion: "content-2", checksum: valid.Checksum);

        AssertRejected(broken, SaveErrorCode.ChecksumMismatch);
    }

    [Fact]
    public void C9_ContentVersionSwappedWithChecksum_NoCompatibilityPath_IsRejectedNotSilentlyLoaded()
    {
        SaveEnvelope valid = ValidEnvelope();
        SaveEnvelope swapped = valid.WithUpdatedState(valid.SchemaVersion, "content-0", valid.Payload);
        SimWorldState target = CreateWorld();

        Assert.Equal(SaveErrorCode.MissingContentCompatibility, Load(swapped, target).ErrorCode);
        // Даже с каталогом, но без шага схемы, состояние не принимается молча.
        var catalog = new ContentAliasCatalog();
        catalog.DeclareCompatible(SaveKind.RunSave, "content-0", Content);
        SaveOperationResult<string> withCatalog = Load(swapped, target, catalog);
        output.WriteLine($"C9 catalog, same schema: {withCatalog.ErrorCode}");
        Assert.False(withCatalog.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, withCatalog.ErrorCode);
    }

    [Fact]
    public void C9_ContentVersionMigration_WritesLogAndKeepsState()
    {
        // Миграция с записью в лог: схема 0 -> 1 с алиасом id; всё остальное состояние переносится.
        var pipeline = new SaveMigrationPipeline(Content);
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetId("pen.new");
        catalog.DeclareCompatible(SaveKind.RunSave, "content-0", Content);
        catalog.AddAlias(new ContentAliasRule(SaveKind.RunSave, "content-0", Content, "pen.old", "pen.new"));
        pipeline.RegisterStep(new DelegateSaveMigrationStep(SaveKind.RunSave, 0,
            (payload, cat, from, to, logs) =>
            {
                Assert.NotNull(cat);
                Assert.True(cat!.TryResolveId(SaveKind.RunSave, "pen", from, to, "pen.old", logs, out _));
                return SaveOperationResult<string>.Success(payload + "\n");
            }));
        var source = new SaveEnvelope(SaveConstants.FormatId, SaveKind.RunSave, 0, "content-0", Game, CreatedUtc,
            "pen.old|state").WithComputedChecksum();

        SaveOperationResult<SaveEnvelope> result = pipeline.Migrate(source, catalog);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Single(result.Logs);
        Assert.Equal("pen.old", result.Logs[0].OriginalId);
        Assert.Equal("pen.new", result.Logs[0].ResolvedId);
        Assert.Equal(IdResolutionOutcome.Aliased, result.Logs[0].Outcome);
        Assert.StartsWith("pen.old|state", result.Value.Payload);
        Assert.Equal(Content, result.Value.ContentVersion);
        Assert.True(result.Value.Validate().IsSuccess);
        Assert.Equal("content-0", source.ContentVersion);
    }

    [Fact]
    public void AllCases_NeverThrow_AndAlwaysReturnAnErrorCode()
    {
        SaveEnvelope valid = ValidEnvelope();
        var cases = new Dictionary<string, SaveEnvelope?>
        {
            ["C1"] = Rebuild(valid, payload: valid.Payload.Substring(0, 10), checksum: valid.Checksum),
            ["C2"] = valid.WithUpdatedState(1, Content, "{"),
            ["C3"] = Rebuild(valid, checksum: "bad"),
            ["C4"] = new SaveEnvelope(valid.Format, (SaveKind)99, 1, Content, Game, CreatedUtc, valid.Payload).WithComputedChecksum(),
            ["C5"] = valid.WithUpdatedState(99, Content, valid.Payload),
            ["C6"] = new SaveEnvelope(valid.Format, valid.Kind, 1, Content, Game, CreatedUtc, "").WithComputedChecksum(),
            ["C7"] = null,
            ["C8"] = new SaveEnvelope("hello", valid.Kind, 1, Content, Game, CreatedUtc, "text").WithComputedChecksum(),
            ["C9"] = valid.WithUpdatedState(1, "content-0", valid.Payload),
        };

        int failures = 0;
        foreach (KeyValuePair<string, SaveEnvelope?> item in cases)
        {
            SimWorldState target = CreateWorld();
            ulong before = target.Capture().ComputeWorldHash();
            SaveOperationResult<string> result = Load(item.Value, target);
            output.WriteLine($"{item.Key}: {result.ErrorCode} - {result.ErrorMessage}");
            Assert.False(result.IsSuccess);
            Assert.NotEqual(SaveErrorCode.None, result.ErrorCode);
            Assert.False(string.IsNullOrEmpty(result.ErrorMessage));
            Assert.Equal(before, target.Capture().ComputeWorldHash());
            failures++;
        }

        Assert.Equal(9, failures);
    }

    [Fact]
    public void RejectedSave_IsDeterministic_SameCodeAndMessageOnRepeat()
    {
        SaveEnvelope valid = ValidEnvelope();
        SaveEnvelope broken = valid.WithUpdatedState(99, Content, valid.Payload);

        SaveOperationResult<string> first = Load(broken, CreateWorld());
        SaveOperationResult<string> second = Load(broken, CreateWorld());

        Assert.Equal(first.ErrorCode, second.ErrorCode);
        Assert.Equal(first.ErrorMessage, second.ErrorMessage);
    }

    private SaveOperationResult<string> AssertRejected(SaveEnvelope broken, SaveErrorCode code)
    {
        SimWorldState target = CreateWorld();
        ulong before = target.Capture().ComputeWorldHash();

        SaveOperationResult<string> result = Load(broken, target);

        output.WriteLine($"{result.ErrorCode} - {result.ErrorMessage}");
        Assert.False(result.IsSuccess);
        Assert.Equal(code, result.ErrorCode);
        Assert.False(string.IsNullOrEmpty(result.ErrorMessage));
        Assert.Equal(before, target.Capture().ComputeWorldHash());
        return result;
    }

    private static SaveEnvelope Rebuild(SaveEnvelope source, string? payload = null, string? contentVersion = null,
        string? checksum = null)
    {
        return new SaveEnvelope(source.Format, source.Kind, source.SchemaVersion,
            contentVersion ?? source.ContentVersion, source.GameVersion, source.CreatedUtc,
            payload ?? source.Payload, checksum);
    }

    private static SaveEnvelope ValidEnvelope()
    {
        return RunSaveSnapshot.Create(CreateWorld(), Layout, Content, Game, CreatedUtc);
    }

    private static SimWorldState CreateWorld()
    {
        var world = new SimWorldState(tick: 15, rng: new RngStreams(RunSeed));
        world.AddPig(new PigSnapshot(1, Vector3.One, Vector3.Zero, 7));
        world.SetPrivateState("run", [1, 2, 3]);
        return world;
    }
}
