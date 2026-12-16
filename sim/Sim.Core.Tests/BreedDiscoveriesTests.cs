using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class BreedDiscoveriesTests
{
    private const string Landrace = "breed.landrace";
    private const string Mangalica = "breed.mangalica";

    [Fact]
    public void SameIdForRouteAndEnding_AreDistinct()
    {
        var d = new BreedDiscoveries();
        var r = d.FinalizeRun(new BreedRunOutcome(Landrace, "x.one", "x.one", died: false));
        Assert.Equal(2, r.NewDiscoveries.Count);
        Assert.True(d.Has(DiscoveryKind.Route, Landrace, "x.one"));
        Assert.True(d.Has(DiscoveryKind.Ending, Landrace, "x.one"));
        Assert.Equal(new BreedCatalogCapacity(4, 3), r.Capacity);
    }

    [Fact]
    public void RepeatFinalize_IsIdempotent()
    {
        var d = new BreedDiscoveries();
        var o = new BreedRunOutcome(Landrace, "route.latch", null, died: false);
        Assert.Single(d.FinalizeRun(o).NewDiscoveries);
        ulong before = d.SnapshotHash();
        var again = d.FinalizeRun(o);
        Assert.Empty(again.NewDiscoveries);
        Assert.Equal(1, again.UniqueDiscoveries);
        Assert.Equal(before, d.SnapshotHash());
    }

    [Fact]
    public void Breeds_AreIndependent()
    {
        var d = new BreedDiscoveries();
        d.FinalizeRun(new BreedRunOutcome(Landrace, "route.latch", null, died: false));
        Assert.Equal(new BreedCatalogCapacity(2, 2), d.GetCatalogCapacity(Landrace));
        Assert.Equal(new BreedCatalogCapacity(1, 1), d.GetCatalogCapacity(Mangalica));
        d.FinalizeRun(new BreedRunOutcome(Mangalica, "route.latch", null, died: false));
        Assert.Equal(2, d.Total);
        Assert.Equal(1, d.GetUniqueCount(Landrace));
    }

    [Fact]
    public void InputOrder_DoesNotAffectSnapshot()
    {
        var outcomes = new[]
        {
            new BreedRunOutcome(Landrace, "route.b", "end.a", died: false),
            new BreedRunOutcome(Mangalica, "route.a", null, died: false),
            new BreedRunOutcome(Landrace, "route.a", null, died: false),
        };
        var fwd = new BreedDiscoveries();
        foreach (var o in outcomes) fwd.FinalizeRun(o);
        var rev = new BreedDiscoveries();
        foreach (var o in outcomes.Reverse()) rev.FinalizeRun(o);

        Assert.Equal(fwd.Snapshot(), rev.Snapshot());
        Assert.Equal(fwd.SnapshotHash(), rev.SnapshotHash());
        Assert.Equal(4, fwd.Snapshot().Length);
        Assert.Equal("route.a", fwd.Snapshot()[0].TargetId);
    }

    [Fact]
    public void DeathWithoutDiscovery_AndScoreAlone_GiveNothing()
    {
        var d = new BreedDiscoveries();
        var r = d.FinalizeRun(new BreedRunOutcome(Landrace, null, null, died: true, score: 100000));
        Assert.Empty(r.NewDiscoveries);
        Assert.Equal(0, d.Total);
        Assert.Equal(new BreedCatalogCapacity(1, 1), d.GetCatalogCapacity(Landrace));
        d.FinalizeRun(new BreedRunOutcome(Landrace, "  ", "", died: false, score: 5000));
        Assert.Equal(0, d.Total);
    }

    [Fact]
    public void AboveCeiling_OnlyStatisticsGrow_CapacityMatchesEvaluator()
    {
        var d = new BreedDiscoveries();
        for (int i = 0; i < 6; i++)
            d.FinalizeRun(new BreedRunOutcome(Landrace, "route." + i, null, died: false));

        Assert.Equal(6, d.GetUniqueCount(Landrace));
        Assert.Equal(4, d.GetOverCeilingCount(Landrace));
        Assert.Equal(BreedLoadoutEvaluator.GetCatalogCapacity(6), d.GetCatalogCapacity(Landrace));
        Assert.Equal(new BreedCatalogCapacity(BreedLoadoutEvaluator.MaxTraitCatalog, BreedLoadoutEvaluator.MaxAbilityCatalog), d.GetCatalogCapacity(Landrace));
    }

    [Fact]
    public void CapacityMatchesBreedProgressState()
    {
        var d = new BreedDiscoveries();
        var p = new BreedProgressState();
        foreach (string id in new[] { "a", "b", "c" })
        {
            d.FinalizeRun(new BreedRunOutcome(Landrace, id, null, died: false));
            p.RecordDiscovery(DiscoveryKind.Route, Landrace, id);
            Assert.Equal(p.GetCatalogCapacity(Landrace), d.GetCatalogCapacity(Landrace));
        }
    }

    [Fact]
    public void DeterministicExample_HashIsStable()
    {
        ulong Run()
        {
            var d = new BreedDiscoveries();
            d.FinalizeRun(new BreedRunOutcome(Landrace, "route.latch", "ending.escape", died: false));
            d.FinalizeRun(new BreedRunOutcome(Mangalica, "route.gap", null, died: false));
            return d.SnapshotHash();
        }
        Assert.Equal(Run(), Run());
    }
}
