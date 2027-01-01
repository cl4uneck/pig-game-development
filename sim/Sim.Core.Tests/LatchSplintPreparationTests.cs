using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class LatchSplintPreparationTests(ITestOutputHelper output)
{
    private const string Gate = "module.pen_gate", GatePath = "data/modules/module.pen_gate.module.json";
    private const string Variation = "test_splint", Latch = "tag.passage.latch";
    private static readonly string[] LatchEdges = ["latch_to_east", "east_to_latch"];
    private static readonly ResolvedLoadout Neutral = new("large_white", 1, MetaProgressionMode.Full,
        [TraitDefinition.Neutral()], null, null);
    private static readonly ResolvedLoadout Lever = new("large_white", 2, MetaProgressionMode.Full,
        [new TraitDefinition("broad_snout", durationMultiplier: 0.8f, noiseMultiplier: 1.25f)],
        new AbilityDefinition("lever", overrideDurationSeconds: 8f, overrideNoise: 25f), null);

    private static JsonNode GateWithSplint()
    {
        var gate = JsonNode.Parse(File.ReadAllText(Path.Combine(RepoPaths.Content, GatePath)))!;
        var variations = gate["variations"]!.AsArray();
        var replacement = variations.Single(item => (string?)item!["variationId"] == "greybox")!.DeepClone();
        replacement["variationId"] = Variation;
        foreach (var edge in replacement["graph"]!["edges"]!.AsArray())
        foreach (var requirement in edge!["requirements"]!.AsArray())
            if ((string?)requirement!["tagId"] == Latch)
                requirement["params"] = new JsonObject { ["latch_splint"] = true };
        variations.Add(replacement);
        return gate;
    }

    [Theory]
    [InlineData(Latch, "latch_splint", "true", true)]
    [InlineData(Latch, "latch_splint", "12", false)]
    [InlineData(Latch, "crowd_verified", "true", false)]
    [InlineData("tag.passage.crowd", "latch_splint", "true", false)]
    [InlineData("tag.passage.soft_ground", "latch_splint", "true", false)]
    [InlineData("tag.passage.crowd", "crowd_verified", "true", true)]
    public void SchemaRestrictsParametersToTheirPassage(string tag, string parameter, string value, bool valid)
    {
        var gate = GateWithSplint();
        var edges = gate["variations"]!.AsArray().Last()!["graph"]!["edges"]!.AsArray();
        var requirement = edges.Single(edge => (string?)edge!["id"] == LatchEdges[0])!["requirements"]![0]!;
        requirement["tagId"] = tag;
        requirement["params"] = new JsonObject { [parameter] = JsonNode.Parse(value) };
        var errors = LevelContentTests.Validate(GatePath, gate.ToJsonString(), singleFile: true);
        if (valid) Assert.Empty(errors);
        else Assert.Contains(errors, error => error.Contains("/requirements/0/params"));
    }

    private static (ModuleDef[] Modules, T0Stage Stage) LoadCatalog()
    {
        string gate = GateWithSplint().ToJsonString();
        Assert.Empty(LevelContentTests.Validate(GatePath, gate));
        var temp = Directory.CreateTempSubdirectory("latch-catalog-");
        try
        {
            foreach (string folder in new[] { "data/modules", "tunables" })
            foreach (string file in Directory.EnumerateFiles(Path.Combine(RepoPaths.Content, folder), "*.json", SearchOption.AllDirectories))
            {
                string target = Path.Combine(temp.FullName, Path.GetRelativePath(RepoPaths.Content, file));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                File.Copy(file, target);
            }
            File.WriteAllText(Path.Combine(temp.FullName, GatePath), gate);
            var catalogType = Assembly.LoadFrom(RunnerLobbyKeyTests.RunnerDll.Value).GetType("Sim.Runner.StageCatalog", true)!;
            var catalog = catalogType.GetMethod("Load")!.Invoke(null, [temp.FullName, "stage.farm_1", 1, 3, SiblingModel.Accumulator]);
            var modules = catalogType.GetProperty("Modules", BindingFlags.NonPublic | BindingFlags.Instance)!;
            return ((ModuleDef[])modules.GetValue(catalog)!, (T0Stage)catalogType.GetProperty("Stage")!.GetValue(catalog)!);
        }
        finally
        {
            temp.Delete(recursive: true);
        }
    }

    [Fact]
    public void LoadedEdgesPrepareOnceBeforeOpeningAndOnlyOpeningUsesTheLoadout()
    {
        var gate = LoadCatalog().Modules.Single(module => module.Id == Gate);
        foreach (string edgeId in LatchEdges)
        foreach (string variation in new[] { "greybox", Variation })
        foreach (bool useLever in new[] { false, true })
        {
            var edge = gate.Variations.Single(item => item.VariationId == variation).Edges.Single(item => item.Id == edgeId);
            var latch = SnoutLatchInteraction.FromEdge(edge);
            var pig = new PigResourceState(10f, 80f);
            var preparation = new List<float>();
            latch.PinPrepared += preparation.Add;
            SnoutLatchOpening? Tick() => latch.Tick(true, true, true, useLever ? Lever : Neutral, pig, useLever);

            if (variation == Variation)
            {
                for (int tick = 1; tick < 12 * SimTick.Hz; tick++) Assert.Null(Tick());
                Assert.Empty(preparation);
                Assert.Null(Tick());
                Assert.Equal([20f], preparation);
                Assert.False(latch.IsOpen);
                Assert.Equal(0, latch.HeldTicks);
                Assert.Equal(10f, pig.WeightKg);
                Assert.Equal(80f, pig.Stamina);
                Assert.Equal(0f, pig.CooldownRemainingSeconds);
            }

            int openingTicks = (useLever ? 8 : 12) * SimTick.Hz;
            for (int tick = 1; tick < openingTicks; tick++) Assert.Null(Tick());
            Assert.Equal(useLever ? 31.25f : 20f, Assert.IsType<SnoutLatchOpening>(Tick()).Noise);
            Assert.True(latch.IsOpen);
            Assert.Null(Tick());
            Assert.Equal(variation == Variation ? new[] { 20f } : Array.Empty<float>(), preparation);
            Assert.Equal(useLever ? 9.5f : 10f, pig.WeightKg);
            Assert.Equal(useLever ? 60f : 80f, pig.Stamina);
        }
    }

    [Theory]
    [InlineData("input")]
    [InlineData("contact")]
    [InlineData("travel")]
    [InlineData("cancel")]
    [InlineData("holder")]
    [InlineData("mode")]
    public void InterruptedPreparationRestartsButConfirmedPinDoesNotReturn(string interruption)
    {
        var latch = new SnoutLatchInteraction(hasInstalledPin: true);
        var pig = new PigResourceState(10f, 80f);
        var other = new PigResourceState(10f, 80f);
        var noise = new List<float>();
        latch.PinPrepared += noise.Add;
        void HoldUntilLastTick()
        {
            for (int tick = 1; tick < 12 * SimTick.Hz; tick++)
                Assert.Null(latch.Tick(true, true, true, Neutral, pig));
            Assert.Equal(12 * SimTick.Hz - 1, latch.HeldTicks);
        }

        HoldUntilLastTick();
        if (interruption == "cancel")
        {
            Assert.True(latch.CancelHold(pig));
        }
        else if (interruption == "input")
        {
            Assert.Null(latch.Tick(held: false, hasValidContact: true, hasFreeTravel: true, Lever, pig, useLever: false));
        }
        else if (interruption is "holder" or "mode")
        {
            Assert.Null(latch.Tick(true, true, true, Lever,
                interruption == "holder" ? other : pig, useLever: interruption == "mode"));
        }
        else
        {
            for (int tick = 0; tick <= SnoutLatchConfig.DefaultContactGraceTicks; tick++)
                Assert.Null(latch.Tick(true, interruption != "contact", interruption != "travel",
                    Lever, pig, useLever: false));
        }
        HoldUntilLastTick();
        Assert.Empty(noise);
        Assert.Null(latch.Tick(true, true, true, Neutral, pig));
        Assert.Equal([20f], noise);
        HoldUntilLastTick();
        Assert.True(latch.CancelHold(pig));
        HoldUntilLastTick();
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(latch.Tick(true, true, true, Neutral, pig)).Noise);
        Assert.Equal([20f], noise);
    }

    [Fact]
    public void PreservedLatchEdgesKeepBothSizeClassesRoutable()
    {
        var (modules, stage) = LoadCatalog();
        var fixture = new ValidatorL1Tests.Fixture();
        var measure = new CountermeasureVariant(Gate, "greybox", Variation);
        var validator = new LevelValidatorL1(ValidatorL1Tests.ToSkeleton(fixture.Skeleton, false), modules,
            fixture.Rules(), LatchEdges.Select(edge => (measure, edge)));
        var host = new T0LevelValidator(validator, fixture.Ctx(), [measure]);
        var slot = fixture.Reserve["slots"]!.AsArray().Single(item => (string?)item!["moduleId"] == Gate)!;
        foreach (string variation in new[] { "greybox", Variation })
        {
            slot["variationId"] = variation;
            var layout = fixture.Layout();
            Assert.Null(stage.Validator.Validate(layout));
            var report = validator.Validate(layout, host.ContextFor(layout));
            Assert.Empty(report.Issues);
            Assert.Equal(2, report.Profiles.Count);
            foreach (var profile in report.Profiles)
            {
                output.WriteLine($"{variation} {profile.ProfileId}: {string.Join(", ", profile.MandatoryRoutes)}");
                Assert.True(profile.ReachesExit);
                Assert.True(profile.MandatoryRoutes.Count >= 2);
                Assert.Contains(profile.ProfileId == "breed.large_white" ? "route.latch" : "route.gap", profile.MandatoryRoutes);
            }
        }
    }
}
