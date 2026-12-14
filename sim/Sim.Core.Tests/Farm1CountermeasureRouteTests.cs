using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class Farm1CountermeasureRouteTests(ITestOutputHelper output)
{
    [Fact]
    public void NarrowGapMemoryWeldsFenceWithoutFallingBack()
    {
        var stage = T0Content.Build();
        var fixture = new ValidatorL1Tests.Fixture();
        var baseline = stage.Generate(42).Layout;
        var entry = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(
            RepoPaths.Content, "data", "countermeasures", "countermeasure.welded_gap_v1.json")));
        var target = entry.GetProperty("target");
        Assert.Equal(stage.StageId, target.GetProperty("stageId").GetString());
        var rule = new CountermeasureRule(entry.GetProperty("id").GetString()!,
            entry.GetProperty("trigger").GetProperty("escape_tag").GetString()!);
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, ["tag.passage.narrow_gap"], [], [rule]));
        var litter = new ValidationContext([fixture.Profiles.Single(profile => profile.SizeClass == "small")]);

        var result = CountermeasureSlotBinder.ApplyForLitter(baseline, ledger,
            [(rule, target.GetProperty("moduleId").GetString()!, target.GetProperty("variationId").GetString()!,
                target.GetProperty("passageEdgeIds").Deserialize<string[]>()!,
                entry.GetProperty("effect").GetProperty("replacementVariationId").GetString()!)],
            ValidatorL1Tests.ToSkeleton(fixture.Skeleton, false), fixture.Modules.Values.Select(ValidatorL1Tests.ToModule),
            litter, stage.Validator.Validate);

        Assert.Equal("countermeasure.welded_gap_v1", result.AppliedId);
        Assert.Equal(RunFlowInputKind.LayoutAccepted, result.Input.Kind);
        Assert.Equal(ValidatorL1Tests.Weld(baseline, stage).CanonicalBytes(), result.Layout.CanonicalBytes());
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void FarmOneKeepsExclusiveRoutesWithoutCrowd(bool welded)
    {
        var fixture = new ValidatorL1Tests.Fixture();
        var stage = T0Content.Build();
        var generated = stage.Generate(42);
        Assert.False(generated.UsedReserve);
        var layout = welded ? ValidatorL1Tests.Weld(generated.Layout, stage) : generated.Layout;
        var context = ((T0LevelValidator)stage.Validator).ContextFor(layout);
        if (welded)
            Assert.Equal("fence_gap", Assert.Single(context.CountermeasureSlots).SlotId);
        else
            Assert.Empty(context.CountermeasureSlots);

        var report = fixture.Validator().Validate(layout, context);
        output.WriteLine(Encoding.UTF8.GetString(report.CanonicalBytes()));
        Assert.Empty(report.Issues);
        Assert.All(report.Profiles, profile =>
        {
            Assert.True(profile.ReachesExit);
            Assert.True(profile.MandatoryRoutes.Count >= fixture.MinRoutes);
            Assert.Contains("route.main", profile.MandatoryRoutes);
            Assert.Contains("route.mud", profile.MandatoryRoutes);
        });
        var small = report.Profiles.Single(profile => profile.ProfileId == "breed.pot_bellied");
        var large = report.Profiles.Single(profile => profile.ProfileId == "breed.large_white");
        Assert.Contains("route.dry", small.MandatoryRoutes);
        Assert.DoesNotContain("route.dry", large.OptionalRoutes);
        Assert.Contains("route.latch", large.MandatoryRoutes);
        Assert.DoesNotContain("route.latch", small.OptionalRoutes);
        Assert.DoesNotContain("route.gap", large.OptionalRoutes);
        if (welded)
            Assert.DoesNotContain("route.gap", small.OptionalRoutes);
        else
            Assert.Contains("route.gap", small.MandatoryRoutes);
    }
}
