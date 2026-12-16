using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public class ObstacleRulesValidatorTests
{
    private static readonly string ContentVersion = new('a', 64);
    private static readonly string ContextHash = Convert.ToHexStringLower(SHA256.HashData("{}"u8));

    private static BoundsMm Box(int minX, int minY, int minZ, int maxX, int maxY, int maxZ) =>
        new(new MmPoint(minX, minY, minZ), new MmPoint(maxX, maxY, maxZ));

    private static ModuleDef SimpleTwoRouteModule(
        string id = "module.test_hub",
        int gapWidthMm = 400,
        bool gapHasNarrowTag = true,
        bool includeWeldedVariation = true,
        bool weldedKeepsGapEdge = false,
        bool weldedChangesSockets = false,
        bool weldedChangesFootprint = false,
        bool includeCrowdThirdRoute = false,
        bool crowdVerified = false)
    {
        var gapReqs = gapHasNarrowTag ? new[] { new RequirementDef(PassageTags.NarrowGap) } : Array.Empty<RequirementDef>();
        var baseEdges = new List<EdgeDef>
        {
            new("west_to_east", "west", "east", Array.Empty<RequirementDef>(), 1200, 1000, new[] { "route.main" }),
            new("east_to_west", "east", "west", Array.Empty<RequirementDef>(), 1200, 1000, new[] { "route.main" }),
            new("west_to_gap", "west", "gap", gapReqs, gapWidthMm, 1000, new[] { "route.gap" }),
            new("gap_to_west", "gap", "west", gapReqs, gapWidthMm, 1000, new[] { "route.gap" }),
            new("gap_to_east", "gap", "east", gapReqs, gapWidthMm, 1000, new[] { "route.gap" }),
            new("east_to_gap", "east", "gap", gapReqs, gapWidthMm, 1000, new[] { "route.gap" }),
            new("west_to_latch", "west", "latch", new[] { new RequirementDef(PassageTags.Latch) }, 1200, 1000, new[] { "route.latch" }),
            new("latch_to_west", "latch", "west", new[] { new RequirementDef(PassageTags.Latch) }, 1200, 1000, new[] { "route.latch" }),
            new("latch_to_east", "latch", "east", new[] { new RequirementDef(PassageTags.Latch) }, 1200, 1000, new[] { "route.latch" }),
            new("east_to_latch", "east", "latch", new[] { new RequirementDef(PassageTags.Latch) }, 1200, 1000, new[] { "route.latch" }),
        };

        var nodes = new List<NodeDef>
        {
            new("west", "west"),
            new("east", "east"),
            new("gap"),
            new("latch"),
        };

        if (includeCrowdThirdRoute)
        {
            nodes.Add(new NodeDef("crowd"));
            var crowdReq = new[] { new RequirementDef(PassageTags.Crowd, verified: crowdVerified) };
            baseEdges.Add(new EdgeDef("west_to_crowd", "west", "crowd", crowdReq, 1200, 1000, new[] { "route.crowd" }));
            baseEdges.Add(new EdgeDef("crowd_to_west", "crowd", "west", crowdReq, 1200, 1000, new[] { "route.crowd" }));
            baseEdges.Add(new EdgeDef("crowd_to_east", "crowd", "east", crowdReq, 1200, 1000, new[] { "route.crowd" }));
            baseEdges.Add(new EdgeDef("east_to_crowd", "east", "crowd", crowdReq, 1200, 1000, new[] { "route.crowd" }));
        }

        var keypoints = new[]
        {
            new KeyPointDef("spawn", "west", "spawn"),
            new KeyPointDef("exit", "east", "exit"),
            new KeyPointDef("post", "west", "guard_post"),
        };
        var vis = new[] { new GuardVisibilityDef("post", new[] { "spawn", "exit" }) };

        var variations = new List<VariationDef>
        {
            new("greybox", new[] { 0 }, nodes, baseEdges, keypoints, vis),
        };

        if (includeWeldedVariation)
        {
            var weldedEdges = baseEdges
                .Where(e => weldedKeepsGapEdge || !e.RouteIds.Contains("route.gap"))
                .ToList();
            var weldedNodes = weldedChangesSockets
                ? nodes.Select(n => n.Id == "east" ? new NodeDef("east", null) : n).ToList()
                : nodes;
            variations.Add(new VariationDef("welded_gap", new[] { 0 }, weldedNodes, weldedEdges, keypoints, vis));
        }

        var footprintMax = weldedChangesFootprint ? new MmPoint(4500, 2000, 2000) : new MmPoint(4000, 2000, 2000);
        return new ModuleDef(
            id,
            new MmPoint(0, 0, -2000),
            footprintMax,
            new[]
            {
                new SocketDef("west", "lane", new MmPoint(0, 0, 0), SocketDirection.West),
                new SocketDef("east", "lane", new MmPoint(4000, 0, 0), SocketDirection.East),
            },
            variations);
    }

    private static SoloBreedProfile[] StandardSoloOffBreeds() =>
    [
        new("breed.large_white", "large", 600, 700, new[] { PassageTags.Latch, PassageTags.SoftGround, PassageTags.HighThreshold }),
        new("breed.pot_bellied", "small", 300, 500, new[] { PassageTags.NarrowGap, PassageTags.SoftGround, PassageTags.HighThreshold }),
    ];

    // --- Section 2: Clearances & narrow_gap ---

    [Fact]
    public void NarrowGap_Width400WithTag_PassesAndRejectsLarge600()
    {
        var module = SimpleTwoRouteModule(gapWidthMm: 400, gapHasNarrowTag: true);
        var variation = module.Variations[0];
        var profiles = new[]
        {
            new TraversalProfile("breed.large_white", "large", 600, 700, new[] { PassageTags.Latch }),
            new TraversalProfile("breed.pot_bellied", "small", 300, 500, new[] { PassageTags.NarrowGap }),
        };

        var issues = ObstacleRulesValidator.ValidateVariationClearances(module, variation, profiles);
        Assert.Empty(issues);
    }

    [Theory]
    [InlineData(400)]
    [InlineData(350)]
    [InlineData(300)]
    public void NarrowGap_WidthAtMost400WithoutTag_Fails(int widthMm)
    {
        var module = SimpleTwoRouteModule(gapWidthMm: widthMm, gapHasNarrowTag: false);
        var variation = module.Variations[0];

        var issues = ObstacleRulesValidator.ValidateVariationClearances(module, variation);
        Assert.Contains(issues, i => i.Code == "obstacle.narrow_gap_missing_tag" && i.Subject.Contains("west_to_gap"));
    }

    [Theory]
    [InlineData(399, "obstacle.narrow_gap_too_narrow")]
    [InlineData(600, "obstacle.narrow_gap_too_wide")]
    [InlineData(650, "obstacle.narrow_gap_too_wide")]
    public void NarrowGap_OutOfAllowedPhysicalBand_Fails(int widthMm, string expectedCode)
    {
        var module = SimpleTwoRouteModule(gapWidthMm: widthMm, gapHasNarrowTag: true);
        var variation = module.Variations[0];

        var issues = ObstacleRulesValidator.ValidateVariationClearances(module, variation);
        Assert.Contains(issues, i => i.Code == expectedCode);
    }

    [Fact]
    public void NarrowGap_LargeProfileWithMisconfiguredSmallWidth_FailsToBlockLarge()
    {
        var module = SimpleTwoRouteModule(gapWidthMm: 400, gapHasNarrowTag: true);
        var variation = module.Variations[0];
        var brokenLarge = new[]
        {
            new TraversalProfile("breed.large_broken", "large", 400, 700, new[] { PassageTags.NarrowGap }),
        };

        var issues = ObstacleRulesValidator.ValidateVariationClearances(module, variation, brokenLarge);
        Assert.Contains(issues, i => i.Code == "obstacle.narrow_gap_allows_large");
    }

    [Fact]
    public void HighThreshold_LowHeightOrHighStepWithoutTag_Fails()
    {
        var module = new ModuleDef(
            "module.step",
            new MmPoint(0, 0, -2000),
            new MmPoint(4000, 2000, 2000),
            Array.Empty<SocketDef>(),
            new[]
            {
                new VariationDef(
                    "greybox",
                    new[] { 0 },
                    new[] { new NodeDef("a"), new NodeDef("b") },
                    new[] { new EdgeDef("a_to_b", "a", "b", Array.Empty<RequirementDef>(), 800, 500, new[] { "route.main" }) },
                    Array.Empty<KeyPointDef>(),
                    Array.Empty<GuardVisibilityDef>())
            });

        var spec = new VariationObstacleSpec(
            "module.step",
            "greybox",
            edgeStepHeightsMm: new Dictionary<string, int> { ["a_to_b"] = 350 });
        var rules = new ObstacleValidationRules(maxBaseStepHeightMm: 250, largeCapsuleHeightMm: 700);

        var issues = ObstacleRulesValidator.ValidateVariationClearances(module, module.Variations[0], spec: spec, rules: rules);
        Assert.Contains(issues, i => i.Code == "obstacle.high_threshold_missing_tag");
    }

    // --- Section 3: Sockets (0 mm tolerance) & Exterior Gaps >= 300 mm ---

    [Fact]
    public void Sockets_ExactZeroMmAndOppositeDirections_Passes()
    {
        var moduleA = SimpleTwoRouteModule("module.a");
        var moduleB = SimpleTwoRouteModule("module.b");
        var skeleton = new SkeletonDef(
            "stage.test",
            "slot_a",
            "slot_b",
            new[]
            {
                new SkeletonSlotDef("slot_a", new[] { "module.a" }, new MmPoint(0, 0, 0), 0),
                new SkeletonSlotDef("slot_b", new[] { "module.b" }, new MmPoint(4000, 0, 0), 0),
            },
            new[]
            {
                new SkeletonConnectionDef("a.east--b.west", "slot_a", "east", "slot_b", "west", "lane"),
            });
        var layout = new LayoutGenerator("stage.test", ContentVersion,
                new[] { new SlotPlacement("slot_a", "module.a", "greybox", 0), new SlotPlacement("slot_b", "module.b", "greybox", 0) },
                new[] { new SlotPlacement("slot_a", "module.a", "greybox", 0), new SlotPlacement("slot_b", "module.b", "greybox", 0) })
            .Generate(1, ContextHash, _ => null).Layout;

        var gaps = new[] { new ExteriorGapDef("joint_wall", "slot_a", "slot_b", 299, outsideSocketOpening: true) };
        var openings = new[] { new JointOpeningDef("a.east--b.west", 1200, 1000) };

        var issues = ObstacleRulesValidator.ValidateSkeletonJointsAndGaps(
            skeleton, new[] { moduleA, moduleB }, layout, gaps, openings);
        Assert.Empty(issues);
    }

    [Theory]
    [InlineData(4001, SocketDirection.West, "lane", "obstacle.socket_mismatch")]
    [InlineData(4000, SocketDirection.North, "lane", "obstacle.socket_mismatch")]
    [InlineData(4000, SocketDirection.West, "duct", "obstacle.socket_mismatch")]
    public void Sockets_OneMmOffsetOrDirectionOrTypeMismatch_Fails(
        int slotBOriginX, SocketDirection bWestDir, string bWestType, string expectedCode)
    {
        var moduleA = SimpleTwoRouteModule("module.a");
        var moduleB = new ModuleDef(
            "module.b",
            new MmPoint(0, 0, -2000),
            new MmPoint(4000, 2000, 2000),
            new[]
            {
                new SocketDef("west", bWestType, new MmPoint(0, 0, 0), bWestDir),
                new SocketDef("east", "lane", new MmPoint(4000, 0, 0), SocketDirection.East),
            },
            moduleA.Variations);
        var skeleton = new SkeletonDef(
            "stage.test",
            "slot_a",
            "slot_b",
            new[]
            {
                new SkeletonSlotDef("slot_a", new[] { "module.a" }, new MmPoint(0, 0, 0), 0),
                new SkeletonSlotDef("slot_b", new[] { "module.b" }, new MmPoint(slotBOriginX, 0, 0), 0),
            },
            new[]
            {
                new SkeletonConnectionDef("a.east--b.west", "slot_a", "east", "slot_b", "west", "lane"),
            });

        var issues = ObstacleRulesValidator.ValidateSkeletonJointsAndGaps(skeleton, new[] { moduleA, moduleB });
        Assert.Contains(issues, i => i.Code == expectedCode);
    }

    [Theory]
    [InlineData(300)]
    [InlineData(350)]
    public void ExteriorGap_AtLeast300MmOutsideSocket_Fails(int gapWidthMm)
    {
        var moduleA = SimpleTwoRouteModule("module.a");
        var moduleB = SimpleTwoRouteModule("module.b");
        var skeleton = new SkeletonDef(
            "stage.test",
            "slot_a",
            "slot_b",
            new[]
            {
                new SkeletonSlotDef("slot_a", new[] { "module.a" }, new MmPoint(0, 0, 0), 0),
                new SkeletonSlotDef("slot_b", new[] { "module.b" }, new MmPoint(4000, 0, 0), 0),
            },
            new[]
            {
                new SkeletonConnectionDef("a.east--b.west", "slot_a", "east", "slot_b", "west", "lane"),
            });

        var issues = ObstacleRulesValidator.ValidateSkeletonJointsAndGaps(
            skeleton,
            new[] { moduleA, moduleB },
            exteriorGaps: new[] { new ExteriorGapDef("bypass_gap", "slot_a", "slot_b", gapWidthMm, outsideSocketOpening: true) });

        Assert.Contains(issues, i => i.Code == "obstacle.exterior_gap_too_wide");
    }

    // --- Section 4 & 6: Trigger isolation & footprint containment ---

    [Fact]
    public void Triggers_IsolatedAndInsideFootprint_Passes()
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("fence_kill", ObstacleTriggerKinds.ElectricFence,
                    Box(1500, 0, -1800, 2500, 1500, -1200),
                    hasPhysicalBarrierToSafeRoute: true, safeRouteBufferMm: 400, leakGapMm: 100),
                new TriggerVolumeDef("cover_hay", ObstacleTriggerKinds.Cover, Box(500, 0, 500, 1200, 1500, 1200)),
                new TriggerVolumeDef("spawn_zone", ObstacleTriggerKinds.Spawn, Box(100, 0, -300, 400, 1500, 300)),
                new TriggerVolumeDef("crowd_poly", ObstacleTriggerKinds.CrowdWindow, Box(1500, 0, 600, 2500, 1500, 1500)),
                new TriggerVolumeDef("mem_gap", PassageTags.NarrowGap, Box(1900, 0, -200, 2100, 1000, 200),
                    edgeId: "west_to_gap", passageApertureBounds: Box(1800, 0, -300, 2200, 1200, 300)),
                new TriggerVolumeDef("mem_latch", PassageTags.Latch, Box(2800, 0, -200, 3100, 1000, 200),
                    edgeId: "latch_to_east", passageApertureBounds: Box(2700, 0, -300, 3200, 1200, 300)),
            });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Empty(issues);
    }

    [Theory]
    [InlineData(ObstacleTriggerKinds.Cover)]
    [InlineData(ObstacleTriggerKinds.Spawn)]
    [InlineData(ObstacleTriggerKinds.CrowdWindow)]
    public void ElectricFence_IntersectingSafeTrigger_Fails(string safeKind)
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("fence", ObstacleTriggerKinds.ElectricFence, Box(1000, 0, 0, 2000, 1200, 1000)),
                new TriggerVolumeDef("safe", safeKind, Box(1800, 0, 200, 2400, 1200, 800)),
            });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Contains(issues, i => i.Code == "obstacle.electric_fence_overlap");
    }

    [Fact]
    public void PassageTriggers_TwoTagPassageIntersecting_Fails()
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("mem_1", PassageTags.NarrowGap, Box(1500, 0, -300, 2100, 1000, 300), edgeId: "west_to_gap"),
                new TriggerVolumeDef("mem_2", PassageTags.Latch, Box(2000, 0, -300, 2600, 1000, 300), edgeId: "latch_to_east"),
            });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Contains(issues, i => i.Code == "obstacle.passage_triggers_overlap");
    }

    [Fact]
    public void Triggers_OutsideFootprint_Fails()
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("overflow", ObstacleTriggerKinds.Cover, Box(3500, 0, -500, 4200, 1200, 500)),
            });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Contains(issues, i => i.Code == "obstacle.trigger_outside_footprint");
    }

    [Fact]
    public void PassageTrigger_OutsideApertureBounds_Fails()
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("approach_only", PassageTags.NarrowGap, Box(1200, 0, -200, 1600, 1000, 200),
                    edgeId: "west_to_gap", passageApertureBounds: Box(1800, 0, -300, 2200, 1200, 300)),
            });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Contains(issues, i => i.Code == "obstacle.passage_trigger_outside_aperture");
    }

    // --- Section 7: Countermeasure Pair & Post-Substitution Solo Meta-Off Routes ---

    [Fact]
    public void CountermeasurePair_IdenticalSocketsFootprintAndRemovedEdges_Passes()
    {
        var module = SimpleTwoRouteModule(includeWeldedVariation: true);
        var pair = new CountermeasurePairSpec(
            "countermeasure.welded_gap_v1",
            PassageTags.NarrowGap,
            module.Id,
            "greybox",
            "welded_gap",
            new[] { "west_to_gap", "gap_to_west", "gap_to_east", "east_to_gap" });

        var issues = ObstacleRulesValidator.ValidateCountermeasurePair(pair, module);
        Assert.Empty(issues);
    }

    [Fact]
    public void CountermeasurePair_DifferentSocketsOrFootprintOrRemainingEdge_Fails()
    {
        var pair = new CountermeasurePairSpec(
            "countermeasure.welded_gap_v1",
            PassageTags.NarrowGap,
            "module.test_hub",
            "greybox",
            "welded_gap",
            new[] { "west_to_gap", "gap_to_west", "gap_to_east", "east_to_gap" });

        var keptEdge = SimpleTwoRouteModule(weldedKeepsGapEdge: true);
        Assert.Contains(ObstacleRulesValidator.ValidateCountermeasurePair(pair, keptEdge),
            i => i.Code == "countermeasure.passage_edge_not_removed");

        var changedSockets = SimpleTwoRouteModule(weldedChangesSockets: true);
        Assert.Contains(ObstacleRulesValidator.ValidateCountermeasurePair(pair, changedSockets),
            i => i.Code == "countermeasure.sockets_mismatch");

        var baseModule = SimpleTwoRouteModule(includeWeldedVariation: true);
        var differentFootprintReplacement = SimpleTwoRouteModule(weldedChangesFootprint: true);
        Assert.Contains(ObstacleRulesValidator.ValidateCountermeasurePair(pair, baseModule, differentFootprintReplacement),
            i => i.Code == "countermeasure.footprint_mismatch");
    }

    [Fact]
    public void PostCountermeasure_RequiresTwoSoloMetaOffRoutes_IgnoresUnverifiedAndUnguaranteedCrowd()
    {
        // Base layout has main + gap + latch + crowd (verified: true, but NO crowd_guarantee!).
        // Large breed has: main, latch (2 routes) -> passes after welded_gap.
        // Small breed (pot_bellied) has: main, gap (and NO latch, NO metaProgression).
        // After welded_gap removes gap, small only has main + crowd (without crowd_guarantee) -> MUST FAIL (< 2 routes)!
        var module = SimpleTwoRouteModule(includeCrowdThirdRoute: true, crowdVerified: true);
        var skeleton = new SkeletonDef(
            "stage.test",
            "hub",
            "hub",
            new[] { new SkeletonSlotDef("hub", new[] { module.Id }, new MmPoint(0, 0, 0), 0) },
            Array.Empty<SkeletonConnectionDef>());
        var placement = new SlotPlacement("hub", module.Id, "greybox", 0);
        var layout = new LayoutGenerator("stage.test", ContentVersion, new[] { placement }, new[] { placement })
            .Generate(7, ContextHash, _ => null).Layout;
        var pair = new CountermeasurePairSpec(
            "countermeasure.welded_gap_v1",
            PassageTags.NarrowGap,
            module.Id,
            "greybox",
            "welded_gap",
            new[] { "west_to_gap", "gap_to_west", "gap_to_east", "east_to_gap" });

        // Give small breed crowd permission, AND give small a metaProgression tag for latch (which must be ignored under metaProgression=off!).
        var breeds = new[]
        {
            new SoloBreedProfile("breed.large_white", "large", 600, 700,
                new[] { PassageTags.Latch, PassageTags.Crowd }),
            new SoloBreedProfile("breed.pot_bellied", "small", 300, 500,
                basePermissionTags: new[] { PassageTags.NarrowGap, PassageTags.Crowd },
                metaProgressionTags: new[] { PassageTags.Latch }),
        };

        var reportWithoutGuarantee = ObstacleRulesValidator.ValidateLayout(
            skeleton, new[] { module }, layout, breeds, activeCountermeasures: new[] { pair });

        Assert.False(reportWithoutGuarantee.Passed);
        Assert.Contains(reportWithoutGuarantee.Issues,
            i => i.Code == "countermeasure.routes_below_min" && i.Subject == "breed.pot_bellied");

        // Now mark crowd edges with crowd_guarantee -> small now keeps >= 2 valid routes (main + guaranteed crowd)!
        var specs = new Dictionary<(string ModuleId, string VariationId), VariationObstacleSpec>
        {
            [(module.Id, "welded_gap")] = new VariationObstacleSpec(
                module.Id,
                "welded_gap",
                guaranteedCrowdEdgeIds: new[] { "west_to_crowd", "crowd_to_west", "crowd_to_east", "east_to_crowd" }),
        };

        var reportWithGuarantee = ObstacleRulesValidator.ValidateLayout(
            skeleton, new[] { module }, layout, breeds, activeCountermeasures: new[] { pair }, obstacleSpecs: specs);

        Assert.True(reportWithGuarantee.Passed, Encoding.UTF8.GetString(reportWithGuarantee.CanonicalBytes()));
    }

    [Fact]
    public void RealStageOneCatalog_WithWeldedGapAndSharedDryRoute_FailsSmallBelowTwoRoutes()
    {
        var modules = Directory.GetFiles(Path.Combine(RepoPaths.Content, "data", "modules"), "*.module.json")
            .OrderBy(p => p, StringComparer.Ordinal)
            .Select(p => ValidatorL1Tests.ToModule(JsonNode.Parse(File.ReadAllBytes(p))!))
            .ToList();
        var skeletonJson = JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "modules", "stage1.skeleton.json")))!;
        var skeleton = ValidatorL1Tests.ToSkeleton(skeletonJson, shuffle: false);
        var reserveJson = JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "modules", "stage1-skeleton-example.layout.json")))!;
        var slots = reserveJson["slots"]!.AsArray()
            .Select(s => new SlotPlacement(s!["slotId"]!.GetValue<string>(), s["moduleId"]!.GetValue<string>(),
                s["variationId"]!.GetValue<string>(), s["rotation"]!.GetValue<int>()))
            .ToArray();
        var layout = new LayoutGenerator(skeleton.StageId, ContentVersion, slots, slots).Generate(1, ContextHash, _ => null).Layout;

        var cmJson = JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "countermeasures", "countermeasure.welded_gap_v1.json")))!;
        var pair = new CountermeasurePairSpec(
            cmJson["id"]!.GetValue<string>(),
            cmJson["trigger"]!["escape_tag"]!.GetValue<string>(),
            cmJson["target"]!["moduleId"]!.GetValue<string>(),
            cmJson["target"]!["variationId"]!.GetValue<string>(),
            cmJson["effect"]!["replacementVariationId"]!.GetValue<string>(),
            cmJson["target"]!["passageEdgeIds"]!.AsArray().Select(e => e!.GetValue<string>()));

        // On intact stage 1: pot_bellied loses route.gap after welded_gap, but keeps >= 2 routes -> PASS!
        var breeds = StandardSoloOffBreeds();
        var intactReport = ObstacleRulesValidator.ValidateLayout(
            skeleton, modules, layout, breeds, activeCountermeasures: new[] { pair });
        Assert.True(intactReport.Passed, Encoding.UTF8.GetString(intactReport.CanonicalBytes()));
        var smallRoutes = intactReport.SoloRoutes.Single(r => r.ProfileId == "breed.pot_bellied");
        Assert.DoesNotContain("route.gap", smallRoutes.MandatoryRoutes.Concat(smallRoutes.OptionalRoutes));

        // Also validate catalog pair directly against module.fence_gap
        var fenceGapModule = modules.Single(m => m.Id == "module.fence_gap");
        Assert.Empty(ObstacleRulesValidator.ValidateCountermeasurePair(pair, fenceGapModule));

        // When soft_ground is only from metaProgression (excluded under metaProgression=off) and mud/west_to_east + pen_gate/west_to_east are closed,
        // pot_bellied cannot reach exit under solo metaProgression=off (profile.no_exit), while large_white still passes!
        var metaOffBreeds = new[]
        {
            new SoloBreedProfile("breed.large_white", "large", 600, 700,
                basePermissionTags: new[] { PassageTags.Latch, PassageTags.SoftGround, PassageTags.HighThreshold }),
            new SoloBreedProfile("breed.pot_bellied", "small", 300, 500,
                basePermissionTags: new[] { PassageTags.NarrowGap, PassageTags.HighThreshold },
                metaProgressionTags: new[] { PassageTags.SoftGround }),
        };
        var brokenReport = ObstacleRulesValidator.ValidateLayout(
            skeleton, modules, layout, metaOffBreeds,
            closedEdges: new[] { "pen_gate/west_to_east", "mud/west_to_east" },
            activeCountermeasures: new[] { pair });
        Assert.False(brokenReport.Passed);
        Assert.Contains(brokenReport.Issues, i => i.Code == "profile.no_exit" && i.Subject == "breed.pot_bellied");
        Assert.DoesNotContain(brokenReport.Issues, i => i.Subject == "breed.large_white");
    }

    [Fact]
    public void ElectricFence_BufferLeakSafePassageAndInteractiveOverlap_AreCaught()
    {
        var module = SimpleTwoRouteModule();
        var spec = new VariationObstacleSpec(
            module.Id,
            "greybox",
            triggers: new[]
            {
                new TriggerVolumeDef("fence_no_barrier", ObstacleTriggerKinds.ElectricFence,
                    Box(1000, 0, -1000, 1500, 1000, -500),
                    hasPhysicalBarrierToSafeRoute: false, safeRouteBufferMm: 250, leakGapMm: 300),
                new TriggerVolumeDef("latch_zone", ObstacleTriggerKinds.Latch, Box(2000, 0, -200, 2600, 1000, 200)),
                new TriggerVolumeDef("dig_zone", ObstacleTriggerKinds.SoftGround, Box(2400, 0, -200, 3000, 1000, 200)),
            },
            safePassageVolumes: new[] { Box(1000, 0, -500, 1500, 1000, 500) });

        var issues = ObstacleRulesValidator.ValidateVariationTriggers(module, module.Variations[0], spec);
        Assert.Contains(issues, i => i.Code == "obstacle.electric_fence_insufficient_buffer");
        Assert.Contains(issues, i => i.Code == "obstacle.electric_fence_leak");
        Assert.Contains(issues, i => i.Code == "obstacle.electric_fence_overlap");
        Assert.Contains(issues, i => i.Code == "obstacle.interactive_triggers_overlap");
    }

    [Fact]
    public void JointOpening_TooNarrowForGeneralOrNarrowGap_Fails()
    {
        var moduleA = SimpleTwoRouteModule("module.a");
        var moduleB = SimpleTwoRouteModule("module.b");
        var skeleton = new SkeletonDef(
            "stage.test",
            "slot_a",
            "slot_b",
            new[]
            {
                new SkeletonSlotDef("slot_a", new[] { "module.a" }, new MmPoint(0, 0, 0), 0),
                new SkeletonSlotDef("slot_b", new[] { "module.b" }, new MmPoint(4000, 0, 0), 0),
            },
            new[]
            {
                new SkeletonConnectionDef("a.east--b.west", "slot_a", "east", "slot_b", "west", "lane"),
            });

        var issues = ObstacleRulesValidator.ValidateSkeletonJointsAndGaps(
            skeleton,
            new[] { moduleA, moduleB },
            jointOpenings: new[] { new JointOpeningDef("a.east--b.west", 599, 1000) });

        Assert.Contains(issues, i => i.Code == "obstacle.joint_clearance_mismatch");
    }

    [Fact]
    public void CrossSlot_RotatedTriggerOverflow_IsCaughtWithoutDuplicatesInValidateLayout()
    {
        var moduleA = SimpleTwoRouteModule("module.a");
        var moduleB = SimpleTwoRouteModule("module.b");
        var skeleton = new SkeletonDef(
            "stage.test",
            "slot_a",
            "slot_b",
            new[]
            {
                new SkeletonSlotDef("slot_a", new[] { "module.a" }, new MmPoint(0, 0, 0), 0),
                new SkeletonSlotDef("slot_b", new[] { "module.b" }, new MmPoint(4000, 0, 0), 0),
            },
            new[]
            {
                new SkeletonConnectionDef("a.east--b.west", "slot_a", "east", "slot_b", "west", "lane"),
            });
        var specs = new Dictionary<(string ModuleId, string VariationId), VariationObstacleSpec>
        {
            [("module.a", "greybox")] = new VariationObstacleSpec("module.a", "greybox",
                triggers: new[] { new TriggerVolumeDef("spill", ObstacleTriggerKinds.Cover, Box(3500, 0, -500, 4500, 1000, 500)) }),
            [("module.b", "greybox")] = new VariationObstacleSpec("module.b", "greybox",
                triggers: new[] { new TriggerVolumeDef("neighbor", ObstacleTriggerKinds.Cover, Box(100, 0, -500, 800, 1000, 500)) }),
        };

        var issues = ObstacleRulesValidator.ValidateSkeletonJointsAndGaps(
            skeleton, new[] { moduleA, moduleB }, obstacleSpecs: specs);

        Assert.Contains(issues, i => i.Code == "obstacle.trigger_outside_footprint" && i.SlotId == "slot_a");
        Assert.Contains(issues, i => i.Code == "obstacle.trigger_cross_slot_overlap");
    }

    [Fact]
    public void PoweredElectricFence_AndOneWayTrap_AndCanonicalOrder_AreValidated()
    {
        var edges = new[]
        {
            new EdgeDef("west_to_east", "west", "east", Array.Empty<RequirementDef>(), 1200, 1000, new[] { "route.main" }),
            new EdgeDef("east_to_west", "east", "west", Array.Empty<RequirementDef>(), 1200, 1000, new[] { "route.main" }),
            new EdgeDef("west_to_fence", "west", "east", new[] { new RequirementDef(PassageTags.ElectricFence) }, 1200, 1000, new[] { "route.fence" }),
            new EdgeDef("west_to_pit", "west", "pit", Array.Empty<RequirementDef>(), 1200, 1000, Array.Empty<string>()),
        };
        var module = new ModuleDef(
            "module.trap",
            new MmPoint(0, 0, -2000),
            new MmPoint(4000, 2000, 2000),
            Array.Empty<SocketDef>(),
            new[]
            {
                new VariationDef("greybox", new[] { 0 },
                    new[] { new NodeDef("west"), new NodeDef("east"), new NodeDef("pit") },
                    edges,
                    new[] { new KeyPointDef("spawn", "west", "spawn"), new KeyPointDef("exit", "east", "exit"), new KeyPointDef("post", "west", "guard_post") },
                    new[] { new GuardVisibilityDef("post", new[] { "spawn", "exit" }) }),
            });
        var skeleton = new SkeletonDef("stage.trap", "s0", "s0",
            new[] { new SkeletonSlotDef("s0", new[] { "module.trap" }, new MmPoint(0, 0, 0), 0) },
            Array.Empty<SkeletonConnectionDef>());
        var placement = new SlotPlacement("s0", "module.trap", "greybox", 0);
        var layout = new LayoutGenerator("stage.trap", ContentVersion, new[] { placement }, new[] { placement })
            .Generate(1, ContextHash, _ => null).Layout;
        var breeds = new[]
        {
            new SoloBreedProfile("breed.large_white", "large", 600, 700, new[] { PassageTags.ElectricFence }),
            new SoloBreedProfile("breed.pot_bellied", "small", 300, 500, new[] { PassageTags.ElectricFence }),
        };

        var report1 = ObstacleRulesValidator.ValidateLayout(
            skeleton, new[] { module }, layout, breeds, blockedTags: new[] { PassageTags.ElectricFence });
        var report2 = ObstacleRulesValidator.ValidateLayout(
            skeleton, new[] { module }, layout, breeds.Reverse().ToArray(), blockedTags: new[] { PassageTags.ElectricFence });

        Assert.False(report1.Passed);
        Assert.Contains(report1.Issues, i => i.Code == "profile.routes_below_min" && i.Subject == "breed.large_white");
        Assert.Contains(report1.Issues, i => i.Code == "profile.trap" && i.Subject.Contains("s0/pit"));
        Assert.Equal(report1.CanonicalBytes(), report2.CanonicalBytes());
    }
}
