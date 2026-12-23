#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Which score tag an attempt produced: a lost-life death tag or the final run-end tag.</summary>
    public enum EscapeScoreTagKind
    {
        AttemptDeath = 0,
        FinalEscape = 1,
        FinalDeath = 2
    }

    /// <summary>
    /// Score tag for one escape attempt or for the final run end (R29, R30, B11). It keeps the
    /// RunScoringCalculator breakdown (base score and multipliers) so the host can show it as-is.
    /// </summary>
    public sealed class EscapeScoreTag
    {
        public EscapeScoreTagKind Kind { get; }
        public bool IsFinal => Kind != EscapeScoreTagKind.AttemptDeath;
        public RunOutcome Outcome { get; }
        public int Stage { get; }
        public string BreedId { get; }
        public RunScoreBreakdown Breakdown { get; }

        public int Score => Breakdown.RoundedScore;
        public double Multiplier => Breakdown.TotalPlayerMultiplier;

        internal EscapeScoreTag(EscapeScoreTagKind kind, string breedId, RunScoreBreakdown breakdown)
        {
            Kind = kind;
            Outcome = breakdown.Outcome;
            Stage = breakdown.Stage;
            BreedId = breedId;
            Breakdown = breakdown;
        }
    }

    /// <summary>Outcome of feeding one EscapeAttemptCommit result into <see cref="EscapeScoreTags"/>.</summary>
    public sealed class EscapeScoreTagUpdate
    {
        /// <summary>Redelivered attempt result: nothing was scored or recorded.</summary>
        public bool IsDuplicate { get; }

        /// <summary>Rejected crossing, Returned attempt, or any event after the run already ended.</summary>
        public bool Ignored { get; }

        /// <summary>Tag created by this event; null for duplicate and ignored events.</summary>
        public EscapeScoreTag? Tag { get; }

        /// <summary>Final tag of the run once it has ended; null while the run is still open.</summary>
        public EscapeScoreTag? FinalTag { get; }

        /// <summary>Single journal entry of the ended run; null until TryRecord records the run end.</summary>
        public PartyJournalEntry? JournalEntry { get; }

        public bool RunEnded { get; }

        /// <summary>True only when this event appended the single run-end entry via TryRecord.</summary>
        public bool JournalRecorded { get; }

        /// <summary>Score of the tag created by this event; 0 for duplicate, ignored and Returned events.</summary>
        public int Points => Tag?.Score ?? 0;

        internal EscapeScoreTagUpdate(bool isDuplicate, bool ignored, EscapeScoreTag? tag,
            EscapeScoreTag? finalTag, PartyJournalEntry? journalEntry, bool runEnded, bool journalRecorded)
        {
            IsDuplicate = isDuplicate;
            Ignored = ignored;
            Tag = tag;
            FinalTag = finalTag;
            JournalEntry = journalEntry;
            RunEnded = runEnded;
            JournalRecorded = journalRecorded;
        }
    }

    /// <summary>
    /// M3 gameplay path that separates the score tag of a lost life from the final PartyJournal
    /// record of the run (R18-R21, R24, R29-R30, B11). A Died attempt always shows a death tag,
    /// but a free sibling keeps the run open: nothing is written to the journal and the run number
    /// stays free. Only an escape or the last death without a sibling ends the run and writes the
    /// single end via <see cref="RunEndJournalWriter.TryRecord"/>. Multipliers are the selected
    /// breed's scoreMult with M3 generation_mult = trait_mult = 1.0.
    /// </summary>
    public sealed class EscapeScoreTags
    {
        public const double M3GenerationMultiplier = 1.0;
        public const double M3TraitMultiplier = 1.0;

        private readonly RunEndJournalWriter _writer;
        private readonly RunScoringCalculator _calculator;
        private readonly string _breedId;
        private readonly double _breedScoreMult;
        private readonly List<EscapeScoreTag> _tags = new List<EscapeScoreTag>();
        private readonly HashSet<EscapeAttemptCommitResult> _processedResults =
            new HashSet<EscapeAttemptCommitResult>();
        private EscapeScoreTag? _finalTag;
        private PartyJournalEntry? _entry;

        public int RunNumber { get; }
        public string BreedId => _breedId;
        public double BreedScoreMult => _breedScoreMult;
        public bool RunEnded => _finalTag != null;
        public EscapeScoreTag? FinalTag => _finalTag;
        public PartyJournalEntry? JournalEntry => _entry;

        /// <summary>All tags shown in this run, oldest first: lost-life tags, then the final tag.</summary>
        public IReadOnlyList<EscapeScoreTag> Tags => _tags.AsReadOnly();

        public EscapeScoreTags(RunEndJournalWriter writer, int runNumber, string breedId,
            double breedScoreMult, RunScoringCalculator? calculator = null)
        {
            if (writer == null) throw new ArgumentNullException(nameof(writer));
            if (runNumber < 1) throw new ArgumentOutOfRangeException(nameof(runNumber));
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("Breed id must be non-empty.", nameof(breedId));
            if (double.IsNaN(breedScoreMult) || double.IsInfinity(breedScoreMult) || breedScoreMult < 1.0)
                throw new ArgumentOutOfRangeException(nameof(breedScoreMult), breedScoreMult,
                    "Scoring multipliers must be finite and >= 1.0.");
            _writer = writer;
            RunNumber = runNumber;
            _breedId = breedId;
            _breedScoreMult = breedScoreMult;
            _calculator = calculator ?? new RunScoringCalculator();
        }

        /// <summary>
        /// Processes the actual result of <see cref="EscapeAttemptCommit.Commit"/> for a single
        /// player. A duplicate, a rejected crossing or a Returned attempt creates no tag and no
        /// points. Died creates a death tag: with a free sibling it only shows that tag; with no
        /// sibling it ends the run and records the single Death entry. Escaped ends the run with
        /// the final Escape tag.
        /// </summary>
        public EscapeScoreTagUpdate Process(EscapeAttemptCommitResult commitResult, int freeSiblingCount)
        {
            if (commitResult == null) throw new ArgumentNullException(nameof(commitResult));
            if (freeSiblingCount < 0) throw new ArgumentOutOfRangeException(nameof(freeSiblingCount));

            IReadOnlyList<RunParticipant> participants = commitResult.Attempt.HasValue
                ? new[] { commitResult.Attempt.Value.Outcome == EscapeAttemptOutcome.Escaped
                    ? RunParticipant.Alive
                    : RunParticipant.Dead }
                : Array.Empty<RunParticipant>();
            return Process(commitResult, freeSiblingCount, participants);
        }

        /// <summary>
        /// Processes the actual result of <see cref="EscapeAttemptCommit.Commit"/> using the
        /// current party roster (<paramref name="participants"/>) so a death with an empty sibling
        /// pool does not end the run while another player is still alive (R21, R24). Re-passing an
        /// already processed attempt result while the run is open is treated as a duplicate.
        /// </summary>
        public EscapeScoreTagUpdate Process(
            EscapeAttemptCommitResult commitResult,
            int freeSiblingCount,
            IReadOnlyList<RunParticipant> participants)
        {
            if (commitResult == null) throw new ArgumentNullException(nameof(commitResult));
            if (freeSiblingCount < 0) throw new ArgumentOutOfRangeException(nameof(freeSiblingCount));
            if (participants == null) throw new ArgumentNullException(nameof(participants));

            if (commitResult.IsDuplicate)
                return Snapshot(isDuplicate: true, ignored: true, tag: null);

            if (_finalTag != null)
                return Snapshot(isDuplicate: false, ignored: true, tag: null);

            if (!commitResult.Attempt.HasValue)
                return Snapshot(isDuplicate: false, ignored: true, tag: null);

            if (_processedResults.Contains(commitResult))
                return Snapshot(isDuplicate: true, ignored: true, tag: null);

            EscapeAttemptResult attempt = commitResult.Attempt.Value;
            bool escaped;
            switch (attempt.Outcome)
            {
                case EscapeAttemptOutcome.Escaped:
                    escaped = true;
                    break;
                case EscapeAttemptOutcome.Died:
                    escaped = false;
                    break;
                case EscapeAttemptOutcome.Returned:
                    return Snapshot(isDuplicate: false, ignored: true, tag: null);
                default:
                    throw new ArgumentOutOfRangeException(nameof(commitResult), attempt.Outcome, "Unknown escape outcome.");
            }

            RunEndResult end = RunEndEvaluator.Evaluate(
                participants,
                freeSiblingCount,
                escaped: escaped);

            _processedResults.Add(commitResult);

            if (!end.RunEnded)
            {
                // Died with a free sibling or another living player: show the death tag, keep the run open.
                EscapeScoreTag attemptTag = CreateTag(EscapeScoreTagKind.AttemptDeath, attempt.Stage);
                return Snapshot(isDuplicate: false, ignored: false, tag: attemptTag);
            }

            EscapeScoreTagKind kind = escaped ? EscapeScoreTagKind.FinalEscape : EscapeScoreTagKind.FinalDeath;
            EscapeScoreTag finalTag = CreateTag(kind, attempt.Stage);
            _finalTag = finalTag;
            bool recorded = _writer.TryRecord(RunNumber, end, attempt.Stage, _breedId,
                out PartyJournalEntry? entry, _breedScoreMult, M3GenerationMultiplier, M3TraitMultiplier);
            _entry = entry;
            return new EscapeScoreTagUpdate(false, false, finalTag, finalTag, entry, true, recorded);
        }

        private EscapeScoreTag CreateTag(EscapeScoreTagKind kind, int stage)
        {
            RunOutcome outcome =
                kind == EscapeScoreTagKind.AttemptDeath || kind == EscapeScoreTagKind.FinalDeath
                    ? RunOutcome.Death
                    : RunOutcome.Escape;
            RunScoreBreakdown breakdown = _calculator.CalculateScore(
                outcome, stage, _breedScoreMult, M3GenerationMultiplier, M3TraitMultiplier);
            var tag = new EscapeScoreTag(kind, _breedId, breakdown);
            _tags.Add(tag);
            return tag;
        }

        private EscapeScoreTagUpdate Snapshot(bool isDuplicate, bool ignored, EscapeScoreTag? tag) =>
            new EscapeScoreTagUpdate(isDuplicate, ignored, tag, _finalTag, _entry, RunEnded, false);
    }
}
