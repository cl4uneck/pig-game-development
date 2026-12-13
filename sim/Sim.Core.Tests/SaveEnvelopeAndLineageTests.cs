using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class SaveEnvelopeAndLineageTests
{
    private static SaveEnvelope MakeEnvelope(
        SaveKind kind = SaveKind.HostMetaSave,
        int schemaVersion = 1,
        string contentVersion = "c1",
        string gameVersion = "0.4.0",
        string createdUtc = "2026-12-13T12:00:00Z",
        string payload = "{\"farmId\":\"alpha\"}")
    {
        return new SaveEnvelope(
            SaveConstants.FormatId,
            kind,
            schemaVersion,
            contentVersion,
            gameVersion,
            createdUtc,
            payload).WithComputedChecksum();
    }

    [Theory]
    [InlineData(SaveKind.HostMetaSave)]
    [InlineData(SaveKind.RunSave)]
    [InlineData(SaveKind.GuestJournal)]
    public void Envelope_ValidatesAllThreeAdr006Kinds_Deterministically(SaveKind kind)
    {
        var env = MakeEnvelope(kind: kind);
        var result = env.Validate();

        Assert.True(result.IsSuccess);
        Assert.Equal(SaveErrorCode.None, result.ErrorCode);
        Assert.Equal(16, env.Checksum.Length);
        Assert.Equal(env.Checksum, env.ComputeChecksum());
    }

    [Fact]
    public void Envelope_ManagedFailure_OnCorruptedChecksumOrTamperedPayload()
    {
        var valid = MakeEnvelope();
        var corruptedChecksum = new SaveEnvelope(
            valid.Format,
            valid.Kind,
            valid.SchemaVersion,
            valid.ContentVersion,
            valid.GameVersion,
            valid.CreatedUtc,
            valid.Payload,
            "0000000000000000");

        var res1 = corruptedChecksum.Validate();
        Assert.False(res1.IsSuccess);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, res1.ErrorCode);

        var tamperedPayload = new SaveEnvelope(
            valid.Format,
            valid.Kind,
            valid.SchemaVersion,
            valid.ContentVersion,
            valid.GameVersion,
            valid.CreatedUtc,
            "{\"farmId\":\"tampered\"}",
            valid.Checksum);

        var res2 = tamperedPayload.Validate();
        Assert.False(res2.IsSuccess);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, res2.ErrorCode);
    }

    [Fact]
    public void Envelope_ManagedFailure_OnInvalidFormatVersionOrEmptyPayload()
    {
        var badFormat = new SaveEnvelope("wrong-format", SaveKind.RunSave, 1, "c1", "0.4.0", "2026-12-13T12:00:00Z", "{}").WithComputedChecksum();
        Assert.Equal(SaveErrorCode.InvalidFormat, badFormat.Validate().ErrorCode);

        var negativeVersion = new SaveEnvelope(SaveConstants.FormatId, SaveKind.RunSave, -1, "c1", "0.4.0", "2026-12-13T12:00:00Z", "{}").WithComputedChecksum();
        Assert.Equal(SaveErrorCode.InvalidVersion, negativeVersion.Validate().ErrorCode);

        var emptyPayload = new SaveEnvelope(SaveConstants.FormatId, SaveKind.GuestJournal, 1, "c1", "0.4.0", "2026-12-13T12:00:00Z", "").WithComputedChecksum();
        Assert.Equal(SaveErrorCode.EmptyOrNullPayload, emptyPayload.Validate().ErrorCode);
    }

    [Fact]
    public void MigrationPipeline_ManagedFailure_OnFutureSchemaVersionAndMissingStep()
    {
        var pipeline = new SaveMigrationPipeline("c2");
        pipeline.SetTargetSchemaVersion(SaveKind.HostMetaSave, 2);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.HostMetaSave,
            0,
            (p, cat, fromC, toC, logs) => SaveOperationResult<string>.Success(p + "|v1")));
        // Intentionally omit v1 -> v2 step.

        var futureEnv = MakeEnvelope(schemaVersion: 99, contentVersion: "c2");
        var futureRes = pipeline.Migrate(futureEnv);
        Assert.False(futureRes.IsSuccess);
        Assert.Equal(SaveErrorCode.UnsupportedFutureSchemaVersion, futureRes.ErrorCode);

        var v0Env = MakeEnvelope(schemaVersion: 0, contentVersion: "c2");
        var missingStepRes = pipeline.Migrate(v0Env);
        Assert.False(missingStepRes.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingMigrationStep, missingStepRes.ErrorCode);
        // Source envelope must remain untouched.
        Assert.Equal(0, v0Env.SchemaVersion);
    }

    [Theory]
    [InlineData(2, false)]
    [InlineData(2, true)]
    [InlineData(1, false)]
    public void MigrationPipeline_RejectsContentChangeWithoutCatalogOrTransform(int schema, bool withCatalog)
    {
        var pipeline = new SaveMigrationPipeline("c2");
        pipeline.SetTargetSchemaVersion(SaveKind.GuestJournal, 2);
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "route:vent" });
        catalog.AddAlias(new ContentAliasRule(SaveKind.GuestJournal, "c1", "c2", "route:old_vent", "route:vent"));
        Assert.True(catalog.IsCompatible(SaveKind.GuestJournal, "c1", "c2"));
        var source = MakeEnvelope(kind: SaveKind.GuestJournal, schemaVersion: schema,
            contentVersion: "c1", payload: "route:old_vent");

        var result = pipeline.Migrate(source, withCatalog ? catalog : null);

        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, result.ErrorCode);
        Assert.Equal("c1", source.ContentVersion);
        Assert.Equal("route:old_vent", source.Payload);
        Assert.True(source.Validate().IsSuccess);
    }

    [Fact]
    public void MigrationPipeline_ContinuousChainV0ToV1ToV2_WithAliasTableAndIdempotence()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetIds(new[] { "route:vent", "route:ditch", "ability:narrow_gap" });
        catalog.AddAlias(new ContentAliasRule(
            SaveKind.GuestJournal,
            "c1",
            "c2",
            "route:old_vent",
            "route:vent"));

        var pipeline = new SaveMigrationPipeline("c2");
        pipeline.SetTargetSchemaVersion(SaveKind.GuestJournal, 2);

        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.GuestJournal,
            0,
            (payload, cat, fromC, toC, logs) =>
                SaveOperationResult<string>.Success("v1:" + payload)));

        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.GuestJournal,
            1,
            (payload, cat, fromC, toC, logs) =>
            {
                // Format: "v1:id1,id2,id3"
                string rawIds = payload.Substring("v1:".Length);
                var kept = new List<string>();
                foreach (string id in rawIds.Split(','))
                {
                    if (cat!.TryResolveId(SaveKind.GuestJournal, "knowledge", fromC, toC, id, logs, out string resolved))
                    {
                        kept.Add(resolved);
                    }
                }
                return SaveOperationResult<string>.Success("v2:" + string.Join(",", kept));
            }));

        var v0 = MakeEnvelope(
            kind: SaveKind.GuestJournal,
            schemaVersion: 0,
            contentVersion: "c1",
            payload: "route:old_vent,route:removed_legacy,ability:narrow_gap");

        var migrated = pipeline.Migrate(v0, catalog);
        Assert.True(migrated.IsSuccess);
        Assert.Equal(2, migrated.Value.SchemaVersion);
        Assert.Equal("c2", migrated.Value.ContentVersion);
        Assert.Equal("v2:route:vent,ability:narrow_gap", migrated.Value.Payload);
        Assert.True(migrated.Value.Validate().IsSuccess);

        Assert.Equal(3, migrated.Logs.Count);
        Assert.Equal(IdResolutionOutcome.Aliased, migrated.Logs[0].Outcome);
        Assert.Equal("route:vent", migrated.Logs[0].ResolvedId);
        Assert.Equal(IdResolutionOutcome.DroppedUnknown, migrated.Logs[1].Outcome);
        Assert.Null(migrated.Logs[1].ResolvedId);
        Assert.Equal(IdResolutionOutcome.DirectMatch, migrated.Logs[2].Outcome);

        // Idempotence: migrating an already-migrated v2 envelope must not alter state.
        var rerun = pipeline.Migrate(migrated.Value, catalog);
        Assert.True(rerun.IsSuccess);
        Assert.Equal(migrated.Value.Payload, rerun.Value.Payload);
        Assert.Equal(migrated.Value.Checksum, rerun.Value.Checksum);
        Assert.Empty(rerun.Logs);
    }

    [Fact]
    public void MigrationPipeline_FailsCleanly_OnIncompatibleContentVersionOrDroppedRequiredRef()
    {
        var catalog = new ContentAliasCatalog();
        catalog.AddTargetId("breed:hill");

        var pipeline = new SaveMigrationPipeline("c2");
        pipeline.SetTargetSchemaVersion(SaveKind.RunSave, 1);
        pipeline.RegisterStep(new DelegateSaveMigrationStep(
            SaveKind.RunSave,
            0,
            (payload, cat, fromC, toC, logs) =>
            {
                if (!cat!.TryResolveId(SaveKind.RunSave, "layoutDescriptor", fromC, toC, payload, logs, out _))
                {
                    return SaveOperationResult<string>.Failure(
                        SaveErrorCode.RequiredReferenceDropped,
                        "Required layout module missing: " + payload);
                }
                return SaveOperationResult<string>.Success(payload);
            }));

        var incompatible = MakeEnvelope(kind: SaveKind.RunSave, schemaVersion: 0, contentVersion: "c0", payload: "mod:unknown");
        var resIncompatible = pipeline.Migrate(incompatible, catalog);
        Assert.False(resIncompatible.IsSuccess);
        Assert.Equal(SaveErrorCode.MissingContentCompatibility, resIncompatible.ErrorCode);

        catalog.DeclareCompatible(SaveKind.RunSave, "c1", "c2");
        var droppedReq = MakeEnvelope(kind: SaveKind.RunSave, schemaVersion: 0, contentVersion: "c1", payload: "mod:unknown");
        var resDropped = pipeline.Migrate(droppedReq, catalog);
        Assert.False(resDropped.IsSuccess);
        Assert.Equal(SaveErrorCode.RequiredReferenceDropped, resDropped.ErrorCode);
        Assert.Single(resDropped.Logs);
        Assert.Equal(IdResolutionOutcome.DroppedUnknown, resDropped.Logs[0].Outcome);
    }

    [Fact]
    public void FarmMemoryState_KeepsLatestApplicationPerIdAcrossRuns()
    {
        var initial = FarmMemoryState.CreateDefault();
        var first = new AppliedCountermeasure("cm:a", 1);
        var other = new AppliedCountermeasure("cm:b", 2);
        var latest = new AppliedCountermeasure("cm:a", 3);
        Assert.True(initial.TryFinalizeRun(1, null, null, new[] { first }, out var one));
        Assert.True(one.TryFinalizeRun(2, null, null, new[] { other }, out var two));
        Assert.True(two.TryFinalizeRun(3, null, null, new[] { latest }, out var three));

        Assert.Equal(new[] { first, other }, two.LastApplied);
        Assert.Equal(new[] { latest, other }, three.LastApplied);
        var restored = new FarmMemoryState(3, Array.Empty<EscapeObservation>(), null, new[] { latest, other, first });
        Assert.Equal(three.LastApplied, restored.LastApplied);
    }

    [Fact]
    public void FarmMemoryState_EnforcesHalfOpenIntervalAndPreventsDoubleFinalization()
    {
        var memory = FarmMemoryState.CreateDefault();
        Assert.Equal(0, memory.LastCompletedRunOrdinal);

        var cm = new CountermeasureWindow("cm:extra_gate", activeFromRunOrdinal: 2, expiresBeforeRunOrdinal: 3);
        Assert.False(cm.IsActiveForRun(1));
        Assert.True(cm.IsActiveForRun(2));
        Assert.False(cm.IsActiveForRun(3));

        Assert.True(memory.TryFinalizeRun(
            1,
            new[] { new EscapeObservation("route:vent", 1), new EscapeObservation("route:vent", 1) },
            new[] { cm },
            new[] { new AppliedCountermeasure("cm:extra_gate", 1) },
            out var afterRun1));

        Assert.Equal(1, afterRun1.LastCompletedRunOrdinal);
        Assert.Single(afterRun1.Observations);

        // Re-finalizing slot <= LastCompletedRunOrdinal must be rejected.
        Assert.False(afterRun1.TryFinalizeRun(1, null, null, null, out var afterDuplicate));
        Assert.Same(afterRun1, afterDuplicate);
    }

    private static LineageGraph BuildCaseL1StateC1()
    {
        var nodes = new[]
        {
            new LineageNode("alpha:boar-g1", 1, "hill", null, null, new PigStats(10, 12, 8)),
            new LineageNode("alpha:sow-g1", 1, "hill", null, null, new PigStats(11, 10, 9)),
            new LineageNode("alpha:sow-g2a", 2, "hill", "alpha:boar-g1", "alpha:sow-g1", new PigStats(10, 11, 9)),
            new LineageNode("alpha:sow-g2b", 2, "hill", "alpha:boar-g1", "alpha:sow-g1", new PigStats(11, 11, 8)),
            new LineageNode("alpha:boar-g3a", 3, "hill", "alpha:sow-g2a", "alpha:sow-g2b", new PigStats(12, 10, 9)),
            new LineageNode("alpha:sow-g3b", 3, "hill", "alpha:sow-g2a", "alpha:sow-g2b", new PigStats(10, 12, 10))
        };

        var edges = new[]
        {
            new LineageEdge("alpha:boar-g1", "alpha:sow-g2a"),
            new LineageEdge("alpha:sow-g1", "alpha:sow-g2a"),
            new LineageEdge("alpha:boar-g1", "alpha:sow-g2b"),
            new LineageEdge("alpha:sow-g1", "alpha:sow-g2b"),
            new LineageEdge("alpha:sow-g2a", "alpha:boar-g3a"),
            new LineageEdge("alpha:sow-g2b", "alpha:boar-g3a"),
            new LineageEdge("alpha:sow-g2a", "alpha:sow-g3b"),
            new LineageEdge("alpha:sow-g2b", "alpha:sow-g3b")
        };

        return new LineageGraph(nodes, edges);
    }

    [Fact]
    public void LineageGraph_CaseL1_PreservesC1ToC2AndAddsG4LitterC3_WithInvariantsI1ToI4()
    {
        var c1 = BuildCaseL1StateC1();
        Assert.Equal(6, c1.NodeCount);
        Assert.Equal(8, c1.EdgeCount);
        Assert.True(c1.ValidateInvariants(6, 8).IsSuccess);

        // Simulate save/load roundtrip C-1 -> C-2.
        var c2 = new LineageGraph(c1.Nodes.ToArray(), c1.Edges.ToArray());
        Assert.True(c2.ValidateInvariants(6, 8, c1).IsSuccess);
        Assert.Equal(c1.ComputeCanonicalHash(), c2.ComputeCanonicalHash());

        // C-3: add G4 litter from G3 parents.
        var g4Litter = new[]
        {
            new LineageNode("alpha:sow-g4a", 4, "hill", "alpha:boar-g3a", "alpha:sow-g3b", new PigStats(11, 11, 10)),
            new LineageNode("alpha:sow-g4b", 4, "hill", "alpha:boar-g3a", "alpha:sow-g3b", new PigStats(12, 11, 9))
        };

        var addResult = c2.AddLitter(g4Litter);
        Assert.True(addResult.IsSuccess);

        var c3 = addResult.Value;
        Assert.Equal(8, c3.NodeCount);
        Assert.Equal(12, c3.EdgeCount);
        Assert.True(c3.ValidateInvariants(8, 12, c1).IsSuccess);

        // I-4: G1-G3 physical stats and breedId remain bit-for-bit equal.
        foreach (var prev in c1.Nodes)
        {
            Assert.True(c3.TryGetNode(prev.Id, out var curr));
            Assert.Equal(prev.Stats, curr.Stats);
            Assert.Equal(prev.BreedId, curr.BreedId);
        }
    }

    [Fact]
    public void LineageGraph_RejectsOrphansDuplicatesAndCatchesRedCaseK1()
    {
        var c1 = BuildCaseL1StateC1();

        // Orphan node (parent does not exist).
        var orphanRes = c1.AddLitter(new[]
        {
            new LineageNode("alpha:orphan-g4", 4, "hill", "alpha:missing-parent", "alpha:sow-g3b")
        });
        Assert.False(orphanRes.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, orphanRes.ErrorCode);

        // Duplicate node ID.
        var dupRes = c1.AddLitter(new[]
        {
            new LineageNode("alpha:boar-g1", 4, "hill", "alpha:boar-g3a", "alpha:sow-g3b")
        });
        Assert.False(dupRes.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, dupRes.ErrorCode);

        // Red case K-1: guest reconnect erroneously adds alpha:boar-g1-copy + edge, even with valid checksum.
        var k1Nodes = c1.Nodes.Concat(new[]
        {
            new LineageNode("alpha:boar-g1-copy", 1, "hill", null, null)
        });
        var k1Edges = c1.Edges.Concat(new[]
        {
            new LineageEdge("alpha:boar-g1-copy", "alpha:sow-g3b")
        });
        var k1Graph = new LineageGraph(k1Nodes, k1Edges);
        var k1Check = k1Graph.ValidateInvariants(expectedNodeCount: 6, expectedEdgeCount: 8, previousSnapshot: c1);
        Assert.False(k1Check.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, k1Check.ErrorCode);
    }

    [Fact]
    public void GuestJournalAndTwoFarms_EnforceIsolationP1ToP3()
    {
        var hostAlpha = new HostMetaSavePayload(
            "alpha",
            "slot-1",
            FarmMemoryState.CreateDefault(),
            BuildCaseL1StateC1());

        var betaLineage = new LineageGraph(
            new[]
            {
                new LineageNode("beta:boar-g1", 1, "hill", null, null),
                new LineageNode("beta:sow-g1", 1, "hill", null, null),
                new LineageNode("beta:sow-g2a", 2, "hill", "beta:boar-g1", "beta:sow-g1")
            },
            new[]
            {
                new LineageEdge("beta:boar-g1", "beta:sow-g2a"),
                new LineageEdge("beta:sow-g1", "beta:sow-g2a")
            });
        var hostBeta = new HostMetaSavePayload("beta", "slot-1", FarmMemoryState.CreateDefault(), betaLineage);

        Assert.True(SaveIsolationValidator.ValidateFarmLineageIsolation(hostAlpha, hostBeta).IsSuccess);

        var guestU = new GuestJournalPayload(
            "U",
            new[]
            {
                new GuestFarmEntry("alpha", new[] { "route:vent", "route:ditch" }, new[] { "narrow_gap" }),
                new GuestFarmEntry("beta", new[] { "route:gate" }, Array.Empty<string>())
            });

        var alphaEntry = guestU.GetEntryForFarm("alpha");
        var betaEntry = guestU.GetEntryForFarm("beta");
        Assert.NotNull(alphaEntry);
        Assert.NotNull(betaEntry);
        Assert.Contains("route:vent", alphaEntry.Knowledge);
        Assert.DoesNotContain("route:vent", betaEntry.Knowledge);
        Assert.Empty(betaEntry.Abilities);
    }

    [Fact]
    public void LineageGraph_CanonicalHash_IsOrderIndependentAndDeterministic()
    {
        var c1 = BuildCaseL1StateC1();
        var reversed = new LineageGraph(c1.Nodes.Reverse(), c1.Edges.Reverse());

        Assert.Equal(c1.ComputeCanonicalHash(), reversed.ComputeCanonicalHash());
    }
}
