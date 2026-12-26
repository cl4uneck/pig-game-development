using System;
using System.Collections.Generic;
using System.IO;
using System.Numerics;
using System.Text;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class SaveAliasPipelineTests(ITestOutputHelper output)
{
    private const string ContentV1 = "content-v1";
    private const string ContentV2 = "content-v2";
    private const string ContentV3 = "content-v3";
    private const string GameVersion = "0.4.0";
    private const string CreatedUtc = "2026-12-16T12:00:00Z";
    private const ulong RunSeed = 7919UL;

    private sealed class CustomBreedStep : ISaveMigrationStep
    {
        public SaveKind Kind => SaveKind.HostMetaSave;
        public int FromVersion { get; }
        public int ToVersion => FromVersion + 1;

        public CustomBreedStep(int fromVersion)
        {
            FromVersion = fromVersion;
        }

        public SaveOperationResult<string> MigratePayload(
            string payload,
            ContentAliasCatalog? catalog,
            string fromContentVersion,
            string toContentVersion,
            IList<MigrationLogEntry> logs)
        {
            JsonObject root = JsonNode.Parse(payload)!.AsObject();
            string breedId = root["breedId"]!.GetValue<string>();
            SaveOperationResult<string> resolved = SaveAliasPipeline.ResolveRequiredId(
                catalog,
                SaveKind.HostMetaSave,
                "breedId",
                fromContentVersion,
                toContentVersion,
                breedId,
                logs);
            if (!resolved.IsSuccess)
            {
                return SaveOperationResult<string>.Failure(resolved.ErrorCode, resolved.ErrorMessage);
            }

            root["breedId"] = resolved.Value;
            return SaveOperationResult<string>.Success(root.ToJsonString());
        }
    }

    private static SaveEnvelope MakeEnvelope(
        SaveKind kind,
        int schemaVersion,
        string contentVersion,
        string payload)
    {
        return new SaveEnvelope(
            SaveConstants.FormatId,
            kind,
            schemaVersion,
            contentVersion,
            GameVersion,
            CreatedUtc,
            payload).WithComputedChecksum();
    }

    [Fact]
    public void Read_WithDifferentContentVersionAndSameSchema_ResolvesAliasAndRecomputesChecksum()
    {
        using var slot = new TemporarySaveSlot();
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "route.vent", "ability.narrow_gap" });
        catalog.AddAlias(new ContentAliasRule(
            SaveKind.GuestJournal,
            ContentV1,
            ContentV2,
            "route.old_vent",
            "route.vent"));

        var sourcePayload = new JsonObject
        {
            ["farmId"] = "farm-alpha",
            ["knowledge"] = new JsonArray { "route.old_vent", "route.removed_legacy" },
            ["abilities"] = new JsonArray { "ability.narrow_gap" }
        };
        SaveEnvelope source = MakeEnvelope(SaveKind.GuestJournal, 1, ContentV1, sourcePayload.ToJsonString());
        Assert.True(SaveFileStore.Write(slot.Path, source).IsSuccess);
        byte[] diskBefore = File.ReadAllBytes(slot.Path);

        var pipeline = new SaveAliasPipeline(ContentV2, catalog);
        pipeline.SetTargetSchemaVersion(SaveKind.GuestJournal, 1);
        pipeline.RegisterContentStep(
            SaveKind.GuestJournal,
            ContentV1,
            ContentV2,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject obj = JsonNode.Parse(payload)!.AsObject();
                var nextKnowledge = new JsonArray();
                foreach (JsonNode? item in obj["knowledge"]!.AsArray())
                {
                    if (cat!.TryResolveId(SaveKind.GuestJournal, "knowledge", fromC, toC, item!.GetValue<string>(), logs, out string resolved))
                    {
                        nextKnowledge.Add(resolved);
                    }
                }
                obj["knowledge"] = nextKnowledge;

                var nextAbilities = new JsonArray();
                foreach (JsonNode? item in obj["abilities"]!.AsArray())
                {
                    SaveOperationResult<string> ab = SaveAliasPipeline.ResolveRequiredId(
                        cat,
                        SaveKind.GuestJournal,
                        "abilities",
                        fromC,
                        toC,
                        item!.GetValue<string>(),
                        logs);
                    if (!ab.IsSuccess)
                    {
                        return SaveOperationResult<string>.Failure(ab.ErrorCode, ab.ErrorMessage);
                    }
                    nextAbilities.Add(ab.Value);
                }
                obj["abilities"] = nextAbilities;

                return SaveOperationResult<string>.Success(obj.ToJsonString());
            });

        SaveOperationResult<SaveEnvelope> result = pipeline.Read(slot.Path);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(1, result.Value.SchemaVersion);
        Assert.Equal(ContentV2, result.Value.ContentVersion);
        Assert.True(result.Value.Validate().IsSuccess);
        Assert.NotEqual(source.Checksum, result.Value.Checksum);
        Assert.Equal(result.Value.ComputeChecksum(), result.Value.Checksum);
        Assert.Equal(diskBefore, File.ReadAllBytes(slot.Path));

        JsonObject migratedJson = JsonNode.Parse(result.Value.Payload)!.AsObject();
        Assert.Single(migratedJson["knowledge"]!.AsArray());
        Assert.Equal("route.vent", migratedJson["knowledge"]![0]!.GetValue<string>());
        Assert.Equal("ability.narrow_gap", migratedJson["abilities"]![0]!.GetValue<string>());

        Assert.Equal(3, result.Logs.Count);
        Assert.Equal(IdResolutionOutcome.Aliased, result.Logs[0].Outcome);
        Assert.Equal("route.old_vent", result.Logs[0].OriginalId);
        Assert.Equal("route.vent", result.Logs[0].ResolvedId);
        Assert.Equal(IdResolutionOutcome.DroppedUnknown, result.Logs[1].Outcome);
        Assert.Equal("route.removed_legacy", result.Logs[1].OriginalId);
        Assert.Null(result.Logs[1].ResolvedId);
        Assert.Equal(IdResolutionOutcome.DirectMatch, result.Logs[2].Outcome);
        Assert.Equal("ability.narrow_gap", result.Logs[2].ResolvedId);
    }

    [Fact]
    public void Migration_ProducesIdempotentLogsAndResult_AcrossRepeatsAndReReads()
    {
        using var slot = new TemporarySaveSlot();
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "breed.hill", "tag.vent" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, ContentV1, ContentV2, "breed.old_hill", "breed.hill"));

        SaveEnvelope source = MakeEnvelope(
            SaveKind.HostMetaSave,
            0,
            ContentV1,
            new JsonObject
            {
                ["farmId"] = "farm-1",
                ["breedId"] = "breed.old_hill",
                ["tag"] = "tag.vent"
            }.ToJsonString());
        Assert.True(SaveFileStore.Write(slot.Path, source).IsSuccess);

        var pipeline = new SaveAliasPipeline(ContentV2, catalog);
        pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, 1);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                SaveOperationResult<string> breed = SaveAliasPipeline.ResolveRequiredId(
                    cat, SaveKind.HostMetaSave, "breedId", fromC, toC, root["breedId"]!.GetValue<string>(), logs);
                if (!breed.IsSuccess) return breed;
                SaveOperationResult<string> tag = SaveAliasPipeline.ResolveRequiredId(
                    cat, SaveKind.HostMetaSave, "tag", fromC, toC, root["tag"]!.GetValue<string>(), logs);
                if (!tag.IsSuccess) return tag;

                root["breedId"] = breed.Value;
                root["tag"] = tag.Value;
                return SaveOperationResult<string>.Success(root.ToJsonString());
            }));

        SaveOperationResult<SaveEnvelope> first = pipeline.Read(slot.Path);
        SaveOperationResult<SaveEnvelope> second = pipeline.Read(slot.Path);
        Assert.True(first.IsSuccess, first.ErrorMessage);
        Assert.True(second.IsSuccess, second.ErrorMessage);

        Assert.Equal(first.Value.Payload, second.Value.Payload);
        Assert.Equal(first.Value.Checksum, second.Value.Checksum);
        Assert.Equal(first.Logs.Count, second.Logs.Count);
        for (int i = 0; i < first.Logs.Count; i++)
        {
            Assert.Equal(first.Logs[i].Kind, second.Logs[i].Kind);
            Assert.Equal(first.Logs[i].Field, second.Logs[i].Field);
            Assert.Equal(first.Logs[i].FromContentVersion, second.Logs[i].FromContentVersion);
            Assert.Equal(first.Logs[i].ToContentVersion, second.Logs[i].ToContentVersion);
            Assert.Equal(first.Logs[i].OriginalId, second.Logs[i].OriginalId);
            Assert.Equal(first.Logs[i].ResolvedId, second.Logs[i].ResolvedId);
            Assert.Equal(first.Logs[i].Outcome, second.Logs[i].Outcome);
        }

        // Persist migrated envelope and re-read: now current, zero extra logs, identical payload & checksum.
        SaveOperationResult<SaveEnvelope> persisted = pipeline.ReadAndPersist(slot.Path);
        Assert.True(persisted.IsSuccess, persisted.ErrorMessage);
        Assert.Equal(first.Value.Checksum, persisted.Value.Checksum);

        SaveOperationResult<SaveEnvelope> reload = pipeline.ReadAndPersist(slot.Path);
        Assert.True(reload.IsSuccess, reload.ErrorMessage);
        Assert.Empty(reload.Logs);
        Assert.Equal(first.Value.Payload, reload.Value.Payload);
        Assert.Equal(first.Value.Checksum, reload.Value.Checksum);
    }

    [Fact]
    public void Migration_ChainsSchemaStepsAndContentSteps_UsingISaveMigrationStepAndDelegateStep()
    {
        using var slot = new TemporarySaveSlot();

        // Hop 1 catalog: c1 -> c2
        var catalogV1ToV2 = new ContentAliasCatalog();
        catalogV1ToV2.AddTargetId("breed.hill_mid");
        catalogV1ToV2.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, ContentV1, ContentV2, "breed.old_hill", "breed.hill_mid"));

        // Hop 2 catalog: c2 -> c3
        var catalogV2ToV3 = new ContentAliasCatalog();
        catalogV2ToV3.AddTargetId("breed.hill_final");
        catalogV2ToV3.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, ContentV2, ContentV3, "breed.hill_mid", "breed.hill_final"));

        var pipeline = new SaveAliasPipeline(ContentV3, catalogV2ToV3);
        pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, 2);

        // Schema chain v0 -> v1 -> v2
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                root["schemaStep1"] = true;
                return SaveOperationResult<string>.Success(root.ToJsonString());
            }));
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                root["schemaStep2"] = true;
                return SaveOperationResult<string>.Success(root.ToJsonString());
            }));

        // Content chain c1 -> c2 -> c3 using ISaveMigrationStep (CustomBreedStep)
        pipeline.RegisterContentStep(ContentV1, ContentV2, new CustomBreedStep(2), catalogV1ToV2);
        pipeline.RegisterContentStep(ContentV2, ContentV3, new CustomBreedStep(2), catalogV2ToV3);

        SaveEnvelope source = MakeEnvelope(
            SaveKind.HostMetaSave,
            0,
            ContentV1,
            new JsonObject
            {
                ["farmId"] = "farm-chain",
                ["breedId"] = "breed.old_hill"
            }.ToJsonString());
        Assert.True(SaveFileStore.Write(slot.Path, source).IsSuccess);

        SaveOperationResult<SaveEnvelope> migrated = pipeline.Read(slot.Path);

        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal(ContentV3, migrated.Value.ContentVersion);
        Assert.True(migrated.Value.Validate().IsSuccess);

        JsonObject json = JsonNode.Parse(migrated.Value.Payload)!.AsObject();
        Assert.True(json["schemaStep1"]!.GetValue<bool>());
        Assert.True(json["schemaStep2"]!.GetValue<bool>());
        Assert.Equal("breed.hill_final", json["breedId"]!.GetValue<string>());

        Assert.Equal(2, migrated.Logs.Count);
        Assert.Equal(ContentV1, migrated.Logs[0].FromContentVersion);
        Assert.Equal(ContentV2, migrated.Logs[0].ToContentVersion);
        Assert.Equal("breed.old_hill", migrated.Logs[0].OriginalId);
        Assert.Equal("breed.hill_mid", migrated.Logs[0].ResolvedId);
        Assert.Equal(IdResolutionOutcome.Aliased, migrated.Logs[0].Outcome);

        Assert.Equal(ContentV2, migrated.Logs[1].FromContentVersion);
        Assert.Equal(ContentV3, migrated.Logs[1].ToContentVersion);
        Assert.Equal("breed.hill_mid", migrated.Logs[1].OriginalId);
        Assert.Equal("breed.hill_final", migrated.Logs[1].ResolvedId);
        Assert.Equal(IdResolutionOutcome.Aliased, migrated.Logs[1].Outcome);
    }

    [Fact]
    public void RejectsUnknownVersionPairAndUnresolvedId_WithoutModifyingFileOnDisk()
    {
        using var slot = new TemporarySaveSlot();

        var catalog = new ContentAliasCatalog();
        catalog.AddTargetId("module.pen");
        catalog.AddAlias(new ContentAliasRule(SaveKind.RunSave, ContentV1, ContentV2, "module.old_pen", "module.pen"));

        var pipeline = new SaveAliasPipeline(ContentV2, catalog);
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);
        pipeline.RegisterContentStep(
            SaveKind.RunSave,
            ContentV1,
            ContentV2,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                SaveOperationResult<string> mod = SaveAliasPipeline.ResolveRequiredId(
                    cat,
                    SaveKind.RunSave,
                    "moduleId",
                    fromC,
                    toC,
                    root["moduleId"]!.GetValue<string>(),
                    logs);
                if (!mod.IsSuccess) return mod;

                root["moduleId"] = mod.Value;
                return SaveOperationResult<string>.Success(root.ToJsonString());
            });

        // 1. Unknown content version pair ("content-unknown" -> ContentV2)
        SaveEnvelope unknownPair = MakeEnvelope(SaveKind.RunSave, 1, "content-unknown", "{\"moduleId\":\"module.old_pen\"}");
        Assert.True(SaveFileStore.Write(slot.Path, unknownPair).IsSuccess);
        byte[] unknownBytesBefore = File.ReadAllBytes(slot.Path);

        SaveOperationResult<SaveEnvelope> resUnknownRead = pipeline.Read(slot.Path);
        SaveOperationResult<SaveEnvelope> resUnknownPersist = pipeline.ReadAndPersist(slot.Path);
        Assert.False(resUnknownRead.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, resUnknownRead.ErrorCode);
        Assert.False(resUnknownPersist.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, resUnknownPersist.ErrorCode);
        Assert.Equal(unknownBytesBefore, File.ReadAllBytes(slot.Path));

        // 2. Compatible pair, but unresolved required ID
        SaveEnvelope unresolved = MakeEnvelope(SaveKind.RunSave, 1, ContentV1, "{\"moduleId\":\"module.deleted_legacy\"}");
        Assert.True(SaveFileStore.Write(slot.Path, unresolved).IsSuccess);
        byte[] unresolvedBytesBefore = File.ReadAllBytes(slot.Path);

        SaveOperationResult<SaveEnvelope> resUnresolvedRead = pipeline.Read(slot.Path);
        SaveOperationResult<SaveEnvelope> resUnresolvedPersist = pipeline.ReadAndPersist(slot.Path);
        Assert.False(resUnresolvedRead.IsSuccess);
        Assert.Equal(SaveErrorCode.RequiredReferenceDropped, resUnresolvedRead.ErrorCode);
        Assert.Single(resUnresolvedRead.Logs);
        Assert.Equal(IdResolutionOutcome.DroppedUnknown, resUnresolvedRead.Logs[0].Outcome);
        Assert.Equal("module.deleted_legacy", resUnresolvedRead.Logs[0].OriginalId);

        Assert.False(resUnresolvedPersist.IsSuccess);
        Assert.Equal(SaveErrorCode.RequiredReferenceDropped, resUnresolvedPersist.ErrorCode);
        Assert.Equal(unresolvedBytesBefore, File.ReadAllBytes(slot.Path));

        // 3. Attempting Write with failing envelope also preserves existing file on disk
        SaveOperationResult<SaveEnvelope> resWriteFail = pipeline.Write(slot.Path, unknownPair);
        Assert.False(resWriteFail.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, resWriteFail.ErrorCode);
        Assert.Equal(unresolvedBytesBefore, File.ReadAllBytes(slot.Path));
        Assert.Single(slot.Directory.GetFiles());
    }

    [Fact]
    public void RejectsMissingStepCorruptChecksumFutureSchemaAndEmptyMigratedPayload_WithoutTouchingDisk()
    {
        using var slot = new TemporarySaveSlot();
        var catalog = new ContentAliasCatalog();
        catalog.DeclareCompatible(SaveKind.RunSave, ContentV1, ContentV2);

        var noStepPipeline = new SaveAliasPipeline(ContentV2, catalog);
        noStepPipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);

        SaveEnvelope validV1 = MakeEnvelope(SaveKind.RunSave, 1, ContentV1, "{\"ok\":true}");
        Assert.True(SaveFileStore.Write(slot.Path, validV1).IsSuccess);
        byte[] bytesBefore = File.ReadAllBytes(slot.Path);

        // Compatible pair declared, but no content step registered
        SaveOperationResult<SaveEnvelope> missingStep = noStepPipeline.ReadAndPersist(slot.Path);
        Assert.False(missingStep.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingMigrationStep, missingStep.ErrorCode);
        Assert.Equal(bytesBefore, File.ReadAllBytes(slot.Path));

        // Future schema version rejected
        SaveEnvelope future = MakeEnvelope(SaveKind.RunSave, 9, ContentV2, "{\"ok\":true}");
        Assert.True(SaveFileStore.Write(slot.Path, future).IsSuccess);
        byte[] futureBytesBefore = File.ReadAllBytes(slot.Path);
        SaveOperationResult<SaveEnvelope> futureRes = noStepPipeline.ReadAndPersist(slot.Path);
        Assert.False(futureRes.IsSuccess);
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, futureRes.ErrorCode);
        Assert.Equal(futureBytesBefore, File.ReadAllBytes(slot.Path));

        // Step producing empty payload fails envelope.Validate()
        var emptyOutputPipeline = new SaveAliasPipeline(ContentV2, catalog);
        emptyOutputPipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);
        emptyOutputPipeline.RegisterContentStep(
            SaveKind.RunSave,
            ContentV1,
            ContentV2,
            (payload, cat, fromC, toC, logs) => SaveOperationResult<string>.Success(string.Empty));

        Assert.True(SaveFileStore.Write(slot.Path, validV1).IsSuccess);
        bytesBefore = File.ReadAllBytes(slot.Path);
        SaveOperationResult<SaveEnvelope> emptyRes = emptyOutputPipeline.ReadAndPersist(slot.Path);
        Assert.False(emptyRes.IsSuccess);
        Assert.Equal(SaveErrorCode.EmptyOrNullPayload, emptyRes.ErrorCode);
        Assert.Equal(bytesBefore, File.ReadAllBytes(slot.Path));

        // Corrupted checksum on disk rejected before migration
        string corruptedJson = File.ReadAllText(slot.Path).Replace(validV1.Checksum, "0000000000000000");
        File.WriteAllText(slot.Path, corruptedJson);
        byte[] corruptBytesBefore = File.ReadAllBytes(slot.Path);
        SaveOperationResult<SaveEnvelope> corruptRes = emptyOutputPipeline.ReadAndPersist(slot.Path);
        Assert.False(corruptRes.IsSuccess);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, corruptRes.ErrorCode);
        Assert.Equal(corruptBytesBefore, File.ReadAllBytes(slot.Path));
    }

    [Fact]
    public void WriteReadMigrateRoundtrip_ToCurrentVersion_PreservesWorldStateContentAndHash()
    {
        using var slot = new TemporarySaveSlot();

        var sourceWorld = new SimWorldState(tick: 42, rng: new RngStreams(RunSeed));
        sourceWorld.AddPig(new PigSnapshot(1, new Vector3(2.5f, 0f, -1.0f), Vector3.Zero, 13));
        sourceWorld.SetPrivateState("run", new byte[] { 4, 8, 15, 16 });
        ulong expectedWorldHash = sourceWorld.Capture().ComputeWorldHash();

        string layoutContentV1 = new string('a', 64);
        string layoutContentV2 = new string('b', 64);

        SlotPlacement[] placements = [new SlotPlacement("entry", "module.old_pen", "main", 2)];
        LayoutDescriptor legacyLayout = new LayoutGenerator("stage.barn", layoutContentV1, placements, placements)
            .Generate(RunSeed, new string('c', 64), _ => null).Layout;
        string legacyLayoutJson = Encoding.UTF8.GetString(legacyLayout.CanonicalBytes());

        SaveEnvelope legacyRun = RunSaveSnapshot.Create(
            sourceWorld,
            legacyLayoutJson,
            layoutContentV1,
            "0.3.0",
            CreatedUtc);
        Assert.True(SaveFileStore.Write(slot.Path, legacyRun).IsSuccess);

        var catalog = new ContentAliasCatalog();
        catalog.AddTargetId("module.pen");
        catalog.AddAlias(new ContentAliasRule(SaveKind.RunSave, layoutContentV1, layoutContentV2, "module.old_pen", "module.pen"));

        var pipeline = new SaveAliasPipeline(layoutContentV2, catalog);
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, RunSaveSnapshot.SchemaVersion);
        pipeline.RegisterContentStep(
            SaveKind.RunSave,
            layoutContentV1,
            layoutContentV2,
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject runObj = JsonNode.Parse(payload)!.AsObject();
                JsonObject layoutObj = JsonNode.Parse(runObj["layoutDescriptor"]!.GetValue<string>())!.AsObject();
                foreach (JsonNode? layoutSlot in layoutObj["slots"]!.AsArray())
                {
                    string modId = layoutSlot!["moduleId"]!.GetValue<string>();
                    SaveOperationResult<string> resolved = SaveAliasPipeline.ResolveRequiredId(
                        cat,
                        SaveKind.RunSave,
                        "layoutDescriptor.slots.moduleId",
                        fromC,
                        toC,
                        modId,
                        logs);
                    if (!resolved.IsSuccess)
                    {
                        return SaveOperationResult<string>.Failure(resolved.ErrorCode, resolved.ErrorMessage);
                    }
                    layoutSlot["moduleId"] = resolved.Value;
                }

                layoutObj["contentVersion"] = toC;
                runObj["layoutDescriptor"] = layoutObj.ToJsonString();
                return SaveOperationResult<string>.Success(runObj.ToJsonString());
            });

        // 1. Read with migration from legacy file on disk
        SaveOperationResult<SaveEnvelope> migratedRead = pipeline.Read(slot.Path);
        Assert.True(migratedRead.IsSuccess, migratedRead.ErrorMessage);
        Assert.Equal(layoutContentV2, migratedRead.Value.ContentVersion);
        Assert.True(migratedRead.Value.Validate().IsSuccess);
        Assert.Single(migratedRead.Logs);
        Assert.Equal(IdResolutionOutcome.Aliased, migratedRead.Logs[0].Outcome);

        var restoredAfterMigration = new SimWorldState(rng: new RngStreams(RunSeed));
        SaveOperationResult<string> restoreRes1 = RunSaveSnapshot.Restore(migratedRead.Value, restoredAfterMigration);
        Assert.True(restoreRes1.IsSuccess, restoreRes1.ErrorMessage);
        ulong hashAfterMigration = restoredAfterMigration.Capture().ComputeWorldHash();
        Assert.Equal(expectedWorldHash, hashAfterMigration);

        // 2. Write back to current version on disk, then read again -> stable content, checksum, and world hash
        SaveOperationResult<SaveEnvelope> writtenCurrent = pipeline.Write(slot.Path, migratedRead.Value);
        Assert.True(writtenCurrent.IsSuccess, writtenCurrent.ErrorMessage);
        Assert.Empty(writtenCurrent.Logs);

        SaveOperationResult<SaveEnvelope> currentRead = pipeline.Read(slot.Path);
        Assert.True(currentRead.IsSuccess, currentRead.ErrorMessage);
        Assert.Empty(currentRead.Logs);
        Assert.Equal(migratedRead.Value.Payload, currentRead.Value.Payload);
        Assert.Equal(migratedRead.Value.Checksum, currentRead.Value.Checksum);
        Assert.Equal(layoutContentV2, currentRead.Value.ContentVersion);

        var restoredCurrent = new SimWorldState(rng: new RngStreams(RunSeed));
        SaveOperationResult<string> restoreRes2 = RunSaveSnapshot.Restore(currentRead.Value, restoredCurrent);
        Assert.True(restoreRes2.IsSuccess, restoreRes2.ErrorMessage);
        Assert.Equal(restoreRes1.Value, restoreRes2.Value);
        Assert.Equal(expectedWorldHash, restoredCurrent.Capture().ComputeWorldHash());

        JsonObject finalLayout = JsonNode.Parse(restoreRes2.Value)!.AsObject();
        Assert.Equal(layoutContentV2, finalLayout["contentVersion"]!.GetValue<string>());
        Assert.Equal("module.pen", finalLayout["slots"]![0]!["moduleId"]!.GetValue<string>());

        output.WriteLine($"RunSave roundtrip hash={expectedWorldHash:x16} checksum={currentRead.Value.Checksum}");
    }

    [Fact]
    public void Read_SchemaAndContentChange_WithLineageStep_KeepsDiscoveredRouteAndIsHashStable()
    {
        using var slot = new TemporarySaveSlot();

        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "hill", "route:vent", "ending:barn" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "route:old_vent", "route:vent"));

        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 880,
            discoveries: new[]
            {
                new DiscoveryKey(DiscoveryKind.Route, "hill", "route:old_vent"),
                new DiscoveryKey(DiscoveryKind.Ending, "hill", "ending:barn")
            },
            history: Array.Empty<LegacyHistoryRecordV1>());
        SaveEnvelope source = MakeEnvelope(SaveKind.HostMetaSave, 1, "c1", LineageMigrationV2.SerializeV1(v1));
        Assert.True(SaveFileStore.Write(slot.Path, source).IsSuccess);

        var pipeline = new SaveAliasPipeline("c2", catalog);
        pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, LineageMigrationV2.TargetSchemaVersion);
        pipeline.RegisterStep(new LineageProfileMigrationStepV1ToV2());
        pipeline.RegisterContentStep(
            SaveKind.HostMetaSave,
            "c1",
            "c2",
            (payload, cat, fromC, toC, logs) =>
            {
                JsonObject root = JsonNode.Parse(payload)!.AsObject();
                foreach (JsonNode? d in root["discoveries"]!.AsArray())
                {
                    JsonObject disc = d!.AsObject();
                    if (disc["kind"]!.GetValue<int>() != (int)DiscoveryKind.Route) continue;
                    SaveOperationResult<string> r = SaveAliasPipeline.ResolveRequiredId(
                        cat, SaveKind.HostMetaSave, "discoveries.routeId", fromC, toC,
                        disc["targetId"]!.GetValue<string>(), logs);
                    if (!r.IsSuccess) return SaveOperationResult<string>.Failure(r.ErrorCode, r.ErrorMessage);
                    disc["targetId"] = r.Value;
                }
                return SaveOperationResult<string>.Success(root.ToJsonString());
            });

        SaveOperationResult<SaveEnvelope> persisted = pipeline.ReadAndPersist(slot.Path);
        Assert.True(persisted.IsSuccess, persisted.ErrorMessage);
        Assert.Equal(LineageMigrationV2.TargetSchemaVersion, persisted.Value.SchemaVersion);
        Assert.Equal("c2", persisted.Value.ContentVersion);

        SaveOperationResult<SaveEnvelope> reread = SaveFileStore.Read(slot.Path);
        Assert.True(reread.IsSuccess, reread.ErrorMessage);
        SaveOperationResult<MigratedProfileV2> v2 = LineageMigrationV2.DeserializeV2(reread.Value.Payload);
        Assert.True(v2.IsSuccess, v2.ErrorMessage);
        Assert.Contains(new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"), v2.Value.Discoveries);
        Assert.Contains(new DiscoveryKey(DiscoveryKind.Ending, "hill", "ending:barn"), v2.Value.Discoveries);
        Assert.DoesNotContain(v2.Value.Discoveries, d => d.TargetId == "route:old_vent");
        Assert.Contains(persisted.Logs, l => l.OriginalId == "route:old_vent"
            && l.ResolvedId == "route:vent" && l.Outcome == IdResolutionOutcome.Aliased);

        // Stable: re-reading the persisted current-version file is a no-op with the same hash.
        SaveOperationResult<SaveEnvelope> again = pipeline.ReadAndPersist(slot.Path);
        Assert.True(again.IsSuccess, again.ErrorMessage);
        Assert.Empty(again.Logs);
        Assert.Equal(reread.Value.Checksum, again.Value.Checksum);
        Assert.Equal(reread.Value.Payload, SaveFileStore.Read(slot.Path).Value.Payload);
    }
}
