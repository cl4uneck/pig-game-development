using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Matrix tests for M4/M5 save compatibility and migration (architecture/m4-save-migration-compatibility.md):
/// 3 SaveKinds x (same version, older supported version chain, unknown/future/broken version),
/// checksum-before-payload enforcement, idempotent reload, farmMemory counter/record preservation,
/// content alias scoping with diagnostic logs, 64-bit string IDs, and atomic disk write recovery.
/// </summary>
public sealed class SaveMigrationCompatibilityTests(ITestOutputHelper output)
{
    private static readonly string ContentV1 = new('a', 64);
    private static readonly string ContentV2 = new('b', 64);
    private static readonly string ContentUnknown = new('f', 64);
    private const string GameVersionM4 = "0.4.0";
    private const string GameVersionM5 = "0.5.0";
    private const string CreatedUtc = "2026-12-15T12:00:00Z";
    private const string FarmId64 = "18446744073709551615";
    private const ulong RunSeed = 9007199254740993UL;

    public static IEnumerable<object[]> AllSaveKinds()
    {
        yield return new object[] { SaveKind.HostMetaSave };
        yield return new object[] { SaveKind.RunSave };
        yield return new object[] { SaveKind.GuestJournal };
    }

    [Theory]
    [MemberData(nameof(AllSaveKinds))]
    public void DiskRoundtrip_PreservesPayloadTextAndChecksumAcrossKinds(SaveKind kind)
    {
        using var slot = new TemporarySaveSlot();
        const string payload = " \n{ \"nested\": [null,true,false,{},[],{\"id\":\"18446744073709551615\"}],"
            + "\"escaped\":\"\\u0444\\/\\\"}\\\\\", \"number\":-1.20e+03 }\t";
        var source = MakeEnvelope(kind, 1, ContentV1, payload, "version-\"\\\nферма");
        var write = SaveFileStore.Write(slot.Path, source);
        Assert.True(write.IsSuccess, write.ErrorMessage);
        using var file = JsonDocument.Parse(File.ReadAllBytes(slot.Path));
        Assert.Equal(kind.ToString(), file.RootElement.GetProperty("kind").GetString());
        Assert.Equal(JsonValueKind.Object, file.RootElement.GetProperty("payload").ValueKind);
        var loaded = SaveFileStore.Read(slot.Path);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(source.GameVersion, loaded.Value.GameVersion);
        Assert.Equal(source.Kind, loaded.Value.Kind);
        Assert.Equal(source.Payload, loaded.Value.Payload);
        Assert.Equal(source.Checksum, loaded.Value.Checksum);
    }

    [Theory]
    [MemberData(nameof(AllSaveKinds))]
    public void Matrix_SameSupportedSchemaAndContent_LoadsWithoutInvokingMigrationSteps(SaveKind kind)
    {
        int stepCalls = 0;
        var pipeline = CreateMatrixPipeline(ContentV2, targetSchemaVersion: 2, onAnyStep: () => stepCalls++);
        var catalog = CreateSharedCatalog(ContentV1, ContentV2);

        // gameVersion does not replace schemaVersion or contentVersion.
        SaveEnvelope envelope = MakeEnvelope(
            kind,
            schemaVersion: 2,
            contentVersion: ContentV2,
            payload: "{\"marker\":\"current\"}",
            gameVersion: GameVersionM4);

        SaveOperationResult<SaveEnvelope> result = pipeline.Migrate(envelope, catalog);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(0, stepCalls);
        Assert.Empty(result.Logs);
        Assert.Equal(2, result.Value.SchemaVersion);
        Assert.Equal(ContentV2, result.Value.ContentVersion);
        Assert.Equal(envelope.Payload, result.Value.Payload);
        Assert.Equal(envelope.Checksum, result.Value.Checksum);
    }

    [Theory]
    [MemberData(nameof(AllSaveKinds))]
    public void Matrix_BrokenChecksumOrTamperedEnvelope_FailsBeforeMigrationAndPreservesSourceAndDisk(SaveKind kind)
    {
        int stepCalls = 0;
        var pipeline = CreateMatrixPipeline(ContentV2, targetSchemaVersion: 2, onAnyStep: () => stepCalls++);
        var catalog = CreateSharedCatalog(ContentV1, ContentV2);
        SaveEnvelope valid = MakeEnvelope(kind, schemaVersion: 0, contentVersion: ContentV1, payload: "{\"id\":\"ok\"}");

        var cases = new (string Name, SaveEnvelope Envelope, SaveErrorCode Expected)[]
        {
            ("wrong_checksum", Rebuild(valid, checksum: "0000000000000000"), SaveErrorCode.ChecksumMismatch),
            ("tampered_payload", Rebuild(valid, payload: "{\"id\":\"tampered\"}"), SaveErrorCode.ChecksumMismatch),
            ("tampered_schema", Rebuild(valid, schemaVersion: 1), SaveErrorCode.ChecksumMismatch),
            ("tampered_content", Rebuild(valid, contentVersion: ContentV2), SaveErrorCode.ChecksumMismatch),
            ("tampered_game_version", Rebuild(valid, gameVersion: GameVersionM5), SaveErrorCode.ChecksumMismatch),
            ("invalid_format", new SaveEnvelope("other-format", kind, 0, ContentV1, GameVersionM4, CreatedUtc, "{\"id\":\"ok\"}").WithComputedChecksum(), SaveErrorCode.InvalidFormat),
            ("negative_schema", new SaveEnvelope(SaveConstants.FormatId, kind, -1, ContentV1, GameVersionM4, CreatedUtc, "{\"id\":\"ok\"}").WithComputedChecksum(), SaveErrorCode.InvalidVersion),
            ("empty_payload", new SaveEnvelope(SaveConstants.FormatId, kind, 0, ContentV1, GameVersionM4, CreatedUtc, "").WithComputedChecksum(), SaveErrorCode.EmptyOrNullPayload),
        };

        foreach (var testCase in cases)
        {
            string beforePayload = testCase.Envelope.Payload;
            string beforeChecksum = testCase.Envelope.Checksum;

            SaveOperationResult<SaveEnvelope> res = pipeline.Migrate(testCase.Envelope, catalog);

            output.WriteLine($"{kind} / {testCase.Name}: {res.ErrorCode} - {res.ErrorMessage}");
            Assert.False(res.IsSuccess);
            Assert.Equal(testCase.Expected, res.ErrorCode);
            Assert.False(string.IsNullOrWhiteSpace(res.ErrorMessage));
            Assert.Equal(beforePayload, testCase.Envelope.Payload);
            Assert.Equal(beforeChecksum, testCase.Envelope.Checksum);
        }

        Assert.Equal(0, stepCalls);

        // File-level broken checksum on disk leaves file bytes untouched.
        using var slot = new TemporarySaveSlot();
        Assert.True(SaveFileStore.Write(slot.Path, valid).IsSuccess);
        string rawJson = File.ReadAllText(slot.Path);
        JsonObject doc = JsonNode.Parse(rawJson)!.AsObject();
        doc["checksum"] = "deadbeefdeadbeef";
        File.WriteAllText(slot.Path, doc.ToJsonString());
        byte[] diskBytesBefore = File.ReadAllBytes(slot.Path);

        SaveOperationResult<SaveEnvelope> diskRead = SaveFileStore.Read(slot.Path);
        Assert.False(diskRead.IsSuccess);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, diskRead.ErrorCode);
        Assert.Equal(diskBytesBefore, File.ReadAllBytes(slot.Path));
    }

    [Theory]
    [MemberData(nameof(AllSaveKinds))]
    public void Matrix_UnknownFutureOrMissingStepVersion_FailsWithoutMutatingSourceOrDisk(SaveKind kind)
    {
        int stepCalls = 0;
        var pipeline = new SaveMigrationPipeline(ContentV2);
        pipeline.SetTargetSchemaVersion(kind, 2);
        // Only register v1 -> v2; omit v0 -> v1 to test unsupported older version / gap.
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            kind,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                stepCalls++;
                return SaveOperationResult<string>.Success(payload);
            }));

        var catalog = CreateSharedCatalog(ContentV1, ContentV2);

        // 1. Future schema version -> rejected without invoking steps.
        SaveEnvelope future = MakeEnvelope(kind, schemaVersion: 3, contentVersion: ContentV2, payload: "{\"v\":3}");
        SaveOperationResult<SaveEnvelope> futureRes = pipeline.Migrate(future, catalog);
        Assert.False(futureRes.IsSuccess);
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, futureRes.ErrorCode);
        Assert.Contains("3", futureRes.ErrorMessage);
        Assert.Contains(kind.ToString(), futureRes.ErrorMessage);
        Assert.Equal(3, future.SchemaVersion);
        Assert.Equal("{\"v\":3}", future.Payload);

        // 2. Unsupported old schema (missing v0 -> v1 step) -> rejected, source untouched.
        SaveEnvelope oldV0 = MakeEnvelope(kind, schemaVersion: 0, contentVersion: ContentV1, payload: "{\"v\":0}");
        SaveOperationResult<SaveEnvelope> missingStepRes = pipeline.Migrate(oldV0, catalog);
        Assert.False(missingStepRes.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingMigrationStep, missingStepRes.ErrorCode);
        Assert.Equal(0, oldV0.SchemaVersion);
        Assert.Equal("{\"v\":0}", oldV0.Payload);

        // 3. Same schemaVersion (2), but incompatible contentVersion -> rejected even when gameVersion matches!
        SaveEnvelope sameSchemaWrongContent = MakeEnvelope(
            kind,
            schemaVersion: 2,
            contentVersion: ContentUnknown,
            payload: "{\"v\":2}",
            gameVersion: GameVersionM5);
        SaveOperationResult<SaveEnvelope> wrongContentSameSchema = pipeline.Migrate(sameSchemaWrongContent, catalog);
        Assert.False(wrongContentSameSchema.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, wrongContentSameSchema.ErrorCode);
        Assert.Equal(ContentUnknown, sameSchemaWrongContent.ContentVersion);

        // 4. Older schemaVersion (1), undeclared contentVersion -> rejected before running step.
        SaveEnvelope oldV1UnknownContent = MakeEnvelope(
            kind,
            schemaVersion: 1,
            contentVersion: ContentUnknown,
            payload: "{\"v\":1}");
        SaveOperationResult<SaveEnvelope> wrongContentOldSchema = pipeline.Migrate(oldV1UnknownContent, catalog);
        Assert.False(wrongContentOldSchema.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, wrongContentOldSchema.ErrorCode);
        Assert.Equal(0, stepCalls);

        // Verify disk preservation when reading & attempting migration on an unsupported future save file.
        using var slot = new TemporarySaveSlot();
        Assert.True(SaveFileStore.Write(slot.Path, future).IsSuccess);
        byte[] beforeDisk = File.ReadAllBytes(slot.Path);

        SaveOperationResult<SaveEnvelope> loaded = SaveFileStore.Read(slot.Path);
        Assert.True(loaded.IsSuccess);
        SaveOperationResult<SaveEnvelope> diskMig = pipeline.Migrate(loaded.Value, catalog);
        Assert.False(diskMig.IsSuccess);
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, diskMig.ErrorCode);
        Assert.Equal(beforeDisk, File.ReadAllBytes(slot.Path));
    }

    [Fact]
    public void HostMetaSave_Migration_PreservesFarmMemoryCounterLineageAndLogsUnknownIds_AndIsIdempotent()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[]
        {
            "breed.hill",
            "tag.passage.narrow_gap",
            "tag.passage.vent",
            "cm.welded_gap_v1"
        });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, ContentV1, ContentV2, "breed.old_hill", "breed.hill"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, ContentV1, ContentV2, "cm.old_welded_gap", "cm.welded_gap_v1"));

        SaveMigrationPipeline pipeline = BuildHostMetaPipeline(ContentV2);

        LineageGraph initialLineage = BuildSampleLineage("breed.old_hill");
        var v0Json = new JsonObject
        {
            ["farmId"] = FarmId64,
            ["activeRunSlotId"] = "slot-5",
            ["farmMemory"] = new JsonObject
            {
                ["lastCompletedRunOrdinal"] = 4,
                ["observations"] = new JsonArray
                {
                    new JsonObject { ["escape_tag"] = "tag.passage.narrow_gap", ["observedRunOrdinal"] = 3 },
                    new JsonObject { ["escape_tag"] = "tag.legacy_removed", ["observedRunOrdinal"] = 3 },
                    new JsonObject { ["escape_tag"] = "tag.passage.vent", ["observedRunOrdinal"] = 4 },
                    new JsonObject { ["escape_tag"] = "tag.passage.vent", ["observedRunOrdinal"] = 4 }
                },
                ["countermeasures"] = new JsonArray
                {
                    new JsonObject
                    {
                        ["id"] = "cm.old_welded_gap",
                        ["activeFromRunOrdinal"] = 5,
                        ["expiresBeforeRunOrdinal"] = 6
                    }
                },
                ["lastApplied"] = new JsonArray
                {
                    new JsonObject { ["id"] = "cm.old_welded_gap", ["runOrdinal"] = 2 },
                    new JsonObject { ["id"] = "cm.removed_legacy", ["runOrdinal"] = 1 }
                }
            },
            ["lineage"] = SerializeLineageJson(initialLineage),
            ["breedUpgrades"] = new JsonObject { ["breed.old_hill"] = 2 }
        };

        SaveEnvelope sourceV0 = MakeEnvelope(
            SaveKind.HostMetaSave,
            schemaVersion: 0,
            contentVersion: ContentV1,
            payload: v0Json.ToJsonString(),
            gameVersion: GameVersionM4);

        SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(sourceV0, catalog);

        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal(ContentV2, migrated.Value.ContentVersion);
        Assert.True(migrated.Value.Validate().IsSuccess);

        // Source envelope must remain untouched.
        Assert.Equal(0, sourceV0.SchemaVersion);
        Assert.Equal(ContentV1, sourceV0.ContentVersion);

        HostMetaSavePayload parsed = ParseHostMetaV2(migrated.Value.Payload);
        Assert.Equal(FarmId64, parsed.FarmId);
        Assert.Equal("slot-5", parsed.ActiveRunSlotId);

        // Counter preserved strictly; dropping unknown IDs must not alter counter or fabricate records.
        Assert.Equal(4, parsed.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal(
            new[]
            {
                new EscapeObservation("tag.passage.narrow_gap", 3),
                new EscapeObservation("tag.passage.vent", 4)
            },
            parsed.FarmMemory.Observations);
        CountermeasureWindow cm = Assert.Single(parsed.FarmMemory.Countermeasures);
        Assert.Equal("cm.welded_gap_v1", cm.Id);
        Assert.Equal(5, cm.ActiveFromRunOrdinal);
        Assert.Equal(6, cm.ExpiresBeforeRunOrdinal);
        Assert.True(cm.IsActiveForRun(5));
        Assert.False(cm.IsActiveForRun(6));

        AppliedCountermeasure applied = Assert.Single(parsed.FarmMemory.LastApplied);
        Assert.Equal("cm.welded_gap_v1", applied.Id);
        Assert.Equal(2, applied.RunOrdinal);

        Assert.Equal(2, parsed.BreedUpgrades["breed.hill"]);
        Assert.False(parsed.BreedUpgrades.ContainsKey("breed.old_hill"));

        // Lineage nodes, edges, and PigStats preserved; invariants pass.
        Assert.Equal(initialLineage.NodeCount, parsed.Lineage.NodeCount);
        Assert.Equal(initialLineage.EdgeCount, parsed.Lineage.EdgeCount);
        Assert.True(parsed.Lineage.ValidateInvariants(initialLineage.NodeCount, initialLineage.EdgeCount).IsSuccess);
        foreach (LineageNode origNode in initialLineage.Nodes)
        {
            Assert.True(parsed.Lineage.TryGetNode(origNode.Id, out LineageNode migratedNode));
            Assert.Equal("breed.hill", migratedNode.BreedId);
            Assert.Equal(origNode.Stats, migratedNode.Stats);
            Assert.Equal(origNode.Generation, migratedNode.Generation);
        }

        // Diagnostic logs recorded unknown IDs and aliases with SaveKind and versions.
        Assert.Contains(migrated.Logs, l =>
            l.Kind == SaveKind.HostMetaSave &&
            l.Field == "farmMemory.observations" &&
            l.OriginalId == "tag.legacy_removed" &&
            l.Outcome == IdResolutionOutcome.DroppedUnknown &&
            l.FromContentVersion == ContentV1 &&
            l.ToContentVersion == ContentV2);
        Assert.Contains(migrated.Logs, l =>
            l.Kind == SaveKind.HostMetaSave &&
            l.Field == "farmMemory.lastApplied" &&
            l.OriginalId == "cm.removed_legacy" &&
            l.Outcome == IdResolutionOutcome.DroppedUnknown);
        Assert.Contains(migrated.Logs, l =>
            l.Kind == SaveKind.HostMetaSave &&
            l.Field == "farmMemory.countermeasures" &&
            l.OriginalId == "cm.old_welded_gap" &&
            l.ResolvedId == "cm.welded_gap_v1" &&
            l.Outcome == IdResolutionOutcome.Aliased);

        // No double finalization of run <= LastCompletedRunOrdinal after migration.
        Assert.False(parsed.FarmMemory.TryFinalizeRun(4, null, null, null, out _));
        Assert.True(parsed.FarmMemory.TryFinalizeRun(5, new[] { new EscapeObservation("tag.passage.vent", 5) }, null, null, out FarmMemoryState afterRun5));
        Assert.Equal(5, afterRun5.LastCompletedRunOrdinal);

        // Idempotence across disk save/reload and repeated migration passes.
        using var slot = new TemporarySaveSlot();
        Assert.True(SaveFileStore.Write(slot.Path, migrated.Value).IsSuccess);
        SaveOperationResult<SaveEnvelope> reloaded = SaveFileStore.Read(slot.Path);
        Assert.True(reloaded.IsSuccess, reloaded.ErrorMessage);

        SaveOperationResult<SaveEnvelope> rerun1 = pipeline.Migrate(reloaded.Value, catalog);
        SaveOperationResult<SaveEnvelope> rerun2 = pipeline.Migrate(rerun1.Value, catalog);

        Assert.True(rerun1.IsSuccess);
        Assert.True(rerun2.IsSuccess);
        Assert.Empty(rerun1.Logs);
        Assert.Empty(rerun2.Logs);
        Assert.Equal(migrated.Value.SchemaVersion, rerun2.Value.SchemaVersion);
        Assert.Equal(migrated.Value.ContentVersion, rerun2.Value.ContentVersion);
        Assert.Equal(migrated.Value.Payload, rerun2.Value.Payload);
        Assert.Equal(migrated.Value.Checksum, rerun2.Value.Checksum);
        HostMetaSavePayload reparsed = ParseHostMetaV2(rerun2.Value.Payload);
        Assert.Equal(parsed.FarmMemory.LastCompletedRunOrdinal, reparsed.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal(parsed.Lineage.ComputeCanonicalHash(), reparsed.Lineage.ComputeCanonicalHash());
    }

    [Fact]
    public void LegacySavesWithoutFarmMemory_DefaultHostCounterToZeroAndResumableRunOrdinalToOne()
    {
        var catalog = new ContentAliasCatalog();
        catalog.DeclareCompatible(SaveKind.HostMetaSave, ContentV1, ContentV2);
        catalog.DeclareCompatible(SaveKind.RunSave, ContentV1, ContentV2);

        SaveMigrationPipeline hostPipeline = BuildHostMetaPipeline(ContentV2);
        var legacyHostJson = new JsonObject
        {
            ["farmId"] = FarmId64,
            ["activeRunSlotId"] = "slot-legacy",
            ["lineage"] = SerializeLineageJson(BuildSampleLineage("breed.hill"))
        };
        catalog.AddTargetId("breed.hill");

        SaveEnvelope legacyHost = MakeEnvelope(
            SaveKind.HostMetaSave,
            schemaVersion: 0,
            contentVersion: ContentV1,
            payload: legacyHostJson.ToJsonString());

        SaveOperationResult<SaveEnvelope> hostRes = hostPipeline.Migrate(legacyHost, catalog);
        Assert.True(hostRes.IsSuccess, hostRes.ErrorMessage);

        HostMetaSavePayload hostParsed = ParseHostMetaV2(hostRes.Value.Payload);
        Assert.Equal(0, hostParsed.FarmMemory.LastCompletedRunOrdinal);
        Assert.Empty(hostParsed.FarmMemory.Observations);
        Assert.Empty(hostParsed.FarmMemory.Countermeasures);
        Assert.Empty(hostParsed.FarmMemory.LastApplied);
        Assert.Empty(hostPipeline.Migrate(hostRes.Value, catalog).Logs);

        // Legacy resumable RunSave without ordinal/observations/countermeasures gets runOrdinal = 1 and empty lists.
        var runPipeline = new SaveMigrationPipeline(ContentV2);
        runPipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);
        runPipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.RunSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject obj = JsonNode.Parse(payload)!.AsObject();
                int runOrdinal = obj["runOrdinal"]?.GetValue<int>() ?? 1;
                obj["runOrdinal"] = runOrdinal;
                obj["currentRunObservations"] ??= new JsonArray();
                obj["activeCountermeasuresSnapshot"] ??= new JsonArray();
                return SaveOperationResult<string>.Success(obj.ToJsonString());
            }));

        SaveEnvelope legacyRun = MakeEnvelope(
            SaveKind.RunSave,
            schemaVersion: 0,
            contentVersion: ContentV1,
            payload: new JsonObject
            {
                ["farmId"] = FarmId64,
                ["runSeed"] = RunSeed.ToString(),
                ["layoutDescriptor"] = "{\"stageId\":\"stage.barn\"}"
            }.ToJsonString());

        SaveOperationResult<SaveEnvelope> runRes = runPipeline.Migrate(legacyRun, catalog);
        Assert.True(runRes.IsSuccess, runRes.ErrorMessage);
        JsonObject migratedRunJson = JsonNode.Parse(runRes.Value.Payload)!.AsObject();
        Assert.Equal(1, migratedRunJson["runOrdinal"]!.GetValue<int>());
        Assert.Empty(migratedRunJson["currentRunObservations"]!.AsArray());
        Assert.Empty(migratedRunJson["activeCountermeasuresSnapshot"]!.AsArray());
        Assert.Equal(RunSeed.ToString(), migratedRunJson["runSeed"]!.GetValue<string>());
    }

    [Fact]
    public void RunSave_Migration_RestoresWorldHashAndLayoutDescriptor_AndRejectsDroppedRequiredModule()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "module.pen", "cm.welded_gap_v1" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.RunSave, ContentV1, ContentV2, "module.old_pen", "module.pen"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.RunSave, ContentV1, ContentV2, "cm.old_welded_gap", "cm.welded_gap_v1"));

        var world = new SimWorldState(tick: 24, rng: new RngStreams(RunSeed));
        world.AddPig(new PigSnapshot(1, new Vector3(1.5f, 0f, 0f), Vector3.Zero, 7));
        world.SetPrivateState("run", [1, 2, 3]);
        ulong expectedWorldHash = world.Capture().ComputeWorldHash();

        SlotPlacement[] slots = [new SlotPlacement("entry", "module.old_pen", "main", 2)];
        LayoutDescriptor layoutV1 = new LayoutGenerator("stage.barn", ContentV1, slots, slots)
            .Generate(RunSeed, new string('c', 64), _ => null).Layout;
        string snapshotBase64 = Convert.ToBase64String(SimSnapshotSerializer.Serialize(world.Capture()));

        var v0RunPayload = new JsonObject
        {
            ["farmId"] = FarmId64,
            ["runOrdinal"] = 5,
            ["runSeed"] = RunSeed.ToString(),
            ["layoutDescriptor"] = JsonNode.Parse(Encoding.UTF8.GetString(layoutV1.CanonicalBytes())),
            ["snapshot"] = snapshotBase64,
            ["activeCountermeasures"] = new JsonArray { "cm.old_welded_gap" }
        };

        var pipeline = new SaveMigrationPipeline(ContentV2);
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, RunSaveSnapshot.SchemaVersion);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.RunSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject obj = JsonNode.Parse(payload)!.AsObject();
                JsonObject layoutObj = obj["layoutDescriptor"]!.AsObject();
                JsonArray slotArray = layoutObj["slots"]!.AsArray();
                foreach (JsonNode? slotNode in slotArray)
                {
                    string modId = slotNode!["moduleId"]!.GetValue<string>();
                    if (!cat!.TryResolveId(SaveKind.RunSave, "layoutDescriptor.slots.moduleId", fromC, toC, modId, logs, out string resolvedMod))
                    {
                        return SaveOperationResult<string>.Failure(
                            SaveErrorCode.RequiredReferenceDropped,
                            $"Required layout module '{modId}' missing in {toC}.");
                    }
                    slotNode["moduleId"] = resolvedMod;
                }
                layoutObj["contentVersion"] = toC;

                var keptCms = new JsonArray();
                foreach (JsonNode? cmNode in obj["activeCountermeasures"]!.AsArray())
                {
                    if (cat!.TryResolveId(SaveKind.RunSave, "activeCountermeasures", fromC, toC, cmNode!.GetValue<string>(), logs, out string resolvedCm))
                    {
                        keptCms.Add(resolvedCm);
                    }
                }

                // Emit canonical RunSaveSnapshot JSON payload alongside preserved run metadata.
                var v1Out = new JsonObject
                {
                    ["layoutDescriptor"] = layoutObj.ToJsonString(),
                    ["snapshot"] = obj["snapshot"]!.GetValue<string>(),
                    ["runOrdinal"] = obj["runOrdinal"]!.GetValue<int>(),
                    ["runSeed"] = obj["runSeed"]!.GetValue<string>(),
                    ["activeCountermeasures"] = keptCms
                };
                return SaveOperationResult<string>.Success(v1Out.ToJsonString());
            }));

        SaveEnvelope sourceRunV0 = MakeEnvelope(
            SaveKind.RunSave,
            schemaVersion: 0,
            contentVersion: ContentV1,
            payload: v0RunPayload.ToJsonString());

        SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(sourceRunV0, catalog);
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(RunSaveSnapshot.SchemaVersion, migrated.Value.SchemaVersion);
        Assert.Equal(ContentV2, migrated.Value.ContentVersion);

        // Restore into a fresh SimWorldState -> world hash matches & LayoutDescriptor preserves resolved module & 64-bit seed string.
        var restoredWorld = new SimWorldState(rng: new RngStreams(RunSeed));
        SaveOperationResult<string> restoredLayout = RunSaveSnapshot.Restore(migrated.Value, restoredWorld);
        Assert.True(restoredLayout.IsSuccess, restoredLayout.ErrorMessage);
        Assert.Equal(expectedWorldHash, restoredWorld.Capture().ComputeWorldHash());

        JsonObject restoredLayoutJson = JsonNode.Parse(restoredLayout.Value)!.AsObject();
        Assert.Equal(ContentV2, restoredLayoutJson["contentVersion"]!.GetValue<string>());
        Assert.Equal(RunSeed.ToString(), restoredLayoutJson["runSeed"]!.GetValue<string>());
        Assert.Equal("module.pen", restoredLayoutJson["slots"]![0]!["moduleId"]!.GetValue<string>());

        // Idempotent reload check.
        SaveOperationResult<SaveEnvelope> rerun = pipeline.Migrate(migrated.Value, catalog);
        Assert.True(rerun.IsSuccess);
        Assert.Equal(migrated.Value.Checksum, rerun.Value.Checksum);
        Assert.Equal(migrated.Value.Payload, rerun.Value.Payload);
        Assert.Empty(rerun.Logs);

        // Missing required module must fail without guessing or substituting a random module.
        JsonObject brokenLayoutPayload = JsonNode.Parse(v0RunPayload.ToJsonString())!.AsObject();
        brokenLayoutPayload["layoutDescriptor"]!["slots"]![0]!["moduleId"] = "module.removed_legacy";
        SaveEnvelope unrecoverable = MakeEnvelope(
            SaveKind.RunSave,
            schemaVersion: 0,
            contentVersion: ContentV1,
            payload: brokenLayoutPayload.ToJsonString());

        SaveOperationResult<SaveEnvelope> failed = pipeline.Migrate(unrecoverable, catalog);
        Assert.False(failed.IsSuccess);
        Assert.Equal(SaveErrorCode.RequiredReferenceDropped, failed.ErrorCode);
        Assert.Equal(0, unrecoverable.SchemaVersion);
        Assert.Equal(ContentV1, unrecoverable.ContentVersion);
        Assert.Contains(failed.Logs, l => l.OriginalId == "module.removed_legacy" && l.Outcome == IdResolutionOutcome.DroppedUnknown);
    }

    [Fact]
    public void GuestJournal_Migration_PreservesFarmIsolationAndDoesNotTouchHostMetaSave()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "route:vent", "route:ditch", "ability:narrow_gap" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.GuestJournal, ContentV1, ContentV2, "route:old_vent", "route:vent"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.GuestJournal, ContentV1, ContentV2, "ability:old_gap", "ability:narrow_gap"));

        // Alias scoped to GuestJournal must NOT authorize HostMetaSave or RunSave.
        Assert.True(catalog.IsCompatible(SaveKind.GuestJournal, ContentV1, ContentV2));
        Assert.False(catalog.IsCompatible(SaveKind.HostMetaSave, ContentV1, ContentV2));
        Assert.False(catalog.IsCompatible(SaveKind.RunSave, ContentV1, ContentV2));

        // DirectMatch in target catalog takes precedence over alias.
        catalog.AddAlias(new ContentAliasRule(SaveKind.GuestJournal, ContentV1, ContentV2, "route:ditch", "route:vent"));
        var resolutionLogs = new List<MigrationLogEntry>();
        Assert.True(catalog.TryResolveId(SaveKind.GuestJournal, "knowledge", ContentV1, ContentV2, "route:ditch", resolutionLogs, out string resolvedDirect));
        Assert.Equal("route:ditch", resolvedDirect);
        Assert.Equal(IdResolutionOutcome.DirectMatch, Assert.Single(resolutionLogs).Outcome);

        var pipeline = new SaveMigrationPipeline(ContentV2);
        pipeline.SetTargetSchemaVersion(SaveKind.GuestJournal, 2);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.GuestJournal,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject obj = JsonNode.Parse(payload)!.AsObject();
                obj["schemaTag"] = "v1";
                return SaveOperationResult<string>.Success(obj.ToJsonString());
            }));
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.GuestJournal,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject obj = JsonNode.Parse(payload)!.AsObject();
                foreach (JsonNode? entryNode in obj["entries"]!.AsArray())
                {
                    JsonObject entry = entryNode!.AsObject();
                    entry["knowledge"] = ResolveStringArray(cat!, SaveKind.GuestJournal, "entries.knowledge", fromC, toC, entry["knowledge"]!.AsArray(), logs);
                    entry["abilities"] = ResolveStringArray(cat!, SaveKind.GuestJournal, "entries.abilities", fromC, toC, entry["abilities"]!.AsArray(), logs);
                }
                obj["schemaTag"] = "v2";
                return SaveOperationResult<string>.Success(obj.ToJsonString());
            }));

        using var dir = new TemporarySaveSlot();
        string hostPath = Path.Combine(dir.Directory.FullName, "host-meta.json");
        string guestPath = Path.Combine(dir.Directory.FullName, "guest-journal.json");

        SaveEnvelope hostMeta = MakeEnvelope(SaveKind.HostMetaSave, 1, ContentV1, "{\"farmId\":\"farm-alpha\"}");
        Assert.True(SaveFileStore.Write(hostPath, hostMeta).IsSuccess);
        byte[] hostBytesBefore = File.ReadAllBytes(hostPath);

        var guestPayloadJson = new JsonObject
        {
            ["playerId"] = "76561198000000001",
            ["entries"] = new JsonArray
            {
                new JsonObject
                {
                    ["farmId"] = "farm-alpha",
                    ["knowledge"] = new JsonArray { "route:old_vent", "route:removed_legacy" },
                    ["abilities"] = new JsonArray { "ability:old_gap" }
                },
                new JsonObject
                {
                    ["farmId"] = "farm-beta",
                    ["knowledge"] = new JsonArray { "route:ditch" },
                    ["abilities"] = new JsonArray { "ability:removed_beta" }
                }
            }
        };

        SaveEnvelope guestV0 = MakeEnvelope(SaveKind.GuestJournal, 0, ContentV1, guestPayloadJson.ToJsonString());
        Assert.True(SaveFileStore.Write(guestPath, guestV0).IsSuccess);

        SaveOperationResult<SaveEnvelope> loadedGuest = SaveFileStore.Read(guestPath);
        Assert.True(loadedGuest.IsSuccess);
        SaveOperationResult<SaveEnvelope> migrated = pipeline.Migrate(loadedGuest.Value, catalog);
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal(ContentV2, migrated.Value.ContentVersion);

        // Parse GuestJournalPayload and verify farmId isolation.
        JsonObject parsedJson = JsonNode.Parse(migrated.Value.Payload)!.AsObject();
        var entries = parsedJson["entries"]!.AsArray()
            .Select(e => new GuestFarmEntry(
                e!["farmId"]!.GetValue<string>(),
                e["knowledge"]!.AsArray().Select(k => k!.GetValue<string>()),
                e["abilities"]!.AsArray().Select(a => a!.GetValue<string>())))
            .ToArray();
        var journal = new GuestJournalPayload(parsedJson["playerId"]!.GetValue<string>(), entries);

        Assert.Equal("76561198000000001", journal.PlayerId);
        GuestFarmEntry? alpha = journal.GetEntryForFarm("farm-alpha");
        GuestFarmEntry? beta = journal.GetEntryForFarm("farm-beta");
        Assert.NotNull(alpha);
        Assert.NotNull(beta);
        Assert.Equal(new[] { "route:vent" }, alpha.Knowledge);
        Assert.Equal(new[] { "ability:narrow_gap" }, alpha.Abilities);
        Assert.Equal(new[] { "route:ditch" }, beta.Knowledge);
        Assert.Empty(beta.Abilities);

        // HostMetaSave on disk must remain byte-for-byte untouched.
        Assert.Equal(hostBytesBefore, File.ReadAllBytes(hostPath));

        // Repeated migration on migrated GuestJournal is idempotent.
        SaveOperationResult<SaveEnvelope> rerun = pipeline.Migrate(migrated.Value, catalog);
        Assert.True(rerun.IsSuccess);
        Assert.Equal(migrated.Value.Payload, rerun.Value.Payload);
        Assert.Equal(migrated.Value.Checksum, rerun.Value.Checksum);
        Assert.Empty(rerun.Logs);
    }

    [Fact]
    public void InterruptedMigrationWrite_AndGuestRunSaveAttempt_PreserveLastVerifiedSave()
    {
        using var slot = new TemporarySaveSlot();
        string hostMetaPath = Path.Combine(slot.Directory.FullName, "host-meta.json");
        SaveEnvelope v0Host = MakeEnvelope(SaveKind.HostMetaSave, 0, ContentV1, "{\"farmMemory\":{\"lastCompletedRunOrdinal\":2}}");
        Assert.True(SaveFileStore.Write(hostMetaPath, v0Host).IsSuccess);
        byte[] originalHostBytes = File.ReadAllBytes(hostMetaPath);

        SaveEnvelope migratedV2 = v0Host.WithUpdatedState(2, ContentV2, "{\"farmMemory\":{\"lastCompletedRunOrdinal\":2}}");

        SaveOperationResult<SaveEnvelope> interrupted = SaveFileStore.Write(
            hostMetaPath,
            migratedV2,
            (temp, dest) => throw new IOException("Simulated power loss during atomic commit"));

        Assert.False(interrupted.IsSuccess);
        Assert.Equal(SaveErrorCode.FileError, interrupted.ErrorCode);
        Assert.Equal(originalHostBytes, File.ReadAllBytes(hostMetaPath));
        Assert.Single(slot.Directory.GetFiles());
        SaveOperationResult<SaveEnvelope> verifiedReload = SaveFileStore.Read(hostMetaPath);
        Assert.True(verifiedReload.IsSuccess);
        Assert.Equal(v0Host.Checksum, verifiedReload.Value.Checksum);

        // Guest cannot overwrite or create RunSave slots.
        var runSlots = new RunSaveFileSlots(slot.Directory.FullName);
        SaveEnvelope runEnv = RunSaveSnapshot.Create(new SimWorldState(tick: 10, rng: new RngStreams(RunSeed)), "{\"stage\":\"s1\"}", ContentV2, GameVersionM5, CreatedUtc);
        Assert.True(runSlots.Create("farm-alpha", 1, runEnv, isHost: true).IsSuccess);

        SaveEnvelope guestAttempt = RunSaveSnapshot.Create(new SimWorldState(tick: 99, rng: new RngStreams(RunSeed)), "{\"stage\":\"tampered\"}", ContentV2, GameVersionM5, CreatedUtc);
        SaveOperationResult<SaveEnvelope> guestWrite = runSlots.Overwrite("farm-alpha", 1, guestAttempt, isHost: false);
        Assert.False(guestWrite.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, guestWrite.ErrorCode);
        Assert.Equal(runEnv.Checksum, runSlots.Read("farm-alpha", 1).Value.Checksum);
    }

    [Fact]
    public void NightSaveAndResume_DoNotIncrementFarmMemoryCounter()
    {
        var ledger = new FarmMemoryLedger(
            lastCompletedRunOrdinal: 2,
            observations: new[] { new FarmObservation("tag.passage.narrow_gap", 2) },
            countermeasures: new[] { new ActiveCountermeasure("cm.welded_gap_v1", 3, 4) },
            lastApplied: Array.Empty<CountermeasureApplication>());

        // Simulate night save & resume via NightSaveTransition.
        var night = new NightSaveTransition(day: 1, isCoop: false);
        Assert.True(night.TrySleep(510L * SimTick.Hz, new[] { 0.4 }));
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, success: true));
        Assert.Equal(2, night.Day);
        Assert.Equal(2, ledger.LastCompletedRunOrdinal);

        // Resume run 3 in RunSaveSnapshot -> counter stays 2 until explicit run finalization.
        var world = new SimWorldState(tick: 120, rng: new RngStreams(RunSeed));
        new RunCountermeasureSnapshot(3, new ActiveCountermeasure("cm.welded_gap_v1", 3, 4)).StoreIn(world);
        SaveEnvelope runSave = RunSaveSnapshot.Create(world, "{\"stageId\":\"stage.barn\"}", ContentV2, GameVersionM5, CreatedUtc);
        var resumedWorld = new SimWorldState(rng: new RngStreams(RunSeed));
        Assert.True(RunSaveSnapshot.Restore(runSave, resumedWorld).IsSuccess);
        Assert.Equal(2, ledger.LastCompletedRunOrdinal);

        // Only finalization increments LastCompletedRunOrdinal once, and duplicate finalization is rejected.
        var catalog = new[] { new CountermeasureRule("cm.welded_gap_v1", "tag.passage.narrow_gap") };
        Assert.True(ledger.TryFinalizeRun(3, new[] { "tag.passage.vent" }, new[] { "cm.welded_gap_v1" }, catalog));
        Assert.Equal(3, ledger.LastCompletedRunOrdinal);
        Assert.False(ledger.TryFinalizeRun(3, new[] { "tag.passage.vent" }, Array.Empty<string>(), catalog));
        Assert.Equal(3, ledger.LastCompletedRunOrdinal);
    }

    private static SaveMigrationPipeline CreateMatrixPipeline(string targetContentVersion, int targetSchemaVersion, Action onAnyStep)
    {
        var pipeline = new SaveMigrationPipeline(targetContentVersion);
        foreach (SaveKind kind in new[] { SaveKind.HostMetaSave, SaveKind.RunSave, SaveKind.GuestJournal })
        {
            pipeline.SetTargetSchemaVersion(kind, targetSchemaVersion);
            for (int v = 0; v < targetSchemaVersion; v++)
            {
                pipeline.RegisterStep(new DelegateSaveMigrationStep(
                    kind,
                    v,
                    (payload, cat, fromC, toC, logs) =>
                    {
                        onAnyStep();
                        return SaveOperationResult<string>.Success(payload);
                    }));
            }
        }
        return pipeline;
    }

    private static ContentAliasCatalog CreateSharedCatalog(string fromContent, string toContent)
    {
        var catalog = new ContentAliasCatalog();
        foreach (SaveKind kind in new[] { SaveKind.HostMetaSave, SaveKind.RunSave, SaveKind.GuestJournal })
        {
            catalog.DeclareCompatible(kind, fromContent, toContent);
        }
        return catalog;
    }

    private static SaveMigrationPipeline BuildHostMetaPipeline(string targetContentVersion)
    {
        var pipeline = new SaveMigrationPipeline(targetContentVersion);
        pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, 2);

        // v0 -> v1: normalize legacy farmMemory defaults if absent.
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                if (root["farmMemory"] is not JsonObject fm)
                {
                    fm = new JsonObject
                    {
                        ["lastCompletedRunOrdinal"] = 0,
                        ["observations"] = new JsonArray(),
                        ["countermeasures"] = new JsonArray(),
                        ["lastApplied"] = new JsonArray()
                    };
                    root["farmMemory"] = fm;
                }
                root["breedUpgrades"] ??= new JsonObject();
                root["schemaTag"] = "v1";
                return SaveOperationResult<string>.Success(root.ToJsonString());
            }));

        // v1 -> v2: resolve content IDs across farmMemory, lineage, and breedUpgrades using ContentAliasCatalog.
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                JsonObject fm = root["farmMemory"]!.AsObject();

                var nextObs = new JsonArray();
                foreach (JsonNode? obsNode in fm["observations"]!.AsArray())
                {
                    string tag = obsNode!["escape_tag"]!.GetValue<string>();
                    if (cat!.TryResolveId(SaveKind.HostMetaSave, "farmMemory.observations", fromC, toC, tag, logs, out string resolvedTag))
                    {
                        nextObs.Add(new JsonObject
                        {
                            ["escape_tag"] = resolvedTag,
                            ["observedRunOrdinal"] = obsNode["observedRunOrdinal"]!.GetValue<int>()
                        });
                    }
                }
                fm["observations"] = nextObs;

                var nextCms = new JsonArray();
                foreach (JsonNode? cmNode in fm["countermeasures"]!.AsArray())
                {
                    string id = cmNode!["id"]!.GetValue<string>();
                    if (cat!.TryResolveId(SaveKind.HostMetaSave, "farmMemory.countermeasures", fromC, toC, id, logs, out string resolvedId))
                    {
                        nextCms.Add(new JsonObject
                        {
                            ["id"] = resolvedId,
                            ["activeFromRunOrdinal"] = cmNode["activeFromRunOrdinal"]!.GetValue<int>(),
                            ["expiresBeforeRunOrdinal"] = cmNode["expiresBeforeRunOrdinal"]!.GetValue<int>()
                        });
                    }
                }
                fm["countermeasures"] = nextCms;

                var nextApplied = new JsonArray();
                foreach (JsonNode? appNode in fm["lastApplied"]!.AsArray())
                {
                    string id = appNode!["id"]!.GetValue<string>();
                    if (cat!.TryResolveId(SaveKind.HostMetaSave, "farmMemory.lastApplied", fromC, toC, id, logs, out string resolvedId))
                    {
                        nextApplied.Add(new JsonObject
                        {
                            ["id"] = resolvedId,
                            ["runOrdinal"] = appNode["runOrdinal"]!.GetValue<int>()
                        });
                    }
                }
                fm["lastApplied"] = nextApplied;

                JsonObject lineageObj = root["lineage"]!.AsObject();
                foreach (JsonNode? node in lineageObj["nodes"]!.AsArray())
                {
                    string breedId = node!["breedId"]!.GetValue<string>();
                    if (!cat!.TryResolveId(SaveKind.HostMetaSave, "lineage.nodes.breedId", fromC, toC, breedId, logs, out string resolvedBreed))
                    {
                        return SaveOperationResult<string>.Failure(
                            SaveErrorCode.RequiredReferenceDropped,
                            $"Lineage breed '{breedId}' missing in {toC}.");
                    }
                    node["breedId"] = resolvedBreed;
                }

                var nextUpgrades = new JsonObject();
                foreach (KeyValuePair<string, JsonNode?> kv in root["breedUpgrades"]!.AsObject())
                {
                    if (cat!.TryResolveId(SaveKind.HostMetaSave, "breedUpgrades", fromC, toC, kv.Key, logs, out string resolvedBreed))
                    {
                        nextUpgrades[resolvedBreed] = kv.Value!.GetValue<int>();
                    }
                }
                root["breedUpgrades"] = nextUpgrades;
                root["schemaTag"] = "v2";
                return SaveOperationResult<string>.Success(root.ToJsonString());
            }));

        return pipeline;
    }

    private static JsonArray ResolveStringArray(
        ContentAliasCatalog catalog,
        SaveKind kind,
        string field,
        string fromC,
        string toC,
        JsonArray source,
        IList<MigrationLogEntry> logs)
    {
        var result = new JsonArray();
        foreach (JsonNode? item in source)
        {
            string id = item!.GetValue<string>();
            if (catalog.TryResolveId(kind, field, fromC, toC, id, logs, out string resolved))
            {
                result.Add(resolved);
            }
        }
        return result;
    }

    private static HostMetaSavePayload ParseHostMetaV2(string payload)
    {
        JsonObject root = JsonNode.Parse(payload)!.AsObject();
        JsonObject fm = root["farmMemory"]!.AsObject();

        var observations = fm["observations"]!.AsArray()
            .Select(o => new EscapeObservation(o!["escape_tag"]!.GetValue<string>(), o["observedRunOrdinal"]!.GetValue<int>()));
        var countermeasures = fm["countermeasures"]!.AsArray()
            .Select(c => new CountermeasureWindow(
                c!["id"]!.GetValue<string>(),
                c["activeFromRunOrdinal"]!.GetValue<int>(),
                c["expiresBeforeRunOrdinal"]!.GetValue<int>()));
        var applied = fm["lastApplied"]!.AsArray()
            .Select(a => new AppliedCountermeasure(a!["id"]!.GetValue<string>(), a["runOrdinal"]!.GetValue<int>()));

        var farmMemory = new FarmMemoryState(
            fm["lastCompletedRunOrdinal"]!.GetValue<int>(),
            observations,
            countermeasures,
            applied);

        JsonObject lin = root["lineage"]!.AsObject();
        var nodes = new List<LineageNode>();
        foreach (JsonNode? n in lin["nodes"]!.AsArray())
        {
            string? pA = n!["parentA"]?.GetValue<string>();
            string? pB = n["parentB"]?.GetValue<string>();
            JsonArray st = n["stats"]!.AsArray();
            nodes.Add(new LineageNode(
                n["id"]!.GetValue<string>(),
                n["generation"]!.GetValue<int>(),
                n["breedId"]!.GetValue<string>(),
                pA,
                pB,
                new PigStats(st[0]!.GetValue<int>(), st[1]!.GetValue<int>(), st[2]!.GetValue<int>())));
        }

        var edges = lin["edges"]!.AsArray()
            .Select(e => new LineageEdge(e!["from"]!.GetValue<string>(), e["to"]!.GetValue<string>()));

        var upgrades = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (KeyValuePair<string, JsonNode?> kv in root["breedUpgrades"]!.AsObject())
        {
            upgrades[kv.Key] = kv.Value!.GetValue<int>();
        }

        return new HostMetaSavePayload(
            root["farmId"]!.GetValue<string>(),
            root["activeRunSlotId"]!.GetValue<string>(),
            farmMemory,
            new LineageGraph(nodes, edges),
            upgrades);
    }

    private static LineageGraph BuildSampleLineage(string breedId)
    {
        var nodes = new[]
        {
            new LineageNode("alpha:boar-g1", 1, breedId, null, null, new PigStats(10, 12, 8)),
            new LineageNode("alpha:sow-g1", 1, breedId, null, null, new PigStats(11, 10, 9)),
            new LineageNode("alpha:sow-g2", 2, breedId, "alpha:boar-g1", "alpha:sow-g1", new PigStats(10, 11, 9))
        };
        var edges = new[]
        {
            new LineageEdge("alpha:boar-g1", "alpha:sow-g2"),
            new LineageEdge("alpha:sow-g1", "alpha:sow-g2")
        };
        return new LineageGraph(nodes, edges);
    }

    private static JsonObject SerializeLineageJson(LineageGraph graph)
    {
        var nodes = new JsonArray();
        foreach (LineageNode n in graph.Nodes)
        {
            nodes.Add(new JsonObject
            {
                ["id"] = n.Id,
                ["generation"] = n.Generation,
                ["breedId"] = n.BreedId,
                ["parentA"] = n.ParentAId,
                ["parentB"] = n.ParentBId,
                ["stats"] = new JsonArray { n.Stats.Speed, n.Stats.Stamina, n.Stats.Stealth }
            });
        }

        var edges = new JsonArray();
        foreach (LineageEdge e in graph.Edges)
        {
            edges.Add(new JsonObject
            {
                ["from"] = e.FromId,
                ["to"] = e.ToId
            });
        }

        return new JsonObject
        {
            ["nodes"] = nodes,
            ["edges"] = edges
        };
    }

    private static SaveEnvelope MakeEnvelope(
        SaveKind kind,
        int schemaVersion,
        string contentVersion,
        string payload,
        string gameVersion = GameVersionM4)
    {
        return new SaveEnvelope(
            SaveConstants.FormatId,
            kind,
            schemaVersion,
            contentVersion,
            gameVersion,
            CreatedUtc,
            payload).WithComputedChecksum();
    }

    private static SaveEnvelope Rebuild(
        SaveEnvelope source,
        int? schemaVersion = null,
        string? contentVersion = null,
        string? gameVersion = null,
        string? payload = null,
        string? checksum = null)
    {
        return new SaveEnvelope(
            source.Format,
            source.Kind,
            schemaVersion ?? source.SchemaVersion,
            contentVersion ?? source.ContentVersion,
            gameVersion ?? source.GameVersion,
            source.CreatedUtc,
            payload ?? source.Payload,
            checksum ?? source.Checksum);
    }
}
