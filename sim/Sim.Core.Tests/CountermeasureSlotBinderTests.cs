using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Sim.Core.LevelGen;
using Xunit;

namespace Sim.Core.Tests;

public class CountermeasureSlotBinderTests
{
    private static readonly string Hash = new('a', 64);
    private static readonly SlotPlacement Gap = new("fence_gap", "module.fence_gap", "greybox", 1);
    private static readonly SlotPlacement Yard = new("yard", "module.yard", "greybox", 0);
    private static readonly SlotPlacement Other = new("yard", "module.yard", "welded_gap", 0);
    private static readonly SlotPlacement[] Pool =
    [
        Gap, new("fence_gap", "module.fence_gap", "alternative", 1),
        new("fence_gap", "module.fence_gap", "welded_gap", 1), Yard, Other
    ];

    private static CountermeasureSlotBinder Bind(int run, bool overflow = false)
    {
        var entry = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(
            RepoPaths.Content, "data", "countermeasures", "countermeasure.welded_gap_v1.json")));
        var target = entry.GetProperty("target");
        string id = entry.GetProperty("id").GetString()!;
        string tag = entry.GetProperty("trigger").GetProperty("escape_tag").GetString()!;
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, new[] { tag }, Array.Empty<string>(), new[] { new CountermeasureRule(id, tag) }));
        var active = ledger.GetActiveCountermeasuresForRun(run);
        return new CountermeasureSlotBinder(target.GetProperty("stageId").GetString()!, Hash, Pool, [Gap, Yard],
            overflow ? active.Concat(active).ToArray() : active,
            [(id, target.GetProperty("moduleId").GetString()!, target.GetProperty("variationId").GetString()!,
                entry.GetProperty("effect").GetProperty("replacementVariationId").GetString()!)]);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(3)]
    public void OutsideActiveRunOnlyReplacementPairIsExcluded(int run)
    {
        var binder = Bind(run);
        Assert.Equal(new[] { Gap, Pool[1], Yard, Other }, binder.Candidates);
        var baseline = new LayoutGenerator("stage.farm_1", Hash, binder.Candidates, [Gap, Yard]);
        Assert.Equal(baseline.Generate(42, Hash, _ => null).Layout.CanonicalBytes(),
            binder.Generate(42, Hash, _ => null).Layout.CanonicalBytes());
    }

    [Fact]
    public void ActiveRunLocksOnlyGapBeforeValidationAndRepeatsExactly()
    {
        var binder = Bind(2);
        Assert.Same(Pool[2], Assert.Single(binder.Candidates, p => p.SlotId == Gap.SlotId));
        Assert.Equal(new[] { Yard, Other }, binder.Candidates.Where(p => p.SlotId == Yard.SlotId));
        var result = binder.Generate(42, Hash, layout =>
        {
            Assert.Equal("welded_gap", layout.Slots[0].VariationId);
            return null;
        });
        Assert.False(result.UsedReserve);
        Assert.Equal(RunFlowInputKind.LayoutAccepted, result.Input.Kind);
        Assert.Equal(result.Layout.CanonicalBytes(), Bind(2).Generate(42, Hash, _ => null).Layout.CanonicalBytes());
        Assert.Same(Bind(1).Generate(42, Hash, _ => null).Layout.Slots[1], result.Layout.Slots[1]);
    }

    [Fact]
    public void RejectionValidatesOriginalReserveAndDoesNotCountScenario()
    {
        int attempts = 0;
        var result = Bind(2).Generate(42, Hash, layout =>
        {
            attempts++;
            Assert.Equal(2, layout.RainIntensity);
            return layout.Slots[0].VariationId == "welded_gap" ? new LayoutRejection("R3") : null;
        }, 2);
        Assert.Equal(17, attempts);
        Assert.True(result.UsedReserve);
        Assert.Equal(new[] { Gap, Yard }, result.Layout.Slots);
        Assert.Equal(RunFlowInputKind.ReserveWithoutCountermeasure, result.Input.Kind);
    }

    [Fact]
    public void RejectsMoreThanM3Limit() => Assert.Throws<ArgumentException>(() => Bind(2, overflow: true));
}
