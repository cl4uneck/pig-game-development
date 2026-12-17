using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class BoarChoiceCardTests
{
    private static readonly string[] Traits = { "t.neutral", "t.t1", "t.t2", "t.t3", "t.extra" };
    private static readonly string[] Abilities = { "a.a", "a.b", "a.c", "a.d" };

    [Theory]
    [InlineData(0, 1, 1, false)]
    [InlineData(1, 2, 2, true)]
    [InlineData(2, 4, 3, true)]
    [InlineData(50, 4, 3, true)]
    public void Build_UsesEvaluatorCapacity(int discoveries, int traits, int abilities, bool grants)
    {
        BreedCatalogCapacity expected = BreedLoadoutEvaluator.GetCatalogCapacity(discoveries);
        BoarChoiceCard card = BoarChoiceCard.Build("breed.a", discoveries, Traits, Abilities);

        Assert.Equal(expected, card.Capacity);
        Assert.Equal(traits, card.TraitOptions.Count);
        Assert.Equal(abilities, card.AbilityOptions.Count);
        Assert.Equal(grants, card.GrantsGenerationAbility);
    }

    [Theory]
    [InlineData(0, 0)]
    [InlineData(1, 1)]
    [InlineData(5, 1)]
    public void Build_NeverPromisesMoreThanOneTraitAndOneAbility(int discoveries, int abilityCount)
    {
        BoarChoiceCard card = BoarChoiceCard.Build("breed.a", discoveries, Traits, Abilities);

        Assert.Equal(1, card.SelectableTraitCount);
        Assert.Equal(abilityCount, card.SelectableAbilityCount);
    }

    [Fact]
    public void Build_IsOrderIndependentAndRepeatable()
    {
        BoarChoiceCard a = BoarChoiceCard.Build("breed.a", 2, Traits, Abilities);
        BoarChoiceCard b = BoarChoiceCard.Build(
            "breed.a", 2, Traits.Reverse().Concat(Traits), Abilities.Reverse());
        BoarChoiceCard c = BoarChoiceCard.Build("breed.a", 2, Traits, Abilities);

        Assert.Equal(a.TraitOptions, b.TraitOptions);
        Assert.Equal(a.AbilityOptions, b.AbilityOptions);
        Assert.Equal(a.TraitOptions, c.TraitOptions);
        Assert.Equal(new[] { "t.extra", "t.neutral", "t.t1", "t.t2" }, a.TraitOptions);
    }

    [Fact]
    public void Build_SmallPoolOrEmptyIdsAreNotPadded()
    {
        BoarChoiceCard card = BoarChoiceCard.Build("breed.a", 2, new[] { "t.x", "", "t.x" }, new string[0]);

        Assert.Equal(new[] { "t.x" }, card.TraitOptions);
        Assert.Empty(card.AbilityOptions);
        Assert.Equal(0, card.SelectableAbilityCount);
    }

    [Fact]
    public void Build_RejectsInvalidInput()
    {
        Assert.Throws<System.ArgumentException>(() => BoarChoiceCard.Build(" ", 0, Traits, Abilities));
        Assert.Throws<System.ArgumentOutOfRangeException>(() => BoarChoiceCard.Build("b", -1, Traits, Abilities));
    }
}
