using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Acceptance cases J0-J5 of testing/m4-party-journal-acceptance.md (pig-game-base) as a
/// table of fixtures run through RunScoringCalculator -> PartyJournal and RunEndJournalWriter.
/// Sort direction and UI fields are open questions of the document and are not asserted.
/// </summary>
public class PartyJournalAcceptanceCasesTests
{
    private const string Landrace = "breed.landrace";
    private const string Mangalica = "breed.mangalica";

    private readonly RunScoringCalculator _calc = new RunScoringCalculator();

    private PartyJournalEntry Add(PartyJournal j, RunOutcome o, string breed, double breedMult)
        => j.Append(_calc.CalculateScore(o, 1, breedMult, 1.0, 1.0), breed);

    [Fact]
    public void J0_EmptyJournal_HasNoEntries_AndIsNotAnError()
    {
        var j = new PartyJournal();
        var ex = Record.Exception(() => j.Entries.ToList());
        Assert.Null(ex);
        Assert.NotNull(j.Entries);
        Assert.True(j.IsEmpty);
        Assert.Equal(0, j.Count);
        Assert.Empty(j.Entries);
    }

    [Fact]
    public void J0_AfterFirstRecord_JournalIsNoLongerEmpty()
    {
        var j = new PartyJournal();
        Add(j, RunOutcome.Escape, Landrace, 1.0);
        Assert.False(j.IsEmpty);
        Assert.Equal(1, j.Count);
    }

    [Theory]
    [InlineData(RunOutcome.Escape, Landrace, 1.0, 140)]
    [InlineData(RunOutcome.Death, Landrace, 1.0, 63)]
    [InlineData(RunOutcome.Escape, Mangalica, 1.2, 168)]
    public void J1_J2_J3_FixtureRows_GiveOutcomeBreedMultiplierScore(RunOutcome outcome, string breed, double m, int score)
    {
        var j = new PartyJournal();
        var w = new RunEndJournalWriter(j);
        var end = outcome == RunOutcome.Escape
            ? RunEndEvaluator.Evaluate(new[] { RunParticipant.Alive }, 1, true)
            : RunEndEvaluator.Evaluate(new[] { RunParticipant.Dead }, 0);
        Assert.True(w.TryRecord(1, end, 1, breed, out _, breedMult: m));
        var e = Assert.Single(j.Entries);
        Assert.Equal(outcome, e.Outcome);
        Assert.Equal(1, e.Stage);
        Assert.Equal(breed, e.BreedId);
        Assert.Equal(m, e.Multiplier);
        Assert.Equal(score, e.Score);
    }

    [Fact]
    public void J2_DeathDiffersFromEscape_SameStageAndMultiplier()
    {
        var j = new PartyJournal();
        var escape = Add(j, RunOutcome.Escape, Landrace, 1.0);
        var death = Add(j, RunOutcome.Death, Landrace, 1.0);
        Assert.Equal(escape.Stage, death.Stage);
        Assert.Equal(escape.Multiplier, death.Multiplier);
        Assert.NotEqual(escape.Outcome, death.Outcome);
        Assert.NotEqual(escape.Score, death.Score);
        Assert.Equal(2, j.Count);
    }

    [Fact]
    public void J3_Mangalica_KeepsBreedAndMultiplier_DifferentFromJ1()
    {
        var j = new PartyJournal();
        var landrace = Add(j, RunOutcome.Escape, Landrace, 1.0);
        var mangalica = Add(j, RunOutcome.Escape, Mangalica, 1.2);
        Assert.Equal(landrace.Outcome, mangalica.Outcome);
        Assert.NotEqual(landrace.BreedId, mangalica.BreedId);
        Assert.NotEqual(landrace.Multiplier, mangalica.Multiplier);
        Assert.Equal(168, mangalica.Score);
        Assert.Equal(140, landrace.Score);
    }

    [Fact]
    public void J4_TwoSequentialRuns_StaySeparateEntries_AndFirstIsNotOverwritten()
    {
        var j = new PartyJournal();
        var first = Add(j, RunOutcome.Escape, Landrace, 1.0);
        var firstSnapshot = (first.RunNumber, first.Outcome, first.Stage, first.BreedId, first.Multiplier, first.Score);
        var second = Add(j, RunOutcome.Death, Landrace, 1.0);

        Assert.Equal(2, j.Count);
        Assert.NotSame(first, second);
        Assert.Equal(firstSnapshot, (first.RunNumber, first.Outcome, first.Stage, first.BreedId, first.Multiplier, first.Score));
        Assert.Equal((RunOutcome.Escape, 140), (first.Outcome, first.Score));
        Assert.Equal((RunOutcome.Death, 63), (second.Outcome, second.Score));
        Assert.Equal(1, first.RunNumber);
        Assert.Equal(2, second.RunNumber);

        // "Reopen": reading the entries again gives the same two records.
        var reopened = j.Entries.ToList();
        Assert.Equal(2, reopened.Count);
        Assert.Same(first, reopened[0]);
        Assert.Same(second, reopened[1]);
    }

    [Fact]
    public void J4_ThroughWriter_TwoRunNumbers_TwoEntriesWithOwnData()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        var escaped = RunEndEvaluator.Evaluate(new[] { RunParticipant.Alive }, 1, true);
        var allDead = RunEndEvaluator.Evaluate(new[] { RunParticipant.Dead }, 0);

        Assert.True(w.TryRecord(1, escaped, 1, Landrace, out var a));
        Assert.True(w.TryRecord(2, allDead, 1, Landrace, out var b));
        Assert.Equal(2, journal.Count);
        Assert.Equal((RunOutcome.Escape, 140), (a!.Outcome, a.Score));
        Assert.Equal((RunOutcome.Death, 63), (b!.Outcome, b.Score));
    }

    [Fact]
    public void J5_TwoRunsWithEqualTagFields_AreTwoDistinctEntries()
    {
        var j = new PartyJournal();
        var a = Add(j, RunOutcome.Escape, Landrace, 1.0);
        var b = Add(j, RunOutcome.Escape, Landrace, 1.0);

        Assert.Equal(2, j.Count);
        Assert.NotSame(a, b);
        Assert.Equal((a.Outcome, a.Stage, a.BreedId, a.Multiplier, a.Score), (b.Outcome, b.Stage, b.BreedId, b.Multiplier, b.Score));
        Assert.Equal(140, a.Score);
        Assert.NotEqual(a.RunNumber, b.RunNumber);
        Assert.Equal(new[] { 1, 2 }, j.Entries.Select(e => e.RunNumber).OrderBy(n => n).ToArray());
    }

    [Fact]
    public void J5_Reopen_DoesNotAddOrMergeEntries()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        var escaped = RunEndEvaluator.Evaluate(new[] { RunParticipant.Alive }, 1, true);
        Assert.True(w.TryRecord(1, escaped, 1, Landrace, out var a));
        Assert.True(w.TryRecord(2, escaped, 1, Landrace, out var b));

        for (int open = 0; open < 2; open++)
        {
            Assert.Equal(2, journal.Entries.Count);
            Assert.All(journal.Entries, e => Assert.Equal(140, e.Score));
            // one-to-one link between journal entries and source runs 1 and 2
            Assert.Equal(new[] { a, b }.OrderBy(e => e!.RunNumber), journal.Entries.OrderBy(e => e.RunNumber));
        }

        // Repeated finalisation of the same source run must not add or duplicate.
        Assert.False(w.TryRecord(1, escaped, 1, Landrace, out var again));
        Assert.Same(a, again);
        Assert.Equal(2, journal.Count);
    }
}
