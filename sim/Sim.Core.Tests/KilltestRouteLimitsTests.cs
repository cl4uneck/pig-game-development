using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class KilltestRouteLimitsTests(ITestOutputHelper output)
{
    private const string LargeBreed = "breed.large_white";
    private const string SmallBreed = "breed.pot_bellied";
    private const string CrowdTag = "tag.passage.crowd";
    private const string FenceTag = "tag.passage.electric_fence";
    private const string LatchTag = "tag.passage.latch";
    private const string GapTag = "tag.passage.narrow_gap";
    private static readonly string ContentVersion = new('a', 64);
    private static readonly string ContextHash = Convert.ToHexStringLower(SHA256.HashData("{}"u8));

    private static double ReadTunable(string relative)
    {
        var node = JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", relative)))!.AsObject();
        return node["value"]!.GetValue<double>();
    }

    private static KilltestRouteLimits LoadLimitsFromTunables() =>
        new(
            (int)ReadTunable("layout/min_routes_per_breed.json"),
            (int)ReadTunable("layout/m3_routes_min.json"),
            (int)ReadTunable("layout/m3_routes_max.json"));

    private static ValidationContext TwoBreedContext()
    {
        int Mm(string relative) => (int)Math.Round(ReadTunable(relative) * 1000);
        return new ValidationContext(
        [
            new TraversalProfile(LargeBreed, "large", Mm("breed/large_white_capsule_width_m.json"), 0, [LatchTag]),
            new TraversalProfile(SmallBreed, "small", Mm("breed/pot_bellied_capsule_width_m.json"), 0, [GapTag]),
        ]);
    }

    private static ValidatorRules DefaultL1Rules(int? minRoutesOverride = null, bool exclusive = true) =>
        new(
            minRoutesOverride ?? (int)ReadTunable("layout/min_routes_per_breed.json"),
            [CrowdTag, FenceTag],
            [],
            ["spawn", "exit"],
            exclusive);

    private static (LevelValidatorL1 Validator, LayoutGenerator Generator, SlotPlacement[] Reserve) BuildSyntheticStage(
        IReadOnlyDictionary<string, EdgeDef[]> variations,
        string reserveVariationId,
        int? minRoutesOverride = null,
        bool exclusive = true,
        CountermeasureVariant[]? countermeasures = null)
    {
        const string stageId = "stage.m3_test";
        const string slotId = "corridor";
        const string moduleId = "module.m3_test";

        var nodes = new[] { new NodeDef("in"), new NodeDef("out") };
        var keyPoints = new[]
        {
            new KeyPointDef("kp_in", "in", "spawn"),
            new KeyPointDef("kp_out", "out", "exit"),
            new KeyPointDef("post", "in", "guard_post"),
        };
        var guardVisibility = new[] { new GuardVisibilityDef("post", ["kp_in", "kp_out"]) };

        var varDefs = variations
            .Select(kvp => new VariationDef(kvp.Key, [0], nodes, kvp.Value, keyPoints, guardVisibility))
            .ToArray();
        var module = new ModuleDef(moduleId, default, default, Array.Empty<SocketDef>(), varDefs);
        var skeleton = new SkeletonDef(
            stageId,
            slotId,
            slotId,
            [new SkeletonSlotDef(slotId, [moduleId], default, 0)],
            Array.Empty<SkeletonConnectionDef>());

        var validator = new LevelValidatorL1(skeleton, [module], DefaultL1Rules(minRoutesOverride, exclusive));

        var excluded = (countermeasures ?? Array.Empty<CountermeasureVariant>())
            .Select(c => (c.ModuleId, c.ReplacementVariationId))
            .ToHashSet();
        var candidates = variations.Keys
            .Where(v => !excluded.Contains((moduleId, v)))
            .Select(v => new SlotPlacement(slotId, moduleId, v, 0))
            .ToArray();
        var reserve = new[] { new SlotPlacement(slotId, moduleId, reserveVariationId, 0) };
        var generator = new LayoutGenerator(stageId, ContentVersion, candidates, reserve);
        return (validator, generator, reserve);
    }

    private static EdgeDef SharedEdge(string id, string routeId) =>
        new(id, "in", "out", Array.Empty<RequirementDef>(), 800, 1000, [routeId]);

    private static EdgeDef LargeEdge(string id, string routeId) =>
        new(id, "in", "out", [new RequirementDef(LatchTag)], 800, 1000, [routeId]);

    private static EdgeDef SmallEdge(string id, string routeId) =>
        new(id, "in", "out", [new RequirementDef(GapTag)], 400, 1000, [routeId]);

    private static EdgeDef CrowdEdge(string id, string routeId, bool verified) =>
        new(id, "in", "out", [new RequirementDef(CrowdTag, verified: verified)], 800, 1000, [routeId]);

    private static LayoutDescriptor SingleSlotLayout(string variationId) =>
        LayoutDescriptor.FromPlacements(
            1,
            "stage.m3_test",
            ContentVersion,
            ContextHash,
            [new SlotPlacement("corridor", "module.m3_test", variationId, 0)],
            null);

    [Fact]
    public void TunablesMatchKilltestLayoutBounds()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        Assert.Equal(2, limits.MinRoutesPerBreed);
        Assert.Equal(3, limits.RoutesMin);
        Assert.Equal(4, limits.RoutesMax);

        Assert.Throws<ArgumentOutOfRangeException>(() => new KilltestRouteLimits(0, 3, 4));
        Assert.Throws<ArgumentOutOfRangeException>(() => new KilltestRouteLimits(2, 0, 4));
        Assert.Throws<ArgumentOutOfRangeException>(() => new KilltestRouteLimits(2, 4, 3));
    }

    [Fact]
    public void TwoUniqueRoutesFailBelowMinRoutesEvenWhenL1AllowsOnePerBody()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        var variations = new Dictionary<string, EdgeDef[]>
        {
            ["two_shared"] = [SharedEdge("e1", "route.main"), SharedEdge("e2", "route.shared")],
            ["two_exclusive"] = [LargeEdge("e1", "route.latch"), SmallEdge("e2", "route.gap")],
        };

        // Case A: real tunables (min_routes_per_breed = 2, m3_routes_min = 3)
        var (l1Strict, genStrict, _) = BuildSyntheticStage(variations, "two_shared");
        var strictCheck = new KilltestRouteLimitsValidator(l1Strict, TwoBreedContext(), limits);
        KilltestRouteLimitsReport sharedReport = strictCheck.Evaluate(SingleSlotLayout("two_shared"));
        Assert.False(sharedReport.Passed);
        Assert.Equal(2, sharedReport.Coverage.DistinctRouteCount);
        Assert.Contains(sharedReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.RouteCountOutOfRange);
        Assert.Contains(sharedReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing);
        Assert.NotNull(strictCheck.Validate(SingleSlotLayout("two_shared")));
        Assert.Throws<LayoutGenerationException>(() => genStrict.Generate(7, ContextHash, strictCheck.Validate));

        // Case B: isolate m3_routes_min = 3 when L1 itself allows 1 route per breed
        var (l1Permissive, genPermissive, _) = BuildSyntheticStage(variations, "two_exclusive", minRoutesOverride: 1);
        var permissiveCheck = new KilltestRouteLimitsValidator(l1Permissive, TwoBreedContext(), limits);
        KilltestRouteLimitsReport exclusiveReport = permissiveCheck.Evaluate(SingleSlotLayout("two_exclusive"));
        Assert.True(exclusiveReport.L1Report.Passed);
        Assert.False(exclusiveReport.Coverage.Passed);
        Assert.Equal(2, exclusiveReport.Coverage.DistinctRouteCount);
        Assert.Contains(exclusiveReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.BodyBelowMinimum);
        Assert.Contains(exclusiveReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.RouteCountOutOfRange);
        LayoutRejection? rejection = permissiveCheck.Validate(SingleSlotLayout("two_exclusive"));
        Assert.NotNull(rejection);
        Assert.Contains("m3.body_below_minimum", rejection!.Reason, StringComparison.Ordinal);
        Assert.Throws<LayoutGenerationException>(() => genPermissive.Generate(7, ContextHash, permissiveCheck.Validate));

        // Case C: with min_routes_per_breed = 1, 2 unique routes fail solely due to m3_routes_min = 3.
        var onePerBreedLimits = new KilltestRouteLimits(1, limits.RoutesMin, limits.RoutesMax);
        var minRoutesOnlyCheck = new KilltestRouteLimitsValidator(l1Permissive, TwoBreedContext(), onePerBreedLimits);
        LayoutRejection? minRejection = minRoutesOnlyCheck.Validate(SingleSlotLayout("two_exclusive"));
        Assert.NotNull(minRejection);
        Assert.Equal("m3.route_count_out_of_range: 2 distinct mandatory routes outside [3, 4]", minRejection!.Reason);
    }

    [Theory]
    [InlineData(3, true)]
    [InlineData(4, true)]
    [InlineData(5, false)]
    public void DistinctRouteCountsThreeFourPassAndFiveFails(int expectedDistinctRoutes, bool expectedPass)
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        var variations = new Dictionary<string, EdgeDef[]>
        {
            // 3 distinct: main (shared), latch (large), gap (small) -> 4 profile entries, 3 unique
            ["three"] =
            [
                SharedEdge("e1", "route.main"),
                LargeEdge("e2", "route.latch"),
                SmallEdge("e3", "route.gap"),
            ],
            // 4 distinct: main + shared (both breeds), latch (large), gap (small) -> 6 profile entries, 4 unique
            ["four"] =
            [
                SharedEdge("e1", "route.main"),
                SharedEdge("e2", "route.shared"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.gap"),
            ],
            // 5 distinct: main (shared), loft + latch (large), dry + gap (small) -> L1 passes, M3 rejects!
            ["five"] =
            [
                SharedEdge("e1", "route.main"),
                LargeEdge("e2", "route.loft"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.dry"),
                SmallEdge("e5", "route.gap"),
            ],
        };

        string variationId = expectedDistinctRoutes switch
        {
            3 => "three",
            4 => "four",
            5 => "five",
            _ => throw new ArgumentOutOfRangeException(nameof(expectedDistinctRoutes)),
        };

        var (l1, _, _) = BuildSyntheticStage(variations, variationId);
        var validator = new KilltestRouteLimitsValidator(l1, TwoBreedContext(), limits);
        KilltestRouteLimitsReport report = validator.Evaluate(SingleSlotLayout(variationId));

        Assert.True(report.L1Report.Passed);
        Assert.Equal(expectedDistinctRoutes, report.Coverage.DistinctRouteCount);
        Assert.Equal(expectedPass, report.Passed);

        LayoutRejection? rejection = validator.Validate(SingleSlotLayout(variationId));
        if (expectedPass)
        {
            Assert.Null(rejection);
            Assert.Empty(report.Coverage.Failures);
        }
        else
        {
            Assert.NotNull(rejection);
            Assert.Null(rejection!.SlotId);
            Assert.Contains("m3.route_count_out_of_range", rejection.Reason, StringComparison.Ordinal);
            Assert.Single(report.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.RouteCountOutOfRange);
        }
    }

    [Fact]
    public void SharedRouteIdCountsOnceAndCrowdOrCoopPathsAreExcluded()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        var variations = new Dictionary<string, EdgeDef[]>
        {
            // 2 shared + 1 exclusive each = 6 MandatoryRoutes entries, 4 unique routeIds + 1 crowd_verified edge -> still 4!
            ["four_plus_crowd"] =
            [
                SharedEdge("e1", "route.main"),
                SharedEdge("e2", "route.shared"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.gap"),
                CrowdEdge("e5", "route.crowd_shortcut", verified: true),
            ],
            // Only 2 mandatory routes + 1 crowd route -> must fail with 2 (crowd excluded)!
            ["two_plus_crowd"] =
            [
                LargeEdge("e1", "route.latch"),
                SmallEdge("e2", "route.gap"),
                CrowdEdge("e3", "route.crowd_shortcut", verified: true),
            ],
        };

        var crowdContext = new ValidationContext(TwoBreedContext().Profiles.Select(p =>
            new TraversalProfile(p.Id, p.SizeClass, p.WidthMm, p.HeightMm, p.PermissionTags.Append(CrowdTag))));
        var (l1, _, _) = BuildSyntheticStage(variations, "four_plus_crowd", minRoutesOverride: 1);
        var validator = new KilltestRouteLimitsValidator(l1, crowdContext, limits);

        KilltestRouteLimitsReport fourReport = validator.Evaluate(SingleSlotLayout("four_plus_crowd"));
        Assert.True(fourReport.Passed);
        Assert.Equal(6, fourReport.Witnesses.Count);
        Assert.Equal(4, fourReport.Coverage.DistinctRouteCount);
        Assert.All(fourReport.L1Report.Profiles, p => Assert.Contains("route.crowd_shortcut", p.OptionalRoutes));
        Assert.All(fourReport.L1Report.Profiles, p => Assert.DoesNotContain("route.crowd_shortcut", p.MandatoryRoutes));

        KilltestRouteLimitsReport twoReport = validator.Evaluate(SingleSlotLayout("two_plus_crowd"));
        Assert.False(twoReport.Passed);
        Assert.Equal(2, twoReport.Coverage.DistinctRouteCount);
        Assert.Contains(twoReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.RouteCountOutOfRange);

        // Cooperative-only route witness is also excluded by RouteCoverageWitness (R5).
        RouteWitness[] withCoopOnly =
        [
            new RouteWitness("route.main", LargeBreed, usesCrowd: false, requiresCooperativeAction: false),
            new RouteWitness("route.main", SmallBreed, usesCrowd: false, requiresCooperativeAction: false),
            new RouteWitness("route.latch", LargeBreed, usesCrowd: false, requiresCooperativeAction: false),
            new RouteWitness("route.gap", SmallBreed, usesCrowd: false, requiresCooperativeAction: true),
        ];
        RouteCoverageResult coopResult = RouteCoverageWitness.Evaluate(
            withCoopOnly, [LargeBreed, SmallBreed], limits.MinRoutesPerBreed, limits.RoutesMin, limits.RoutesMax);
        Assert.False(coopResult.Passed);
        Assert.Equal(2, coopResult.DistinctRouteCount);
        Assert.Contains(coopResult.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing && f.Body == SmallBreed);
    }

    [Fact]
    public void SubstitutionLosingExclusiveRouteIsRejectedThroughL1AndWitness()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        var countermeasure = new CountermeasureVariant("module.m3_test", "base_four", "welded_no_small_exclusive");
        var variations = new Dictionary<string, EdgeDef[]>
        {
            // Base: large={main,dry,latch}, small={main,dry,gap} -> 4 distinct, both exclusive.
            ["base_four"] =
            [
                SharedEdge("e1", "route.main"),
                SharedEdge("e2", "route.dry"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.gap"),
            ],
            // Substituted: gap removed. large={main,dry,latch}, small={main,dry} -> 3 distinct, >= 2 each, small lost exclusive!
            ["welded_no_small_exclusive"] =
            [
                SharedEdge("e1", "route.main"),
                SharedEdge("e2", "route.dry"),
                LargeEdge("e3", "route.latch"),
            ],
        };

        var (l1, _, _) = BuildSyntheticStage(variations, "base_four", countermeasures: [countermeasure]);
        var validator = new KilltestRouteLimitsValidator(l1, TwoBreedContext(), limits, [countermeasure]);

        LayoutDescriptor substituted = SingleSlotLayout("welded_no_small_exclusive");
        KilltestRouteLimitsReport report = validator.Evaluate(substituted);

        Assert.False(report.Passed);
        Assert.NotNull(report.BaselineL1Report);
        Assert.True(report.BaselineL1Report!.Passed);
        Assert.Equal(3, report.Coverage.DistinctRouteCount);
        Assert.Contains(report.L1Report.Issues, i => i.Code == "countermeasure.removes_exclusive_route" && i.SlotId == "corridor");
        Assert.Contains(report.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteLost && f.Body == SmallBreed);

        LayoutRejection? rejection = validator.Validate(substituted);
        Assert.NotNull(rejection);
        Assert.Equal("corridor", rejection!.SlotId);
        Assert.Equal("countermeasure.removes_exclusive_route: small", rejection.Reason);

        // When L1 exclusive check is off, RouteCoverageWitness still catches ExclusiveRouteLost as a LayoutRejection.
        var (l1NoExcl, _, _) = BuildSyntheticStage(variations, "base_four", exclusive: false, countermeasures: [countermeasure]);
        var witnessOnlyExcl = new KilltestRouteLimitsValidator(l1NoExcl, TwoBreedContext(), limits, [countermeasure]);
        LayoutRejection? coverageRejection = witnessOnlyExcl.Validate(substituted);
        Assert.NotNull(coverageRejection);
        Assert.Equal("m3.exclusive_route_lost: " + SmallBreed, coverageRejection!.Reason);

        // Explicit baseline comparison without countermeasure catalog produces the same ExclusiveRouteLost verdict.
        var explicitOnly = new KilltestRouteLimitsValidator(l1NoExcl, TwoBreedContext(), limits);
        KilltestRouteLimitsReport explicitReport = explicitOnly.Evaluate(substituted, SingleSlotLayout("base_four"));
        Assert.False(explicitReport.Passed);
        Assert.Contains(explicitReport.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteLost && f.Body == SmallBreed);
        Assert.Equal("m3.exclusive_route_lost: " + SmallBreed, explicitReport.ToRejection()!.Reason);
    }

    [Fact]
    public void GeneratorRejectsOverLimitCandidatesAndChecksReserveWithSameDelegate()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();

        // 1) Mixed pool: some seeds draw 5-route variation (rejected), redraws/retries hit 4-route variation (issued).
        var mixedVariations = new Dictionary<string, EdgeDef[]>
        {
            ["five"] =
            [
                SharedEdge("e1", "route.main"),
                LargeEdge("e2", "route.loft"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.dry"),
                SmallEdge("e5", "route.gap"),
            ],
            ["four"] =
            [
                SharedEdge("e1", "route.main"),
                SharedEdge("e2", "route.shared"),
                LargeEdge("e3", "route.latch"),
                SmallEdge("e4", "route.gap"),
            ],
        };
        var (l1Mixed, genMixed, _) = BuildSyntheticStage(mixedVariations, "four");
        var checkMixed = new KilltestRouteLimitsValidator(l1Mixed, TwoBreedContext(), limits);

        bool sawRejection = false;
        (LayoutDescriptor layout, int attempts, bool usedReserve) = genMixed.Generate(
            1,
            ContextHash,
            candidate =>
            {
                LayoutRejection? r = checkMixed.Validate(candidate);
                if (r != null) sawRejection = true;
                return r;
            });
        Assert.False(usedReserve);
        Assert.Equal("four", layout.Slots[0].VariationId);
        Assert.True(attempts >= 1);
        Assert.True(sawRejection || attempts == 1);

        // Force a seed where the first draw hits "five" so we verify rejection -> redraw -> pass.
        ulong seedHittingFiveFirst = Enumerable.Range(1, 50)
            .Select(i => (ulong)i)
            .First(seed =>
            {
                int rejects = 0;
                genMixed.Generate(seed, ContextHash, candidate =>
                {
                    LayoutRejection? r = checkMixed.Validate(candidate);
                    if (r != null) rejects++;
                    return r;
                });
                return rejects > 0;
            });
        var rejections = new List<string>();
        var issuedAfterRetry = genMixed.Generate(seedHittingFiveFirst, ContextHash, candidate =>
        {
            LayoutRejection? r = checkMixed.Validate(candidate);
            if (r != null) rejections.Add(r.Reason);
            return r;
        });
        Assert.False(issuedAfterRetry.UsedReserve);
        Assert.NotEmpty(rejections);
        Assert.All(rejections, r => Assert.Contains("m3.route_count_out_of_range", r, StringComparison.Ordinal));
        Assert.Equal("four", issuedAfterRetry.Layout.Slots[0].VariationId);

        // 2) Invalid reserve (all candidates and reserve have 5 routes): generator checks reserve with same delegate and throws.
        var (l1BadReserve, genBadReserve, _) = BuildSyntheticStage(
            new Dictionary<string, EdgeDef[]> { ["five"] = mixedVariations["five"] },
            "five");
        var checkBadReserve = new KilltestRouteLimitsValidator(l1BadReserve, TwoBreedContext(), limits);
        var ex = Assert.Throws<LayoutGenerationException>(() => genBadReserve.Generate(1, ContextHash, checkBadReserve.Validate));
        Assert.Contains("Reserve layout: m3.route_count_out_of_range: 5", ex.Message, StringComparison.Ordinal);

        // Verify reserve acceptance path: 32 variations (31 with 5 routes, 1 reserve with 4 routes) so a seed
        // exhausts 16 stage draws via m3.route_count_out_of_range and validates the reserve with the same delegate.
        var (reserveLayout, reserveAttempts, reserveUsed, reserveValidator) = RunReserveFallbackVerification(limits);
        Assert.True(reserveUsed);
        Assert.Equal(17, reserveAttempts);
        Assert.Equal("v00_four", reserveLayout.Slots[0].VariationId);
        Assert.Null(reserveValidator.Validate(reserveLayout));
    }

    private static (LayoutDescriptor Layout, int Attempts, bool UsedReserve, KilltestRouteLimitsValidator Validator) RunReserveFallbackVerification(KilltestRouteLimits limits)
    {
        var nodes = new[] { new NodeDef("in"), new NodeDef("out") };
        var keyPoints = new[]
        {
            new KeyPointDef("kp_in", "in", "spawn"),
            new KeyPointDef("kp_out", "out", "exit"),
            new KeyPointDef("post", "in", "guard_post"),
        };
        var guardVisibility = new[] { new GuardVisibilityDef("post", ["kp_in", "kp_out"]) };

        EdgeDef[] fourEdges =
        [
            SharedEdge("e1", "route.main"), SharedEdge("e2", "route.shared"),
            LargeEdge("e3", "route.latch"), SmallEdge("e4", "route.gap")
        ];
        EdgeDef[] fiveEdges =
        [
            SharedEdge("e1", "route.main"), LargeEdge("e2", "route.loft"), LargeEdge("e3", "route.latch"),
            SmallEdge("e4", "route.dry"), SmallEdge("e5", "route.gap")
        ];

        var variations = new List<VariationDef>
        {
            new("v00_four", [0], nodes, fourEdges, keyPoints, guardVisibility)
        };
        var candidates = new List<SlotPlacement>
        {
            new("corridor", "module.m3_test", "v00_four", 0)
        };
        for (int i = 1; i <= 31; i++)
        {
            string id = $"v{i:00}_five";
            variations.Add(new VariationDef(id, [0], nodes, fiveEdges, keyPoints, guardVisibility));
            candidates.Add(new SlotPlacement("corridor", "module.m3_test", id, 0));
        }

        var module = new ModuleDef("module.m3_test", default, default, Array.Empty<SocketDef>(), variations);
        var skeleton = new SkeletonDef("stage.m3_test", "corridor", "corridor",
            [new SkeletonSlotDef("corridor", ["module.m3_test"], default, 0)], Array.Empty<SkeletonConnectionDef>());
        var l1 = new LevelValidatorL1(skeleton, [module], DefaultL1Rules());
        var validator = new KilltestRouteLimitsValidator(l1, TwoBreedContext(), limits);
        var reserve = new[] { new SlotPlacement("corridor", "module.m3_test", "v00_four", 0) };
        var generator = new LayoutGenerator("stage.m3_test", ContentVersion, candidates, reserve);

        for (ulong seed = 1; seed <= 100; seed++)
        {
            int seenRejections = 0;
            var result = generator.Generate(seed, ContextHash, candidate =>
            {
                LayoutRejection? r = validator.Validate(candidate);
                if (r != null) seenRejections++;
                return r;
            });
            if (result.UsedReserve && seenRejections == 16)
            {
                return (result.Layout, result.Attempts, result.UsedReserve, validator);
            }
        }

        throw new InvalidOperationException("No seed triggered reserve fallback within 100 attempts.");
    }

    [Fact]
    public void RealStageOneCatalogReportsEightActualRoutesAndRejectsOverM3MaxWhileM2StaysUnrestricted()
    {
        KilltestRouteLimits limits = LoadLimitsFromTunables();
        var fixture = new ValidatorL1Tests.Fixture();
        CountermeasureVariant[] countermeasures = ValidatorL1Tests.Countermeasures();
        var m3Validator = new KilltestRouteLimitsValidator(fixture.Validator(), fixture.Ctx(), limits, countermeasures);

        LayoutDescriptor realLayout = fixture.Layout(seed: 1);
        KilltestRouteLimitsReport report = m3Validator.Evaluate(realLayout);

        output.WriteLine($"stage1 distinct mandatory routes = {report.Coverage.DistinctRouteCount}, " +
            $"limits = [{limits.RoutesMin}, {limits.RoutesMax}]");

        // Real stage1 catalog passes L1, has 8 distinct routeIds on edges (not truncated to 4), and fails M3 max (4).
        Assert.True(report.L1Report.Passed);
        Assert.Equal(8, report.Coverage.DistinctRouteCount);
        Assert.False(report.Passed);
        Assert.Single(report.Coverage.Failures, f => f.Kind == RouteCoverageFailureKind.RouteCountOutOfRange);

        LayoutRejection? rejection = m3Validator.Validate(realLayout);
        Assert.NotNull(rejection);
        Assert.Null(rejection!.SlotId);
        Assert.Equal("m3.route_count_out_of_range: 8 distinct mandatory routes outside [3, 4]", rejection.Reason);

        // Generator path on real stage1 with M3 limits rejects candidates and reserve alike.
        var skeletonJson = fixture.Skeleton;
        var modulesDict = fixture.Modules.Values.ToDictionary(
            m => m["id"]!.GetValue<string>(),
            m => m["variations"]!.AsArray()
                .Select(v => (
                    v!["variationId"]!.GetValue<string>(),
                    v["allowedRotations"]!.AsArray().Select(r => r!.GetValue<int>()).ToArray()))
                .ToArray());
        var skeletonSlots = skeletonJson["slots"]!.AsArray().Select(s => (
            s!["slotId"]!.GetValue<string>(),
            s["rotation"]!.GetValue<int>(),
            s["allowedModuleIds"]!.AsArray().Select(x => x!.GetValue<string>()).ToArray()));
        var reserveSlots = fixture.Reserve["slots"]!.AsArray().Select(s => new SlotPlacement(
            s!["slotId"]!.GetValue<string>(),
            s["moduleId"]!.GetValue<string>(),
            s["variationId"]!.GetValue<string>(),
            s["rotation"]!.GetValue<int>()));
        var generator = LayoutGenerator.FromSkeleton(
            skeletonJson["stageId"]!.GetValue<string>(),
            ContentVersion,
            skeletonSlots,
            modulesDict,
            reserveSlots,
            excludedFromBasePool: countermeasures.Select(c => (c.ModuleId, c.ReplacementVariationId)));

        var ex = Assert.Throws<LayoutGenerationException>(() => generator.Generate(1, ContextHash, m3Validator.Validate));
        Assert.Contains("8 distinct mandatory routes outside [3, 4]", ex.Message, StringComparison.Ordinal);

        // M2 global probe (T0Content / StageCatalog) must remain unrestricted and keep issuing stage.farm_1.
        T0Session m2Session = T0Content.Session(1);
        T0World m2World = m2Session.Load(T0Content.StageId);
        Assert.NotNull(m2World);
        Assert.Equal(T0Content.StageId, m2Session.Layout!.StageId);
        Assert.Null(m2Session.Validate().Rejection);
    }
}
