using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class SkillLevelChoiceTests
{
    private static Dictionary<int, IReadOnlyList<string>> Catalog() => new()
    {
        [1] = new[] { "quiet_step", "strong_push" },
        [2] = new[] { "quick_dig", "long_sprint" }
    };

    [Fact]
    public void FirstChoiceIsStored_ReplaysAndOtherBranchesDoNotGrantAgain()
    {
        var choices = new SkillLevelChoice(Catalog());
        Assert.False(choices.TryGetChoice("pig-a", 1, out var before));
        Assert.Null(before);

        int grants = 0;
        foreach (string id in new[] { "quiet_step", "quiet_step", "strong_push", "unknown" })
        {
            if (choices.TryChoose("pig-a", 1, id)) grants++;
        }

        Assert.Equal(1, grants);
        Assert.True(choices.TryGetChoice("pig-a", 1, out var selected));
        Assert.Equal("quiet_step", selected);
    }

    [Fact]
    public void LevelsAndPigsHaveIndependentChoices()
    {
        var choices = new SkillLevelChoice(Catalog());
        Assert.True(choices.TryChoose("pig-a", 1, "quiet_step"));
        Assert.True(choices.TryChoose("pig-a", 2, "long_sprint"));
        Assert.True(choices.TryChoose("pig-b", 1, "strong_push"));
        Assert.True(choices.TryChoose("pig-b", 2, "long_sprint"));

        Assert.True(choices.TryGetChoice("pig-a", 1, out var a1));
        Assert.True(choices.TryGetChoice("pig-a", 2, out var a2));
        Assert.True(choices.TryGetChoice("pig-b", 1, out var b1));
        Assert.True(choices.TryGetChoice("pig-b", 2, out var b2));
        Assert.Equal("quiet_step", a1);
        Assert.Equal("long_sprint", a2);
        Assert.Equal("strong_push", b1);
        Assert.Equal("long_sprint", b2);
        Assert.False(choices.TryGetChoice("pig-c", 1, out _));
    }

    [Theory]
    [InlineData(1, "unknown")]
    [InlineData(1, "quick_dig")]
    [InlineData(1, "QUIET_STEP")]
    [InlineData(1, " quiet_step")]
    [InlineData(1, null)]
    [InlineData(1, "")]
    [InlineData(1, " ")]
    [InlineData(0, "quiet_step")]
    [InlineData(-1, "quiet_step")]
    [InlineData(99, "quiet_step")]
    public void InvalidChoiceDoesNotReserveLevelOrChangeExistingChoice(int level, string? id)
    {
        var choices = new SkillLevelChoice(Catalog());
        Assert.False(choices.TryChoose("pig-a", level, id));
        Assert.False(choices.TryGetChoice("pig-a", level, out var missing));
        Assert.Null(missing);
        Assert.True(choices.TryChoose("pig-a", 1, "quiet_step"));
        Assert.False(choices.TryChoose("pig-a", level, id));
        Assert.True(choices.TryGetChoice("pig-a", 1, out var selected));
        Assert.Equal("quiet_step", selected);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    public void InvalidPigIsRejected(string? pigId)
    {
        var choices = new SkillLevelChoice(Catalog());
        Assert.False(choices.TryChoose(pigId, 1, "quiet_step"));
        Assert.False(choices.TryGetChoice(pigId, 1, out var selected));
        Assert.Null(selected);
        Assert.True(choices.TryChoose("pig-a", 1, "quiet_step"));
    }

    [Fact]
    public void CatalogIsCopiedAndIdsUseOrdinalComparison()
    {
        var options = new[] { "quiet_step", "strong_push" };
        var catalog = Catalog();
        catalog[1] = options;
        var choices = new SkillLevelChoice(catalog);
        options[0] = "replacement";
        catalog.Clear();

        Assert.False(choices.TryChoose("pig-a", 1, "replacement"));
        Assert.True(choices.TryChoose("pig-a", 1, "quiet_step"));
        Assert.True(choices.TryChoose("PIG-A", 1, "strong_push"));
        Assert.True(choices.TryGetChoice("pig-a", 1, out var lower));
        Assert.True(choices.TryGetChoice("PIG-A", 1, out var upper));
        Assert.Equal("quiet_step", lower);
        Assert.Equal("strong_push", upper);
    }

    [Fact]
    public void ReplayingSameInputsProducesSameDecisionsAndChoices()
    {
        var first = new SkillLevelChoice(Catalog());
        var second = new SkillLevelChoice(Catalog());
        var commands = new[]
        {
            ("pig-a", 1, "unknown"), ("pig-b", 1, "strong_push"),
            ("pig-a", 1, "quiet_step"), ("pig-a", 1, "quiet_step"),
            ("pig-a", 1, "strong_push"), ("pig-a", 2, "quick_dig")
        };
        bool[] expected = { false, true, true, false, false, true };
        for (int i = 0; i < commands.Length; i++)
        {
            var (pig, level, skill) = commands[i];
            Assert.Equal(expected[i], first.TryChoose(pig, level, skill));
            Assert.Equal(expected[i], second.TryChoose(pig, level, skill));
            Assert.Equal(first.TryGetChoice(pig, level, out var a),
                second.TryGetChoice(pig, level, out var b));
            Assert.Equal(a, b);
        }
    }

    [Fact]
    public void NullCatalogIsRejected()
    {
        Assert.Throws<ArgumentNullException>(() => new SkillLevelChoice(null!));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(-1)]
    public void NonPositiveCatalogLevelIsRejected(int level)
    {
        Assert.Throws<ArgumentException>(() => new SkillLevelChoice(
            new Dictionary<int, IReadOnlyList<string>> { [level] = new[] { "skill" } }));
    }

    [Fact]
    public void InvalidCatalogOptionsAreRejected()
    {
        foreach (IReadOnlyList<string> options in new IReadOnlyList<string>[]
                 { null!, Array.Empty<string>(), new[] { "" }, new[] { " " }, new string[] { null! }, new[] { "skill", "skill" } })
        {
            Assert.Throws<ArgumentException>(() => new SkillLevelChoice(
                new Dictionary<int, IReadOnlyList<string>> { [1] = options }));
        }
    }
}
