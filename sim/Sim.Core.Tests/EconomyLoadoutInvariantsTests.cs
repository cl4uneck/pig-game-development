using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M4-QA-ECONOMY-LOADOUT: инварианты E06-E10 из design/m4-economy-progression-invariants.md (§7).
/// Продукционный код не меняется. Негативный контроль: проверяющие функции принимают делегат реализации,
/// запускаются на настоящем Sim.Core (ноль нарушений) и на намеренно сломанной копии (нарушения найдены).
/// </summary>
public class EconomyLoadoutInvariantsTests
{
    private const string Breed = "breed.landrace";
    private const float Eps = 1e-4f;

    // Пресет §6: fixture.
    private static AbilityDefinition Lever() => new(
        id: "lever", weightCostKg: 0.5f, staminaCost: 20f,
        fullCooldownSeconds: 30f, reducedCooldownSeconds: 60f,
        overrideDurationSeconds: 8f);

    private static AbilityDefinition PlainAbility() => new("plain");

    private static TraitDefinition Broad() => new("broad_snout", "tempo_noise", durationMultiplier: 0.8f, noiseMultiplier: 1.25f);
    private static TraitDefinition T2() => new("T2", "tempo_noise", durationMultiplier: 1.25f, noiseMultiplier: 0.8f);
    private static TraitDefinition T3() => new("T3", "stamina", staminaCostMultiplier: 0.8f, cooldownMultiplier: 1.25f);
    private static TraitDefinition Greedy() => new("greedy", "appetite", noiseMultiplier: 1.1f);

    private static TraitDefinition[] Catalog() => new[] { Broad(), T2(), T3(), Greedy() };

    private static Pcg32 Rng(ulong seed) => RngStreams.Create(seed, "economy.loadout");

    /// <summary>Сид, при котором предок наследуется (или нет) для пула из одной черты.</summary>
    private static ulong FindSeed(bool inherits)
    {
        for (ulong s = 1; s < 10000; s++)
        {
            bool hit = Rng(s).NextFloat01() < BreedLoadoutEvaluator.AncestorTraitChance;
            if (hit == inherits) return s;
        }
        throw new InvalidOperationException("no seed");
    }

    private static ResolvedLoadout Resolve(int gen, MetaProgressionMode mode, TraitDefinition? boar,
        TraitDefinition? ancestor, AbilityDefinition? ability, bool inherit) =>
        BreedLoadoutEvaluator.ResolveLoadout(Breed, gen, mode, boar,
            ancestor == null ? null : new[] { ancestor }, ability, Rng(FindSeed(inherit)));

    // ---------- проверяющие функции (принимают реализацию) ----------

    private delegate BreedCatalogCapacity CapacityFn(int uniqueDiscoveries);
    private delegate IReadOnlyList<TraitDefinition> MergeFn(TraitDefinition boar, TraitDefinition ancestor);
    private delegate float DurationFn(IReadOnlyList<TraitDefinition> traits, float? abilityOverride, float baseDuration);

    private static List<string> CapacityViolations(CapacityFn fn)
    {
        var v = new List<string>();
        for (int n = 0; n <= 12; n++)
        {
            var exp = n == 0 ? new BreedCatalogCapacity(1, 1)
                : n == 1 ? new BreedCatalogCapacity(2, 2)
                : new BreedCatalogCapacity(4, 3);
            var got = fn(n);
            if (!got.Equals(exp)) v.Add($"n={n}: {got.TraitCatalogMax}/{got.AbilityCatalogMax} != {exp.TraitCatalogMax}/{exp.AbilityCatalogMax}");
        }
        return v;
    }

    private static List<string> SlotViolations(MergeFn fn)
    {
        var v = new List<string>();
        foreach (var boar in Catalog())
        foreach (var anc in Catalog())
        {
            var res = fn(boar, anc);
            if (res.Count > BreedLoadoutEvaluator.MaxActiveTraitsFull) v.Add($"{boar.Id}+{anc.Id}: slots={res.Count}");
            if (res.Select(t => t.Id).Distinct().Count() != res.Count) v.Add($"{boar.Id}+{anc.Id}: duplicate trait id");
            var groups = res.Where(t => t.ExclusiveGroup.Length > 0).Select(t => t.ExclusiveGroup).ToList();
            if (groups.Distinct().Count() != groups.Count) v.Add($"{boar.Id}+{anc.Id}: same exclusiveGroup twice");
        }
        return v;
    }

    private static List<string> DurationViolations(DurationFn fn)
    {
        var v = new List<string>();
        void Check(string name, float got, float exp)
        {
            if (Math.Abs(got - exp) > Eps) v.Add($"{name}: {got} != {exp}");
        }
        Check("broad alone", fn(new[] { Broad() }, null, 12f), 9.6f);
        Check("broad + ability", fn(new[] { Broad() }, 8f, 12f), 8f);   // min(12*0.8, 8) = 8
        Check("T2 + ability", fn(new[] { T2() }, 8f, 12f), 10f);        // 8 * 1.25
        Check("ability only", fn(new[] { TraitDefinition.Neutral() }, 8f, 12f), 8f);
        return v;
    }

    // ---------- реализации: настоящая и сломанные ----------

    private static BreedCatalogCapacity RealCapacity(int n) => BreedLoadoutEvaluator.GetCatalogCapacity(n);
    private static BreedCatalogCapacity UncappedCapacity(int n) => new(n + 1, n + 1); // мутант: лимит снят

    private static IReadOnlyList<TraitDefinition> RealMerge(TraitDefinition boar, TraitDefinition anc)
    {
        // Предок гарантированно выпал: ищем сид, а пул из одной черты даёт нужного предка.
        return BreedLoadoutEvaluator.ResolveLoadout(Breed, 2, MetaProgressionMode.Full, boar, new[] { anc },
            Lever(), Rng(FindSeed(true))).ActiveTraits;
    }

    private static IReadOnlyList<TraitDefinition> NoCapMerge(TraitDefinition boar, TraitDefinition anc) =>
        new[] { boar, anc }; // мутант: нет замены по группе, нет дедупликации

    private static float RealDuration(IReadOnlyList<TraitDefinition> traits, float? ov, float baseDur)
    {
        var ability = new AbilityDefinition("a", overrideDurationSeconds: ov);
        var loadout = new ResolvedLoadout(Breed, 2, MetaProgressionMode.Full, traits, ability, null);
        return BreedLoadoutEvaluator.EvaluateAction(loadout, baseDur, 10f, useActiveAbility: true).DurationSeconds;
    }

    private static float MultiplicativeDuration(IReadOnlyList<TraitDefinition> traits, float? ov, float baseDur)
    {
        float d = ov ?? baseDur; // мутант: ускорения одной оси перемножаются
        foreach (var t in traits) d *= t.DurationMultiplier;
        return d;
    }

    // ---------- E06 ----------

    [Fact]
    public void E06_UnlockThresholdsSaturateAtFourAndThree()
    {
        Assert.Empty(CapacityViolations(RealCapacity));
        Assert.Equal(4, BreedLoadoutEvaluator.MaxTraitCatalog);
        Assert.Equal(3, BreedLoadoutEvaluator.MaxAbilityCatalog);
        Assert.Equal(2, BreedLoadoutEvaluator.MaxActiveTraitsFull);
        Assert.Equal(1, BreedLoadoutEvaluator.MaxActiveTraitsReduced);
        Assert.Equal(1, BreedLoadoutEvaluator.MaxActiveAbilities);
    }

    [Fact]
    public void E06_AllTraitPairsAndAbilities_NeverExceedActiveLimits_ForG1G3G10()
    {
        var traits = Catalog().Concat(new[] { TraitDefinition.Neutral() }).ToArray();
        var abilities = new AbilityDefinition?[] { null, Lever(), PlainAbility() };
        foreach (int gen in new[] { 1, 3, 10 })
        foreach (var mode in new[] { MetaProgressionMode.Full, MetaProgressionMode.Reduced, MetaProgressionMode.Off })
        foreach (var boar in traits)
        foreach (var anc in traits)
        foreach (var ab in abilities)
        for (ulong seed = 1; seed <= 20; seed++)
        {
            var l = BreedLoadoutEvaluator.ResolveLoadout(Breed, gen, mode, boar, new[] { anc }, ab, Rng(seed));
            int maxTraits = mode == MetaProgressionMode.Full && gen > 1 ? 2 : 1;
            Assert.InRange(l.ActiveTraits.Count, 1, maxTraits);
            Assert.True(l.ActiveAbility == null || (mode != MetaProgressionMode.Off && gen > 1));
            var groups = l.ActiveTraits.Where(t => t.ExclusiveGroup.Length > 0).Select(t => t.ExclusiveGroup).ToList();
            Assert.Equal(groups.Count, groups.Distinct().Count());
            Assert.Equal(l.ActiveTraits.Count, l.ActiveTraits.Select(t => t.Id).Distinct().Count());
        }
    }

    [Fact(Skip = "E06 'нет старых эффектов': в текущем API нет модели «старых» эффектов черт, проверить нечем; вернуться при появлении миграции каталога")]
    public void E06_NoLegacyEffects() { }

    // ---------- E07 ----------

    [Fact]
    public void E07_AncestorInSameGroup_ReplacesBoarTraitCompletely()
    {
        var l = Resolve(2, MetaProgressionMode.Full, Broad(), T2(), Lever(), inherit: true);
        Assert.Single(l.ActiveTraits);
        Assert.Equal("T2", l.ActiveTraits[0].Id);
        Assert.Equal("T2", l.InheritedAncestorTrait!.Id);
        // Нет двойного эффекта: действует множитель только предка (штраф 1.25 сохранён), ускорение 0.8 исчезло.
        var r = BreedLoadoutEvaluator.EvaluateAction(l, 12f, 10f, useActiveAbility: false);
        Assert.Equal(15f, r.DurationSeconds, 3);
    }

    [Fact]
    public void E07_AncestorInOtherGroup_TakesSecondSlot_PenaltyKept_NoThirdSlot()
    {
        var l = Resolve(2, MetaProgressionMode.Full, T3(), T2(), Lever(), inherit: true);
        Assert.Equal(2, l.ActiveTraits.Count);
        Assert.Equal(new[] { "T3", "T2" }, l.ActiveTraits.Select(t => t.Id).ToArray());
        var r = BreedLoadoutEvaluator.EvaluateAction(l, 12f, 10f, useActiveAbility: true);
        Assert.Equal(10f, r.DurationSeconds, 3);       // min(12, 8) * 1.25, штраф T2 остался
        Assert.Equal(16f, r.AbilityStaminaCost, 3);    // T3
        Assert.Equal(37.5f, r.AbilityCooldownSeconds, 3); // штраф кулдауна T3 остался
        Assert.Equal(1, BreedLoadoutEvaluator.MaxActiveAbilities);
    }

    [Fact]
    public void E07_IdenticalTrait_DoesNotStack_AndBothRngOutcomesAreValid()
    {
        var same = Resolve(2, MetaProgressionMode.Full, T3(), T3(), Lever(), inherit: true);
        Assert.Single(same.ActiveTraits);
        var r = BreedLoadoutEvaluator.EvaluateAction(same, 12f, 10f, useActiveAbility: true);
        Assert.Equal(16f, r.AbilityStaminaCost, 3);    // 20*0.8, а не 20*0.64

        var miss = Resolve(2, MetaProgressionMode.Full, Broad(), T2(), Lever(), inherit: false);
        Assert.Single(miss.ActiveTraits);
        Assert.Equal("broad_snout", miss.ActiveTraits[0].Id);
        Assert.Null(miss.InheritedAncestorTrait);
    }

    [Fact]
    public void E07_SlotLimitCheck_RealPasses_UncappedMutantsAreCaught()
    {
        Assert.Empty(SlotViolations(RealMerge));
        Assert.NotEmpty(SlotViolations(NoCapMerge));
        Assert.NotEmpty(CapacityViolations(UncappedCapacity));
    }

    // ---------- E08 ----------

    [Fact]
    public void E08_Modes_FullReducedOff_CooldownsAndCatalogPreserved()
    {
        var progress = new BreedProgressState();
        progress.RecordDiscovery(DiscoveryKind.Route, Breed, "r1");
        progress.RecordDiscovery(DiscoveryKind.Ending, Breed, "e1");
        var capBefore = progress.GetCatalogCapacity(Breed);

        var off = Resolve(3, MetaProgressionMode.Off, T3(), null, Lever(), false);
        Assert.True(off.ActiveTraits[0].IsNeutral);
        Assert.Null(off.ActiveAbility);
        Assert.Equal(capBefore, progress.GetCatalogCapacity(Breed)); // каталог не стёрт

        var reduced = Resolve(3, MetaProgressionMode.Reduced, TraitDefinition.Neutral(), null, Lever(), false);
        Assert.Single(reduced.ActiveTraits);
        Assert.Equal(60f, BreedLoadoutEvaluator.EvaluateAction(reduced, 12f, 10f, true).AbilityCooldownSeconds, 3);

        var reducedT3 = Resolve(3, MetaProgressionMode.Reduced, T3(), T2(), Lever(), true);
        Assert.Single(reducedT3.ActiveTraits);
        Assert.Equal(75f, BreedLoadoutEvaluator.EvaluateAction(reducedT3, 12f, 10f, true).AbilityCooldownSeconds, 3);

        var fullT3 = Resolve(3, MetaProgressionMode.Full, T3(), null, Lever(), false);
        Assert.Equal(37.5f, BreedLoadoutEvaluator.EvaluateAction(fullT3, 12f, 10f, true).AbilityCooldownSeconds, 3);

        // Следующий помёт снова Full: режим не липнет, способность возвращается.
        var next = Resolve(4, MetaProgressionMode.Full, T3(), null, Lever(), false);
        Assert.NotNull(next.ActiveAbility);
        Assert.Equal(30f, BreedLoadoutEvaluator.EvaluateAction(Resolve(4, MetaProgressionMode.Full, TraitDefinition.Neutral(), null, Lever(), false), 12f, 10f, true).AbilityCooldownSeconds, 3);
    }

    // ---------- E09 ----------

    [Fact]
    public void E09_GenerationNumberDoesNotChangeBaseStatsOrPrices()
    {
        ActionEvaluationResult? first = null;
        foreach (int gen in new[] { 2, 3, 7, 10, 50 })
        {
            var l = BreedLoadoutEvaluator.ResolveLoadout(Breed, gen, MetaProgressionMode.Full, T3(), null, Lever(), Rng(5));
            var r = BreedLoadoutEvaluator.EvaluateAction(l, 12f, 10f, true);
            first ??= r;
            Assert.Equal(first.Value.DurationSeconds, r.DurationSeconds);
            Assert.Equal(first.Value.Noise, r.Noise);
            Assert.Equal(first.Value.AbilityStaminaCost, r.AbilityStaminaCost);
            Assert.Equal(first.Value.AbilityWeightCostKg, r.AbilityWeightCostKg);
            Assert.Equal(first.Value.AbilityCooldownSeconds, r.AbilityCooldownSeconds);
        }
    }

    [Fact]
    public void E09_LifeSkillsAreNotInheritedByNewLitter()
    {
        var catalog = new Dictionary<int, IReadOnlyList<string>> { [1] = new[] { "quiet_step", "strong_push" } };
        var life1 = new SkillLevelChoice(catalog);
        Assert.True(life1.TryChoose("pig-a", 1, "quiet_step"));

        // Смерть и новый помёт: новая жизнь = новый экземпляр, чужие/прежние навыки не видны.
        var life2 = new SkillLevelChoice(catalog);
        Assert.False(life2.TryGetChoice("pig-a", 1, out var inherited));
        Assert.Null(inherited);
        Assert.False(life2.TryGetChoice("pig-b", 1, out _));
        Assert.True(life2.TryChoose("pig-a", 1, "strong_push"));

        // Внутри жизни выбор не перезаписывается.
        Assert.False(life1.TryChoose("pig-a", 1, "strong_push"));
        Assert.True(life1.TryGetChoice("pig-a", 1, out var kept));
        Assert.Equal("quiet_step", kept);
    }

    // ---------- E10 ----------

    [Fact]
    public void E10_AbilityOnTopOfTrait_TimeIsMinNotProduct()
    {
        Assert.Empty(DurationViolations(RealDuration));
        Assert.NotEmpty(DurationViolations(MultiplicativeDuration)); // Red: перемножение 8*0.8=6.4 ловится
    }

    [Fact]
    public void E10_T3_CostsSixteenInsteadOfTwenty_PenaltyRemains()
    {
        var l = Resolve(2, MetaProgressionMode.Full, T3(), null, Lever(), false);
        var r = BreedLoadoutEvaluator.EvaluateAction(l, 12f, 10f, true);
        Assert.Equal(16f, r.AbilityStaminaCost, 3);
        Assert.Equal(0.5f, r.AbilityWeightCostKg, 3);
        Assert.Equal(37.5f, r.AbilityCooldownSeconds, 3); // штраф кулдауна T3 не исчез

        var res = new PigResourceState(weightKg: 10f, stamina: 100f);
        var act = BreedLoadoutEvaluator.TryActivateAbility(l, res);
        Assert.True(act.Succeeded);
        Assert.Equal(84f, res.Stamina, 3);
        Assert.Equal(37.5f, res.CooldownRemainingSeconds, 3);
        // Повтор до окончания кулдауна отклоняется и ничего не списывает.
        Assert.Equal(AbilityActivationFailure.OnCooldown, BreedLoadoutEvaluator.TryActivateAbility(l, res).Failure);
        Assert.Equal(84f, res.Stamina, 3);

        // Без T3 цена 20.
        var plain = Resolve(2, MetaProgressionMode.Full, TraitDefinition.Neutral(), null, Lever(), false);
        Assert.Equal(20f, BreedLoadoutEvaluator.EvaluateAction(plain, 12f, 10f, true).AbilityStaminaCost, 3);
    }
}
