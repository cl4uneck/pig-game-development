using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SaveLineagePipelineTests
{
    private const string Created = "2026-12-16T12:00:00Z";

    private static LegacyHistoryRecordV1 Record(string id, string run, string pig, string outcome, int score,
        string farm = "farm-alpha", LegacyAwardStatus status = LegacyAwardStatus.ConfirmedAwarded) =>
        new(id, farm, run, pig, outcome, 1, "hill", 2, score, status, hasReplayData: false);

    private static LegacyProfileV1 Profile(params LegacyHistoryRecordV1[] history) =>
        new(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 640,
            discoveries: new[]
            {
                new DiscoveryKey(DiscoveryKind.Route, "hill", "route:old_vent"),
                new DiscoveryKey(DiscoveryKind.Ending, "hill", "ending:barn")
            },
            history: history,
            farmMemory: new LegacyFarmMemoryV1(lastCompletedRunOrdinal: 3),
            activeRun: new LegacyActiveRunV1("slot-main", "farm-alpha", "run-004", 4, 1001UL, "{\"s\":1}",
                new[] { new LegacyActivePigV1("alpha:pig-g2", "hill", generation: 2) }),
            lineage: new LineageGraph(
                new[]
                {
                    new LineageNode("alpha:boar-g1", 1, "hill", null, null, new PigStats(10, 12, 8)),
                    new LineageNode("alpha:sow-g1", 1, "hill", null, null, new PigStats(11, 10, 9)),
                    new LineageNode("alpha:pig-g2", 2, "hill", "alpha:boar-g1", "alpha:sow-g1", new PigStats(12, 11, 9))
                },
                new[] { new LineageEdge("alpha:boar-g1", "alpha:pig-g2"), new LineageEdge("alpha:sow-g1", "alpha:pig-g2") }),
            breedUpgrades: new Dictionary<string, int>(StringComparer.Ordinal) { ["hill"] = 2 });

    private static LegacyProfileV1 ValidProfile() => Profile(
        Record("h-1", "run-001", "pig-001", "escape", 300),
        Record("h-2", "run-002", "pig-001", "death", 40),
        Record(null!, "run-003", null!, "death", 0, status: LegacyAwardStatus.Unknown));

    private static SaveEnvelope Envelope(LegacyProfileV1 profile, string content = "c1") =>
        new SaveEnvelope(SaveConstants.FormatId, SaveKind.HostMetaSave, 1, content, "0.4.0", Created,
            LineageMigrationV2.SerializeV1(profile)).WithComputedChecksum();

    private static ContentAliasCatalog Catalog()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "hill", "route:vent", "ending:barn" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "route:old_vent", "route:vent"));
        return catalog;
    }

    private static string WriteFile(TemporarySaveSlot slot, SaveEnvelope envelope)
    {
        Assert.True(SaveFileStore.Write(slot.Path, envelope).IsSuccess);
        return slot.Path;
    }

    [Fact]
    public void OldMetaSaveMigratesThroughLineageMigrationV2WithJournalAndKeepsAllRecords()
    {
        LegacyProfileV1 v1 = ValidProfile();
        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, Envelope(v1));
        byte[] before = File.ReadAllBytes(path);

        var read = SaveLineagePipeline.Read(path, "c2", Catalog());
        Assert.True(read.IsSuccess, read.ErrorMessage);
        Assert.Equal(before, File.ReadAllBytes(path));

        SaveLineageMigration m = read.Value;
        Assert.True(m.WasMigrated);
        Assert.False(m.FileRewritten);
        Assert.Equal((1, 2, "c1", "c2"), (m.FromSchemaVersion, m.ToSchemaVersion, m.FromContentVersion, m.ToContentVersion));
        Assert.True(m.Envelope.Validate().IsSuccess);

        // Journal: alias resolution is logged, and the result carries the same entries.
        Assert.Contains(m.Logs, l => l.Outcome == IdResolutionOutcome.Aliased &&
            l.OriginalId == "route:old_vent" && l.ResolvedId == "route:vent");
        Assert.Same(m.Logs, read.Logs);

        MigratedProfileV2 v2 = m.Profile!;
        Assert.Equal(new[] { "h-1", "h-2", "legacy-hist-2" }, v2.History.Select(h => h.EntryId));
        Assert.Equal(new[] { 300, 40, 0 }, v2.History.Select(h => h.ScoreTag.SavedScore));
        Assert.Equal(new[] { MigrationRecordStatus.CommittedLegacy, MigrationRecordStatus.CommittedLegacy,
            MigrationRecordStatus.LegacyUnresolved }, v2.History.Select(h => h.Status));
        Assert.Equal(640, v2.InitialScoreBalance);
        Assert.Equal(3, v2.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal("run-004", v2.ActiveRun!.RunId);
        Assert.Equal(2, v2.BreedUpgrades["hill"]);
        Assert.Contains(new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"), v2.Discoveries);
        Assert.Equal((3, 3, 2), (m.HistoryCount, m.LineageNodeCount, m.LineageEdgeCount));
        Assert.Equal(v1.Lineage!.ComputeCanonicalHash(), m.LineageHash);
    }

    [Fact]
    public void MigrateFileRewritesOnceAndRepeatIsIdempotentByContentAndHash()
    {
        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, Envelope(ValidProfile()));

        var first = SaveLineagePipeline.MigrateFile(path, "c2", Catalog());
        Assert.True(first.IsSuccess, first.ErrorMessage);
        Assert.True(first.Value.FileRewritten);
        byte[] afterFirst = File.ReadAllBytes(path);
        var onDisk = SaveFileStore.Read(path);
        Assert.Equal(first.Value.Checksum, onDisk.Value.Checksum);
        Assert.Equal(2, onDisk.Value.SchemaVersion);

        var second = SaveLineagePipeline.MigrateFile(path, "c2", Catalog());
        Assert.True(second.IsSuccess, second.ErrorMessage);
        Assert.False(second.Value.WasMigrated);
        Assert.False(second.Value.FileRewritten);
        Assert.Empty(second.Value.Logs);
        Assert.Equal(afterFirst, File.ReadAllBytes(path));
        Assert.Equal(first.Value.Checksum, second.Value.Checksum);
        Assert.Equal(first.Value.LineageHash, second.Value.LineageHash);
        Assert.Equal(first.Value.Envelope.Payload, second.Value.Envelope.Payload);
    }

    [Fact]
    public void RepeatedMigrationOfSameInputGivesSameEnvelopeAndHash()
    {
        SaveEnvelope source = Envelope(ValidProfile());
        var a = SaveLineagePipeline.Migrate(source, "c2", Catalog());
        var b = SaveLineagePipeline.Migrate(source, "c2", Catalog());
        Assert.True(a.IsSuccess && b.IsSuccess, a.ErrorMessage + b.ErrorMessage);
        Assert.Equal(a.Value.Checksum, b.Value.Checksum);
        Assert.Equal(a.Value.Envelope.Payload, b.Value.Envelope.Payload);
        Assert.Equal(a.Value.LineageHash, b.Value.LineageHash);
        Assert.Equal(a.Value.Logs.Select(Describe), b.Value.Logs.Select(Describe));

        var again = SaveLineagePipeline.Migrate(a.Value.Envelope, "c2", Catalog());
        Assert.True(again.IsSuccess, again.ErrorMessage);
        Assert.False(again.Value.WasMigrated);
        Assert.Same(a.Value.Envelope.Payload, again.Value.Envelope.Payload);
        Assert.Equal(a.Value.LineageHash, again.Value.LineageHash);

        static string Describe(MigrationLogEntry l) => $"{l.Field}|{l.OriginalId}|{l.ResolvedId}|{l.Outcome}";
    }

    public static TheoryData<string, LegacyProfileV1> RejectedProfiles => new()
    {
        { "Conflicting event keys", Profile(
            Record("h-1", "run-001", "pig-001", "escape", 300),
            Record("h-2", "run-001", "pig-001", "death", 0)) },
        { "has saved scores", Profile(
            Record("h-1", "run-001", "pig-001", "escape", 300),
            Record("h-2", "run-001", "pig-001", "escape", 310)) },
        { "does not match profile farm", Profile(
            Record("h-1", "run-001", "pig-001", "escape", 300),
            Record("h-2", "run-001", "pig-001", "escape", 300, farm: "farm-beta")) },
    };

    [Theory]
    [MemberData(nameof(RejectedProfiles))]
    public void ConflictOrIncompatibleRecordIsRejectedBeforeWriteAndFileStaysUnchanged(string reason, LegacyProfileV1 profile)
    {
        var key = new MigrationEventKey(1, "farm-alpha", "run-001", "pig-001", "escape");
        Assert.True(key.ConflictsWith(new MigrationEventKey(1, "farm-alpha", "run-001", "pig-001", "death")));

        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, Envelope(profile));
        byte[] before = File.ReadAllBytes(path);

        foreach (var result in new[]
        {
            SaveLineagePipeline.MigrateFile(path, "c2", Catalog()),
            SaveLineagePipeline.Read(path, "c1"),
            SaveLineagePipeline.Write(path, Envelope(profile, "c1")),
        })
        {
            Assert.False(result.IsSuccess);
            Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
            Assert.Contains(reason, result.ErrorMessage);
        }

        Assert.Equal(before, File.ReadAllBytes(path));
        Assert.Equal(new[] { slot.Path }, Directory.GetFiles(slot.Directory.FullName));
    }

    [Fact]
    public void TamperedCurrentSaveWithConflictingCommittedKeysIsRejected()
    {
        var migrated = SaveLineagePipeline.Migrate(Envelope(ValidProfile()), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        string payload = migrated.Value.Envelope.Payload;
        Assert.Contains("run-002", payload);

        // h-2 (death in run-002) now claims run-001, where h-1 already committed an escape.
        SaveEnvelope tampered = migrated.Value.Envelope.WithUpdatedState(2, "c1", payload.Replace("run-002", "run-001"));
        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, tampered);
        byte[] before = File.ReadAllBytes(path);

        var read = SaveLineagePipeline.MigrateFile(path, "c1");
        Assert.Equal(SaveErrorCode.InvariantViolation, read.ErrorCode);
        Assert.Contains("Conflicting event keys", read.ErrorMessage);
        Assert.Equal(before, File.ReadAllBytes(path));
    }

    [Theory]
    [InlineData(99)]
    [InlineData(2)]
    [InlineData(-1)]
    public void UnknownHistoryStatusIsRejectedOnReadAndWriteAndFilesStayByteIdentical(int status)
    {
        var migrated = SaveLineagePipeline.Migrate(Envelope(ValidProfile()), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        SaveEnvelope healthy = migrated.Value.Envelope;
        string payload = healthy.Payload;
        const string committed = "\"status\":0";
        int at = payload.IndexOf(committed, StringComparison.Ordinal);
        Assert.True(at >= 0);
        // Recompute the checksum so only the status check can reject the envelope.
        SaveEnvelope tampered = healthy.WithUpdatedState(2, "c1",
            payload.Remove(at, committed.Length).Insert(at, "\"status\":" + status));
        Assert.True(tampered.Validate().IsSuccess);

        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, tampered);
        byte[] before = File.ReadAllBytes(path);
        AssertRejected(SaveLineagePipeline.Read(path, "c1"));
        AssertRejected(SaveLineagePipeline.MigrateFile(path, "c1"));
        AssertRejected(SaveLineagePipeline.Write(path, tampered));
        Assert.Equal(before, File.ReadAllBytes(path));

        // A healthy slot must not be overwritten by the incompatible envelope either.
        WriteFile(slot, healthy);
        byte[] healthyBytes = File.ReadAllBytes(path);
        AssertRejected(SaveLineagePipeline.Write(path, tampered));
        Assert.Equal(healthyBytes, File.ReadAllBytes(path));

        void AssertRejected(SaveOperationResult<SaveLineageMigration> result)
        {
            Assert.False(result.IsSuccess);
            Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
            Assert.Contains("unknown status " + status, result.ErrorMessage);
        }
    }

    [Fact]
    public void BlankLegacyPigIdRemainsAWildcardAfterWriteAndRead()
    {
        using var slot = new TemporarySaveSlot();
        var source = Profile(Record("h-1", "run-003", "  ", "death", 40));
        var written = SaveLineagePipeline.Write(slot.Path, Envelope(source));
        Assert.True(written.IsSuccess, written.ErrorMessage);
        var read = SaveLineagePipeline.Read(slot.Path, "c1");
        Assert.True(read.IsSuccess, read.ErrorMessage);
        var profile = read.Value.Profile!;
        Assert.Equal(MigrationRecordStatus.LegacyUnresolved, Assert.Single(profile.History).Status);
        Assert.Null(Assert.Single(profile.UnresolvedBlockers).PigId);
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved,
            profile.EvaluateOutcome("farm-alpha", "run-003", "pig-001", "death").Decision);
    }

    [Theory]
    [InlineData("missing")]
    [InlineData("wrong run")]
    [InlineData("narrowed wildcard")]
    [InlineData("extra wildcard")]
    [InlineData("duplicate")]
    public void UnresolvedHistoryMustStillBlockRetryBeforeReplacingAnyFile(string damage)
    {
        var migrated = SaveLineagePipeline.Migrate(Envelope(ValidProfile()), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        SaveEnvelope healthy = migrated.Value.Envelope;
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved,
            migrated.Value.Profile!.EvaluateOutcome("farm-alpha", "run-003", "pig-001", "death").Decision);

        // The last history entry lacks a pig id. Its blocker must cover every pig in run-003.
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonArray blockers = payload["unresolvedBlockers"]!.AsArray();
        Assert.Single(blockers);
        switch (damage)
        {
            case "missing": blockers.Clear(); break;
            case "wrong run": blockers[0]!["runId"] = "run-999"; break;
            case "narrowed wildcard": blockers[0]!["pigId"] = "pig-999"; break;
            case "extra wildcard": blockers.Add(new JsonObject { ["sourceEntryId"] = "orphan" }); break;
            case "duplicate": blockers.Add(blockers[0]!.DeepClone()); break;
            default: throw new ArgumentOutOfRangeException(nameof(damage));
        }
        AssertRejectedBeforeWrite(healthy, payload, "retry blocker");
    }

    [Fact]
    public void RepeatedUnresolvedRecordsRequireOneBlockerPerOccurrence()
    {
        var record = Record("h-1", "run-003", null!, "death", 0);
        var migrated = SaveLineagePipeline.Migrate(Envelope(Profile(record, record)), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        SaveEnvelope healthy = migrated.Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonArray blockers = payload["unresolvedBlockers"]!.AsArray();
        Assert.Equal(2, blockers.Count);
        blockers.RemoveAt(0);
        AssertRejectedBeforeWrite(healthy, payload, "retry blocker");
    }

    [Fact]
    public void UnsupportedCommittedEventKeyVersionCannotBypassAlreadyCommitted()
    {
        var migrated = SaveLineagePipeline.Migrate(Envelope(ValidProfile()), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted,
            migrated.Value.Profile!.EvaluateOutcome("farm-alpha", "run-001", "pig-001", "escape").Decision);
        SaveEnvelope healthy = migrated.Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        payload["history"]![0]!["eventKeyVersion"] = MigrationEventKey.CurrentVersion + 1;
        AssertRejectedBeforeWrite(healthy, payload, "event key version");
    }

    [Theory]
    [InlineData(true, false)]
    [InlineData(false, false)]
    [InlineData(false, true)]
    public void ActiveRunRetryFlagMustAgreeWithHistory(bool unreconciled, bool matchingBlocker)
    {
        SaveEnvelope legacy = Envelope(ValidProfile());
        JsonNode source = JsonNode.Parse(legacy.Payload)!;
        source["activeRun"]!["hasUnreconciledHistory"] = unreconciled;
        if (matchingBlocker)
        {
            // A different outcome in this run blocks the run even without a direct match on escape.
            source["history"]![2]!["runId"] = "run-004";
            source["history"]![2]!["runOrdinal"] = 4;
        }
        var migrated = SaveLineagePipeline.Migrate(legacy.WithUpdatedState(1, "c1", source.ToJsonString()), "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        var profile = migrated.Value.Profile!;
        var run = profile.ActiveRun!;
        bool blocked = unreconciled || matchingBlocker;
        Assert.Equal(blocked ? OutcomeRetryDecision.BlockedByLegacyUnresolved : OutcomeRetryDecision.Allowed,
            profile.EvaluateOutcome(run.FarmId, run.RunId, run.PrimaryPigId, "escape", run.RunOrdinal).Decision);

        SaveEnvelope healthy = migrated.Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        payload["activeRun"]!["blocksAmbiguousRetry"] = !blocked;
        AssertRejectedBeforeWrite(healthy, payload, "active run");
    }

    private static SaveEnvelope CommittedActiveRun(int schema)
    {
        var legacy = Envelope(Profile(new LegacyHistoryRecordV1("h-4", "farm-alpha", "run-004",
            "pig-real", "death", 4, "hill", 2, 40, LegacyAwardStatus.ConfirmedAwarded, hasReplayData: false)));
        JsonNode payload = JsonNode.Parse(legacy.Payload)!;
        payload["activeRun"]!["pigs"]![0]!["pigId"] = "pig-real";
        legacy = legacy.WithUpdatedState(1, "c1", payload.ToJsonString());
        var healthy = schema == 1 ? legacy : SaveLineagePipeline.Migrate(legacy, "c1").Value.Envelope;
        AssertAlreadyCommitted(healthy);
        return healthy;
    }

    private static void AssertAlreadyCommitted(SaveEnvelope source)
    {
        var result = SaveLineagePipeline.Migrate(source, "c1");
        Assert.True(result.IsSuccess, result.ErrorMessage);
        var profile = result.Value.Profile!;
        var run = profile.ActiveRun!;
        Assert.Equal(640, profile.InitialScoreBalance);
        Assert.Equal("pig-real", run.PrimaryPigId);
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted,
            profile.EvaluateOutcome(run.FarmId, run.RunId, run.PrimaryPigId, "death", run.RunOrdinal).Decision);
    }

    [Theory]
    [InlineData(1, 1, 2)]
    [InlineData(1, 2, 1)]
    [InlineData(2, 1, 2)]
    [InlineData(2, 2, 1)]
    public void ConflictingLevelsForDecodedBreedAreRejectedBeforeWrite(int schema, int first, int second)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonArray upgrades = payload["breedUpgrades"]!.AsArray();
        upgrades[0]!["level"] = first;
        upgrades.Add(new JsonObject { ["breedId"] = "hill", ["level"] = second });
        AssertRejectedBeforeWrite(healthy, payload, "breedUpgrades");
        upgrades[1]!["breedId"] = "escapedHill";
        AssertRejectedBeforeWrite(healthy, payload.ToJsonString().Replace("escapedHill", @"h\u0069ll"), "breedUpgrades");
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void EqualUpgradesAreIdempotentAndCaseRemainsSignificant(int schema)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonArray upgrades = payload["breedUpgrades"]!.AsArray();
        upgrades.Add(upgrades[0]!.DeepClone());
        upgrades.Add(new JsonObject { ["breedId"] = "Hill", ["level"] = 1 });
        using var slot = new TemporarySaveSlot();
        var write = SaveLineagePipeline.Write(slot.Path, healthy.WithUpdatedState(schema, "c1", payload.ToJsonString()));
        Assert.True(write.IsSuccess, write.ErrorMessage);
        var loaded = SaveLineagePipeline.Read(slot.Path, "c1").Value.Profile!.BreedUpgrades;
        Assert.Equal(2, loaded.Count);
        Assert.Equal(2, loaded["hill"]);
        Assert.Equal(1, loaded["Hill"]);
    }

    [Fact]
    public void DifferentSourceBreedsCanConvergeThroughAnAlias()
    {
        SaveEnvelope healthy = CommittedActiveRun(1);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        payload["breedUpgrades"]!.AsArray().Add(new JsonObject { ["breedId"] = "old_hill", ["level"] = 3 });
        var catalog = Catalog();
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "old_hill", "hill"));
        var result = SaveLineagePipeline.Migrate(healthy.WithUpdatedState(1, "c1", payload.ToJsonString()), "c2", catalog);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(3, result.Value.Profile!.BreedUpgrades["hill"]);
        Assert.Contains(result.Logs, l => l.Outcome == IdResolutionOutcome.Aliased && l.OriginalId == "old_hill");
    }

    [Theory]
    [InlineData("run")]
    [InlineData("pig")]
    [InlineData("both")]
    [InlineData("no pigs")]
    [InlineData("secondary")]
    [InlineData("secondary run")]
    [InlineData("unknown")]
    [InlineData("unknown sibling")]
    [InlineData("wildcard pig")]
    [InlineData("missing ordinal")]
    [InlineData("same run different ordinal")]
    public void DerivedIdentityCannotReopenAnOutcome(string damage)
    {
        SaveEnvelope healthy = CommittedActiveRun(1);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonObject run = payload["activeRun"]!.AsObject();
        JsonArray pigs = run["pigs"]!.AsArray();
        JsonObject history = payload["history"]![0]!.AsObject();
        switch (damage)
        {
            case "run": run.Remove("runId"); break;
            case "pig": pigs[0]!.AsObject().Remove("pigId"); break;
            case "both": run["runId"] = null; pigs[0]!["pigId"] = " "; break;
            case "no pigs": pigs.Clear(); break;
            case "secondary":
            case "secondary run":
                pigs.Insert(0, new JsonObject { ["pigId"] = "other" });
                if (damage == "secondary") pigs[1]!["pigId"] = null;
                else run.Remove("runId");
                break;
            case "unknown": history["awardStatus"] = (int)LegacyAwardStatus.Unknown; run.Remove("runId"); break;
            case "unknown sibling":
                history["awardStatus"] = (int)LegacyAwardStatus.Unknown;
                history["pigId"] = "other";
                run.Remove("runId");
                break;
            case "wildcard pig": history.Remove("pigId"); run.Remove("runId"); break;
            case "missing ordinal": history.Remove("runOrdinal"); run.Remove("runId"); break;
            case "same run different ordinal": history["runOrdinal"] = 3; pigs[0]!["pigId"] = null; break;
            default: throw new ArgumentOutOfRangeException(nameof(damage));
        }
        AssertRejectedBeforeWrite(healthy, payload, "active run");
        using var slot = new TemporarySaveSlot();
        var profile = SaveLineagePipeline.Read(WriteFile(slot, healthy), "c1").Value.Profile!;
        var active = profile.ActiveRun!;
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted,
            profile.EvaluateOutcome(active.FarmId, active.RunId, active.PrimaryPigId, "death", active.RunOrdinal).Decision);
        Assert.Equal(OutcomeRetryDecision.ConflictingOutcome,
            profile.EvaluateOutcome(active.FarmId, active.RunId, active.PrimaryPigId, "escape").Decision);
    }

    [Theory]
    [InlineData("other run", OutcomeRetryDecision.Allowed)]
    [InlineData("other pig", OutcomeRetryDecision.Allowed)]
    [InlineData("earlier run", OutcomeRetryDecision.Allowed)]
    [InlineData("no history", OutcomeRetryDecision.Allowed)]
    [InlineData("wildcard run", OutcomeRetryDecision.BlockedByLegacyUnresolved)]
    [InlineData("unknown", OutcomeRetryDecision.BlockedByLegacyUnresolved)]
    public void LegacyIdsStayStableWhenUnrelatedOrStillBlocked(string scenario, OutcomeRetryDecision expected)
    {
        SaveEnvelope healthy = CommittedActiveRun(1);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonObject run = payload["activeRun"]!.AsObject();
        JsonObject pig = run["pigs"]![0]!.AsObject();
        JsonObject history = payload["history"]![0]!.AsObject();
        switch (scenario)
        {
            case "other run": run["runId"] = "Run-004"; pig.Remove("pigId"); break;
            case "other pig": run.Remove("runId"); pig["pigId"] = "Pig-real"; break;
            case "earlier run": run.Remove("runId"); history["runOrdinal"] = 3; break;
            case "no history": run.Remove("runId"); pig.Remove("pigId"); payload.AsObject().Remove("history"); break;
            case "wildcard run": run.Remove("runId"); history.Remove("runId"); break;
            case "unknown": pig.Remove("pigId"); history["awardStatus"] = (int)LegacyAwardStatus.Unknown; break;
            default: throw new ArgumentOutOfRangeException(nameof(scenario));
        }
        var source = healthy.WithUpdatedState(1, "c1", payload.ToJsonString());
        using var slot = new TemporarySaveSlot();
        var written = SaveLineagePipeline.MigrateFile(WriteFile(slot, source), "c1");
        Assert.True(written.IsSuccess, written.ErrorMessage);
        var read = SaveLineagePipeline.Read(slot.Path, "c1").Value;
        Assert.Equal(SaveLineagePipeline.Migrate(source, "c1").Value.Checksum, read.Checksum);
        var active = read.Profile!.ActiveRun!;
        Assert.Equal(expected, read.Profile.EvaluateOutcome(active.FarmId, active.RunId,
            active.PrimaryPigId, "death", active.RunOrdinal).Decision);
    }

    [Theory]
    [InlineData(1, "null entry", "history")]
    [InlineData(2, "null entry", "history")]
    [InlineData(1, "trailing null", "history")]
    [InlineData(2, "trailing null", "history")]
    [InlineData(1, "object history", "history")]
    [InlineData(2, "object history", "history")]
    [InlineData(2, "missing history", "history")]
    [InlineData(2, "null history", "history")]
    [InlineData(1, "missing balance", "AggregatedScoreBalance")]
    [InlineData(2, "missing balance", "InitialScoreBalance")]
    [InlineData(2, "ghost", "active run")]
    [InlineData(2, "empty pigs", "active run")]
    [InlineData(1, "duplicate", "active run")]
    [InlineData(2, "duplicate", "active run")]
    [InlineData(1, "null pig", "active run")]
    [InlineData(2, "null pig", "active run")]
    public void DamagedCommittedRunIsRejectedBeforeWrite(int schema, string damage, string reason)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonObject payload = JsonNode.Parse(healthy.Payload)!.AsObject();
        JsonNode run = payload["activeRun"]!;
        JsonArray pigs = run["pigs"]!.AsArray();
        switch (damage)
        {
            case "null entry": payload["history"]![0] = null; break;
            case "trailing null": payload["history"]!.AsArray().Add(null); break;
            case "object history": payload["history"] = new JsonObject(); break;
            case "missing history": Assert.True(payload.Remove("history")); break;
            case "null history": payload["history"] = null; break;
            case "missing balance":
                Assert.True(payload.Remove(schema == 1 ? "aggregatedScoreBalance" : "initialScoreBalance"));
                run["initialScoreBalance"] = 640; // A nested field cannot replace the profile balance.
                break;
            case "ghost": run["primaryPigId"] = "pig-ghost"; break;
            case "empty pigs": pigs.Clear(); break;
            case "duplicate": pigs.Add(pigs[0]!.DeepClone()); break;
            case "null pig": pigs[0] = null; break;
            default: throw new ArgumentOutOfRangeException(nameof(damage));
        }
        AssertRejectedBeforeWrite(healthy, payload, reason);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void PrimaryPigIsMatchedByExactIdEvenWhenNotFirstInV2(int schema)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonArray pigs = payload["activeRun"]!["pigs"]!.AsArray();
        JsonNode sibling = pigs[0]!.DeepClone();
        sibling["pigId"] = "Pig-real";
        pigs.Insert(schema == 1 ? 1 : 0, sibling);
        AssertAlreadyCommitted(healthy.WithUpdatedState(schema, "c1", payload.ToJsonString()));
    }

    [Theory]
    [InlineData("discoveries")]
    [InlineData("breedUpgrades")]
    [InlineData("lineage.nodes")]
    [InlineData("farmMemory.observations")]
    public void CurrentProfileCannotDefaultStoredArraysToEmpty(string collection)
    {
        SaveEnvelope healthy = CommittedActiveRun(2);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        string[] path = collection.Split('.');
        JsonNode owner = path.Length == 1 ? payload : payload[path[0]]!;
        owner[path[^1]] = null;
        AssertRejectedBeforeWrite(healthy, payload, path[^1]);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void EscapedHistoryKeyStillRejectsNullRecords(int schema)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        payload["history"]![0] = null;
        string json = payload.ToJsonString().Replace("history", @"hist\u006fry");
        var damaged = healthy.WithUpdatedState(schema, "c1", json);
        Assert.True(damaged.Validate().IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, SaveLineagePipeline.Migrate(damaged, "c1").ErrorCode);
    }

    [Theory]
    [InlineData(1, "history", "savedScore")]
    [InlineData(2, "history", "savedScore")]
    [InlineData(2, "history", "entryId")]
    [InlineData(2, "history", "status")]
    [InlineData(2, "history", "isLegacy")]
    [InlineData(2, "history", "replayStatus")]
    [InlineData(1, "discoveries", "kind")]
    [InlineData(2, "discoveries", "kind")]
    [InlineData(1, "breedUpgrades", "level")]
    [InlineData(2, "breedUpgrades", "level")]
    [InlineData(1, "breedUpgrades", "breedId")]
    [InlineData(2, "breedUpgrades", "breedId")]
    public void MissingRecordFieldsCannotBeReplacedWithDefaults(int schema, string collection, string field)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        Assert.True(payload[collection]![0]!.AsObject().Remove(field));
        AssertRejectedBeforeWrite(healthy, payload, field);
    }

    [Theory]
    [InlineData(1, "discoveries")]
    [InlineData(2, "discoveries")]
    [InlineData(1, "breedUpgrades")]
    [InlineData(2, "breedUpgrades")]
    [InlineData(2, "unresolvedBlockers")]
    [InlineData(1, "lineage.nodes")]
    [InlineData(2, "lineage.edges")]
    [InlineData(1, "farmMemory.observations")]
    [InlineData(2, "farmMemory.countermeasures")]
    [InlineData(2, "farmMemory.lastApplied")]
    [InlineData(1, "activeRun.currentRunObservations")]
    [InlineData(2, "activeRun.activeCountermeasuresSnapshot")]
    public void NullRecordsCannotSilentlyDisappear(int schema, string collection)
    {
        SaveEnvelope healthy = CommittedActiveRun(schema);
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        string[] path = collection.Split('.');
        JsonArray items = path.Aggregate(payload, (node, key) => node[key]!).AsArray();
        if (items.Count == 0)
            items.Add(null);
        else
            items[0] = null;
        AssertRejectedBeforeWrite(healthy, payload, path[^1]);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void EmptyHistoryAndExplicitZeroAreValidEvenWithEscapedKeys(int schema)
    {
        SaveEnvelope source = Envelope(Profile());
        if (schema == 2)
            source = SaveLineagePipeline.Migrate(source, "c1").Value.Envelope;
        JsonNode payload = JsonNode.Parse(source.Payload)!;
        payload[schema == 1 ? "aggregatedScoreBalance" : "initialScoreBalance"] = 0;
        string json = payload.ToJsonString().Replace("history", @"hist\u006fry")
            .Replace("initialScoreBalance", @"initialScore\u0042alance");
        var result = SaveLineagePipeline.Migrate(source.WithUpdatedState(schema, "c1", json), "c1");
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Empty(result.Value.Profile!.History);
        Assert.Equal(0, result.Value.Profile.InitialScoreBalance);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void LegacyProfileCanOmitHistoryAndPigList(bool omit)
    {
        SaveEnvelope source = Envelope(Profile());
        JsonObject payload = JsonNode.Parse(source.Payload)!.AsObject();
        payload["activeRun"] = new JsonObject();
        if (omit)
            payload.Remove("history");
        else
        {
            payload["history"] = null;
            payload["activeRun"]!["pigs"] = null;
        }
        var result = SaveLineagePipeline.Migrate(source.WithUpdatedState(1, "c1", payload.ToJsonString()), "c1");
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Empty(result.Value.Profile!.History);
        Assert.Single(result.Value.Profile.ActiveRun!.Pigs);
    }

    [Fact]
    public void ProfileChecksDoNotReplaceVersionOrCompatibilityErrors()
    {
        SaveEnvelope healthy = CommittedActiveRun(2);
        JsonObject payload = JsonNode.Parse(healthy.Payload)!.AsObject();
        Assert.True(payload.Remove("initialScoreBalance"));
        var broken = healthy.WithUpdatedState(2, "c1", payload.ToJsonString());
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, SaveLineagePipeline.Migrate(broken, "c2").ErrorCode);
        payload["schemaVersion"] = 3;
        var future = healthy.WithUpdatedState(2, "c1", payload.ToJsonString());
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, SaveLineagePipeline.Migrate(future, "c1").ErrorCode);
    }

    [Fact]
    public void LegacyRunCanStillDerivePrimaryPigAndOrdinal()
    {
        SaveEnvelope legacy = Envelope(Profile());
        JsonNode payload = JsonNode.Parse(legacy.Payload)!;
        payload["farmMemory"]!["lastCompletedRunOrdinal"] = null;
        payload["activeRun"]!["runOrdinal"] = null;
        payload["activeRun"]!["pigs"]!.AsArray().Clear();
        var result = SaveLineagePipeline.Migrate(legacy.WithUpdatedState(1, "c1", payload.ToJsonString()), "c1");
        Assert.True(result.IsSuccess, result.ErrorMessage);
        var run = result.Value.Profile!.ActiveRun!;
        Assert.Equal(1, run.RunOrdinal);
        Assert.Equal(Assert.Single(run.Pigs).PigId, run.PrimaryPigId);
    }

    [Theory]
    [InlineData(1, "aggregatedScoreBalance", "ScoreBalance")]
    [InlineData(2, "initialScoreBalance", "ScoreBalance")]
    [InlineData(1, "lastCompletedRunOrdinal", "LastCompletedRunOrdinal")]
    [InlineData(2, "lastCompletedRunOrdinal", "LastCompletedRunOrdinal")]
    [InlineData(2, "initialScoreBalance", "ScoreBalance", int.MinValue)]
    [InlineData(2, "lastCompletedRunOrdinal", "LastCompletedRunOrdinal", int.MinValue)]
    public void NegativeProfileCountersAreRejectedBeforeWrite(int schema, string field, string reason, int value = -1)
    {
        // Empty history isolates the ordinal guard from committed event keys.
        SaveEnvelope legacy = Envelope(Profile());
        var migrated = SaveLineagePipeline.Migrate(legacy, "c1");
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(OutcomeRetryDecision.AlreadyFinalizedOrdinal,
            migrated.Value.Profile!.EvaluateOutcome("farm-alpha", "run-002", "pig-001", "escape", 2).Decision);

        SaveEnvelope healthy = schema == 1 ? legacy : migrated.Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        JsonNode owner = field == "lastCompletedRunOrdinal" ? payload["farmMemory"]! : payload;
        owner[field] = value;
        var stale = new SaveEnvelope(healthy.Format, healthy.Kind, schema, healthy.ContentVersion,
            healthy.GameVersion, healthy.CreatedUtc, payload.ToJsonString(), healthy.Checksum);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, SaveLineagePipeline.Migrate(stale, "c1").ErrorCode);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility,
            SaveLineagePipeline.Migrate(stale.WithComputedChecksum(), "unknown").ErrorCode);
        AssertRejectedBeforeWrite(healthy, payload, reason);
    }

    [Theory]
    [InlineData("null memory")]
    [InlineData("null ordinal")]
    [InlineData("missing ordinal")]
    public void PresentFarmMemoryRequiresAnOrdinalBeforeWrite(string damage)
    {
        SaveEnvelope healthy = SaveLineagePipeline.Migrate(Envelope(Profile()), "c1").Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        if (damage == "null memory")
            payload["farmMemory"] = null;
        else if (damage == "null ordinal")
            payload["farmMemory"]!["lastCompletedRunOrdinal"] = null;
        else
            payload["farmMemory"]!.AsObject().Remove("lastCompletedRunOrdinal");
        AssertRejectedBeforeWrite(healthy, payload, "LastCompletedRunOrdinal");
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void OmittedFarmMemoryStillDefaultsToZero(int schema)
    {
        SaveEnvelope source = Envelope(Profile());
        if (schema == 2)
            source = SaveLineagePipeline.Migrate(source, "c1").Value.Envelope;
        JsonObject payload = JsonNode.Parse(source.Payload)!.AsObject();
        Assert.True(payload.Remove("farmMemory"));
        var result = SaveLineagePipeline.Migrate(source.WithUpdatedState(schema, "c1", payload.ToJsonString()), "c1");
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(0, result.Value.Profile!.FarmMemory.LastCompletedRunOrdinal);
    }

    [Theory]
    [InlineData("runId", "")]
    [InlineData("primaryPigId", "")]
    [InlineData("runId", " ")]
    [InlineData("primaryPigId", " ")]
    public void ActiveRunRequiresStableEventIdsBeforeWrite(string field, string value)
    {
        SaveEnvelope healthy = SaveLineagePipeline.Migrate(Envelope(ValidProfile()), "c1").Value.Envelope;
        JsonNode payload = JsonNode.Parse(healthy.Payload)!;
        payload["activeRun"]![field] = value;
        AssertRejectedBeforeWrite(healthy, payload, "active run");
    }

    [Fact]
    public void ZeroBalanceAndOrdinalSurviveMigrationAndCurrentSchemaRead()
    {
        SaveEnvelope legacy = Envelope(Profile());
        JsonNode payload = JsonNode.Parse(legacy.Payload)!;
        payload["aggregatedScoreBalance"] = 0;
        payload["farmMemory"]!["lastCompletedRunOrdinal"] = 0;
        using var slot = new TemporarySaveSlot();
        var written = SaveLineagePipeline.Write(slot.Path, legacy.WithUpdatedState(1, "c1", payload.ToJsonString()));
        Assert.True(written.IsSuccess, written.ErrorMessage);
        var read = SaveLineagePipeline.Read(slot.Path, "c1");
        Assert.True(read.IsSuccess, read.ErrorMessage);
        var profile = read.Value.Profile!;
        Assert.Equal(0, profile.InitialScoreBalance);
        Assert.Equal(0, profile.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal(OutcomeRetryDecision.Allowed,
            profile.EvaluateOutcome("farm-alpha", "run-001", "pig-001", "escape", 1).Decision);
    }

    private static void AssertRejectedBeforeWrite(SaveEnvelope healthy, JsonNode payload, string reason) =>
        AssertRejectedBeforeWrite(healthy, payload.ToJsonString(), reason);

    private static void AssertRejectedBeforeWrite(SaveEnvelope healthy, string payload, string reason)
    {
        SaveEnvelope broken = healthy.WithUpdatedState(healthy.SchemaVersion, healthy.ContentVersion, payload);
        Assert.True(broken.Validate().IsSuccess);
        var stale = new SaveEnvelope(healthy.Format, healthy.Kind, healthy.SchemaVersion, healthy.ContentVersion,
            healthy.GameVersion, healthy.CreatedUtc, broken.Payload, healthy.Checksum);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, SaveLineagePipeline.Migrate(stale, "c1").ErrorCode);
        AssertRejected(SaveLineagePipeline.Migrate(broken, "c1"));

        using var slot = new TemporarySaveSlot();
        AssertRejected(SaveLineagePipeline.Write(slot.Path, broken));
        Assert.Empty(slot.Directory.GetFileSystemInfos());
        string path = WriteFile(slot, broken);
        byte[] before = File.ReadAllBytes(path);
        AssertRejected(SaveLineagePipeline.Read(path, "c1"));
        Assert.Equal(before, File.ReadAllBytes(path));
        AssertRejected(SaveLineagePipeline.MigrateFile(path, "c1"));
        Assert.Equal(before, File.ReadAllBytes(path));

        WriteFile(slot, healthy);
        byte[] original = File.ReadAllBytes(path);
        AssertRejected(SaveLineagePipeline.Write(path, broken));
        Assert.Equal(original, File.ReadAllBytes(path));
        Assert.Equal(new[] { path }, Directory.GetFileSystemEntries(slot.Directory.FullName));

        void AssertRejected(SaveOperationResult<SaveLineageMigration> result)
        {
            Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
            Assert.Contains(reason, result.ErrorMessage);
        }
    }

    [Fact]
    public void WriteMigratesLegacyEnvelopeToCurrentSchemaAndRunSavePassesThrough()
    {
        using var slot = new TemporarySaveSlot();
        var written = SaveLineagePipeline.Write(slot.Path, Envelope(ValidProfile()));
        Assert.True(written.IsSuccess, written.ErrorMessage);
        Assert.True(written.Value.FileRewritten);
        Assert.Equal(LineageMigrationV2.TargetSchemaVersion, SaveFileStore.Read(slot.Path).Value.SchemaVersion);

        SaveEnvelope run = RunSaveSnapshot.Create(new SimWorldState(tick: 5, rng: new RngStreams(7919)),
            "{\"barn\":1}", "c1", "0.4.0", Created);
        var runRead = SaveLineagePipeline.Migrate(run, "c1");
        Assert.True(runRead.IsSuccess, runRead.ErrorMessage);
        Assert.False(runRead.Value.WasMigrated);
        Assert.Null(runRead.Value.Profile);
        Assert.Null(runRead.Value.LineageHash);
        Assert.Same(run, runRead.Value.Envelope);
    }

    [Fact]
    public void UnsupportedInputsFailWithManagedCodes()
    {
        SaveEnvelope future = new SaveEnvelope(SaveConstants.FormatId, SaveKind.RunSave, 9, "c1", "0.4.0", Created, "{}")
            .WithComputedChecksum();
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, SaveLineagePipeline.Migrate(future, "c1").ErrorCode);

        SaveEnvelope guest = new SaveEnvelope(SaveConstants.FormatId, SaveKind.GuestJournal, 1, "c1", "0.4.0", Created, "{}")
            .WithComputedChecksum();
        Assert.Equal(SaveErrorCode.InvalidFormat, SaveLineagePipeline.Migrate(guest, "c1").ErrorCode);

        SaveEnvelope legacy = Envelope(ValidProfile());
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, SaveLineagePipeline.Migrate(legacy, "c9").ErrorCode);
        var badChecksum = new SaveEnvelope(legacy.Format, legacy.Kind, legacy.SchemaVersion, legacy.ContentVersion,
            legacy.GameVersion, legacy.CreatedUtc, legacy.Payload, "0000000000000000");
        Assert.Equal(SaveErrorCode.ChecksumMismatch, SaveLineagePipeline.Migrate(badChecksum, "c2").ErrorCode);
        Assert.Equal(SaveErrorCode.EmptyOrNullPayload, SaveLineagePipeline.Migrate(null!, "c2").ErrorCode);

        using var slot = new TemporarySaveSlot();
        Assert.Equal(SaveErrorCode.FileNotFound, SaveLineagePipeline.MigrateFile(slot.Path, "c2").ErrorCode);
        Assert.False(File.Exists(slot.Path));
    }

    private static SaveEnvelope RunSaveWithPayload(string payload) =>
        new SaveEnvelope(SaveConstants.FormatId, SaveKind.RunSave, RunSaveSnapshot.SchemaVersion, "c1", "0.4.0", Created, payload)
            .WithComputedChecksum();

    [Fact]
    public void UnloadableRunSaveIsRejectedBeforeWriteAndHealthySlotStaysByteIdentical()
    {
        SaveEnvelope good = RunSaveSnapshot.Create(new SimWorldState(tick: 5, rng: new RngStreams(7919)),
            "{\"barn\":1}", "c1", "0.4.0", Created);
        Assert.True(SaveLineagePipeline.Migrate(good, "c1").IsSuccess);

        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, good);
        byte[] before = File.ReadAllBytes(path);

        foreach (string bad in new[] { "{}", "{\"layoutDescriptor\":\"x\"}", "{\"layoutDescriptor\":\"x\",\"snapshot\":\"!!\"}" })
        {
            var result = SaveLineagePipeline.Write(path, RunSaveWithPayload(bad));
            Assert.False(result.IsSuccess);
            Assert.Equal(before, File.ReadAllBytes(path));
            Assert.Equal(new[] { slot.Path }, Directory.GetFiles(slot.Directory.FullName));
        }

        // Same write path for a world saved without a shared RNG still passes.
        SaveEnvelope noRng = RunSaveSnapshot.Create(new SimWorldState(tick: 3), "{\"barn\":1}", "c1", "0.4.0", Created);
        Assert.True(SaveLineagePipeline.Write(path, noRng).IsSuccess);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void ActiveRunOfAnotherFarmIsRejectedBeforeWriteAndSourceBytesStayUnchanged(int schema)
    {
        LegacyProfileV1 v1 = Profile(Record("h-1", "run-001", "pig-001", "escape", 300));
        LegacyProfileV1 foreign = new(1, "farm-alpha", v1.ActiveRunSlotId, v1.AggregatedScoreBalance, v1.Discoveries,
            v1.History, v1.FarmMemory, new LegacyActiveRunV1("slot-main", "farm-beta", "run-004", 4, 1001UL, "{\"s\":1}",
                new[] { new LegacyActivePigV1("alpha:pig-g2", "hill", generation: 2) }),
            v1.Lineage, v1.BreedUpgrades);

        SaveEnvelope source = Envelope(foreign);
        if (schema == 2)
        {
            // Build a current-schema save carrying the foreign run by editing the farm id of the active run only.
            var ok = SaveLineagePipeline.Migrate(Envelope(v1), "c1");
            Assert.True(ok.IsSuccess, ok.ErrorMessage);
            string payload = ok.Value.Envelope.Payload;
            int at = payload.IndexOf("run-004", StringComparison.Ordinal);
            Assert.True(at > 0);
            int farm = payload.LastIndexOf("farm-alpha", at, StringComparison.Ordinal);
            Assert.True(farm >= 0);
            source = ok.Value.Envelope.WithUpdatedState(2, "c1",
                payload.Remove(farm, "farm-alpha".Length).Insert(farm, "farm-beta"));
        }

        using var slot = new TemporarySaveSlot();
        string path = WriteFile(slot, source);
        byte[] before = File.ReadAllBytes(path);

        foreach (var result in new[]
        {
            SaveLineagePipeline.MigrateFile(path, "c1"),
            SaveLineagePipeline.Read(path, "c1"),
            SaveLineagePipeline.Write(path, source),
        })
        {
            Assert.False(result.IsSuccess);
            Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
            Assert.Contains("active run", result.ErrorMessage);
        }
        Assert.Equal(before, File.ReadAllBytes(path));
        Assert.Equal(new[] { slot.Path }, Directory.GetFiles(slot.Directory.FullName));
    }
}
