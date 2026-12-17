using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Xunit;

namespace Sim.Core.Tests;

public class LevelContentTests
{
    private const string Yard = "data/modules/module.yard.module.json";
    private const string Layout = "data/modules/stage1-example.layout.json";

    [Theory]
    [InlineData("unknown_tag", "/requirements/0/tagId")]
    [InlineData("dangling_socket", "/socketId: unknown socket 'missing'")]
    [InlineData("dangling_edge", "/from: unknown node 'missing'")]
    public void InvalidModule_IsRejectedAndOriginalPasses(string fault, string diagnostic)
    {
        var module = JsonNode.Parse(ReadContent(Yard))!;
        var variation = module["variations"]![0]!;
        switch (fault)
        {
            case "unknown_tag":
                variation["graph"]!["edges"]![1]!["requirements"]![0]!["tagId"] = "tag.passage.unknown";
                break;
            case "dangling_socket":
                variation["graph"]!["nodes"]![0]!["socketId"] = "missing";
                break;
            case "dangling_edge":
                variation["graph"]!["edges"]![0]!["from"] = "missing";
                break;
        }

        Assert.Contains(Validate(Yard, module.ToJsonString()), error => error.Contains(diagnostic));
        Assert.Empty(Validate(Yard, ReadContent(Yard)));
    }

    [Theory]
    [InlineData("0", true)]
    [InlineData("18446744073709551615", true)]
    [InlineData("18446744073709551616", false)]
    [InlineData("042", false)]
    [InlineData("42\n", false)]
    public void Layout_RunSeedIsCanonicalUint64(string seed, bool valid)
    {
        var layout = JsonNode.Parse(ReadContent(Layout))!;
        layout["runSeed"] = seed;

        var errors = Validate(Layout, layout.ToJsonString());
        if (valid) Assert.Empty(errors);
        else Assert.Contains(errors, error => error.Contains("/runSeed"));
    }

    [Fact]
    public void Layout_AcceptsWeldedGapConditionOnFenceGapSlot()
    {
        const string Skeleton = "data/modules/stage1-skeleton-example.layout.json";
        var layout = JsonNode.Parse(ReadContent(Skeleton))!;
        Assert.Contains(layout["slots"]!.AsArray(), s => s!["slotId"]!.GetValue<string>() == "fence_gap");
        layout["conditions"]!.AsArray().Add(JsonNode.Parse(
            """{"id":"countermeasure.welded_gap_v1","params":{"slotId":"fence_gap"}}"""));

        Assert.Empty(Validate(Skeleton, layout.ToJsonString()));
    }

    [Fact]
    public void Layout_AcceptsStageConditionAndSlotCountermeasure()
    {
        var layout = JsonNode.Parse(ReadContent(Layout))!;
        layout["conditions"]!.AsArray().Add(JsonNode.Parse(
            """{"id":"countermeasure.welded_gap_v1","params":{"slotId":"yard"}}"""));

        Assert.Empty(Validate(Layout, layout.ToJsonString()));
    }

    [Theory]
    [InlineData("""{"id":"unknown.unregistered","params":{"slotId":"yard"}}""")]
    [InlineData("""{"id":"weather.rain","params":{"slotId":"yard"}}""")]
    [InlineData("""{"id":"weather.rain","params":{"intensity":"2"}}""")]
    [InlineData("""{"id":"countermeasure.welded_gap_v1","params":{"intensity":2}}""")]
    public void Layout_RejectsUnknownConditionsAndIncorrectParameters(string condition)
    {
        var layout = JsonNode.Parse(ReadContent(Layout))!;
        layout["conditions"] = new JsonArray(JsonNode.Parse(condition));

        Assert.Contains(Validate(Layout, layout.ToJsonString()), error => error.Contains("/conditions/0"));
    }

    [Fact]
    public void Layout_RejectsUnknownVariationDisallowedRotationAndAbsentConditionSlot()
    {
        var layout = JsonNode.Parse(ReadContent(Layout))!;
        layout["slots"]![0]!["variationId"] = "missing";
        layout["slots"]![1]!["rotation"] = 1;
        layout["conditions"]!.AsArray().Add(JsonNode.Parse(
            """{"id":"countermeasure.welded_gap_v1","params":{"slotId":"missing"}}"""));

        var errors = Validate(Layout, layout.ToJsonString());
        Assert.Contains(errors, error => error.Contains("/variationId: unknown variation 'missing'"));
        Assert.Contains(errors, error => error.Contains("/rotation: 1 is not allowed"));
        Assert.Contains(errors, error => error.Contains("/params/slotId: unknown slot 'missing'"));
    }

    [Fact]
    public void ModuleTagRegistry_MatchesBreedRegistry()
    {
        static string[] Tags(string kind) =>
            JsonNode.Parse(ReadContent($"schemas/{kind}.schema.json"))!["$defs"]!["passageTagId"]!["enum"]!
                .AsArray().Select(tag => tag!.GetValue<string>()).ToArray();

        Assert.Equal(Tags("breed"), Tags("module"));
    }

    [Fact]
    public void LegacyToolkitModule_StillMatchesSchema()
    {
        var legacy = JsonNode.Parse(File.ReadAllText(Path.Combine(RepoPaths.Root, "tools", "content",
            "examples", "green", "feeder_corridor.module.json")))!;
        legacy["$schema"] = "../../schemas/module.schema.json";

        Assert.Empty(Validate(Yard, legacy.ToJsonString(), singleFile: true));
    }

    private static string ReadContent(string path) => File.ReadAllText(Path.Combine(RepoPaths.Content, path));

    internal static List<string> Validate(string changedPath, string json, bool singleFile = false)
    {
        var schemas = new[] { "schemas/module.schema.json", "schemas/layout.schema.json", "schemas/skeleton.schema.json" }
            .ToDictionary(path => path, ReadContent);
        var data = singleFile
            ? new[] { new ContentValidator.DataFile(changedPath, json) }
            : ContentValidator.FromDirectory(RepoPaths.Content).Data
                .Where(file => file.Path.StartsWith("data/modules/", StringComparison.Ordinal))
                .Select(file => file.Path == changedPath ? new ContentValidator.DataFile(changedPath, json) : file)
                .ToArray();
        return new ContentValidator(schemas, data, []).Validate();
    }
}
