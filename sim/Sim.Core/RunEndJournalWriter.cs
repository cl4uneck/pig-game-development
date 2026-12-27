using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Appends exactly one <see cref="PartyJournalEntry"/> per finished run (M4, R14 idempotency).
    /// A run is identified by an external, caller-supplied run number; processing the same
    /// run number again never adds a second entry and never scores the run twice.
    /// </summary>
    public sealed class RunEndJournalWriter
    {
        private readonly PartyJournal _journal;
        internal RunScoringCalculator Calculator { get; }

        // A sibling can take over with a new tag handler before the final entry exists.
        private readonly Dictionary<int, HashSet<long>> _scoredLosses = new Dictionary<int, HashSet<long>>();
        private readonly Dictionary<int, PartyJournalEntry> _recordedRuns = new Dictionary<int, PartyJournalEntry>();

        public RunEndJournalWriter(PartyJournal journal, RunScoringCalculator? calculator = null)
        {
            _journal = journal ?? throw new ArgumentNullException(nameof(journal));
            Calculator = calculator ?? new RunScoringCalculator();
        }

        public PartyJournal Journal => _journal;

        internal PartyJournalEntry? RecordedRun(int runNumber) =>
            _recordedRuns.TryGetValue(runNumber, out var entry) ? entry : null;

        internal bool HasScoredLoss(int runNumber, long attemptId) =>
            _scoredLosses.TryGetValue(runNumber, out var losses) && losses.Contains(attemptId);

        internal void MarkScoredLoss(int runNumber, long attemptId)
        {
            if (!_scoredLosses.TryGetValue(runNumber, out var losses))
            {
                losses = new HashSet<long>();
                _scoredLosses.Add(runNumber, losses);
            }
            losses.Add(attemptId);
        }

        /// <summary>Maps the run-end reason to the journal outcome: Escaped -> Escape, AllDead -> Death, Abandoned -> Slaughter.</summary>
        public static RunOutcome MapOutcome(RunEndReason reason)
        {
            switch (reason)
            {
                case RunEndReason.Escaped: return RunOutcome.Escape;
                case RunEndReason.AllDead: return RunOutcome.Death;
                case RunEndReason.Abandoned: return RunOutcome.Slaughter;
                default: throw new ArgumentOutOfRangeException(nameof(reason), reason, "Unknown run end reason.");
            }
        }

        /// <summary>
        /// Records the finished run. Returns true and the new entry only when the run ended now
        /// and this run number was not recorded before; otherwise returns false (entry is the
        /// previously recorded one for a repeat, or null when the run has not ended).
        /// </summary>
        public bool TryRecord(
            int runNumber,
            RunEndResult end,
            int stage,
            string breedId,
            out PartyJournalEntry? entry,
            double breedMult = 1.0,
            double generationMult = 1.0,
            double traitMult = 1.0)
        {
            if (runNumber < 1) throw new ArgumentOutOfRangeException(nameof(runNumber));
            if (_recordedRuns.TryGetValue(runNumber, out var existing))
            {
                entry = existing;
                return false;
            }
            if (!end.RunEnded || !end.Reason.HasValue)
            {
                entry = null;
                return false;
            }
            return Record(runNumber, MapOutcome(end.Reason.Value), stage, breedId, breedMult, generationMult, traitMult, out entry);
        }

        /// <summary>
        /// Records the result of an escape attempt. A failed attempt that returns the pig
        /// writes nothing; Escaped gives Escape, Died gives Death.
        /// </summary>
        public bool TryRecordEscapeAttempt(
            int runNumber,
            EscapeAttemptResult attempt,
            string breedId,
            out PartyJournalEntry? entry,
            double breedMult = 1.0,
            double generationMult = 1.0,
            double traitMult = 1.0)
        {
            if (runNumber < 1) throw new ArgumentOutOfRangeException(nameof(runNumber));
            if (_recordedRuns.TryGetValue(runNumber, out var existing))
            {
                entry = existing;
                return false;
            }
            if (attempt.Outcome == EscapeAttemptOutcome.Returned)
            {
                entry = null;
                return false;
            }
            RunOutcome outcome = attempt.Outcome == EscapeAttemptOutcome.Escaped ? RunOutcome.Escape : RunOutcome.Death;
            return Record(runNumber, outcome, attempt.Stage, breedId, breedMult, generationMult, traitMult, out entry);
        }

        private bool Record(
            int runNumber, RunOutcome outcome, int stage, string breedId,
            double breedMult, double generationMult, double traitMult, out PartyJournalEntry? entry)
        {
            RunScoreBreakdown score = Calculator.CalculateScore(outcome, stage, breedMult, generationMult, traitMult);
            PartyJournalEntry created = _journal.Append(score, breedId);
            _recordedRuns.Add(runNumber, created);
            _scoredLosses.Remove(runNumber);
            entry = created;
            return true;
        }
    }
}
