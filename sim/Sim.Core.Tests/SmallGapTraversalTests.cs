using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SmallGapTraversalTests
{
    private const int StartTick = 71;
    private static readonly IntVector3Mm Entry = new(500, 0, 1000);
    private static readonly IntVector3Mm Exit = new(1500, 0, 1000);
    private static readonly NoiseSourceCell Source = new(1, 1);
    private static readonly PassageEdgeSpec Gap = new(new PassageAddress("yard", "gap"),
        new ClearanceMm(Millimetres("route/small_gap_width_m"), 500),
        new[] { new PassageRequirement(PassageTags.NarrowGap) });

    private static decimal Tunable(string key) => JsonSerializer.Deserialize<JsonElement>(
        File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", key + ".json")))
        .GetProperty("value").GetDecimal();

    private static int Millimetres(string key) => (int)(1000m * Tunable(key));

    private static PigPassageProfile Profile(string breed, bool permitted = true) => new(
        breed, Millimetres($"breed/{breed}_capsule_width_m"), 400,
        new EffectivePigPermissions(permitted ? new[] { PassageTags.NarrowGap } : Array.Empty<string>()));

    private static ResolvedLoadout Loadout(int generation, string ability = "squeeze") =>
        BreedLoadoutEvaluator.ResolveLoadout("pot_bellied", generation, MetaProgressionMode.Full,
            new TraitDefinition("low_profile", durationMultiplier: (float)Tunable("trait/low_profile_small_gap_time_mult")),
            null, new AbilityDefinition(ability,
                weightCostKg: (float)Tunable("ability/weight_cost_kg"),
                staminaCost: (float)Tunable("ability/stamina_cost"),
                fullCooldownSeconds: (float)Tunable("ability/cooldown_s"),
                overrideDurationSeconds: (float)Tunable("ability/squeeze_time_s"),
                overrideNoise: (float)Tunable("ability/squeeze_noise")),
            RngStreams.Create(7, "small-gap"));

    private sealed class Attempt
    {
        public readonly StageNoiseCounter Counter = new(10m);
        public readonly StageNoiseReceipt Receipt;
        public readonly SmallGapTraversal Traversal;
        public readonly PigResourceState Resources;

        public Attempt(float weight = 5f, float stamina = 100f, float cooldown = 0f)
        {
            Resources = new PigResourceState(weight, stamina, (float)Tunable("body/stamina_max"), cooldown);
            Receipt = new StageNoiseReceipt(Counter);
            Traversal = new SmallGapTraversal(Entry, Exit, Receipt, "gap:7", Source);
        }

        public bool Start(bool squeeze = true, int generation = 2, PigPassageProfile? profile = null,
            PassageWorldContext? world = null, string ability = "squeeze", PassageEdgeSpec? edge = null) =>
            Traversal.TryStart(StartTick, edge ?? Gap, profile ?? Profile("pot_bellied"),
                world ?? new PassageWorldContext(), Loadout(generation, ability), Resources, squeeze,
                (float)Tunable("action/small_gap_base_s"), (float)Tunable("action/base_noise"));

        public (float Weight, float Stamina, float Cooldown) Balance =>
            (Resources.WeightKg, Resources.Stamina, Resources.CooldownRemainingSeconds);

        public void AssertUnmovedAndSilent()
        {
            Assert.False(Traversal.IsComplete);
            Assert.Equal(Entry, Traversal.PositionMm);
            Assert.Empty(Receipt.Stimuli);
            Assert.Empty(Receipt.Diagnostics);
            Assert.Equal(0m, Counter.Noise);
        }
    }

    [Theory]
    [InlineData(1, false, 360, 20)]
    [InlineData(2, false, 288, 20)]
    [InlineData(2, true, 240, 10)]
    public void M3_MovesAndConfirmsOnceOnTheFinalTick(int generation, bool squeeze, int ticks, int noise)
    {
        var attempt = new Attempt();
        var action = attempt.Traversal;
        var profile = Profile("pot_bellied");
        Assert.Equal(400, Gap.ClearanceMm.WidthMm);
        Assert.True(attempt.Start(squeeze, generation, profile));
        var paid = squeeze ? (4.5f, 80f, 30f) : (5f, 100f, 0f);
        Assert.Equal(paid, attempt.Balance);
        Assert.False(attempt.Start(false));
        Assert.False(action.Tick(StartTick));
        for (int elapsed = 1; elapsed < ticks; elapsed++)
        {
            Assert.False(action.Tick(StartTick + elapsed));
            Assert.False(action.Tick(StartTick + elapsed));
            attempt.AssertUnmovedAndSilent();
        }

        int finish = StartTick + ticks;
        attempt.Counter.NoiseThresholdCrossed += _ => Assert.False(action.Tick(finish + 1));
        Assert.True(action.Tick(finish));
        Assert.True(action.IsComplete);
        Assert.Equal(Exit, action.PositionMm);
        Assert.False(action.Tick(finish + 1));
        Assert.False(attempt.Start(false));
        Assert.Equal(new NoiseStimulus("gap:7", Source, finish, noise), Assert.Single(attempt.Receipt.Stimuli));
        Assert.Equal((decimal)noise, attempt.Counter.Noise);
        Assert.Equal(paid, attempt.Balance);
        Assert.Equal(300, profile.WidthMm);
    }

    [Theory]
    [InlineData("large_white", false, true)]
    [InlineData("pot_bellied", true, true)]
    [InlineData("pot_bellied", false, false)]
    public void PassageDenialPrecedesPayment(string breed, bool closed, bool permitted)
    {
        var profile = Profile(breed, permitted);
        var world = new PassageWorldContext(closed ? new[] { Gap.Address } : null);
        var attempt = new Attempt();
        Assert.False(attempt.Start(profile: profile, world: world));
        Assert.False(attempt.Start(false, profile: profile, world: world));
        AssertRejected(attempt, (5f, 100f, 0f));
        Assert.Equal(closed, world.IsEdgeClosedByMemory(Gap.Address));
        Assert.Equal(breed == "large_white" ? 600 : 300, profile.WidthMm);
    }

    [Theory]
    [InlineData(0.49f, 100f, 0f)]
    [InlineData(5f, 19f, 0f)]
    [InlineData(5f, 100f, 1f)]
    public void SqueezeCannotFallBackOrPartiallyCharge(float weight, float stamina, float cooldown)
    {
        var attempt = new Attempt(weight, stamina, cooldown);
        Assert.False(attempt.Start());
        AssertRejected(attempt, (weight, stamina, cooldown));
    }

    [Fact]
    public void SqueezeRequiresTheRightAbilityAndTarget()
    {
        var attempt = new Attempt();
        Assert.False(attempt.Start(generation: 1));
        Assert.False(attempt.Start(ability: "lever"));
        Assert.False(attempt.Start(edge: new PassageEdgeSpec(Gap.Address, Gap.ClearanceMm)));
        AssertRejected(attempt, (5f, 100f, 0f));
    }

    private static void AssertRejected(Attempt attempt, (float, float, float) expected)
    {
        for (int elapsed = 1; elapsed <= 360; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));
        attempt.AssertUnmovedAndSilent();
        Assert.Equal(expected, attempt.Balance);
    }

    [Fact]
    public void IdenticalInputRepeatsTheWholeTrace()
    {
        static List<(IntVector3Mm, bool, float, float, float, ulong)> Replay()
        {
            var attempt = new Attempt(0.5f, 20f);
            Assert.True(attempt.Start());
            var trace = new List<(IntVector3Mm, bool, float, float, float, ulong)>();
            for (int elapsed = 1; elapsed <= 241; elapsed++)
            {
                bool moved = attempt.Traversal.Tick(StartTick + elapsed);
                var (weight, stamina, cooldown) = attempt.Balance;
                trace.Add((attempt.Traversal.PositionMm, moved, weight, stamina, cooldown, attempt.Counter.StateHash()));
            }
            Assert.Equal((0f, 0f, 30f), attempt.Balance);
            Assert.Equal(StartTick + 240, Assert.Single(attempt.Receipt.Stimuli).Tick);
            return trace;
        }

        Assert.Equal(Replay(), Replay());
    }
}
