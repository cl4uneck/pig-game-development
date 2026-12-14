using System;
using System.Collections.Generic;
using System.IO;
using System.Numerics;
using System.Text.Json;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M3 worker perception matrix (docs/qa/m3-farmer-perception-alert-matrix.md): LOS-01..LOS-05,
/// NOISE-01..NOISE-05 and CM-01 on the T0 grid world. Range and sector (Q1-Q3) are test parameters;
/// durations and noise come from content/tunables. LOS-06, LOS-07 and the M4 cases are out of scope.
/// </summary>
public class WorkerPerceptionMatrixTests
{
    // Q1-Q3 are open: range and half angle are passed in, not read from content.
    private const float Range = 3f;
    private const float HalfAngle = 30f;
    private const float Tolerance = 0.001f;

    private static readonly Vector3 West = new(.5f, .5f, 1.5f);
    private static readonly Vector3 East = new(2.5f, .5f, 1.5f);

    // Cells are [x,z]; the middle column x=1 is the wall line between West and East.
    private static GridWorldQuery Wall(int centerCell) =>
        new(new[,] { { 0, 0, 0 }, { -1, centerCell, -1 }, { 0, 0, 0 } });

    private static Vector3[] Body(Vector3 at, float halfHeight = .2f) =>
        new[] { at - new Vector3(0, halfHeight, .15f), at + new Vector3(0, halfHeight, .15f) };

    private static bool See(IWorldQuery world, Vector3 eye, Vector3 target, float halfAngle = HalfAngle) =>
        WorkerSight.CanSee(world, eye, target - eye, Range, halfAngle, Body(target));

    // ---------------------------------------------------------------- LOS

    // LOS-01: solid cover blocks inside nominal range; the paired open fixture sees the same target.
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void Los01_SolidCoverBlocksAndOpenPairSees(bool reverse)
    {
        var eye = reverse ? East : West;
        var target = reverse ? West : East;
        var solid = new GridWorldQuery(new[,] { { 0, 0, 0 }, { -1, -1, -1 }, { 0, 0, 0 } });
        var open = new GridWorldQuery(new int[3, 3]);

        Assert.False(See(solid, eye, target));
        Assert.True(See(open, eye, target));
    }

    // LOS-02: low cover hides a low profile but the exposed top of a tall profile is seen.
    [Fact]
    public void Los02_LowCoverHidesSmallProfileButNotExposedTopOfLarge()
    {
        var world = new LowCover(.7f);
        var eye = new Vector3(0, 1, 0);
        var small = new Vector3(2, .3f, 0);
        var large = new Vector3(2, .6f, 0);

        Assert.False(WorkerSight.CanSee(world, eye, Vector3.UnitX, Range, HalfAngle, new[] { small }));
        Assert.True(WorkerSight.CanSee(world, eye, Vector3.UnitX, Range, HalfAngle, new[] { small, large }));
        // Paired fixture without cover: the small profile is visible too.
        Assert.True(WorkerSight.CanSee(new LowCover(0f), eye, Vector3.UnitX, Range, HalfAngle, new[] { small }));
    }

    // LOS-03: the wall around the gap blocks; visibility exists only through the open gap, from both sides.
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void Los03_GapIsSeenOnlyThroughTheOpening(bool reverse)
    {
        var open = Wall(0);
        var eye = reverse ? East : West;
        var target = reverse ? West : East;

        // (a) behind the wall line, off the axis of the gap: wall around the gap blocks.
        var offAxis = reverse ? new Vector3(.5f, .5f, 2.9f) : new Vector3(2.5f, .5f, 2.9f);
        Assert.False(See(open, eye, offAxis, 60f));
        // (b)/(c) through the open gap: visible from both sides, and inside the gap cell itself.
        Assert.True(See(open, eye, target));
        Assert.True(See(open, West, new Vector3(1.5f, .5f, 1.5f)));
        Assert.True(See(open, East, new Vector3(1.5f, .5f, 1.5f)));
    }

    // LOS-04: a latch door in the sector: exposure is seen on every tick while open and lost when it is closed.
    [Fact]
    public void Los04_LatchExposureIsTrackedPerTickAndBrokenByLeavingCover()
    {
        // 12 s base latch time at 10 ticks per second; the pig leaves cover after tick 40.
        const int ticks = 120, interruptAfter = 40;
        for (int tick = 0; tick < ticks; tick++)
        {
            bool interrupted = tick >= interruptAfter;
            var world = Wall(interrupted ? -1 : 0);
            Assert.Equal(!interrupted, See(world, West, East));
        }
    }

    // LOS-05: the welded_gap overlay closes the gap cell like a solid wall, from both sides.
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void Los05_WeldedGapOverlayBlocksSight(bool reverse)
    {
        var eye = reverse ? East : West;
        var target = reverse ? West : East;

        Assert.True(See(Wall(0), eye, target));
        Assert.False(See(Wall(-1), eye, target));
    }

    // Negative control: with the cover check disabled the blocking cases would wrongly see the target.
    [Fact]
    public void Los_NegativeControl_DisabledCoverCheckFailsTheBlockingCases()
    {
        var noCover = new NoCoverWorld();

        // The LOS-01 / LOS-05 expectation (False) no longer holds, so those tests would fail.
        Assert.True(See(noCover, West, East));
    }

    // CM-01: welded narrow gap: the passage is closed for LoS (LOS-05) and for paths; other edges remain.
    [Fact]
    public void Cm01_WeldedGapClosesPassageAndSightButKeepsOtherEdges()
    {
        // Row z=1 is the narrow gap; row z=0 is a separate open route around the wall.
        int[,] Layout(int gap) => new[,]
        {
            { 0, 0, 0 },
            { -1, gap, -1 },
            { 0, 0, 0 },
        };
        var open = new GridWorldQuery(Layout(0));
        var welded = new GridWorldQuery(Layout(-1));
        var path = new List<Vector3>();

        Assert.True(open.TryFindPath(West, East, 0, path));
        Assert.True(open.HasLineOfSight(West, East));

        Assert.False(welded.TryFindPath(West, East, 0, path));
        Assert.False(welded.HasLineOfSight(West, East));
        Assert.False(See(welded, West, East));

        // Worker parameters are unchanged between runs: the same range and angle give the same answer on open ground.
        Assert.True(See(new GridWorldQuery(new int[3, 3]), West, East));
        // Remaining valid edges stay usable on the same side of the wall.
        Assert.True(welded.TryFindPath(West, new Vector3(.5f, .5f, 2.5f), 0, path));
    }

    // ---------------------------------------------------------------- NOISE

    private static decimal Tunable(string relative)
    {
        var json = JsonSerializer.Deserialize<JsonElement>(
            File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", relative)));
        return json.GetProperty("value").GetDecimal();
    }

    private static float TunableF(string relative) => (float)Tunable(relative);

    private static TraitDefinition BroadSnout() => new(
        id: "broad_snout",
        exclusiveGroup: "tempo_noise",
        durationMultiplier: TunableF("trait/broad_snout_latch_time_mult.json"),
        noiseMultiplier: TunableF("trait/broad_snout_noise_mult.json"));

    private static AbilityDefinition Lever() => new(
        id: "lever",
        weightCostKg: TunableF("ability/weight_cost_kg.json"),
        staminaCost: TunableF("ability/stamina_cost.json"),
        fullCooldownSeconds: TunableF("ability/cooldown_s.json"),
        reducedCooldownSeconds: 60f,
        overrideDurationSeconds: TunableF("ability/lever_time_s.json"),
        overrideNoise: TunableF("ability/lever_noise.json"));

    private static AbilityDefinition Squeeze() => new(
        id: "squeeze",
        weightCostKg: 0f,
        staminaCost: 0f,
        fullCooldownSeconds: 0f,
        reducedCooldownSeconds: 0f,
        overrideDurationSeconds: TunableF("ability/squeeze_time_s.json"),
        overrideNoise: TunableF("ability/squeeze_noise.json"));

    private static ActionEvaluationResult Evaluate(
        TraitDefinition? trait, AbilityDefinition? ability, int generation = 2, string breedId = "breed.large_white")
    {
        // Full mode with no ancestor pool (default generation 2): exactly the given trait and ability.
        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            breedId, generation, MetaProgressionMode.Full, trait, null, ability,
            RngStreams.Create(7, "worker-perception.noise"));
        return BreedLoadoutEvaluator.EvaluateAction(
            loadout,
            TunableF("action/latch_base_s.json"),
            TunableF("action/base_noise.json"),
            ability != null);
    }

    /// <summary>Delivers the evaluated action's noise through the bridge into one stage counter.</summary>
    private static decimal EmittedNoise(decimal baseNoise, decimal multiplier, bool broadSnout)
    {
        var counter = new StageNoiseCounter();
        var bridge = new ActionNoiseBridge(new StageNoiseReceipt(counter), baseNoise, multiplier);
        Assert.Equal(NoiseReceiptOutcome.Applied, bridge.Deliver("e1", new NoiseSourceCell(1, 1), 1, broadSnout));
        return counter.Noise;
    }

    // NOISE-01: G1 neutral latch: 12 s, noise 20.
    [Fact]
    public void Noise01_NeutralLatchIsBaseTimeAndBaseNoise()
    {
        var result = Evaluate(null, null, generation: 1);

        Assert.Equal(12f, result.DurationSeconds, Tolerance);
        Assert.Equal(20f, result.Noise, Tolerance);
        Assert.Equal(20m, EmittedNoise(Tunable("action/base_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), false));
    }

    // NOISE-02: broad_snout without lever: 12 * 0.8 = 9.6 s, noise 20 * 1.25 = 25.
    [Fact]
    public void Noise02_BroadSnoutShortensLatchAndRaisesNoise()
    {
        var result = Evaluate(BroadSnout(), null);

        Assert.Equal(9.6f, result.DurationSeconds, Tolerance);
        Assert.Equal(25f, result.Noise, Tolerance);
        Assert.Equal(25m, EmittedNoise(Tunable("action/base_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), true));
    }

    // NOISE-03: lever with a neutral trait: 8 s, noise 25, -0.5 kg, -20 stamina, cooldown 30 s.
    [Fact]
    public void Noise03_LeverIsEightSecondsNoise25WithCosts()
    {
        var result = Evaluate(null, Lever());

        Assert.Equal(8f, result.DurationSeconds, Tolerance);
        Assert.Equal(25f, result.Noise, Tolerance);
        Assert.Equal(0.5f, result.AbilityWeightCostKg, Tolerance);
        Assert.Equal(20f, result.AbilityStaminaCost, Tolerance);
        Assert.Equal(30f, result.AbilityCooldownSeconds, Tolerance);
        Assert.Equal(25m, EmittedNoise(Tunable("ability/lever_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), false));
    }

    // NOISE-04: broad_snout + lever: exactly 8 s (R32 minimum, not 6.4) and exactly 31.25 noise (not 25).
    [Fact]
    public void Noise04_BroadSnoutPlusLeverTakesMinimumTimeAndMultipliedNoise()
    {
        var result = Evaluate(BroadSnout(), Lever());

        Assert.Equal(8f, result.DurationSeconds, Tolerance);
        Assert.NotEqual(6.4f, result.DurationSeconds, 2);
        Assert.Equal(31.25f, result.Noise, Tolerance);
        Assert.Equal(31.25m, EmittedNoise(Tunable("ability/lever_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), true));
    }

    // NOISE-05: squeeze: 8 s, noise 10, half of the base 20.
    [Fact]
    public void Noise05_SqueezeIsEightSecondsNoise10()
    {
        var result = Evaluate(null, Squeeze(), breedId: "breed.pot_bellied");

        Assert.Equal(8f, result.DurationSeconds, Tolerance);
        Assert.Equal(10f, result.Noise, Tolerance);
        Assert.Equal(Tunable("action/base_noise.json") / 2m, EmittedNoise(Tunable("ability/squeeze_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), false));
    }

    // Negative control: replacing the broad_snout multiplier with 1 makes NOISE-04's expected 31.25 FAIL.
    [Fact]
    public void Noise_NegativeControl_BroadSnoutMultiplierOfOneBreaksNoise04()
    {
        decimal real = EmittedNoise(Tunable("ability/lever_noise.json"), Tunable("trait/broad_snout_noise_mult.json"), true);
        decimal broken = EmittedNoise(Tunable("ability/lever_noise.json"), 1m, true);

        Assert.Equal(31.25m, real);
        Assert.Equal(25m, broken);
        Assert.NotEqual(31.25m, broken);
        Assert.ThrowsAny<Xunit.Sdk.XunitException>(() => Assert.Equal(31.25m, broken));
    }

    private sealed class NoCoverWorld : IWorldQuery
    {
        public bool HasLineOfSight(Vector3 from, Vector3 to) => true;
        public bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass) => true;
        public bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path) => false;
        public bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable)
        {
            walkable = point;
            return true;
        }
    }

    private sealed class LowCover : IWorldQuery
    {
        private readonly float _height;
        public LowCover(float height) => _height = height;

        // A wall of the given height halfway between the eye and the targets.
        public bool HasLineOfSight(Vector3 from, Vector3 to) => (from.Y + to.Y) / 2 > _height;
        public bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass) => throw new NotSupportedException();
        public bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path) => throw new NotSupportedException();
        public bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable) =>
            throw new NotSupportedException();
    }
}
