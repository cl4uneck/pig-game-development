using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public sealed class LineageMigrationV2Tests
{
    private static LegacyProfileV1 BuildRichLegacyProfile(
        int aggregatedBalance = 1250,
        LegacyFarmMemoryV1? farmMemory = null,
        LegacyActiveRunV1? activeRun = null)
    {
        var discoveries = new[]
        {
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"),
            new DiscoveryKey(DiscoveryKind.Ending, "hill", "ending:barn")
        };

        var history = new[]
        {
            new LegacyHistoryRecordV1(
                recordId: "hist-1",
                farmId: "farm-alpha",
                runId: "run-001",
                pigId: "pig-001",
                outcomeKind: "escape",
                runOrdinal: 1,
                breedId: "hill",
                stage: 2,
                savedScore: 300,
                awardStatus: LegacyAwardStatus.ConfirmedAwarded,
                hasReplayData: false)
        };

        return new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: aggregatedBalance,
            discoveries: discoveries,
            history: history,
            farmMemory: farmMemory,
            activeRun: activeRun,
            lineage: new LineageGraph(
                new[]
                {
                    new LineageNode("alpha:boar-g1", 1, "hill", null, null, new PigStats(10, 12, 8)),
                    new LineageNode("alpha:sow-g1", 1, "hill", null, null, new PigStats(11, 10, 9))
                },
                Array.Empty<LineageEdge>()),
            breedUpgrades: new Dictionary<string, int>(StringComparer.Ordinal) { ["hill"] = 2 });
    }

    [Fact]
    public void CommittedLegacy_PreservesHistoryAndBalance_WithoutReawardingOrSyntheticEvents()
    {
        var v1 = BuildRichLegacyProfile(aggregatedBalance: 1250);

        var result = LineageMigrationV2.Migrate(v1);
        Assert.True(result.IsSuccess, result.ErrorMessage);

        MigratedProfileV2 v2 = result.Value;
        Assert.Equal(2, v2.SchemaVersion);
        Assert.Equal("farm-alpha", v2.FarmId);
        Assert.Equal(1250, v2.InitialScoreBalance);
        Assert.Equal(0, v2.MigrationScoreDelta);
        Assert.Equal(0, v2.MigrationXpDelta);
        Assert.Equal(0, v2.SyntheticEventsGenerated);
        Assert.Equal(2, v2.Lineage.NodeCount);
        Assert.Equal(2, v2.BreedUpgrades["hill"]);

        Assert.Single(v2.History);
        MigratedHistoryEntryV2 entry = v2.History[0];
        Assert.Equal(MigrationRecordStatus.CommittedLegacy, entry.Status);
        Assert.Equal("committed-legacy", entry.StatusToken);
        Assert.True(entry.IsCommitted);
        Assert.True(entry.IsLegacy);
        Assert.True(entry.EventKey.HasValue);
        Assert.Equal(new MigrationEventKey(1, "farm-alpha", "run-001", "pig-001", "escape"), entry.EventKey!.Value);
        Assert.False(string.IsNullOrEmpty(entry.DeterministicEventId));

        // Legacy tag preserves saved score and reports replay error instead of fabricating §13.6 fields.
        Assert.Equal(300, entry.ScoreTag.SavedScore);
        Assert.True(entry.ScoreTag.IsLegacy);
        Assert.Equal(LegacyTagReplayStatus.MissingReplayData, entry.ScoreTag.ReplayStatus);
        Assert.False(string.IsNullOrEmpty(entry.ScoreTag.ReplayError));
        Assert.Null(entry.ScoreTag.FormulaVersion);
        Assert.Null(entry.ScoreTag.CatalogVersion);

        // Replaying the committed event returns the saved entry with 0 delta; another outcome for the same pig conflicts.
        OutcomeRetryEvaluation replay = v2.EvaluateOutcome("farm-alpha", "run-001", "pig-001", "escape");
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted, replay.Decision);
        Assert.False(replay.IsAllowed);
        Assert.Equal(0, replay.ScoreDelta);
        Assert.Equal(0, replay.XpDelta);
        Assert.Same(entry, replay.MatchedEntry);

        OutcomeRetryEvaluation conflict = v2.EvaluateOutcome("farm-alpha", "run-001", "pig-001", "death");
        Assert.Equal(OutcomeRetryDecision.ConflictingOutcome, conflict.Decision);
        Assert.False(conflict.IsAllowed);
        Assert.Equal(0, conflict.ScoreDelta);
    }

    [Fact]
    public void LegacyUnresolved_MarksAmbiguousOrUnprovenRecords_AndBlocksPotentiallyMatchingAutoRetry()
    {
        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 600,
            discoveries: new[] { new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent") },
            history: new[]
            {
                // Missing pigId -> cannot construct unambiguous eventId.
                new LegacyHistoryRecordV1(
                    recordId: "hist-missing-pig",
                    farmId: "farm-alpha",
                    runId: "run-002",
                    pigId: null,
                    outcomeKind: "escape",
                    runOrdinal: 2,
                    breedId: "hill",
                    stage: 1,
                    savedScore: 210,
                    awardStatus: LegacyAwardStatus.ConfirmedAwarded,
                    hasReplayData: false),
                // All IDs present, but award status cannot be proven.
                new LegacyHistoryRecordV1(
                    recordId: "hist-unproven-award",
                    farmId: "farm-alpha",
                    runId: "run-003",
                    pigId: "pig-009",
                    outcomeKind: "death",
                    runOrdinal: 3,
                    breedId: "hill",
                    stage: 3,
                    savedScore: 140,
                    awardStatus: LegacyAwardStatus.Unknown,
                    hasReplayData: false)
            });

        var result = LineageMigrationV2.Migrate(v1);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        MigratedProfileV2 v2 = result.Value;

        Assert.Equal(600, v2.InitialScoreBalance);
        Assert.Equal(0, v2.MigrationXpDelta);
        Assert.Equal(2, v2.History.Count);
        Assert.All(v2.History, h =>
        {
            Assert.Equal(MigrationRecordStatus.LegacyUnresolved, h.Status);
            Assert.Equal("legacy-unresolved", h.StatusToken);
            Assert.False(h.IsCommitted);
            Assert.Null(h.EventKey);
            Assert.Null(h.DeterministicEventId);
            Assert.False(string.IsNullOrEmpty(h.UnresolvedReason));
        });
        Assert.Equal(2, v2.UnresolvedBlockers.Count);

        // Potentially matching outcomes are blocked without guessing IDs or re-awarding.
        var blockedMissingPig = v2.EvaluateOutcome("farm-alpha", "run-002", "pig-guessed", "escape");
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved, blockedMissingPig.Decision);
        Assert.False(blockedMissingPig.IsAllowed);
        Assert.Equal(0, blockedMissingPig.ScoreDelta);
        Assert.Equal(0, blockedMissingPig.XpDelta);
        Assert.NotNull(blockedMissingPig.BlockingEntry);

        var blockedUnproven = v2.EvaluateOutcome("farm-alpha", "run-003", "pig-009", "death");
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved, blockedUnproven.Decision);
        Assert.False(blockedUnproven.IsAllowed);

        // Unrelated run is allowed.
        var unrelated = v2.EvaluateOutcome("farm-alpha", "run-099", "pig-099", "escape");
        Assert.Equal(OutcomeRetryDecision.Allowed, unrelated.Decision);
        Assert.True(unrelated.IsAllowed);

        // Existing discovery remains in the set and grants 0 XP.
        Assert.Equal(0, v2.EvaluateNewDiscoveriesXpDelta(new[]
        {
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent")
        }));

        // Explicit resolution removes the blocker cleanly.
        Assert.True(v2.TryResolveUnresolvedEntry("hist-missing-pig", "farm-alpha", "run-002", "pig-resolved", "escape", out MigratedProfileV2 resolved));
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted, resolved.EvaluateOutcome("farm-alpha", "run-002", "pig-resolved", "escape").Decision);
        Assert.Equal(OutcomeRetryDecision.Allowed, resolved.EvaluateOutcome("farm-alpha", "run-002", "pig-other", "escape").Decision);
    }

    [Fact]
    public void ConflictingLegacyRecordsInSamePig_BecomeLegacyUnresolved_InsteadOfDoubleAwarding()
    {
        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 500,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: new[]
            {
                new LegacyHistoryRecordV1("h1", "farm-alpha", "run-1", "pig-1", "escape", 1, "hill", 1, 140, LegacyAwardStatus.ConfirmedAwarded, false),
                new LegacyHistoryRecordV1("h2", "farm-alpha", "run-1", "pig-1", "death", 1, "hill", 1, 63, LegacyAwardStatus.ConfirmedAwarded, false)
            });

        var res = LineageMigrationV2.Migrate(v1);
        Assert.True(res.IsSuccess, res.ErrorMessage);
        Assert.All(res.Value.History, h => Assert.Equal(MigrationRecordStatus.LegacyUnresolved, h.Status));
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved,
            res.Value.EvaluateOutcome("farm-alpha", "run-1", "pig-1", "escape").Decision);
    }

    [Fact]
    public void DiscoveriesAndFarmMemory_ApplyAliasesAndLogs_WithoutDuplicateXpOrChangingOrdinal()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "hill", "route:vent", "route:ditch", "route:gate", "ending:barn", "tag.vent", "cm:extra_gate" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "route:old_ditch", "route:ditch"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "tag.old_vent", "tag.vent"));

        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 900,
            discoveries: new[]
            {
                new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"),
                new DiscoveryKey(DiscoveryKind.Route, "hill", "route:old_ditch"),
                new DiscoveryKey(DiscoveryKind.Route, "hill", "route:removed_legacy"),
                new DiscoveryKey(DiscoveryKind.Ending, "hill", "ending:barn")
            },
            history: Array.Empty<LegacyHistoryRecordV1>(),
            farmMemory: new LegacyFarmMemoryV1(
                lastCompletedRunOrdinal: 4,
                observations: new[]
                {
                    new EscapeObservation("tag.old_vent", 4),
                    new EscapeObservation("tag.unknown", 4)
                },
                countermeasures: new[]
                {
                    new CountermeasureWindow("cm:extra_gate", 5, 6),
                    new CountermeasureWindow("cm:removed", 5, 6)
                },
                lastApplied: new[]
                {
                    new AppliedCountermeasure("cm:extra_gate", 4),
                    new AppliedCountermeasure("cm:removed", 3)
                }));

        var res = LineageMigrationV2.Migrate(v1, catalog, "c1", "c2");
        Assert.True(res.IsSuccess, res.ErrorMessage);
        MigratedProfileV2 v2 = res.Value;

        Assert.Equal(0, v2.MigrationXpDelta);
        Assert.Equal(3, v2.Discoveries.Count);
        Assert.Contains(new DiscoveryKey(DiscoveryKind.Route, "hill", "route:ditch"), v2.Discoveries);
        Assert.DoesNotContain(new DiscoveryKey(DiscoveryKind.Route, "hill", "route:removed_legacy"), v2.Discoveries);

        // Existing discoveries yield 0 XP; only a brand new discovery yields +1 XP.
        Assert.Equal(0, v2.EvaluateNewDiscoveriesXpDelta(new[]
        {
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"),
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:ditch")
        }));
        Assert.Equal(1, v2.EvaluateNewDiscoveriesXpDelta(new[]
        {
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:ditch"),
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:gate"),
            new DiscoveryKey(DiscoveryKind.Route, "hill", "route:gate")
        }));

        // FarmMemory preserves LastCompletedRunOrdinal and logs dropped unknown IDs.
        Assert.Equal(4, v2.FarmMemory.LastCompletedRunOrdinal);
        Assert.Single(v2.FarmMemory.Observations);
        Assert.Equal("tag.vent", v2.FarmMemory.Observations[0].EscapeTag);
        Assert.Single(v2.FarmMemory.Countermeasures);
        Assert.Equal("cm:extra_gate", v2.FarmMemory.Countermeasures[0].Id);
        Assert.Single(v2.FarmMemory.LastApplied);
        Assert.Contains(res.Logs, l => l.Outcome == IdResolutionOutcome.Aliased && l.ResolvedId == "route:ditch");
        Assert.Contains(res.Logs, l => l.Outcome == IdResolutionOutcome.DroppedUnknown && l.OriginalId == "route:removed_legacy");
        Assert.Contains(res.Logs, l => l.Outcome == IdResolutionOutcome.DroppedUnknown && l.OriginalId == "tag.unknown");
    }

    [Fact]
    public void ResumableOldRun_MissingFarmMemoryAndIds_AssignsOrdinal1AndStableIds_Idempotently()
    {
        var activeRun = new LegacyActiveRunV1(
            slotId: "slot-1",
            farmId: null,
            runId: null,
            runOrdinal: null,
            runSeed: 77123UL,
            layoutDescriptor: "{\"stage\":1}",
            pigs: new[]
            {
                new LegacyActivePigV1(pigId: null, breedId: "hill", generation: 1, siblingIndex: 0),
                new LegacyActivePigV1(pigId: "pig-existing-2", breedId: "hill", generation: 1, siblingIndex: 1)
            });

        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: null,
            activeRunSlotId: "slot-1",
            aggregatedScoreBalance: 420,
            discoveries: new[] { new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent") },
            history: Array.Empty<LegacyHistoryRecordV1>(),
            farmMemory: null,
            activeRun: activeRun);

        var firstRun = LineageMigrationV2.Migrate(v1);
        var repeatedFromV1 = LineageMigrationV2.Migrate(v1);

        Assert.True(firstRun.IsSuccess, firstRun.ErrorMessage);
        Assert.True(repeatedFromV1.IsSuccess, repeatedFromV1.ErrorMessage);

        MigratedProfileV2 v2 = firstRun.Value;
        Assert.False(string.IsNullOrWhiteSpace(v2.FarmId));
        Assert.Equal(420, v2.InitialScoreBalance);
        Assert.Equal(0, v2.FarmMemory.LastCompletedRunOrdinal);
        Assert.Empty(v2.FarmMemory.Observations);
        Assert.Empty(v2.FarmMemory.Countermeasures);
        Assert.Empty(v2.FarmMemory.LastApplied);

        Assert.NotNull(v2.ActiveRun);
        Assert.Equal(1, v2.ActiveRun!.RunOrdinal);
        Assert.Equal(v2.FarmId, v2.ActiveRun.FarmId);
        Assert.False(string.IsNullOrWhiteSpace(v2.ActiveRun.RunId));
        Assert.False(string.IsNullOrWhiteSpace(v2.ActiveRun.PrimaryPigId));
        Assert.Equal(2, v2.ActiveRun.Pigs.Count);
        Assert.False(string.IsNullOrWhiteSpace(v2.ActiveRun.Pigs[0].PigId));
        Assert.Equal("pig-existing-2", v2.ActiveRun.Pigs[1].PigId);
        Assert.Empty(v2.ActiveRun.CurrentRunObservations);
        Assert.Empty(v2.ActiveRun.ActiveCountermeasuresSnapshot);

        // Deterministic across identical inputs.
        Assert.Equal(v2.FarmId, repeatedFromV1.Value.FarmId);
        Assert.Equal(v2.ActiveRun.RunId, repeatedFromV1.Value.ActiveRun!.RunId);
        Assert.Equal(v2.ActiveRun.PrimaryPigId, repeatedFromV1.Value.ActiveRun.PrimaryPigId);

        // Re-running migration on the already migrated v2 profile keeps exact IDs, ordinal, and balance.
        var secondPass = LineageMigrationV2.Migrate(v2);
        Assert.True(secondPass.IsSuccess, secondPass.ErrorMessage);
        Assert.Equal(v2.FarmId, secondPass.Value.FarmId);
        Assert.Equal(v2.InitialScoreBalance, secondPass.Value.InitialScoreBalance);
        Assert.Equal(v2.FarmMemory.LastCompletedRunOrdinal, secondPass.Value.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal(v2.ActiveRun.RunOrdinal, secondPass.Value.ActiveRun!.RunOrdinal);
        Assert.Equal(v2.ActiveRun.RunId, secondPass.Value.ActiveRun.RunId);
        Assert.Equal(v2.ActiveRun.PrimaryPigId, secondPass.Value.ActiveRun.PrimaryPigId);
        Assert.Equal(v2.ActiveRun.Pigs[0].PigId, secondPass.Value.ActiveRun.Pigs[0].PigId);
        Assert.Equal(v2.ActiveRun.Pigs[1].PigId, secondPass.Value.ActiveRun.Pigs[1].PigId);
    }

    [Fact]
    public void ResumableOldRun_MissingLastCompletedOrdinalInsideFarmMemory_BecomesZeroAndAssignsOrdinal1()
    {
        var v1 = BuildRichLegacyProfile(
            aggregatedBalance: 100,
            farmMemory: new LegacyFarmMemoryV1(lastCompletedRunOrdinal: null),
            activeRun: new LegacyActiveRunV1("slot-main", "farm-alpha", runId: null, runOrdinal: null, runSeed: 99UL));

        var res = LineageMigrationV2.Migrate(v1);
        Assert.True(res.IsSuccess, res.ErrorMessage);
        Assert.Equal(0, res.Value.FarmMemory.LastCompletedRunOrdinal);
        Assert.NotNull(res.Value.ActiveRun);
        Assert.Equal(1, res.Value.ActiveRun!.RunOrdinal);
        Assert.False(string.IsNullOrWhiteSpace(res.Value.ActiveRun.RunId));
        Assert.False(string.IsNullOrWhiteSpace(res.Value.ActiveRun.PrimaryPigId));
    }

    [Fact]
    public void ResumableOldRun_UnreconciledHistory_BlocksAmbiguousRetry()
    {
        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-1",
            aggregatedScoreBalance: 500,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>(),
            farmMemory: null,
            activeRun: new LegacyActiveRunV1(
                slotId: "slot-1",
                farmId: "farm-alpha",
                runId: null,
                runOrdinal: null,
                runSeed: 555UL,
                layoutDescriptor: "{}",
                pigs: new[] { new LegacyActivePigV1(null, "hill", 1, 0) },
                hasUnreconciledHistory: true));

        var res = LineageMigrationV2.Migrate(v1);
        Assert.True(res.IsSuccess, res.ErrorMessage);
        MigratedProfileV2 v2 = res.Value;

        Assert.NotNull(v2.ActiveRun);
        Assert.True(v2.ActiveRun!.BlocksAmbiguousRetry);
        var eval = v2.EvaluateOutcome(v2.ActiveRun.FarmId, v2.ActiveRun.RunId, v2.ActiveRun.PrimaryPigId, "escape", v2.ActiveRun.RunOrdinal);
        Assert.Equal(OutcomeRetryDecision.BlockedByLegacyUnresolved, eval.Decision);
        Assert.False(eval.IsAllowed);
    }

    [Fact]
    public void MigrationEventKey_LengthPrefixedEncoding_PreventsBoundaryCollisions()
    {
        var a = new MigrationEventKey(1, "f1:r1", "p1", "o1", "escape");
        var b = new MigrationEventKey(1, "f1", "r1:p1", "o1", "escape");

        Assert.NotEqual(a, b);
        Assert.NotEqual(a.ToCanonicalBytes(), b.ToCanonicalBytes());
        Assert.NotEqual(a.ToCanonicalId(), b.ToCanonicalId());
        Assert.False(MigrationEventKey.TryCreate(1, "f1", "", "p1", "escape", out _));
        Assert.False(MigrationEventKey.TryCreate(1, "f1", "r1", " ", "escape", out _));
    }

    [Fact]
    public void SaveMigrationPipeline_And_SaveFileStore_V1ToV2RoundtripIsIdempotent()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "hill", "route:vent", "route:ditch", "ending:barn" });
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
            history: new[]
            {
                new LegacyHistoryRecordV1("h-1", "farm-alpha", "run-1", "pig-1", "escape", 1, "hill", 1, 140, LegacyAwardStatus.ConfirmedAwarded, false),
                new LegacyHistoryRecordV1("h-2", "farm-alpha", "run-2", null, "death", 2, "hill", 2, 79, LegacyAwardStatus.ConfirmedAwarded, false)
            },
            farmMemory: null,
            activeRun: new LegacyActiveRunV1("slot-main", "farm-alpha", null, null, 1001UL, "{\"s\":1}"));

        string v1Json = LineageMigrationV2.SerializeV1(v1);
        SaveEnvelope v1Envelope = new SaveEnvelope(
            SaveConstants.FormatId,
            SaveKind.HostMetaSave,
            schemaVersion: 1,
            contentVersion: "c1",
            gameVersion: "0.4.0",
            createdUtc: "2026-12-15T12:00:00Z",
            payload: v1Json).WithComputedChecksum();

        using var dir = new TemporarySaveSlot();
        string metaPath = Path.Combine(dir.Directory.FullName, "host-meta.json");
        Assert.True(SaveFileStore.Write(metaPath, v1Envelope).IsSuccess);

        var loadedV1 = SaveFileStore.Read(metaPath);
        Assert.True(loadedV1.IsSuccess);

        SaveMigrationPipeline pipeline = LineageMigrationV2.CreatePipeline("c2");
        var migrated = pipeline.Migrate(loadedV1.Value, catalog);
        Assert.True(migrated.IsSuccess, migrated.ErrorMessage);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal("c2", migrated.Value.ContentVersion);
        Assert.True(migrated.Value.Validate().IsSuccess);

        Assert.True(SaveFileStore.Write(metaPath, migrated.Value).IsSuccess);
        var loadedV2 = SaveFileStore.Read(metaPath);
        Assert.True(loadedV2.IsSuccess);

        var deserializedV2 = LineageMigrationV2.DeserializeV2(loadedV2.Value.Payload);
        Assert.True(deserializedV2.IsSuccess, deserializedV2.ErrorMessage);
        Assert.Equal(880, deserializedV2.Value.InitialScoreBalance);
        Assert.Equal(0, deserializedV2.Value.FarmMemory.LastCompletedRunOrdinal);
        Assert.Equal(1, deserializedV2.Value.ActiveRun!.RunOrdinal);
        Assert.Equal(MigrationRecordStatus.CommittedLegacy, deserializedV2.Value.History[0].Status);
        Assert.Equal(MigrationRecordStatus.LegacyUnresolved, deserializedV2.Value.History[1].Status);
        Assert.Contains(new DiscoveryKey(DiscoveryKind.Route, "hill", "route:vent"), deserializedV2.Value.Discoveries);

        // Idempotent re-run on already-migrated v2 envelope.
        var rerun = pipeline.Migrate(loadedV2.Value, catalog);
        Assert.True(rerun.IsSuccess);
        Assert.Equal(loadedV2.Value.Checksum, rerun.Value.Checksum);
        Assert.Equal(loadedV2.Value.Payload, rerun.Value.Payload);
        Assert.Empty(rerun.Logs);
    }

    [Fact]
    public void InvalidInputs_ReturnManagedFailures_WithoutThrowing()
    {
        var negativeBalance = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-1",
            aggregatedScoreBalance: -1,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>());
        Assert.Equal(SaveErrorCode.InvariantViolation, LineageMigrationV2.Migrate(negativeBalance).ErrorCode);

        var negativeOrdinal = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-1",
            aggregatedScoreBalance: 0,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>(),
            farmMemory: new LegacyFarmMemoryV1(lastCompletedRunOrdinal: -3));
        Assert.Equal(SaveErrorCode.InvariantViolation, LineageMigrationV2.Migrate(negativeOrdinal).ErrorCode);

        var pipeline = LineageMigrationV2.CreatePipeline("c2");
        var futureEnv = new SaveEnvelope(
            SaveConstants.FormatId,
            SaveKind.HostMetaSave,
            schemaVersion: 99,
            contentVersion: "c2",
            gameVersion: "0.4.0",
            createdUtc: "2026-12-15T12:00:00Z",
            payload: "{}").WithComputedChecksum();
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, pipeline.Migrate(futureEnv).ErrorCode);

        var badJson = LineageMigrationV2.DeserializeV1("{not valid json");
        Assert.False(badJson.IsSuccess);
        Assert.Equal(SaveErrorCode.InvalidFormat, badJson.ErrorCode);

        var orphanLineage = new LineageGraph(
            new[] { new LineageNode("child-1", 2, "hill", "missing-a", "missing-b") },
            Array.Empty<LineageEdge>());
        var badLineageProfile = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-1",
            aggregatedScoreBalance: 0,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>(),
            lineage: orphanLineage);
        Assert.Equal(SaveErrorCode.InvariantViolation, LineageMigrationV2.Migrate(badLineageProfile).ErrorCode);
    }

    [Fact]
    public void ReplayableLegacyTag_PreservesSavedScoreFormulaAndCatalog_WithoutRecalculation()
    {
        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 125,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: new[]
            {
                new LegacyHistoryRecordV1(
                    recordId: "hist-replayable",
                    farmId: "farm-alpha",
                    runId: "run-7",
                    pigId: "pig-7",
                    outcomeKind: "death",
                    runOrdinal: 7,
                    breedId: "mangalica",
                    stage: 3,
                    savedScore: 125,
                    awardStatus: LegacyAwardStatus.ConfirmedAwarded,
                    hasReplayData: true,
                    formulaVersion: 1,
                    catalogVersion: "cat-v1")
            });

        var res = LineageMigrationV2.Migrate(v1);
        Assert.True(res.IsSuccess, res.ErrorMessage);
        LegacyScoreTag tag = res.Value.History[0].ScoreTag;
        Assert.Equal(125, tag.SavedScore);
        Assert.True(tag.HasCompleteReplayFields);
        Assert.Equal(LegacyTagReplayStatus.Replayable, tag.ReplayStatus);
        Assert.Null(tag.ReplayError);
        Assert.Equal(1, tag.FormulaVersion);
        Assert.Equal("cat-v1", tag.CatalogVersion);
    }

    [Fact]
    public void StaleRunOrdinalAtOrBelowLastCompleted_PreventsDuplicateFinalization_AndReturnsSavedTag()
    {
        var v1 = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 450,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: new[]
            {
                new LegacyHistoryRecordV1("h3", "farm-alpha", "run-3", "pig-3", "escape", 3, "hill", 2, 206, LegacyAwardStatus.ConfirmedAwarded, false)
            },
            farmMemory: new LegacyFarmMemoryV1(lastCompletedRunOrdinal: 3));

        var res = LineageMigrationV2.Migrate(v1);
        Assert.True(res.IsSuccess, res.ErrorMessage);
        MigratedProfileV2 v2 = res.Value;

        // Same committed event returns AlreadyCommitted with saved score tag.
        var committed = v2.EvaluateOutcome("farm-alpha", "run-3", "pig-3", "escape", runOrdinal: 3);
        Assert.Equal(OutcomeRetryDecision.AlreadyCommitted, committed.Decision);
        Assert.NotNull(committed.MatchedEntry);
        Assert.Equal(206, committed.MatchedEntry!.ScoreTag.SavedScore);

        // New pig on stale ordinal <= 3 is blocked by LastCompletedRunOrdinal.
        var stale = v2.EvaluateOutcome("farm-alpha", "run-3", "pig-new", "escape", runOrdinal: 3);
        Assert.Equal(OutcomeRetryDecision.AlreadyFinalizedOrdinal, stale.Decision);
        Assert.False(stale.IsAllowed);

        // Next run ordinal 4 is allowed.
        var nextRun = v2.EvaluateOutcome("farm-alpha", "run-4", "pig-4", "escape", runOrdinal: 4);
        Assert.Equal(OutcomeRetryDecision.Allowed, nextRun.Decision);
        Assert.True(nextRun.IsAllowed);
    }

    [Fact]
    public void MigrateBreedUpgrades_DifferentInsertionOrders_ProduceIdenticalOrdinalSortedLogs()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "breed:alpha", "breed:zeta" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "Zebra_old", "breed:zeta"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "alpha_old", "breed:alpha"));
        catalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c1", "c2", "alpha_legacy", "breed:alpha"));

        var forwardUpgrades = new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["alpha_old"] = 2,
            ["mid_unknown"] = 1,
            ["alpha_legacy"] = 4,
            ["Zebra_old"] = 3
        };
        var reverseUpgrades = new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["Zebra_old"] = 3,
            ["alpha_legacy"] = 4,
            ["mid_unknown"] = 1,
            ["alpha_old"] = 2
        };

        var profileA = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 0,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>(),
            breedUpgrades: forwardUpgrades);
        var profileB = new LegacyProfileV1(
            schemaVersion: 1,
            farmId: "farm-alpha",
            activeRunSlotId: "slot-main",
            aggregatedScoreBalance: 0,
            discoveries: Array.Empty<DiscoveryKey>(),
            history: Array.Empty<LegacyHistoryRecordV1>(),
            breedUpgrades: reverseUpgrades);

        var resA = LineageMigrationV2.Migrate(profileA, catalog, "c1", "c2");
        var resB = LineageMigrationV2.Migrate(profileB, catalog, "c1", "c2");

        Assert.True(resA.IsSuccess, resA.ErrorMessage);
        Assert.True(resB.IsSuccess, resB.ErrorMessage);

        string[] expectedOrder = { "Zebra_old", "alpha_legacy", "alpha_old", "mid_unknown" };
        Assert.Equal(expectedOrder, resA.Logs.Select(l => l.OriginalId).ToArray());
        Assert.Equal(expectedOrder, resB.Logs.Select(l => l.OriginalId).ToArray());
        Assert.Equal(
            resA.Logs.Select(l => (l.Field, l.OriginalId, l.ResolvedId, l.Outcome)).ToArray(),
            resB.Logs.Select(l => (l.Field, l.OriginalId, l.ResolvedId, l.Outcome)).ToArray());

        Assert.Equal(4, resA.Value.BreedUpgrades["breed:alpha"]);
        Assert.Equal(3, resA.Value.BreedUpgrades["breed:zeta"]);
        Assert.Equal(resA.Value.BreedUpgrades["breed:alpha"], resB.Value.BreedUpgrades["breed:alpha"]);
        Assert.Equal(resA.Value.BreedUpgrades["breed:zeta"], resB.Value.BreedUpgrades["breed:zeta"]);
        Assert.False(resA.Value.BreedUpgrades.ContainsKey("mid_unknown"));

        // Re-migration of v2 profiles also keeps deterministic order.
        var rerunCatalog = new ContentAliasCatalog();
        rerunCatalog.AddTargetIds(new[] { "breed:alpha" });
        rerunCatalog.AddAlias(new ContentAliasRule(SaveKind.HostMetaSave, "c2", "c3", "breed:zeta", "breed:zeta_v3"));
        rerunCatalog.AddTargetIds(new[] { "breed:zeta_v3" });
        var rerunA = LineageMigrationV2.Migrate(resA.Value, rerunCatalog, "c2", "c3");
        var rerunB = LineageMigrationV2.Migrate(resB.Value, rerunCatalog, "c2", "c3");
        Assert.True(rerunA.IsSuccess, rerunA.ErrorMessage);
        Assert.True(rerunB.IsSuccess, rerunB.ErrorMessage);
        Assert.Equal(
            rerunA.Logs.Select(l => (l.Field, l.OriginalId, l.ResolvedId, l.Outcome)).ToArray(),
            rerunB.Logs.Select(l => (l.Field, l.OriginalId, l.ResolvedId, l.Outcome)).ToArray());
    }
}
