using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class PartyJournalTests
{
    private readonly RunScoringCalculator _calc = new RunScoringCalculator();

    private PartyJournalEntry Add(PartyJournal j, RunOutcome o, int stage, string breed, double breedMult)
        => j.Append(_calc.CalculateScore(o, stage, breedMult), breed);

    [Fact]
    public void J0_EmptyJournal_IsEmptyNotError()
    {
        var j = new PartyJournal();
        Assert.True(j.IsEmpty);
        Assert.Equal(0, j.Count);
        Assert.NotNull(j.Entries);
        Assert.Empty(j.Entries);
    }

    [Fact]
    public void J1_EscapeLandrace_Gives140()
    {
        var j = new PartyJournal();
        var e = Add(j, RunOutcome.Escape, 1, "breed.landrace", 1.0);
        Assert.Equal(RunOutcome.Escape, e.Outcome);
        Assert.Equal(1, e.Stage);
        Assert.Equal("breed.landrace", e.BreedId);
        Assert.Equal(1.0, e.Multiplier);
        Assert.Equal(140, e.Score);
    }

    [Fact]
    public void J2_DeathStage1_Gives63()
    {
        var j = new PartyJournal();
        var e = Add(j, RunOutcome.Death, 1, "breed.landrace", 1.0);
        Assert.Equal(RunOutcome.Death, e.Outcome);
        Assert.Equal(63, e.Score);
    }

    [Fact]
    public void J3_EscapeMangalica_Gives168()
    {
        var j = new PartyJournal();
        var e = Add(j, RunOutcome.Escape, 1, "breed.mangalica", 1.2);
        Assert.Equal("breed.mangalica", e.BreedId);
        Assert.Equal(1.2, e.Multiplier, precision: 9);
        Assert.Equal(168, e.Score);
    }

    [Fact]
    public void J4_TwoRuns_StaySeparateAndFirstNotOverwritten()
    {
        var j = new PartyJournal();
        Add(j, RunOutcome.Escape, 1, "breed.landrace", 1.0);
        var first = j.Entries[0];
        Add(j, RunOutcome.Death, 1, "breed.landrace", 1.0);

        Assert.Equal(2, j.Count);
        Assert.Same(first, j.Entries[0]);
        Assert.Equal((RunOutcome.Escape, 140), (j.Entries[0].Outcome, j.Entries[0].Score));
        Assert.Equal((RunOutcome.Death, 63), (j.Entries[1].Outcome, j.Entries[1].Score));
    }

    [Fact]
    public void J5_IdenticalTagFields_AreDistinguishedByRunNumber()
    {
        var j = new PartyJournal();
        Add(j, RunOutcome.Escape, 1, "breed.landrace", 1.0);
        Add(j, RunOutcome.Escape, 1, "breed.landrace", 1.0);

        Assert.Equal(2, j.Count);
        Assert.Equal(new[] { 1, 2 }, j.Entries.Select(e => e.RunNumber).OrderBy(n => n).ToArray());
        Assert.All(j.Entries, e => Assert.Equal(140, e.Score));
        Assert.NotSame(j.Entries[0], j.Entries[1]);

        // Re-reading does not add entries.
        Assert.Equal(2, j.Entries.Count);
        Assert.Equal(2, j.Count);
    }

    [Fact]
    public void Append_RejectsEmptyBreed()
    {
        var j = new PartyJournal();
        Assert.Throws<System.ArgumentException>(() => j.Append(_calc.CalculateScore(RunOutcome.Escape, 1), " "));
        Assert.True(j.IsEmpty);
    }

    [Fact]
    public void Scenarios_AreDeterministicOnRepeat()
    {
        string Run()
        {
            var j = new PartyJournal();
            Add(j, RunOutcome.Escape, 1, "breed.landrace", 1.0);
            Add(j, RunOutcome.Death, 1, "breed.landrace", 1.0);
            Add(j, RunOutcome.Escape, 1, "breed.mangalica", 1.2);
            return string.Join(";", j.Entries.Select(e => $"{e.RunNumber}:{e.Outcome}:{e.Stage}:{e.BreedId}:{e.Multiplier:R}:{e.Score}"));
        }
        Assert.Equal(Run(), Run());
    }
}
