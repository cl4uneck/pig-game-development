using Xunit;

namespace Sim.Core.Tests;

public class RunEndJournalWriterTests
{
    private static RunEndResult Ended(bool escaped = false, bool abandon = false, RunParticipant p = RunParticipant.Alive, int free = 1)
        => RunEndEvaluator.Evaluate(new[] { p }, free, escaped, abandon);

    private static RunEndResult AllDead()
        => RunEndEvaluator.Evaluate(new[] { RunParticipant.Dead }, 0);

    [Fact]
    public void Escape_WritesEscapeEntry_J1()
    {
        var w = new RunEndJournalWriter(new PartyJournal());
        Assert.True(w.TryRecord(1, Ended(escaped: true), 1, "breed.landrace", out var e));
        Assert.Equal(RunOutcome.Escape, e!.Outcome);
        Assert.Equal(140, e.Score);
        Assert.Equal(1.0, e.Multiplier);
    }

    [Fact]
    public void AllDead_WritesDeathEntry_J2()
    {
        var w = new RunEndJournalWriter(new PartyJournal());
        Assert.True(w.TryRecord(1, AllDead(), 1, "breed.landrace", out var e));
        Assert.Equal(RunOutcome.Death, e!.Outcome);
        Assert.Equal(63, e.Score);
    }

    [Fact]
    public void Abandon_WritesSlaughterEntry()
    {
        var w = new RunEndJournalWriter(new PartyJournal());
        Assert.True(w.TryRecord(1, Ended(abandon: true), 1, "breed.landrace", out var e));
        Assert.Equal(RunOutcome.Slaughter, e!.Outcome);
    }

    [Fact]
    public void Mangalica_KeepsBreedAndMultiplier_J3()
    {
        var w = new RunEndJournalWriter(new PartyJournal());
        w.TryRecord(1, Ended(escaped: true), 1, "breed.mangalica", out var e, breedMult: 1.2);
        Assert.Equal("breed.mangalica", e!.BreedId);
        Assert.Equal(1.2, e.Multiplier);
        Assert.Equal(168, e.Score);
    }

    [Fact]
    public void RepeatSameRunNumber_NoSecondEntry()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        var end = Ended(escaped: true);
        Assert.True(w.TryRecord(1, end, 1, "breed.landrace", out var first));
        Assert.False(w.TryRecord(1, end, 1, "breed.landrace", out var again));
        Assert.Same(first, again);
        Assert.Equal(1, journal.Count);
    }

    [Fact]
    public void NotEndedAndPreviousReason_WriteNothing()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        Assert.False(w.TryRecord(1, Ended(), 1, "breed.landrace", out var none));
        Assert.Null(none);
        var repeat = RunEndEvaluator.Evaluate(new[] { RunParticipant.Alive }, 1, escaped: true, previousReason: RunEndReason.Escaped);
        Assert.False(w.TryRecord(1, repeat, 1, "breed.landrace", out _));
        Assert.True(journal.IsEmpty);
    }

    [Fact]
    public void ReturnedEscapeAttempt_WritesNothing_ThenLaterRunRecords()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        var returned = new EscapeAttemptResult(EscapeAttemptOutcome.Returned, 1, 0, 1, 0.55, 0.8, 0.9f, 0.9f);
        Assert.False(w.TryRecordEscapeAttempt(1, returned, "breed.landrace", out var e));
        Assert.Null(e);
        Assert.True(journal.IsEmpty);
        var escaped = new EscapeAttemptResult(EscapeAttemptOutcome.Escaped, 1, 0, 0, 0.55, 0.8, 0.1f, null);
        Assert.True(w.TryRecordEscapeAttempt(1, escaped, "breed.landrace", out e));
        Assert.Equal(RunOutcome.Escape, e!.Outcome);
        var died = new EscapeAttemptResult(EscapeAttemptOutcome.Died, 1, 0, 1, 0.55, 0.8, 0.9f, 0.1f);
        Assert.True(w.TryRecordEscapeAttempt(2, died, "breed.landrace", out e));
        Assert.Equal(RunOutcome.Death, e!.Outcome);
    }

    [Fact]
    public void TwoRuns_KeepOrderAndSeparateEntries_J4J5()
    {
        var journal = new PartyJournal();
        var w = new RunEndJournalWriter(journal);
        w.TryRecord(1, Ended(escaped: true), 1, "breed.landrace", out _);
        w.TryRecord(2, Ended(escaped: true), 1, "breed.landrace", out _);
        w.TryRecord(2, Ended(escaped: true), 1, "breed.landrace", out _);
        Assert.Equal(2, journal.Count);
        Assert.Equal(1, journal.Entries[0].RunNumber);
        Assert.Equal(2, journal.Entries[1].RunNumber);
    }
}
