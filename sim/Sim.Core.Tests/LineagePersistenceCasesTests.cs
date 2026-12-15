using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Cases L-1, K-1 and K-2 from testing/m4-lineage-persistence-cases.md on LineageGraph.
/// Sim.Core has no lineage payload serializer yet (open item O-1), so the tests use a test-local
/// JSON round trip through a checksummed SaveEnvelope. Ids and breeds are fictional.
/// </summary>
public class LineagePersistenceCasesTests
{
    private static LineageGraph BuildC1()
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

    private static LineageNode[] G4Litter() => new[]
    {
        new LineageNode("alpha:sow-g4a", 4, "hill", "alpha:boar-g3a", "alpha:sow-g3b", new PigStats(11, 11, 10)),
        new LineageNode("alpha:sow-g4b", 4, "hill", "alpha:boar-g3a", "alpha:sow-g3b", new PigStats(12, 11, 9))
    };

    private static LineageGraph BuildC3()
    {
        SaveOperationResult<LineageGraph> r = BuildC1().AddLitter(G4Litter());
        Assert.True(r.IsSuccess);
        return r.Value;
    }

    // ---- test-local persistence: lineage -> payload string -> envelope -> lineage ----

    private static string SerializeLineage(LineageGraph g)
    {
        using var ms = new System.IO.MemoryStream();
        using (var w = new Utf8JsonWriter(ms))
        {
            w.WriteStartObject();
            w.WriteStartObject("lineage");
            w.WriteStartArray("nodes");
            foreach (LineageNode n in g.Nodes)
            {
                w.WriteStartObject();
                w.WriteString("id", n.Id);
                w.WriteNumber("generation", n.Generation);
                w.WriteString("breedId", n.BreedId);
                if (n.ParentAId == null && n.ParentBId == null) w.WriteNull("parents");
                else
                {
                    w.WriteStartArray("parents");
                    w.WriteStringValue(n.ParentAId);
                    w.WriteStringValue(n.ParentBId);
                    w.WriteEndArray();
                }
                w.WriteStartArray("stats");
                w.WriteNumberValue(n.Stats.Speed);
                w.WriteNumberValue(n.Stats.Stamina);
                w.WriteNumberValue(n.Stats.Stealth);
                w.WriteEndArray();
                w.WriteEndObject();
            }
            w.WriteEndArray();
            w.WriteStartArray("edges");
            foreach (LineageEdge e in g.Edges)
            {
                w.WriteStartObject();
                w.WriteString("from", e.FromId);
                w.WriteString("to", e.ToId);
                w.WriteEndObject();
            }
            w.WriteEndArray();
            w.WriteEndObject();
            w.WriteEndObject();
        }
        return System.Text.Encoding.UTF8.GetString(ms.ToArray());
    }

    private static LineageGraph DeserializeLineage(string payload)
    {
        using JsonDocument doc = JsonDocument.Parse(payload);
        JsonElement root = doc.RootElement.GetProperty("lineage");
        var nodes = new List<LineageNode>();
        foreach (JsonElement n in root.GetProperty("nodes").EnumerateArray())
        {
            string? a = null, b = null;
            JsonElement p = n.GetProperty("parents");
            if (p.ValueKind == JsonValueKind.Array)
            {
                a = p[0].GetString();
                b = p[1].GetString();
            }
            JsonElement s = n.GetProperty("stats");
            nodes.Add(new LineageNode(
                n.GetProperty("id").GetString()!,
                n.GetProperty("generation").GetInt32(),
                n.GetProperty("breedId").GetString()!,
                a, b,
                new PigStats(s[0].GetInt32(), s[1].GetInt32(), s[2].GetInt32())));
        }
        var edges = new List<LineageEdge>();
        foreach (JsonElement e in root.GetProperty("edges").EnumerateArray())
        {
            edges.Add(new LineageEdge(e.GetProperty("from").GetString()!, e.GetProperty("to").GetString()!));
        }
        return new LineageGraph(nodes, edges);
    }

    private static SaveEnvelope Save(LineageGraph g)
    {
        return new SaveEnvelope(
            SaveConstants.FormatId, SaveKind.HostMetaSave, 1, "c1", "0.4.0",
            "2026-12-14T12:00:00Z", SerializeLineage(g)).WithComputedChecksum();
    }

    private static LineageGraph Load(SaveEnvelope env)
    {
        Assert.True(env.Validate().IsSuccess);
        return DeserializeLineage(env.Payload);
    }

    /// <summary>Full content comparison by sets (not order, not counts).</summary>
    private static bool SameContent(LineageGraph a, LineageGraph b)
    {
        return a.NodeCount == b.NodeCount
            && a.EdgeCount == b.EdgeCount
            && a.Nodes.ToHashSet().SetEquals(b.Nodes)
            && a.Edges.ToHashSet().SetEquals(b.Edges);
    }

    private static void AssertContentEqual(LineageGraph expected, LineageGraph actual)
    {
        Assert.Equal(expected.NodeCount, actual.NodeCount);
        Assert.Equal(expected.EdgeCount, actual.EdgeCount);
        foreach (LineageNode n in expected.Nodes)
        {
            Assert.True(actual.TryGetNode(n.Id, out LineageNode got), "missing node " + n.Id);
            Assert.Equal(n.Id, got.Id);
            Assert.Equal(n.Generation, got.Generation);
            Assert.Equal(n.BreedId, got.BreedId);
            Assert.Equal(n.ParentAId, got.ParentAId);
            Assert.Equal(n.ParentBId, got.ParentBId);
            Assert.Equal(n.Stats, got.Stats);
        }
        Assert.True(expected.Edges.ToHashSet().SetEquals(actual.Edges));
        Assert.Equal(expected.ComputeCanonicalHash(), actual.ComputeCanonicalHash());
    }

    // ---- L-1 ----

    [Theory]
    [InlineData(1, 6, 8)]
    [InlineData(3, 8, 12)]
    public void L1_SaveLoad_PreservesCountsAndContent(int state, int nodes, int edges)
    {
        LineageGraph before = state == 1 ? BuildC1() : BuildC3();
        Assert.Equal(nodes, before.NodeCount);
        Assert.Equal(edges, before.EdgeCount);

        SaveEnvelope env = Save(before);
        LineageGraph after = Load(env);

        Assert.Equal(nodes, after.NodeCount);
        Assert.Equal(edges, after.EdgeCount);
        AssertContentEqual(before, after);
        Assert.True(after.ValidateInvariants(nodes, edges, before).IsSuccess);
    }

    [Fact]
    public void L1_ThreeStates_C1ToC2ToC3_AndRepeatedLoadIsIdentical()
    {
        LineageGraph c1 = BuildC1();
        Assert.True(c1.ValidateInvariants(6, 8).IsSuccess);

        // C-2: save and load.
        SaveEnvelope env1 = Save(c1);
        LineageGraph c2 = Load(env1);
        Assert.Equal(6, c2.NodeCount);
        Assert.Equal(8, c2.EdgeCount);
        AssertContentEqual(c1, c2);
        Assert.True(c2.ValidateInvariants(6, 8, c1).IsSuccess);

        // C-3: next litter, atomic replacement of the save.
        SaveOperationResult<LineageGraph> litter = c2.AddLitter(G4Litter());
        Assert.True(litter.IsSuccess);
        LineageGraph c3 = litter.Value;
        Assert.Equal(8, c3.NodeCount);
        Assert.Equal(12, c3.EdgeCount);
        Assert.True(c3.ValidateInvariants(8, 12, c1).IsSuccess);

        SaveEnvelope env3 = Save(c3);
        LineageGraph c3Loaded = Load(env3);
        AssertContentEqual(c3, c3Loaded);

        // Repeated load of the same envelope: identical payload, counts and content.
        LineageGraph again1 = Load(env3);
        LineageGraph again2 = Load(env3);
        Assert.Equal(8, again1.NodeCount);
        Assert.Equal(12, again1.EdgeCount);
        AssertContentEqual(again1, again2);
        Assert.Equal(env3.Payload, SerializeLineage(again2));
        Assert.Equal(env3.Checksum, Save(again2).WithComputedChecksum().Checksum);

        // Repeated load of C-1 after C-3 was written does not drift.
        AssertContentEqual(c1, Load(env1));
    }

    // ---- K-1 ----

    [Fact]
    public void K1_AppendedNodeOnGuestReconnect_IsDetected_EvenWithRecomputedChecksum()
    {
        LineageGraph c1 = BuildC1();
        var k1 = new LineageGraph(
            c1.Nodes.Concat(new[] { new LineageNode("alpha:boar-g1-copy", 1, "hill", null, null) }),
            c1.Edges.Concat(new[] { new LineageEdge("alpha:boar-g1-copy", "alpha:sow-g3b") }));
        Assert.Equal(7, k1.NodeCount);
        Assert.Equal(9, k1.EdgeCount);

        // The checksum is recomputed after the corruption, so the envelope is valid.
        SaveEnvelope corrupted = Save(k1);
        Assert.True(corrupted.Validate().IsSuccess);
        LineageGraph loaded = Load(corrupted);

        SaveOperationResult<bool> verdict = loaded.ValidateInvariants(6, 8, c1);
        Assert.False(verdict.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, verdict.ErrorCode);
        Assert.Contains("I-3", verdict.ErrorMessage);
        Assert.False(SameContent(c1, loaded));
    }

    // ---- K-2 ----

    private static LineageGraph BuildK2Swap()
    {
        LineageGraph c1 = BuildC1();
        IEnumerable<LineageNode> nodes = c1.Nodes.Select(n => n.Id == "alpha:boar-g3a"
            ? new LineageNode(n.Id, n.Generation, n.BreedId, "alpha:boar-g1", "alpha:sow-g2b", n.Stats)
            : n);
        IEnumerable<LineageEdge> edges = c1.Edges.Select(e =>
            e.FromId == "alpha:sow-g2a" && e.ToId == "alpha:boar-g3a"
                ? new LineageEdge("alpha:boar-g1", "alpha:boar-g3a")
                : e);
        return new LineageGraph(nodes, edges);
    }

    [Fact]
    public void K2_PositiveControl_ReversedEdgeOrder_Passes()
    {
        LineageGraph c1 = BuildC1();
        var reversed = new LineageGraph(c1.Nodes, c1.Edges.Reverse());

        Assert.Equal(8, reversed.EdgeCount);
        Assert.True(SameContent(c1, reversed));
        Assert.True(reversed.ValidateInvariants(6, 8, c1).IsSuccess);
        Assert.Equal(c1.ComputeCanonicalHash(), reversed.ComputeCanonicalHash());
    }

    [Fact]
    public void K2_ParentSwapWithUnchangedCounts_IsDetected_AndCountsAloneDoNotCatchIt()
    {
        LineageGraph c1 = BuildC1();
        LineageGraph k2 = BuildK2Swap();

        // The counts-only checks and checksum are blind to the swap.
        Assert.Equal(6, k2.NodeCount);
        Assert.Equal(8, k2.EdgeCount);
        Assert.True(k2.ValidateInvariants(6, 8).IsSuccess);
        SaveEnvelope env = Save(k2);
        Assert.True(env.Validate().IsSuccess);
        LineageGraph loaded = Load(env);
        Assert.Equal(c1.NodeCount, loaded.NodeCount);
        Assert.Equal(c1.EdgeCount, loaded.EdgeCount);

        // Full content comparison catches it.
        Assert.False(SameContent(c1, loaded));
        Assert.NotEqual(c1.ComputeCanonicalHash(), loaded.ComputeCanonicalHash());

        // Exact pair differences from the document.
        var removed = c1.Edges.Except(loaded.Edges).ToList();
        var added = loaded.Edges.Except(c1.Edges).ToList();
        Assert.Equal(new[] { new LineageEdge("alpha:sow-g2a", "alpha:boar-g3a") }, removed);
        Assert.Equal(new[] { new LineageEdge("alpha:boar-g1", "alpha:boar-g3a") }, added);
        Assert.True(loaded.TryGetNode("alpha:boar-g3a", out LineageNode swapped));
        Assert.Equal("alpha:boar-g1", swapped.ParentAId);
        Assert.Equal("alpha:sow-g2b", swapped.ParentBId);

        // The invariant checker with the previous snapshot yields a failing verdict.
        SaveOperationResult<bool> verdict = loaded.ValidateInvariants(6, 8, c1);
        Assert.False(verdict.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, verdict.ErrorCode);
        Assert.Contains("alpha:boar-g3a", verdict.ErrorMessage);
    }
}
