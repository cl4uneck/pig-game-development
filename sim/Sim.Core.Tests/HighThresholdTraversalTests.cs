using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public sealed class HighThresholdTraversalTests
{
    private const int StartTick = 71;
    private static readonly IntVector3Mm Entry = new(500, 0, 1000);
    private static readonly IntVector3Mm Exit = new(1500, 0, 1000);
    private static readonly NoiseSourceCell Source = new(2, 3);
    private static readonly PassageEdgeSpec Threshold = new(
        new PassageAddress("yard", "threshold"),
        new ClearanceMm(650, 750),
        new[] { new PassageRequirement(PassageTags.HighThreshold) });

    private static decimal Tunable(string key) => JsonSerializer.Deserialize<JsonElement>(
        File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", key + ".json")))
        .GetProperty("value").GetDecimal();

    private static int Millimetres(string key) => (int)(1000m * Tunable(key));

    private static PigPassageProfile Profile(string breed, bool permitted = true) => new(
        breed,
        Millimetres($"breed/{breed}_capsule_width_m"),
        breed == "large_white" ? 700 : 500,
        new EffectivePigPermissions(permitted ? new[] { PassageTags.HighThreshold } : Array.Empty<string>()));

    private static ResolvedLoadout Loadout(
        string breed,
        int generation,
        MetaProgressionMode mode = MetaProgressionMode.Full,
        string traitIdOverride = "",
        float? traitDurationOverride = null)
    {
        TraitDefinition boarTrait;
        AbilityDefinition? ability;
        if (breed == "pot_bellied")
        {
            string traitId = string.IsNullOrEmpty(traitIdOverride) ? "low_profile" : traitIdOverride;
            boarTrait = new TraitDefinition(
                traitId,
                durationMultiplier: traitDurationOverride ?? (float)Tunable("trait/low_profile_small_gap_time_mult"));
            ability = new AbilityDefinition(
                "squeeze",
                weightCostKg: (float)Tunable("ability/weight_cost_kg"),
                staminaCost: (float)Tunable("ability/stamina_cost"),
                fullCooldownSeconds: (float)Tunable("ability/cooldown_s"),
                overrideDurationSeconds: (float)Tunable("ability/squeeze_time_s"),
                overrideNoise: (float)Tunable("ability/squeeze_noise"));
        }
        else
        {
            string traitId = string.IsNullOrEmpty(traitIdOverride) ? "broad_snout" : traitIdOverride;
            boarTrait = new TraitDefinition(
                traitId,
                durationMultiplier: traitDurationOverride ?? (float)Tunable("trait/broad_snout_latch_time_mult"),
                noiseMultiplier: (float)Tunable("trait/broad_snout_noise_mult"));
            ability = new AbilityDefinition(
                "lever",
                weightCostKg: (float)Tunable("ability/weight_cost_kg"),
                staminaCost: (float)Tunable("ability/stamina_cost"),
                fullCooldownSeconds: (float)Tunable("ability/cooldown_s"),
                overrideDurationSeconds: (float)Tunable("ability/lever_time_s"),
                overrideNoise: (float)Tunable("ability/lever_noise"));
        }

        return BreedLoadoutEvaluator.ResolveLoadout(
            breed,
            generation,
            mode,
            boarTrait,
            ancestorTraitPool: null,
            selectedAbility: ability,
            rng: RngStreams.Create(7, "high-threshold"));
    }

    private sealed class Attempt
    {
        public readonly StageNoiseCounter Counter = new(10m);
        public readonly StageNoiseReceipt Receipt;
        public readonly HighThresholdTraversal Traversal;
        public readonly PigResourceState Resources;

        public Attempt(float weight = 5f, float stamina = 100f, float cooldown = 0f)
        {
            Resources = new PigResourceState(weight, stamina, (float)Tunable("body/stamina_max"), cooldown);
            Receipt = new StageNoiseReceipt(Counter);
            Traversal = new HighThresholdTraversal(Entry, Exit, Receipt, "threshold:7", Source);
        }

        public bool Start(
            string breed = "pot_bellied",
            int generation = 2,
            MetaProgressionMode mode = MetaProgressionMode.Full,
            PigPassageProfile? profile = null,
            PassageWorldContext? world = null,
            PassageEdgeSpec? edge = null,
            ResolvedLoadout? loadout = null,
            float? baseDurationSeconds = null,
            float? baseNoise = null,
            float? lowProfileMult = null) =>
            Traversal.TryStart(
                StartTick,
                edge ?? Threshold,
                profile ?? Profile(breed),
                world ?? new PassageWorldContext(),
                loadout ?? Loadout(breed, generation, mode),
                Resources,
                baseDurationSeconds ?? (float)Tunable("action/small_gap_base_s"),
                baseNoise ?? (float)Tunable("action/base_noise"),
                lowProfileMult ?? (float)Tunable("trait/low_profile_high_threshold_time_mult"));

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
    [InlineData("large_white", 1, 360, 20)]
    [InlineData("large_white", 2, 360, 20)]
    [InlineData("pot_bellied", 1, 360, 20)]
    [InlineData("pot_bellied", 2, 450, 20)]
    public void BothBreedsAndGenerationsCompleteAtExact30HzTickWithoutSpendingWeightOrCarryingLatchOrSqueezeBonuses(
        string breed, int generation, int expectedTicks, int expectedNoise)
    {
        var attempt = new Attempt(weight: 5f, stamina: 100f, cooldown: 0f);
        var traversal = attempt.Traversal;
        var profile = Profile(breed);

        Assert.True(attempt.Start(breed, generation, profile: profile));
        Assert.Equal((5f, 100f, 0f), attempt.Balance);
        Assert.False(attempt.Start(breed, generation, profile: profile));
        Assert.False(traversal.Tick(StartTick));
        Assert.False(traversal.Tick(StartTick - 1));

        for (int elapsed = 1; elapsed < expectedTicks; elapsed++)
        {
            Assert.False(traversal.Tick(StartTick + elapsed));
            Assert.False(traversal.Tick(StartTick + elapsed));
            attempt.AssertUnmovedAndSilent();
        }

        int finish = StartTick + expectedTicks;
        attempt.Counter.NoiseThresholdCrossed += _ => Assert.False(traversal.Tick(finish + 1));
        Assert.True(traversal.Tick(finish));
        Assert.True(traversal.IsComplete);
        Assert.Equal(Exit, traversal.PositionMm);
        Assert.False(traversal.Tick(finish + 1));
        Assert.False(attempt.Start(breed, generation, profile: profile));

        Assert.Equal(new NoiseStimulus("threshold:7", Source, finish, expectedNoise), Assert.Single(attempt.Receipt.Stimuli));
        Assert.Equal((decimal)expectedNoise, attempt.Counter.Noise);
        Assert.Equal((5f, 100f, 0f), attempt.Balance);
    }

    [Theory]
    [InlineData("low_profile", 0.8f)]
    [InlineData("low_profile", 1.25f)]
    [InlineData("trait.low_profile", 1.0f)]
    public void LowProfileAppliesConfiguredMultiplierOnceRegardlessOfTraitDurationValue(string traitId, float traitDuration)
    {
        var attempt = new Attempt();
        var loadout = Loadout("pot_bellied", generation: 2, traitIdOverride: traitId, traitDurationOverride: traitDuration);

        Assert.True(attempt.Start("pot_bellied", 2, loadout: loadout));
        for (int elapsed = 1; elapsed < 450; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));

        Assert.True(attempt.Traversal.Tick(StartTick + 450));
        Assert.Equal(Exit, attempt.Traversal.PositionMm);
        Assert.Equal(20m, attempt.Counter.Noise);
    }

    [Fact]
    public void OrdinaryTraversalDoesNotRequireAbilityWeightStaminaOrReadyCooldown()
    {
        var attempt = new Attempt(weight: 0f, stamina: 0f, cooldown: 15f);
        Assert.True(attempt.Start("pot_bellied", generation: 2));

        for (int elapsed = 1; elapsed < 450; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));

        Assert.True(attempt.Traversal.Tick(StartTick + 450));
        Assert.True(attempt.Traversal.IsComplete);
        Assert.Equal((0f, 0f, 15f), attempt.Balance);
    }

    [Fact]
    public void MetaProgressionOffIgnoresLowProfilePenalty()
    {
        var attempt = new Attempt();
        Assert.True(attempt.Start("pot_bellied", generation: 2, mode: MetaProgressionMode.Off));

        for (int elapsed = 1; elapsed < 360; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));

        Assert.True(attempt.Traversal.Tick(StartTick + 360));
        Assert.Equal(Exit, attempt.Traversal.PositionMm);
    }

    [Theory]
    [InlineData(1, 30)]
    [InlineData(2, 38)]
    public void FractionalDurationRoundsUpToNextWhole30HzTick(int generation, int expectedTicks)
    {
        var attempt = new Attempt();
        Assert.True(attempt.Start("pot_bellied", generation, baseDurationSeconds: 1.0f));

        for (int elapsed = 1; elapsed < expectedTicks; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));

        Assert.False(attempt.Traversal.IsComplete);
        Assert.True(attempt.Traversal.Tick(StartTick + expectedTicks));
        Assert.True(attempt.Traversal.IsComplete);
    }

    [Fact]
    public void ZeroBaseDurationCompletesInOneTick()
    {
        var attempt = new Attempt();
        Assert.True(attempt.Start("pot_bellied", generation: 2, baseDurationSeconds: 0f, baseNoise: 0f));
        Assert.True(attempt.Traversal.Tick(StartTick + 1));
        Assert.True(attempt.Traversal.IsComplete);
        Assert.Equal(0m, attempt.Counter.Noise);
    }

    [Theory]
    [InlineData("large_white", 400, 750, false, true)]
    [InlineData("pot_bellied", 650, 400, false, true)]
    [InlineData("pot_bellied", 650, 750, true, true)]
    [InlineData("pot_bellied", 650, 750, false, false)]
    [InlineData("large_white", 650, 750, true, true)]
    [InlineData("large_white", 650, 750, false, false)]
    public void PassageDenialByDimensionsPermissionsOrMemoryLeavesPositionAndResourcesUnchanged(
        string breed, int widthMm, int heightMm, bool closedByMemory, bool permitted)
    {
        var edge = new PassageEdgeSpec(
            Threshold.Address,
            new ClearanceMm(widthMm, heightMm),
            Threshold.Requirements);
        var profile = Profile(breed, permitted);
        var world = new PassageWorldContext(closedByMemory ? new[] { Threshold.Address } : null);
        var attempt = new Attempt(weight: 3.5f, stamina: 75f, cooldown: 5f);

        Assert.False(attempt.Start(breed, generation: 2, profile: profile, world: world, edge: edge));
        AssertRejected(attempt, (3.5f, 75f, 5f));
        Assert.Equal(closedByMemory, world.IsEdgeClosedByMemory(Threshold.Address));
    }

    [Theory]
    [InlineData(null)]
    [InlineData(PassageTags.NarrowGap)]
    [InlineData(PassageTags.Latch)]
    [InlineData(PassageTags.SoftGround)]
    public void RejectsEdgesWithoutHighThresholdTag(string? tagId)
    {
        var requirements = tagId == null
            ? Array.Empty<PassageRequirement>()
            : new[] { new PassageRequirement(tagId) };
        var edge = new PassageEdgeSpec(new PassageAddress("yard", "other"), Threshold.ClearanceMm, requirements);
        var permissions = tagId == null
            ? new[] { PassageTags.HighThreshold }
            : new[] { PassageTags.HighThreshold, tagId };
        var profile = new PigPassageProfile("pot_bellied", 300, 500, new EffectivePigPermissions(permissions));
        var attempt = new Attempt();

        Assert.False(attempt.Start("pot_bellied", generation: 2, profile: profile, edge: edge));
        AssertRejected(attempt, (5f, 100f, 0f));
    }

    [Fact]
    public void RejectsHighThresholdWhenCombinedWorldConditionBlocksPassage()
    {
        var fenced = new PassageEdgeSpec(
            Threshold.Address,
            Threshold.ClearanceMm,
            new[]
            {
                new PassageRequirement(PassageTags.HighThreshold),
                new PassageRequirement(PassageTags.ElectricFence)
            });
        var profile = new PigPassageProfile(
            "pot_bellied",
            300,
            500,
            new EffectivePigPermissions(new[] { PassageTags.HighThreshold, PassageTags.ElectricFence }));
        var world = new PassageWorldContext(electricFenceActive: true);
        var attempt = new Attempt();

        Assert.False(attempt.Start("pot_bellied", generation: 2, profile: profile, world: world, edge: fenced));
        AssertRejected(attempt, (5f, 100f, 0f));
    }

    [Fact]
    public void IdenticalInputRepeatsTheWholeTrace()
    {
        static List<(IntVector3Mm, bool, float, float, float, ulong)> Replay()
        {
            var attempt = new Attempt(weight: 2.5f, stamina: 60f, cooldown: 0f);
            Assert.True(attempt.Start("pot_bellied", generation: 2));
            var trace = new List<(IntVector3Mm, bool, float, float, float, ulong)>();
            for (int elapsed = 1; elapsed <= 451; elapsed++)
            {
                bool moved = attempt.Traversal.Tick(StartTick + elapsed);
                var (weight, stamina, cooldown) = attempt.Balance;
                trace.Add((attempt.Traversal.PositionMm, moved, weight, stamina, cooldown, attempt.Counter.StateHash()));
            }
            Assert.Equal((2.5f, 60f, 0f), attempt.Balance);
            Assert.Equal(StartTick + 450, Assert.Single(attempt.Receipt.Stimuli).Tick);
            return trace;
        }

        Assert.Equal(Replay(), Replay());
    }

    [Fact]
    public void InvalidArgumentsThrowWithoutMutatingState()
    {
        var attempt = new Attempt();
        Assert.Throws<ArgumentException>(() => new HighThresholdTraversal(Entry, Exit, attempt.Receipt, " ", Source));
        Assert.Throws<ArgumentNullException>(() => new HighThresholdTraversal(Entry, Exit, null!, "id", Source));

        Assert.Throws<ArgumentOutOfRangeException>(() => attempt.Traversal.TryStart(
            -1, Threshold, Profile("pot_bellied"), new PassageWorldContext(),
            Loadout("pot_bellied", 2), attempt.Resources, 12f, 20f, 1.25f));
        Assert.Throws<ArgumentOutOfRangeException>(() => attempt.Start("pot_bellied", 2, baseDurationSeconds: -1f));
        Assert.Throws<ArgumentOutOfRangeException>(() => attempt.Start("pot_bellied", 2, baseNoise: -1f));
        Assert.Throws<ArgumentOutOfRangeException>(() => attempt.Start("pot_bellied", 2, lowProfileMult: 0f));
        Assert.Throws<ArgumentOutOfRangeException>(() => attempt.Start("pot_bellied", 2, lowProfileMult: float.NaN));

        attempt.AssertUnmovedAndSilent();
        Assert.Equal((5f, 100f, 0f), attempt.Balance);
    }

    private static void AssertRejected(Attempt attempt, (float, float, float) expectedBalance)
    {
        for (int elapsed = 1; elapsed <= 450; elapsed++)
            Assert.False(attempt.Traversal.Tick(StartTick + elapsed));
        attempt.AssertUnmovedAndSilent();
        Assert.Equal(expectedBalance, attempt.Balance);
    }
}
