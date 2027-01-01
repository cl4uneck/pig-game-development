using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Regression test for issue #1584: pen_gate and fence_gap must not offer a free west_to_east/east_to_west bypass
/// (requirements: []) on stage1.skeleton.json, and content/data/breeds.json must carry the real permissionTags so
/// LevelValidatorL1 validates directly from content data while preserving R7 route exclusivity.
/// </summary>
public sealed class Stage1FreeBypassRegressionTests(ITestOutputHelper output)
{
    private static readonly string[] BypassModules = ["module.pen_gate.module.json", "module.fence_gap.module.json"];
    private static readonly string[] MainEdges = ["west_to_east", "east_to_west"];

    private static JsonNode ReadContent(params string[] parts) =>
        JsonNode.Parse(File.ReadAllBytes(Path.Combine(new[] { RepoPaths.Content }.Concat(parts).ToArray())))!;

    private static string Str(JsonNode node, string key) => node[key]!.GetValue<string>();

    [Fact]
    public void PenGateAndFenceGapHaveNoUntaggedMainBypassAcrossAllVariations()
    {
        foreach (string file in BypassModules)
        {
            var module = ReadContent("data", "modules", file);
            foreach (var variation in module["variations"]!.AsArray())
            {
                string variationId = Str(variation!, "variationId");
                var edges = variation!["graph"]!["edges"]!.AsArray();
                foreach (string edgeId in MainEdges)
                {
                    var edge = edges.Single(e => Str(e!, "id") == edgeId)!;
                    var reqs = edge["requirements"]!.AsArray();
                    Assert.True(reqs.Count > 0, $"{file} variation '{variationId}' edge '{edgeId}' must not have empty requirements");
                    Assert.All(reqs, r => Assert.False(string.IsNullOrWhiteSpace(Str(r!, "tagId"))));
                    Assert.Equal(1200, edge["clearanceMm"]!["width"]!.GetValue<int>());
                    Assert.Equal(1000, edge["clearanceMm"]!["height"]!.GetValue<int>());
                }
            }
        }
    }

    [Fact]
    public void CountermeasureVariationsKeepMainBypassRequirementsMatchingGreybox()
    {
        foreach (var (file, replacement) in new[]
                 {
                     ("module.pen_gate.module.json", "latch_splint"),
                     ("module.fence_gap.module.json", "welded_gap"),
                 })
        {
            var module = ReadContent("data", "modules", file);
            var variations = module["variations"]!.AsArray();
            var greybox = variations.Single(v => Str(v!, "variationId") == "greybox")!;
            var replaced = variations.Single(v => Str(v!, "variationId") == replacement)!;
            foreach (string edgeId in MainEdges)
            {
                var baseEdge = greybox["graph"]!["edges"]!.AsArray().Single(e => Str(e!, "id") == edgeId)!;
                var repEdge = replaced["graph"]!["edges"]!.AsArray().Single(e => Str(e!, "id") == edgeId)!;
                Assert.Equal(baseEdge["requirements"]!.ToJsonString(), repEdge["requirements"]!.ToJsonString());
                Assert.Equal(baseEdge["clearanceMm"]!.ToJsonString(), repEdge["clearanceMm"]!.ToJsonString());
            }
        }
    }

    [Fact]
    public void BreedsJsonProvidesPermissionTagsAndPassesStageOneL1WithExclusivity()
    {
        var breeds = ReadContent("data", "breeds.json")["items"]!.AsArray();
        Assert.True(breeds.Count >= 2);
        foreach (var breed in breeds)
        {
            var tags = breed!["permissionTags"]!.AsArray().Select(t => t!.GetValue<string>()).ToArray();
            Assert.NotEmpty(tags);
            Assert.Contains("tag.passage.soft_ground", tags);
            Assert.Contains("tag.passage.high_threshold", tags);
        }

        int WidthMm(string sizeClass) => sizeClass switch
        {
            "large" => (int)Math.Round(ReadContent("tunables", "breed", "large_white_capsule_width_m.json")["value"]!.GetValue<double>() * 1000),
            "small" => (int)Math.Round(ReadContent("tunables", "breed", "pot_bellied_capsule_width_m.json")["value"]!.GetValue<double>() * 1000),
            _ => throw new ArgumentOutOfRangeException(nameof(sizeClass), sizeClass, "unexpected M3 size class"),
        };

        var m3Profiles = breeds
            .Where(b => Str(b!, "id") is "breed.large_white" or "breed.pot_bellied")
            .Select(b => new TraversalProfile(
                Str(b!, "id"),
                Str(b!, "sizeClass"),
                WidthMm(Str(b!, "sizeClass")),
                0,
                b!["permissionTags"]!.AsArray().Select(t => t!.GetValue<string>())))
            .ToArray();
        Assert.Equal(2, m3Profiles.Length);

        var fixture = new ValidatorL1Tests.Fixture();
        var validator = fixture.Validator();
        var layout = fixture.Layout();

        var report = validator.Validate(layout, new ValidationContext(m3Profiles));
        output.WriteLine(Encoding.UTF8.GetString(report.CanonicalBytes()));
        Assert.True(report.Passed, Encoding.UTF8.GetString(report.CanonicalBytes()));

        var large = report.Profiles.Single(p => p.ProfileId == "breed.large_white");
        var small = report.Profiles.Single(p => p.ProfileId == "breed.pot_bellied");
        Assert.Contains("route.latch", large.MandatoryRoutes);
        Assert.DoesNotContain("route.gap", large.OptionalRoutes);
        Assert.Contains("route.gap", small.MandatoryRoutes);
        Assert.DoesNotContain("route.latch", small.OptionalRoutes);

        // An untagged profile cannot freely bypass pen_gate/fence_gap on stage1.skeleton.json.
        var untagged = new TraversalProfile("breed.untagged", "small", WidthMm("small"), 0, []);
        var untaggedReport = validator.Validate(layout, new ValidationContext([untagged]));
        Assert.False(untaggedReport.Passed);
        Assert.Contains(untaggedReport.Issues, i => i.Code == "profile.no_exit" && i.Subject == "breed.untagged");
    }
}
