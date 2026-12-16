using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// One completed run in the hub "party journal" (M4). Score and multiplier are taken
    /// from a <see cref="RunScoreBreakdown"/> produced by <see cref="RunScoringCalculator"/>.
    /// </summary>
    public sealed class PartyJournalEntry
    {
        /// <summary>1-based ordinal of the completed run inside the journal; unique per entry.</summary>
        public int RunNumber { get; }
        public RunOutcome Outcome { get; }
        public int Stage { get; }
        public string BreedId { get; }
        public double Multiplier { get; }
        public int Score { get; }

        public PartyJournalEntry(int runNumber, RunOutcome outcome, int stage, string breedId, double multiplier, int score)
        {
            RunNumber = runNumber;
            Outcome = outcome;
            Stage = stage;
            BreedId = breedId;
            Multiplier = multiplier;
            Score = score;
        }
    }

    /// <summary>
    /// Ordered append-only list of completed runs. Entries are kept in completion order;
    /// the display sort direction is not fixed here. An empty journal is a valid state
    /// (Count == 0, IsEmpty), not an error.
    /// </summary>
    public sealed class PartyJournal
    {
        private readonly List<PartyJournalEntry> _entries = new List<PartyJournalEntry>();

        public int Count => _entries.Count;
        public bool IsEmpty => _entries.Count == 0;

        /// <summary>Entries in completion order (oldest first). Never null; empty when no runs completed.</summary>
        public IReadOnlyList<PartyJournalEntry> Entries => _entries.AsReadOnly();

        /// <summary>
        /// Appends a completed run and returns the new entry. Earlier entries are never modified.
        /// Equal tag fields do not merge entries: each gets the next unique run number.
        /// </summary>
        public PartyJournalEntry Append(RunScoreBreakdown score, string breedId)
        {
            if (string.IsNullOrWhiteSpace(breedId))
            {
                throw new ArgumentException("Breed id must be non-empty.", nameof(breedId));
            }

            var entry = new PartyJournalEntry(
                _entries.Count + 1,
                score.Outcome,
                score.Stage,
                breedId,
                score.TotalPlayerMultiplier,
                score.RoundedScore);
            _entries.Add(entry);
            return entry;
        }
    }
}
