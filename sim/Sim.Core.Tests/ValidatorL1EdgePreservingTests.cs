using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public class ValidatorL1EdgePreservingTests
{
    private const string Latch = "tag.passage.latch", Threshold = "tag.passage.high_threshold";
    private static readonly CountermeasureVariant Splint = new("module.latch_gate", "latch_plain", "latch_splint");

    private static EdgeDef Gate(RequirementDef[] requirements, string id = "latch_in", int width = 800, int height = 1000) =>
        new(id, "west", "east", requirements, width, height, ["route.latch"]);

    private static ValidationReport Validate(EdgeDef replacement, bool exclusive = true, EdgeDef? original = null)
    {
        const string stage = "stage.farm_1", slot = "gate";
        string hash = new('a', 64);
        VariationDef Variation(string id, EdgeDef gate) => new(id, [0], [new("west"), new("east")],
            [new("main", "west", "east", [], 800, 1000, ["route.main"]),
             new("gap", "west", "east", [], 400, 1000, ["route.gap"]), gate],
            [new("in", "west", "entry"), new("out", "east", "exit")], []);
        var module = new ModuleDef(Splint.ModuleId, default, default, [],
            [Variation(Splint.BaseVariationId, original ?? Gate([new(Latch)])),
             Variation(Splint.ReplacementVariationId, replacement)]);
        var skeleton = new SkeletonDef(stage, slot, slot, [new(slot, [module.Id], default, 0)], []);
        var placement = new SlotPlacement(slot, module.Id, Splint.ReplacementVariationId, 0);
        var layout = new LayoutGenerator(stage, hash, [placement], [placement]).Generate(42, hash, _ => null, 2).Layout;
        var rules = new ValidatorRules(2, ["crowd"], ["crowd"], [], exclusive);
        var validator = new LevelValidatorL1(skeleton, [module], rules, [(Splint, "latch_in")]);
        var context = new ValidationContext([new("small", "small", 300, 500, []),
            new("large", "large", 600, 700, [Latch, Threshold, "crowd"])]);
        var host = new T0LevelValidator(validator, context, [Splint]);
        return validator.Validate(layout, host.ContextFor(layout));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void EqualOrStricterGateKeepsBothExclusiveRoutes(bool requirePreparation)
    {
        var gate = Gate([new(Latch, latchSplint: requirePreparation)]);
        var report = Validate(gate);
        Assert.Empty(report.Issues);
        Assert.Equal(["route.latch", "route.main"], report.Profiles[0].MandatoryRoutes);
        Assert.Equal(["route.gap", "route.main"], report.Profiles[1].MandatoryRoutes);
        Assert.Equal(report.CanonicalBytes(), Validate(gate).CanonicalBytes());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void SameRouteUnderAnotherEdgeIdDoesNotPreserveTarget(bool exclusive)
    {
        var report = Validate(Gate([new(Latch)], "other"), exclusive);
        var issue = Assert.Single(report.Issues);
        Assert.Equal("countermeasure.edge_missing", issue.Code);
        Assert.Equal("gate", issue.SlotId);
        Assert.Equal("gate/latch_in", issue.Subject);
    }

    [Theory]
    [InlineData(false, 800, 1000)]
    [InlineData(true, 801, 1000)]
    [InlineData(true, 800, 1001)]
    public void WeakerGateFailsEvenWhenBothProfilesKeepTheirRoutes(bool keepLatch, int width, int height)
    {
        var report = Validate(Gate(keepLatch ? [new(Latch, latchSplint: true)] : [new(Threshold)], width: width, height: height));
        var issue = Assert.Single(report.Issues);
        Assert.Equal("countermeasure.requirement_weaker", issue.Code);
        Assert.Equal("gate", issue.SlotId);
        Assert.Equal("gate/latch_in", issue.Subject);
    }

    [Fact]
    public void NewlyVerifiedConditionCannotPromoteAnOptionalPassageToMandatory()
    {
        var report = Validate(Gate([new(Latch), new("crowd", verified: true)]), exclusive: false,
            original: Gate([new(Latch), new("crowd")]));
        Assert.Equal("countermeasure.requirement_weaker", Assert.Single(report.Issues).Code);
    }

    [Fact]
    public void StricterGateStillHasToMeetRouteGuarantees()
    {
        var report = Validate(Gate([new(Latch)], width: 550));
        Assert.Contains(report.Issues, issue => issue.Code == "profile.routes_below_min" && issue.Subject == "large");
        Assert.Contains(report.Issues, issue => issue.Code == "countermeasure.removes_exclusive_route" && issue.Subject == "large");
    }
}
