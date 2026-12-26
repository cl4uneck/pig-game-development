using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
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
        var world = new SimWorldState();
        result.Snapshot.StoreIn(world);
        var saved = world.Capture();
        var restored = RunCountermeasureSnapshot.Restore(saved);
        Assert.Equal(2, restored.RunOrdinal);
        Assert.Equal(new ActiveCountermeasure(rule.Id, 2, 3), restored.Active);
        var section = Assert.Single(saved.PrivateState);
        Assert.Equal("farm.countermeasures.v1", section.Key);
        string expectedHash = ExpectedContextHash(stage.ContextHash, litter.Profiles.Single(), section);
        var welded = ValidatorL1Tests.Weld(baseline, stage);
        Assert.NotEqual(welded.GenerationContextHash, result.Layout.GenerationContextHash);
        Assert.Equal(expectedHash, result.Layout.GenerationContextHash);
        var expected = LayoutDescriptor.FromPlacements(baseline.RunSeed, stage.StageId, stage.ContentVersion, expectedHash,
            welded.Slots.ToArray(), baseline.RainIntensity,
            [LayoutCondition.Countermeasure("countermeasure.welded_gap_v1", "fence_gap")]);
        Assert.Equal(expected.CanonicalBytes(), result.Layout.CanonicalBytes());
    }

    private static string ExpectedContextHash(string baseHash, TraversalProfile profile, SimStateSection saved)
    {
        using var bytes = new MemoryStream();
        using (var writer = new BinaryWriter(bytes, Encoding.UTF8))
        {
            writer.Write(saved.Key);
            writer.Write(baseHash);
            writer.Write(profile.Id);
            writer.Write(profile.SizeClass);
            writer.Write(profile.WidthMm);
            writer.Write(profile.HeightMm);
            writer.Write(profile.PermissionTags.Count);
            foreach (string tag in profile.PermissionTags.Order(StringComparer.Ordinal)) writer.Write(tag);
            writer.Write(0);
            writer.Write(0);
            writer.Write(saved.Data.Span);
        }
        return Convert.ToHexStringLower(SHA256.HashData(bytes.ToArray()));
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
