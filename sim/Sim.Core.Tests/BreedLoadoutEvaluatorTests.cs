using System;
using Xunit;

namespace Sim.Core.Tests;

public class BreedLoadoutEvaluatorTests
{
    private static TraitDefinition BroadSnout() => new(
        id: "broad_snout",
        exclusiveGroup: "tempo_noise",
        durationMultiplier: 0.8f,
        noiseMultiplier: 1.25f);

    private static TraitDefinition T2Cautious() => new(
        id: "T2",
        exclusiveGroup: "tempo_noise",
        durationMultiplier: 1.25f,
        noiseMultiplier: 0.8f);

    private static TraitDefinition T3Persistent() => new(
        id: "T3",
        exclusiveGroup: "stamina",
        staminaCostMultiplier: 0.8f,
        cooldownMultiplier: 1.25f);

    private static AbilityDefinition LeverAbility() => new(
        id: "lever",
        weightCostKg: 0.5f,
        staminaCost: 20.0f,
        fullCooldownSeconds: 30.0f,
        reducedCooldownSeconds: 60.0f,
        overrideDurationSeconds: 8.0f,
        overrideNoise: 25.0f);

    [Fact]
    public void Discoveries_AreIdempotentAndTypedByKindAndBreed()
    {
        var progress = new BreedProgressState();
        Assert.Equal(new BreedCatalogCapacity(1, 1), progress.GetCatalogCapacity("breed.landrace"));

        // First route discovery -> +1
        Assert.True(progress.RecordDiscovery(DiscoveryKind.Route, "breed.landrace", "route.latch"));
        Assert.Equal(1, progress.GetUniqueDiscoveryCount("breed.landrace"));
        Assert.Equal(new BreedCatalogCapacity(2, 2), progress.GetCatalogCapacity("breed.landrace"));

        // Duplicate route discovery -> idempotent (false, count stays 1)
        Assert.False(progress.RecordDiscovery(DiscoveryKind.Route, "breed.landrace", "route.latch"));
        Assert.Equal(1, progress.GetUniqueDiscoveryCount("breed.landrace"));

        // Same targetId but Ending kind -> distinct discovery!
        Assert.True(progress.RecordDiscovery(DiscoveryKind.Ending, "breed.landrace", "route.latch"));
        Assert.Equal(2, progress.GetUniqueDiscoveryCount("breed.landrace"));
        Assert.Equal(new BreedCatalogCapacity(4, 3), progress.GetCatalogCapacity("breed.landrace"));

        // Extra discoveries above 2 stay capped at 4 / 3
        Assert.True(progress.RecordDiscovery(DiscoveryKind.Route, "breed.landrace", "route.gap"));
        Assert.Equal(3, progress.GetUniqueDiscoveryCount("breed.landrace"));
        Assert.Equal(new BreedCatalogCapacity(4, 3), progress.GetCatalogCapacity("breed.landrace"));

        // Different breed has independent counter
        Assert.Equal(0, progress.GetUniqueDiscoveryCount("breed.mangalica"));
        Assert.Equal(new BreedCatalogCapacity(1, 1), progress.GetCatalogCapacity("breed.mangalica"));
    }

    [Fact]
    public void Generation1_HasNeutralTraitAndNoAbility_EvenInFullMode()
    {
        var rng = RngStreams.Create(42, "breed.loadout");
        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace",
            generation: 1,
            MetaProgressionMode.Full,
            BroadSnout(),
            new[] { T3Persistent() },
            LeverAbility(),
            rng);

        Assert.Single(loadout.ActiveTraits);
        Assert.True(loadout.ActiveTraits[0].IsNeutral);
        Assert.Null(loadout.ActiveAbility);
        Assert.Null(loadout.InheritedAncestorTrait);
    }

    [Fact]
    public void MetaProgressionOff_ForcesNeutralTraitAndNoAbility()
    {
        var rng = RngStreams.Create(123, "breed.loadout");
        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace",
            generation: 3,
            MetaProgressionMode.Off,
            BroadSnout(),
            new[] { T3Persistent() },
            LeverAbility(),
            rng);

        Assert.Single(loadout.ActiveTraits);
        Assert.True(loadout.ActiveTraits[0].IsNeutral);
        Assert.Null(loadout.ActiveAbility);
        Assert.Null(loadout.InheritedAncestorTrait);
    }

    [Fact]
    public void AncestorTraitChance_IsThirtyPercentAndDeterministicWithPcg32()
    {
        int inheritedCount = 0;
        const int trials = 2000;
        var pool = new[] { T3Persistent() };

        for (ulong i = 0; i < trials; i++)
        {
            var rngA = RngStreams.Create(i + 1, "ancestor");
            var rngB = RngStreams.Create(i + 1, "ancestor");

            var loadoutA = BreedLoadoutEvaluator.ResolveLoadout(
                "breed.landrace", 2, MetaProgressionMode.Full, BroadSnout(), pool, LeverAbility(), rngA);
            var loadoutB = BreedLoadoutEvaluator.ResolveLoadout(
                "breed.landrace", 2, MetaProgressionMode.Full, BroadSnout(), pool, LeverAbility(), rngB);

            Assert.Equal(loadoutA.ActiveTraits.Count, loadoutB.ActiveTraits.Count);
            if (loadoutA.InheritedAncestorTrait != null)
            {
                inheritedCount++;
                Assert.Equal(2, loadoutA.ActiveTraits.Count);
            }
            else
            {
                Assert.Single(loadoutA.ActiveTraits);
            }
        }

        double rate = (double)inheritedCount / trials;
        Assert.InRange(rate, 0.25, 0.35);
    }

    [Theory]
    [InlineData("neutral", "tempo_noise", true)]
    [InlineData("broad_snout", "", true)]
    [InlineData("neutral", "", false)]
    public void NeutralAncestor_ReplacesBoarTraitOnlyOnConflict(string id, string group, bool replaces)
    {
        ulong? triggerSeed = FindAncestorTriggerSeed();
        Assert.NotNull(triggerSeed);
        var boar = BroadSnout();
        var ancestor = new TraitDefinition(id, exclusiveGroup: group, isNeutral: true);
        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace", 2, MetaProgressionMode.Full, boar, new[] { ancestor },
            LeverAbility(), RngStreams.Create(triggerSeed!.Value, "ancestor"));

        Assert.Same(ancestor, loadout.InheritedAncestorTrait);
        Assert.Same(replaces ? ancestor : boar, Assert.Single(loadout.ActiveTraits));
        var action = BreedLoadoutEvaluator.EvaluateAction(loadout, 12f, 20f, useActiveAbility: false);
        Assert.Equal(replaces ? 12.0 : 9.6, action.DurationSeconds, 4);
        Assert.Equal(replaces ? 20.0 : 25.0, action.Noise, 4);
    }

    [Fact]
    public void ConflictingExclusiveGroup_ReplacesBoarTraitWithAncestorTrait()
    {
        ulong? triggerSeed = FindAncestorTriggerSeed();
        Assert.NotNull(triggerSeed);

        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            BroadSnout(),
            new[] { T2Cautious() },
            LeverAbility(),
            RngStreams.Create(triggerSeed!.Value, "ancestor"));

        Assert.Single(loadout.ActiveTraits);
        Assert.Equal("T2", loadout.ActiveTraits[0].Id);
        Assert.Equal("T2", loadout.InheritedAncestorTrait?.Id);
    }

    [Fact]
    public void NonConflictingExclusiveGroup_OccupiesSecondSlotUpToTwo()
    {
        ulong? triggerSeed = FindAncestorTriggerSeed();
        Assert.NotNull(triggerSeed);

        var loadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            BroadSnout(),
            new[] { T3Persistent() },
            LeverAbility(),
            RngStreams.Create(triggerSeed!.Value, "ancestor"));

        Assert.Equal(2, loadout.ActiveTraits.Count);
        Assert.Equal("broad_snout", loadout.ActiveTraits[0].Id);
        Assert.Equal("T3", loadout.ActiveTraits[1].Id);
    }

    [Fact]
    public void R32_BroadSnoutPlusLever_DoesNotMultiplyTimeAccelerationAndKeepsNoisePenalty()
    {
        var loadout = new ResolvedLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            new[] { BroadSnout() },
            LeverAbility(),
            inheritedAncestorTrait: null);

        // min(12 * 0.8, 8) = 8 s; noise = 25 * 1.25 = 31.25
        var result = BreedLoadoutEvaluator.EvaluateAction(
            loadout,
            baseDurationSeconds: 12.0f,
            baseNoise: 20.0f,
            useActiveAbility: true);

        Assert.Equal(8.0, result.DurationSeconds, 4);
        Assert.Equal(31.25, result.Noise, 4);
    }

    [Fact]
    public void R32_T2CautiousPlusAbilityA_AppliesPenaltyAfterBestPositiveDuration()
    {
        var loadout = new ResolvedLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            new[] { T2Cautious() },
            LeverAbility(),
            inheritedAncestorTrait: null);

        // 8 * 1.25 = 10 s; noise = 25 * 0.8 = 20
        var result = BreedLoadoutEvaluator.EvaluateAction(
            loadout,
            baseDurationSeconds: 12.0f,
            baseNoise: 20.0f,
            useActiveAbility: true);

        Assert.Equal(10.0, result.DurationSeconds, 4);
        Assert.Equal(20.0, result.Noise, 4);
    }

    [Fact]
    public void T3Persistent_ReducesStaminaCostTo16AndSetsCooldownByMode()
    {
        var fullLoadout = new ResolvedLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            new[] { T3Persistent() },
            LeverAbility(),
            inheritedAncestorTrait: null);

        var fullEval = BreedLoadoutEvaluator.EvaluateAction(fullLoadout, 12.0f, 20.0f, useActiveAbility: true);
        Assert.Equal(16.0, fullEval.AbilityStaminaCost, 4);
        Assert.Equal(37.5, fullEval.AbilityCooldownSeconds, 4);

        var reducedLoadout = BreedLoadoutEvaluator.ResolveLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Reduced,
            T3Persistent(),
            new[] { BroadSnout() },
            LeverAbility(),
            RngStreams.Create(1, "reduced"));

        Assert.Single(reducedLoadout.ActiveTraits);
        Assert.Null(reducedLoadout.InheritedAncestorTrait);

        var reducedEval = BreedLoadoutEvaluator.EvaluateAction(reducedLoadout, 12.0f, 20.0f, useActiveAbility: true);
        Assert.Equal(16.0, reducedEval.AbilityStaminaCost, 4);
        Assert.Equal(75.0, reducedEval.AbilityCooldownSeconds, 4);
    }

    [Fact]
    public void TryActivateAbility_RejectsWithoutDeducting_WhenWeightStaminaOrCooldownInsufficient()
    {
        var loadout = new ResolvedLoadout(
            "breed.landrace",
            generation: 2,
            MetaProgressionMode.Full,
            new[] { TraitDefinition.Neutral() },
            LeverAbility(),
            inheritedAncestorTrait: null);

        // Insufficient weight (< 0.5 kg)
        var lowWeight = new PigResourceState(weightKg: 0.4f, stamina: 100.0f);
        var weightFail = BreedLoadoutEvaluator.TryActivateAbility(loadout, lowWeight);
        Assert.False(weightFail.Succeeded);
        Assert.Equal(AbilityActivationFailure.InsufficientWeight, weightFail.Failure);
        Assert.Equal(0.4, lowWeight.WeightKg, 4);
        Assert.Equal(100.0, lowWeight.Stamina, 4);
        Assert.Equal(0.0, lowWeight.CooldownRemainingSeconds, 4);

        // Insufficient stamina (< 20)
        var lowStamina = new PigResourceState(weightKg: 5.0f, stamina: 19.9f);
        var staminaFail = BreedLoadoutEvaluator.TryActivateAbility(loadout, lowStamina);
        Assert.False(staminaFail.Succeeded);
        Assert.Equal(AbilityActivationFailure.InsufficientStamina, staminaFail.Failure);
        Assert.Equal(5.0, lowStamina.WeightKg, 4);
        Assert.Equal(19.9, lowStamina.Stamina, 4);
        Assert.Equal(0.0, lowStamina.CooldownRemainingSeconds, 4);

        // Exact payment succeeds, then immediate second activation fails on cooldown without deducting
        var validState = new PigResourceState(weightKg: 0.5f, stamina: 20.0f);
        var ok = BreedLoadoutEvaluator.TryActivateAbility(loadout, validState);
        Assert.True(ok.Succeeded);
        Assert.Equal(0.0, validState.WeightKg, 4);
        Assert.Equal(0.0, validState.Stamina, 4);
        Assert.Equal(30.0, validState.CooldownRemainingSeconds, 4);

        var withResourcesOnCd = new PigResourceState(weightKg: 5.0f, stamina: 100.0f, cooldownRemainingSeconds: 5.0f);
        var cdFail = BreedLoadoutEvaluator.TryActivateAbility(loadout, withResourcesOnCd);
        Assert.False(cdFail.Succeeded);
        Assert.Equal(AbilityActivationFailure.OnCooldown, cdFail.Failure);
        Assert.Equal(5.0, withResourcesOnCd.WeightKg, 4);
        Assert.Equal(100.0, withResourcesOnCd.Stamina, 4);
        Assert.Equal(5.0, withResourcesOnCd.CooldownRemainingSeconds, 4);
    }

    private static ulong? FindAncestorTriggerSeed()
    {
        for (ulong seed = 1; seed < 1000; seed++)
        {
            if (RngStreams.Create(seed, "ancestor").NextFloat01() < BreedLoadoutEvaluator.AncestorTraitChance)
                return seed;
        }
        return null;
    }
}
