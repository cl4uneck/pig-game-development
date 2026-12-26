using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

// R18-R21, R24, R29-R30, B11: a death tag for a lost life is shown separately from the final
// PartyJournal record; only the actual EscapeAttemptCommit result creates tags and points.
public class EscapeScoreTagsTests
{
    private const int Stage1 = 1;

    private static JsonElement BreedRecord(string id) =>
        JsonSerializer.Deserialize<JsonElement>(
                File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "breeds.json")))
            .GetProperty("items")
            .EnumerateArray()
            .Single(b => b.GetProperty("id").GetString() == id);

    private static string BreedId(JsonElement breed) => breed.GetProperty("id").GetString()!;

    private static double BreedScoreMult(JsonElement breed) =>
        (double)breed.GetProperty("scoreMult").GetDecimal();

    private static RunFlowSnapshot StartDay()
    {
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static int ExpectedScore(double raw) => (int)Math.Round(raw, 0, MidpointRounding.AwayFromZero);

    private static EscapeScoreTags NewTags(PartyJournal journal, string breedId, double scoreMult,
        out RunEndJournalWriter writer)
    {
        writer = new RunEndJournalWriter(journal);
        return new EscapeScoreTags(writer, runNumber: 1, breedId: breedId, breedScoreMult: scoreMult);
    }

    private static void AssertBreakdown(RunScoreBreakdown b, RunOutcome outcome, double breedMult,
        double outcomeFactor, double raw, int rounded, string breedId)
    {
        Assert.Equal(outcome, b.Outcome);
        Assert.Equal(Stage1, b.Stage);
        Assert.Equal(140.0, b.BaseScore, precision: 6);
        Assert.Equal(0.0, b.StageClearBonus, precision: 6);
        Assert.Equal(0.0, b.FullPathBonus, precision: 6);
        Assert.Equal(1.0, b.StageMultiplier, precision: 6);
        Assert.Equal(outcomeFactor, b.OutcomeFactor, precision: 6);
        Assert.Equal(breedMult, b.BreedMultiplier, precision: 6);
        Assert.Equal(1.0, b.GenerationMultiplier, precision: 6);
        Assert.Equal(1.0, b.TraitMultiplier, precision: 6);
        Assert.Equal(breedMult, b.TotalPlayerMultiplier, precision: 6);
        Assert.Equal(raw, b.RawScore, precision: 6);
        Assert.Equal(rounded, b.RoundedScore);
        Assert.False(string.IsNullOrWhiteSpace(breedId));
    }

    [Theory]
    [InlineData("breed.large_white", 12UL)]
    [InlineData("breed.pot_bellied", 12UL)]
    public void BothBreeds_DeathWithSibling_ShowsDeathTag_ThenEscapeRecordsSingleFinalEntry(
        string id, ulong seed)
    {
        JsonElement breed = BreedRecord(id);
        string breedId = BreedId(breed);
        double scoreMult = BreedScoreMult(breed);
        Assert.Equal(id, breedId);
        Assert.Equal(1.0, scoreMult, precision: 6);

        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, breedId, scoreMult, out var writer);
        var commit = new EscapeAttemptCommit(new RngStreams(seed), new RunScoringCalculator());

        var died = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);

        EscapeScoreTagUpdate deathUpdate = tags.Process(died, freeSiblingCount: 1);

        Assert.False(deathUpdate.IsDuplicate);
        Assert.False(deathUpdate.Ignored);
        EscapeScoreTag deathTag = Assert.IsType<EscapeScoreTag>(deathUpdate.Tag);
        Assert.Equal(EscapeScoreTagKind.AttemptDeath, deathTag.Kind);
        Assert.False(deathTag.IsFinal);
        Assert.Equal(RunOutcome.Death, deathTag.Outcome);
        Assert.Equal(Stage1, deathTag.Stage);
        Assert.Equal(breedId, deathTag.BreedId);
        Assert.Equal(63, deathUpdate.Points);
        Assert.Equal(63, deathTag.Score);
        Assert.Equal(scoreMult, deathTag.Multiplier, precision: 6);
        AssertBreakdown(deathTag.Breakdown, RunOutcome.Death, scoreMult, 0.45,
            63.0 * scoreMult, ExpectedScore(63.0 * scoreMult), breedId);
        Assert.Null(deathUpdate.FinalTag);
        Assert.Null(deathUpdate.JournalEntry);
        Assert.False(deathUpdate.RunEnded);
        Assert.False(deathUpdate.JournalRecorded);
        Assert.True(journal.IsEmpty);
        Assert.False(tags.RunEnded);
        Assert.Null(tags.FinalTag);
        Assert.Single(tags.Tags);
        Assert.Same(deathTag, tags.Tags[0]);

        // Sibling takes over: the same run continues, and the earlier death tag did not reserve the run number.
        RunFlowSnapshot resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        Assert.Equal(RunFlowState.StageDay, resumed.State);

        var escaped = commit.Commit(resumed, attemptId: 2);
        Assert.Equal(EscapeAttemptOutcome.Escaped, escaped.Attempt?.Outcome);

        EscapeScoreTagUpdate escapeUpdate = tags.Process(escaped, freeSiblingCount: 1);

        Assert.False(escapeUpdate.IsDuplicate);
        Assert.False(escapeUpdate.Ignored);
        EscapeScoreTag finalTag = Assert.IsType<EscapeScoreTag>(escapeUpdate.Tag);
        Assert.Equal(EscapeScoreTagKind.FinalEscape, finalTag.Kind);
        Assert.True(finalTag.IsFinal);
        Assert.Equal(RunOutcome.Escape, finalTag.Outcome);
        Assert.Equal(Stage1, finalTag.Stage);
        Assert.Equal(breedId, finalTag.BreedId);
        Assert.Same(finalTag, escapeUpdate.FinalTag);
        Assert.Equal(ExpectedScore(140.0 * scoreMult), escapeUpdate.Points);
        Assert.Equal(ExpectedScore(140.0 * scoreMult), finalTag.Score);
        AssertBreakdown(finalTag.Breakdown, RunOutcome.Escape, scoreMult, 1.0,
            140.0 * scoreMult, ExpectedScore(140.0 * scoreMult), breedId);
        Assert.True(escapeUpdate.RunEnded);
        Assert.True(escapeUpdate.JournalRecorded);

        PartyJournalEntry entry = Assert.IsType<PartyJournalEntry>(escapeUpdate.JournalEntry);
        Assert.Same(entry, Assert.Single(journal.Entries));
        Assert.Equal(1, entry.RunNumber);
        Assert.Equal(RunOutcome.Escape, entry.Outcome);
        Assert.Equal(Stage1, entry.Stage);
        Assert.Equal(breedId, entry.BreedId);
        Assert.Equal(scoreMult, entry.Multiplier, precision: 6);
        Assert.Equal(ExpectedScore(140.0 * scoreMult), entry.Score);
        Assert.True(tags.RunEnded);
        Assert.Same(finalTag, tags.FinalTag);
        Assert.Same(entry, tags.JournalEntry);
        Assert.Equal(2, tags.Tags.Count);
        Assert.Equal(1, journal.Count);
        Assert.Single(writer.Journal.Entries);
    }

    [Theory]
    [InlineData("breed.large_white", 1UL)]
    [InlineData("breed.pot_bellied", 1UL)]
    public void BothBreeds_LastDeathWithoutSibling_ShowsFinalTagAndRecordsSingleDeathEntry(
        string id, ulong seed)
    {
        JsonElement breed = BreedRecord(id);
        string breedId = BreedId(breed);
        double scoreMult = BreedScoreMult(breed);

        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, breedId, scoreMult, out _);
        var commit = new EscapeAttemptCommit(new RngStreams(seed), new RunScoringCalculator());

        var died = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);

        EscapeScoreTagUpdate update = tags.Process(died, freeSiblingCount: 0);

        EscapeScoreTag finalTag = Assert.IsType<EscapeScoreTag>(update.Tag);
        Assert.Equal(EscapeScoreTagKind.FinalDeath, finalTag.Kind);
        Assert.True(finalTag.IsFinal);
        Assert.Equal(RunOutcome.Death, finalTag.Outcome);
        Assert.Same(finalTag, update.FinalTag);
        Assert.Equal(ExpectedScore(63.0 * scoreMult), update.Points);
        AssertBreakdown(finalTag.Breakdown, RunOutcome.Death, scoreMult, 0.45,
            63.0 * scoreMult, ExpectedScore(63.0 * scoreMult), breedId);
        Assert.True(update.RunEnded);
        Assert.True(update.JournalRecorded);

        PartyJournalEntry entry = Assert.IsType<PartyJournalEntry>(update.JournalEntry);
        Assert.Same(entry, Assert.Single(journal.Entries));
        Assert.Equal(1, entry.RunNumber);
        Assert.Equal(RunOutcome.Death, entry.Outcome);
        Assert.Equal(breedId, entry.BreedId);
        Assert.Equal(scoreMult, entry.Multiplier, precision: 6);
        Assert.Equal(ExpectedScore(63.0 * scoreMult), entry.Score);
        Assert.True(tags.RunEnded);
        Assert.Same(finalTag, tags.FinalTag);
        Assert.Single(tags.Tags);
    }

    [Fact]
    public void DeathWithSibling_ThenLaterDeathWithoutSibling_RecordsSingleDeathEnd()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        string breedId = BreedId(breed);
        double scoreMult = BreedScoreMult(breed);

        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, breedId, scoreMult, out _);
        var commit = new EscapeAttemptCommit(new RngStreams(3), new RunScoringCalculator());

        var firstDied = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, firstDied.Attempt?.Outcome);
        EscapeScoreTagUpdate first = tags.Process(firstDied, freeSiblingCount: 1);
        Assert.Equal(EscapeScoreTagKind.AttemptDeath, first.Tag!.Kind);
        Assert.Equal(63, first.Points);
        Assert.True(journal.IsEmpty);
        Assert.False(first.RunEnded);

        RunFlowSnapshot resumed = RunFlow.Apply(firstDied.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        var secondDied = commit.Commit(resumed, attemptId: 2);
        Assert.Equal(EscapeAttemptOutcome.Died, secondDied.Attempt?.Outcome);

        EscapeScoreTagUpdate second = tags.Process(secondDied, freeSiblingCount: 0);
        Assert.Equal(EscapeScoreTagKind.FinalDeath, second.Tag!.Kind);
        Assert.True(second.RunEnded);
        Assert.True(second.JournalRecorded);
        Assert.Equal(ExpectedScore(63.0 * scoreMult), second.Points);
        PartyJournalEntry entry = Assert.IsType<PartyJournalEntry>(second.JournalEntry);
        Assert.Same(entry, Assert.Single(journal.Entries));
        Assert.Equal(1, entry.RunNumber);
        Assert.Equal(RunOutcome.Death, entry.Outcome);
        Assert.Equal(ExpectedScore(63.0 * scoreMult), entry.Score);
        Assert.Equal(2, tags.Tags.Count);
    }

    [Fact]
    public void ReturnedAttempt_CreatesNoPointsOrTag_AndRunContinues()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(4), new RunScoringCalculator());

        var returned = commit.Commit(StartDay(), attemptId: 10);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);

        EscapeScoreTagUpdate update = tags.Process(returned, freeSiblingCount: 1);

        Assert.False(update.IsDuplicate);
        Assert.True(update.Ignored);
        Assert.Null(update.Tag);
        Assert.Null(update.FinalTag);
        Assert.Null(update.JournalEntry);
        Assert.Equal(0, update.Points);
        Assert.False(update.RunEnded);
        Assert.False(update.JournalRecorded);
        Assert.True(journal.IsEmpty);
        Assert.False(tags.RunEnded);
        Assert.Empty(tags.Tags);

        var escaped = commit.Commit(returned.Snapshot, attemptId: 11);
        Assert.Equal(EscapeAttemptOutcome.Escaped, escaped.Attempt?.Outcome);
        EscapeScoreTagUpdate escapeUpdate = tags.Process(escaped, freeSiblingCount: 1);
        Assert.Equal(EscapeScoreTagKind.FinalEscape, escapeUpdate.Tag!.Kind);
        Assert.Equal(140, escapeUpdate.Points);
        Assert.Equal(RunOutcome.Escape, Assert.Single(journal.Entries).Outcome);
        Assert.Single(tags.Tags);
    }

    [Fact]
    public void DuplicateEvent_CreatesNoPointsAndDoesNotReserveJournalEntry()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(12), new RunScoringCalculator());

        var died = commit.Commit(StartDay(), attemptId: 5);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);
        EscapeScoreTagUpdate first = tags.Process(died, freeSiblingCount: 1);
        Assert.Equal(63, first.Points);

        var duplicate = commit.Commit(died.Snapshot, attemptId: 5);
        Assert.True(duplicate.IsDuplicate);
        EscapeScoreTagUpdate repeat = tags.Process(duplicate, freeSiblingCount: 1);

        Assert.True(repeat.IsDuplicate);
        Assert.True(repeat.Ignored);
        Assert.Null(repeat.Tag);
        Assert.Equal(0, repeat.Points);
        Assert.False(repeat.JournalRecorded);
        Assert.True(journal.IsEmpty);
        Assert.Single(tags.Tags);
        Assert.False(tags.RunEnded);
    }

    [Fact]
    public void DuplicateAfterEscape_DoesNotAddSecondTagOrJournalEntry()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(2), new RunScoringCalculator());

        var escaped = commit.Commit(StartDay(), attemptId: 7);
        Assert.Equal(EscapeAttemptOutcome.Escaped, escaped.Attempt?.Outcome);
        EscapeScoreTagUpdate first = tags.Process(escaped, freeSiblingCount: 1);
        Assert.True(first.JournalRecorded);
        Assert.Equal(140, first.Points);

        var duplicate = commit.Commit(escaped.Snapshot, attemptId: 7);
        Assert.True(duplicate.IsDuplicate);
        EscapeScoreTagUpdate repeat = tags.Process(duplicate, freeSiblingCount: 1);

        Assert.True(repeat.IsDuplicate);
        Assert.Null(repeat.Tag);
        Assert.Equal(0, repeat.Points);
        Assert.False(repeat.JournalRecorded);
        Assert.Same(first.FinalTag, repeat.FinalTag);
        Assert.Single(tags.Tags);
        Assert.Single(journal.Entries);
    }

    [Fact]
    public void RepeatDeathWithSibling_DoesNotCreateSecondTagOrScoreTwice()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(12), new RunScoringCalculator());

        var died = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);
        EscapeScoreTagUpdate first = tags.Process(died, freeSiblingCount: 1);
        Assert.False(first.IsDuplicate);
        Assert.False(first.Ignored);
        Assert.Equal(EscapeScoreTagKind.AttemptDeath, first.Tag!.Kind);
        Assert.Equal(63, first.Points);

        EscapeScoreTagUpdate repeat = tags.Process(died, freeSiblingCount: 1);

        Assert.True(repeat.IsDuplicate);
        Assert.True(repeat.Ignored);
        Assert.Null(repeat.Tag);
        Assert.Equal(0, repeat.Points);
        Assert.False(repeat.RunEnded);
        Assert.False(repeat.JournalRecorded);
        Assert.True(journal.IsEmpty);
        Assert.Single(tags.Tags);
        Assert.False(tags.RunEnded);
    }

    [Fact]
    public void TwoPlayers_EmptySiblingPool_FirstDeathKeepsRunOpen_ThenSecondPlayerEscapes()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        string breedId = BreedId(breed);
        double scoreMult = BreedScoreMult(breed);

        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, breedId, scoreMult, out var writer);
        var commit = new EscapeAttemptCommit(new RngStreams(12), new RunScoringCalculator());

        var died = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);

        EscapeScoreTagUpdate deathUpdate = tags.Process(
            died,
            freeSiblingCount: 0,
            new[] { RunParticipant.Dead, RunParticipant.Alive });

        Assert.False(deathUpdate.IsDuplicate);
        Assert.False(deathUpdate.Ignored);
        EscapeScoreTag deathTag = Assert.IsType<EscapeScoreTag>(deathUpdate.Tag);
        Assert.Equal(EscapeScoreTagKind.AttemptDeath, deathTag.Kind);
        Assert.False(deathTag.IsFinal);
        Assert.Equal(63, deathUpdate.Points);
        Assert.False(deathUpdate.RunEnded);
        Assert.False(deathUpdate.JournalRecorded);
        Assert.True(journal.IsEmpty);
        Assert.False(tags.RunEnded);
        Assert.Null(tags.FinalTag);
        Assert.Single(tags.Tags);

        RunFlowSnapshot resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        var recreated = new EscapeScoreTags(writer, 1, breedId, scoreMult);
        var replay = recreated.Process(died, 0, new[] { RunParticipant.Eliminated, RunParticipant.Dead });
        Assert.True(replay.IsDuplicate);
        Assert.Equal(0, replay.Points);
        Assert.False(replay.RunEnded);
        Assert.True(journal.IsEmpty);

        var escaped = commit.Commit(resumed, attemptId: 2);
        Assert.Equal(EscapeAttemptOutcome.Escaped, escaped.Attempt?.Outcome);

        EscapeScoreTagUpdate escapeUpdate = tags.Process(
            escaped,
            freeSiblingCount: 0,
            new[] { RunParticipant.Eliminated, RunParticipant.Alive });

        Assert.False(escapeUpdate.IsDuplicate);
        Assert.False(escapeUpdate.Ignored);
        EscapeScoreTag finalTag = Assert.IsType<EscapeScoreTag>(escapeUpdate.Tag);
        Assert.Equal(EscapeScoreTagKind.FinalEscape, finalTag.Kind);
        Assert.True(finalTag.IsFinal);
        Assert.Equal(ExpectedScore(140.0 * scoreMult), escapeUpdate.Points);
        Assert.True(escapeUpdate.RunEnded);
        Assert.True(escapeUpdate.JournalRecorded);

        PartyJournalEntry entry = Assert.IsType<PartyJournalEntry>(escapeUpdate.JournalEntry);
        Assert.Same(entry, Assert.Single(journal.Entries));
        Assert.Equal(1, entry.RunNumber);
        Assert.Equal(RunOutcome.Escape, entry.Outcome);
        Assert.Equal(ExpectedScore(140.0 * scoreMult), entry.Score);
        Assert.Equal(2, tags.Tags.Count);
    }

    [Fact]
    public void RepeatFinalEvent_DoesNotScoreOrRecordTwice()
    {
        JsonElement breed = BreedRecord("breed.pot_bellied");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(2), new RunScoringCalculator());

        var escaped = commit.Commit(StartDay(), attemptId: 1);
        EscapeScoreTagUpdate first = tags.Process(escaped, freeSiblingCount: 1);
        Assert.Equal(140, first.Points);
        Assert.Single(journal.Entries);

        EscapeScoreTagUpdate repeat = tags.Process(escaped, freeSiblingCount: 1);

        Assert.False(repeat.IsDuplicate);
        Assert.True(repeat.Ignored);
        Assert.Null(repeat.Tag);
        Assert.Equal(0, repeat.Points);
        Assert.False(repeat.JournalRecorded);
        Assert.True(repeat.RunEnded);
        Assert.Same(first.FinalTag, repeat.FinalTag);
        Assert.Same(first.JournalEntry, repeat.JournalEntry);
        Assert.Single(tags.Tags);
        Assert.Single(journal.Entries);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void RecreatedTags_SameWriterAndRunNumber_DoNotAwardScoreAgain(bool replayLostLife)
    {
        var journal = new PartyJournal();
        var writer = new RunEndJournalWriter(journal);
        var original = new EscapeScoreTags(writer, 1, "breed.large_white", 1.0);
        var commit = new EscapeAttemptCommit(new RngStreams(12));
        var died = commit.Commit(StartDay(), attemptId: 1);
        original.Process(died, freeSiblingCount: 1);
        var resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        var escaped = commit.Commit(resumed, attemptId: 2);
        var first = original.Process(escaped, freeSiblingCount: 0);
        Assert.True(first.JournalRecorded);

        var restored = new EscapeScoreTags(writer, 1, "breed.large_white", 1.0);
        var repeat = restored.Process(replayLostLife ? died : escaped, freeSiblingCount: 1);

        Assert.True(repeat.IsDuplicate);
        Assert.True(repeat.Ignored);
        Assert.True(repeat.RunEnded);
        Assert.False(repeat.JournalRecorded);
        Assert.Same(first.JournalEntry, repeat.JournalEntry);
        Assert.Equal(0, repeat.Points);
        Assert.Empty(restored.Tags);
        Assert.Single(journal.Entries);
    }

    [Theory]
    [InlineData(12UL, 1, RunOutcome.Escape)]
    [InlineData(12UL, 0, RunOutcome.Escape)]
    [InlineData(3UL, 0, RunOutcome.Death)]
    public void RecreatedBeforeFinal_RedeliveredLossCannotScoreOrEndTheNextLife(
        ulong seed, int remaining, RunOutcome expected)
    {
        var writer = new RunEndJournalWriter(new PartyJournal());
        EscapeScoreTags NewHandler() => new EscapeScoreTags(writer, 1, "breed.large_white", 1.0);
        var commit = new EscapeAttemptCommit(new RngStreams(seed));
        var died = commit.Commit(StartDay(), attemptId: 1);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);
        Assert.Equal(63, NewHandler().Process(died, freeSiblingCount: 1).Points);
        var resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        Assert.Equal(RunFlowState.StageDay, resumed.State);

        var current = NewHandler();
        var replay = current.Process(died, remaining);
        Assert.False(replay.RunEnded);
        Assert.Equal(0, replay.Points);
        Assert.True(replay.IsDuplicate);
        Assert.True(replay.Ignored);
        Assert.False(replay.JournalRecorded);
        Assert.Null(replay.Tag);
        Assert.Null(replay.FinalTag);
        Assert.Null(replay.JournalEntry);
        Assert.Empty(current.Tags);
        Assert.True(writer.Journal.IsEmpty);

        var last = commit.Commit(resumed, attemptId: 2);
        var final = current.Process(last, freeSiblingCount: 0);
        Assert.True(final.JournalRecorded);
        Assert.Equal(expected, final.FinalTag!.Outcome);
        Assert.Equal(expected == RunOutcome.Escape ? 140 : 63, final.Points);
        Assert.Same(final.FinalTag, Assert.Single(current.Tags));
        foreach (var result in new[] { died, last, commit.Commit(last.Snapshot, attemptId: 2) })
        {
            var repeat = NewHandler().Process(result, 0);
            Assert.True(repeat.IsDuplicate);
            Assert.True(repeat.RunEnded);
            Assert.False(repeat.JournalRecorded);
            Assert.Null(repeat.Tag);
            Assert.Equal(0, repeat.Points);
            Assert.Same(final.JournalEntry, repeat.JournalEntry);
        }
        Assert.Equal(expected, Assert.Single(writer.Journal.Entries).Outcome);
    }

    [Fact]
    public void ReplayingCommit_UsesAttemptIdScopedToRunAndWriter()
    {
        var writer = new RunEndJournalWriter(new PartyJournal());
        EscapeScoreTagUpdate Play(RunEndJournalWriter target, int run)
        {
            var attempt = new EscapeAttemptCommit(new RngStreams(12)).Commit(StartDay(), attemptId: 7);
            return new EscapeScoreTags(target, run, "breed.large_white", 1.0).Process(attempt, 1);
        }

        Assert.Equal(63, Play(writer, 1).Points);
        Assert.Equal(0, Play(writer, 1).Points);
        Assert.Equal(63, Play(writer, 2).Points);
        Assert.Equal(63, Play(new RunEndJournalWriter(new PartyJournal()), 1).Points);
        Assert.Equal(0, Play(writer, 1).Points);
        Assert.True(writer.Journal.IsEmpty);
    }

    [Theory]
    [InlineData(12UL, 200)]
    [InlineData(3UL, 90)]
    public void WriterScoringConfig_AppliesToBothLivesAndJournal(ulong seed, int expected)
    {
        var calculator = new RunScoringCalculator(new ScoringConfig(baseEscapeScore: 200));
        var writer = new RunEndJournalWriter(new PartyJournal(), calculator);
        var tags = new EscapeScoreTags(writer, 1, "breed.large_white", 1.0);
        var commit = new EscapeAttemptCommit(new RngStreams(seed), calculator);
        var died = commit.Commit(StartDay(), attemptId: 1);
        var loss = tags.Process(died, 1);
        var resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
        var final = tags.Process(commit.Commit(resumed, attemptId: 2), 0);

        Assert.Equal(expected, Assert.Single(writer.Journal.Entries).Score);
        Assert.Equal(final.JournalEntry!.Score, final.Tag!.Score);
        Assert.Equal(200, final.Tag.Breakdown.BaseScore);
        Assert.Equal(90, loss.Points);
        Assert.Equal(200, loss.Tag!.Breakdown.BaseScore);
    }

    [Fact]
    public void ReplayWithRedelivery_PreservesTagsJournalAndRandomStreams()
    {
        static (EscapeScoreTags Tags, byte[] State) Play(bool redeliver)
        {
            var streams = new RngStreams(12);
            var commit = new EscapeAttemptCommit(streams);
            var journal = new PartyJournal();
            var tags = NewTags(journal, "breed.large_white", 1.0, out _);
            var died = commit.Commit(StartDay(), attemptId: 1);
            tags.Process(died, freeSiblingCount: 1);
            var resumed = RunFlow.Apply(died.Snapshot, RunFlowInput.DeathResolved()).Snapshot;
            if (redeliver)
            {
                // The sibling has already taken over and the free pool is now empty.
                Assert.Equal(0, tags.Process(died, freeSiblingCount: 0).Points);
                Assert.Equal(0, tags.Process(commit.Commit(resumed, attemptId: 1), freeSiblingCount: 0).Points);
                Assert.True(journal.IsEmpty);
            }

            var escaped = commit.Commit(resumed, attemptId: 2);
            tags.Process(escaped, freeSiblingCount: 0);
            Assert.Equal(RunOutcome.Escape, Assert.Single(journal.Entries).Outcome);
            return (tags, streams.ExportState());
        }

        var baseline = Play(false);
        var replay = Play(true);
        Assert.Equal(baseline.State, replay.State);
        Assert.Equal(baseline.Tags.Tags.Select(t => (t.Kind, t.Breakdown)),
            replay.Tags.Tags.Select(t => (t.Kind, t.Breakdown)));
        Assert.Equal(baseline.Tags.JournalEntry!.Score, replay.Tags.JournalEntry!.Score);
    }

    [Fact]
    public void RejectedCrossing_CreatesNoPointsOrTag()
    {
        JsonElement breed = BreedRecord("breed.large_white");
        var journal = new PartyJournal();
        EscapeScoreTags tags = NewTags(journal, BreedId(breed), BreedScoreMult(breed), out _);
        var commit = new EscapeAttemptCommit(new RngStreams(4), new RunScoringCalculator());
        var vote = RunFlow.Apply(StartDay(), RunFlowInput.ForkZoneGathered()).Snapshot;

        var rejected = commit.Commit(vote, attemptId: 17);
        Assert.Null(rejected.Attempt);
        EscapeScoreTagUpdate update = tags.Process(rejected, freeSiblingCount: 1);

        Assert.True(update.Ignored);
        Assert.False(update.IsDuplicate);
        Assert.Null(update.Tag);
        Assert.Equal(0, update.Points);
        Assert.False(update.RunEnded);
        Assert.True(journal.IsEmpty);
        Assert.Empty(tags.Tags);
    }

    [Fact]
    public void SelectedBreedScoreMult_FlowsIntoDeathAndEscapeTags()
    {
        JsonElement breed = BreedRecord("breed.mangalica");
        string breedId = BreedId(breed);
        double scoreMult = BreedScoreMult(breed);
        Assert.Equal(1.2, scoreMult, precision: 6);

        // Escape at stage 1: 140 * 1.2 = 168.
        var escapeJournal = new PartyJournal();
        EscapeScoreTags escapeTags = NewTags(escapeJournal, breedId, scoreMult, out _);
        var escapeCommit = new EscapeAttemptCommit(new RngStreams(2), new RunScoringCalculator());
        EscapeScoreTagUpdate escapeUpdate =
            escapeTags.Process(escapeCommit.Commit(StartDay(), attemptId: 1), freeSiblingCount: 1);
        Assert.Equal(168, escapeUpdate.Points);
        Assert.Equal(scoreMult, escapeUpdate.Tag!.Multiplier, precision: 6);
        Assert.Equal(168, Assert.Single(escapeJournal.Entries).Score);
        Assert.Equal(scoreMult, escapeJournal.Entries[0].Multiplier, precision: 6);

        // Death at stage 1: 140 * 0.45 * 1.2 = 75.6 -> 76.
        var deathJournal = new PartyJournal();
        EscapeScoreTags deathTags = NewTags(deathJournal, breedId, scoreMult, out _);
        var deathCommit = new EscapeAttemptCommit(new RngStreams(1), new RunScoringCalculator());
        EscapeScoreTagUpdate deathUpdate =
            deathTags.Process(deathCommit.Commit(StartDay(), attemptId: 1), freeSiblingCount: 0);
        Assert.Equal(76, deathUpdate.Points);
        Assert.Equal(scoreMult, deathUpdate.Tag!.Multiplier, precision: 6);
        Assert.Equal(76, Assert.Single(deathJournal.Entries).Score);
    }

    [Fact]
    public void ConstructorAndProcess_ValidateArguments()
    {
        var journal = new PartyJournal();
        var writer = new RunEndJournalWriter(journal);

        Assert.Throws<ArgumentNullException>(() =>
            new EscapeScoreTags(null!, 1, "breed.large_white", 1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new EscapeScoreTags(writer, 0, "breed.large_white", 1.0));
        Assert.Throws<ArgumentException>(() =>
            new EscapeScoreTags(writer, 1, " ", 1.0));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new EscapeScoreTags(writer, 1, "breed.large_white", 0.5));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new EscapeScoreTags(writer, 1, "breed.large_white", double.NaN));

        var tags = new EscapeScoreTags(writer, 1, "breed.large_white", 1.0);
        Assert.Throws<ArgumentNullException>(() => tags.Process(null!, 1));
        var commit = new EscapeAttemptCommit(new RngStreams(2), new RunScoringCalculator());
        var escaped = commit.Commit(StartDay(), attemptId: 1);
        Assert.Throws<ArgumentOutOfRangeException>(() => tags.Process(escaped, -1));
        Assert.Throws<ArgumentNullException>(() => tags.Process(escaped, 1, null!));
        Assert.True(journal.IsEmpty);
    }
}
