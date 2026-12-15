using System;
using System.Collections.Generic;
using System.IO;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// A deduplicated passage observation recorded for a completed run (ZR-13, ADR-006).
    /// </summary>
    public readonly struct FarmObservation : IEquatable<FarmObservation>
    {
        public string EscapeTag { get; }
        public int ObservedRunOrdinal { get; }

        public FarmObservation(string escapeTag, int observedRunOrdinal)
        {
            if (string.IsNullOrWhiteSpace(escapeTag))
            {
                throw new ArgumentException("Escape tag must be non-empty.", nameof(escapeTag));
            }
            if (observedRunOrdinal < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(observedRunOrdinal), "Run ordinal must be >= 1.");
            }

            EscapeTag = escapeTag;
            ObservedRunOrdinal = observedRunOrdinal;
        }

        public bool Equals(FarmObservation other) =>
            ObservedRunOrdinal == other.ObservedRunOrdinal &&
            string.Equals(EscapeTag, other.EscapeTag, StringComparison.Ordinal);

        public override bool Equals(object obj) => obj is FarmObservation other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = ObservedRunOrdinal;
                return hash * 397 ^ FarmMemoryLedger.StableStringHash(EscapeTag);
            }
        }

        public override string ToString() => $"{EscapeTag}@{ObservedRunOrdinal}";
    }

    /// <summary>
    /// Active countermeasure scheduled for the half-open interval [ActiveFromRunOrdinal, ExpiresBeforeRunOrdinal).
    /// </summary>
    public readonly struct ActiveCountermeasure : IEquatable<ActiveCountermeasure>
    {
        public string Id { get; }
        public int ActiveFromRunOrdinal { get; }
        public int ExpiresBeforeRunOrdinal { get; }

        public ActiveCountermeasure(string id, int activeFromRunOrdinal, int expiresBeforeRunOrdinal)
        {
            if (string.IsNullOrWhiteSpace(id))
            {
                throw new ArgumentException("Countermeasure id must be non-empty.", nameof(id));
            }
            if (activeFromRunOrdinal < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(activeFromRunOrdinal), "ActiveFromRunOrdinal must be >= 1.");
            }
            if (expiresBeforeRunOrdinal <= activeFromRunOrdinal)
            {
                throw new ArgumentOutOfRangeException(nameof(expiresBeforeRunOrdinal), "ExpiresBeforeRunOrdinal must be > ActiveFromRunOrdinal.");
            }

            Id = id;
            ActiveFromRunOrdinal = activeFromRunOrdinal;
            ExpiresBeforeRunOrdinal = expiresBeforeRunOrdinal;
        }

        public bool IsActiveAt(int runOrdinal) =>
            ActiveFromRunOrdinal <= runOrdinal && runOrdinal < ExpiresBeforeRunOrdinal;

        public bool Equals(ActiveCountermeasure other) =>
            ActiveFromRunOrdinal == other.ActiveFromRunOrdinal &&
            ExpiresBeforeRunOrdinal == other.ExpiresBeforeRunOrdinal &&
            string.Equals(Id, other.Id, StringComparison.Ordinal);

        public override bool Equals(object obj) => obj is ActiveCountermeasure other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = FarmMemoryLedger.StableStringHash(Id);
                hash = hash * 397 ^ ActiveFromRunOrdinal;
                return hash * 397 ^ ExpiresBeforeRunOrdinal;
            }
        }

        public override string ToString() => $"{Id}[{ActiveFromRunOrdinal},{ExpiresBeforeRunOrdinal})";
    }

    /// <summary>
    /// Records the most recent completed run ordinal in which a countermeasure was actually applied.
    /// </summary>
    public readonly struct CountermeasureApplication : IEquatable<CountermeasureApplication>
    {
        public string Id { get; }
        public int RunOrdinal { get; }

        public CountermeasureApplication(string id, int runOrdinal)
        {
            if (string.IsNullOrWhiteSpace(id))
            {
                throw new ArgumentException("Countermeasure id must be non-empty.", nameof(id));
            }
            if (runOrdinal < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(runOrdinal), "Run ordinal must be >= 1.");
            }

            Id = id;
            RunOrdinal = runOrdinal;
        }

        public bool Equals(CountermeasureApplication other) =>
            RunOrdinal == other.RunOrdinal &&
            string.Equals(Id, other.Id, StringComparison.Ordinal);

        public override bool Equals(object obj) => obj is CountermeasureApplication other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                return (FarmMemoryLedger.StableStringHash(Id) * 397) ^ RunOrdinal;
            }
        }

        public override string ToString() => $"{Id}@{RunOrdinal}";
    }

    /// <summary>
    /// Catalog entry mapping an observed escape_tag to a countermeasure id and duration in runs.
    /// </summary>
    public readonly struct CountermeasureRule : IEquatable<CountermeasureRule>
    {
        public string Id { get; }
        public string TriggerEscapeTag { get; }
        public int DurationRuns { get; }

        public CountermeasureRule(
            string id,
            string triggerEscapeTag,
            int durationRuns = FarmMemoryLedger.DefaultDurationRuns)
        {
            if (string.IsNullOrWhiteSpace(id))
            {
                throw new ArgumentException("Countermeasure id must be non-empty.", nameof(id));
            }
            if (string.IsNullOrWhiteSpace(triggerEscapeTag))
            {
                throw new ArgumentException("Trigger escape tag must be non-empty.", nameof(triggerEscapeTag));
            }
            if (durationRuns < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(durationRuns), "DurationRuns must be >= 1.");
            }

            Id = id;
            TriggerEscapeTag = triggerEscapeTag;
            DurationRuns = durationRuns;
        }

        public bool Equals(CountermeasureRule other) =>
            DurationRuns == other.DurationRuns &&
            string.Equals(Id, other.Id, StringComparison.Ordinal) &&
            string.Equals(TriggerEscapeTag, other.TriggerEscapeTag, StringComparison.Ordinal);

        public override bool Equals(object obj) => obj is CountermeasureRule other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = FarmMemoryLedger.StableStringHash(Id);
                hash = hash * 397 ^ FarmMemoryLedger.StableStringHash(TriggerEscapeTag);
                return hash * 397 ^ DurationRuns;
            }
        }

        public override string ToString() => $"{Id}<-{TriggerEscapeTag}({DurationRuns})";
    }

    /// <summary>
    /// Collects unique escape_tag observations during a single in-progress run.
    /// </summary>
    public sealed class RunObservationCollector
    {
        private readonly HashSet<string> _tags = new HashSet<string>(StringComparer.Ordinal);

        public int RunOrdinal { get; }
        public int Count => _tags.Count;

        public RunObservationCollector(int runOrdinal)
        {
            if (runOrdinal < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(runOrdinal), "Run ordinal must be >= 1.");
            }
            RunOrdinal = runOrdinal;
        }

        public bool TryRecordEscapeTag(string escapeTag)
        {
            if (string.IsNullOrWhiteSpace(escapeTag))
            {
                throw new ArgumentException("Escape tag must be non-empty.", nameof(escapeTag));
            }
            return _tags.Add(escapeTag);
        }

        public IReadOnlyList<string> GetSortedTags()
        {
            var list = new List<string>(_tags);
            list.Sort(StringComparer.Ordinal);
            return list;
        }
    }

    public sealed class RunCountermeasureSnapshot
    {
        public const string SectionKey = "farm.countermeasures.v1";
        public int RunOrdinal { get; }
        public ActiveCountermeasure? Active { get; }

        internal RunCountermeasureSnapshot(int runOrdinal, ActiveCountermeasure? active = null)
        {
            if (runOrdinal < 1) throw new ArgumentOutOfRangeException(nameof(runOrdinal));
            if (active.HasValue && !active.Value.IsActiveAt(runOrdinal))
                throw new ArgumentException("Countermeasure outside the saved run interval.", nameof(active));
            RunOrdinal = runOrdinal;
            Active = active;
        }

        internal void WriteCanonical(BinaryWriter writer)
        {
            writer.Write(RunOrdinal);
            writer.Write(Active.HasValue);
            if (Active is ActiveCountermeasure measure)
            {
                writer.Write(measure.ActiveFromRunOrdinal);
                writer.Write(measure.ExpiresBeforeRunOrdinal);
                writer.Write(measure.Id);
            }
        }

        private byte[] CanonicalBytes()
        {
            using var stream = new MemoryStream();
            using (var writer = new BinaryWriter(stream, SnapshotRules.Utf8)) WriteCanonical(writer);
            return stream.ToArray();
        }

        public void StoreIn(SimWorldState world) => world.SetPrivateState(SectionKey, CanonicalBytes());

        public static RunCountermeasureSnapshot Restore(SimSnapshot snapshot)
        {
            foreach (var section in snapshot.PrivateState)
            {
                if (section.Key != SectionKey) continue;
                try
                {
                    using var reader = new BinaryReader(new MemoryStream(section.Data.ToArray()), SnapshotRules.Utf8);
                    int run = reader.ReadInt32();
                    ActiveCountermeasure? active = null;
                    if (reader.ReadBoolean())
                    {
                        int start = reader.ReadInt32();
                        int end = reader.ReadInt32();
                        active = new ActiveCountermeasure(reader.ReadString(), start, end);
                    }
                    var restored = new RunCountermeasureSnapshot(run, active);
                    if (!section.Data.Span.SequenceEqual(restored.CanonicalBytes())) break;
                    return restored;
                }
                catch (Exception error) when (error is ArgumentException || error is IOException)
                {
                    throw new FormatException("Invalid run countermeasure snapshot.", error);
                }
            }
            throw new FormatException("Missing or malformed run countermeasure snapshot.");
        }
    }

    /// <summary>
    /// Pure deterministic model of host farm memory (ZR-13, ADR-006):
    /// - Deduplicates escape_tag observations per run.
    /// - Finalizes runs atomically with idempotency guard for runOrdinal <= LastCompletedRunOrdinal.
    /// - Retains observations only for the last 3 completed runs.
    /// - Schedules countermeasures over half-open intervals [activeFromRunOrdinal, expiresBeforeRunOrdinal).
    /// - Rotates countermeasure selection using lastApplied, skipping measures applied in N-1.
    /// </summary>
    public sealed class FarmMemoryLedger
    {
        public const int ObservationWindowRuns = 3;
        public const int DefaultDurationRuns = 1;
        public const int M3MaxActiveCountermeasures = 1;
        public const int M4MaxActiveCountermeasures = 1;

        private List<FarmObservation> _observations;
        private List<ActiveCountermeasure> _countermeasures;
        private List<CountermeasureApplication> _lastApplied;

        public int LastCompletedRunOrdinal { get; private set; }
        public int NextRunOrdinal => LastCompletedRunOrdinal + 1;

        public IReadOnlyList<FarmObservation> Observations => _observations;
        public IReadOnlyList<ActiveCountermeasure> Countermeasures => _countermeasures;
        public IReadOnlyList<CountermeasureApplication> LastApplied => _lastApplied;

        public FarmMemoryLedger()
        {
            LastCompletedRunOrdinal = 0;
            _observations = new List<FarmObservation>();
            _countermeasures = new List<ActiveCountermeasure>();
            _lastApplied = new List<CountermeasureApplication>();
        }

        public FarmMemoryLedger(
            int lastCompletedRunOrdinal,
            IEnumerable<FarmObservation> observations,
            IEnumerable<ActiveCountermeasure> countermeasures,
            IEnumerable<CountermeasureApplication> lastApplied)
        {
            if (lastCompletedRunOrdinal < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(lastCompletedRunOrdinal), "LastCompletedRunOrdinal must be >= 0.");
            }

            LastCompletedRunOrdinal = lastCompletedRunOrdinal;
            _observations = NormalizeObservations(observations, lastCompletedRunOrdinal);
            _countermeasures = NormalizeCountermeasures(countermeasures);
            _lastApplied = NormalizeLastApplied(lastApplied);
        }

        /// <summary>
        /// Returns countermeasures active for the given runOrdinal under half-open [activeFrom, expiresBefore).
        /// </summary>
        public IReadOnlyList<ActiveCountermeasure> GetActiveCountermeasuresForRun(int runOrdinal)
        {
            var result = new List<ActiveCountermeasure>();
            for (int i = 0; i < _countermeasures.Count; i++)
            {
                ActiveCountermeasure cm = _countermeasures[i];
                if (cm.IsActiveAt(runOrdinal))
                {
                    result.Add(cm);
                }
            }
            result.Sort(CompareActiveCountermeasure);
            return result;
        }

        public bool TryFinalizeRun(
            RunObservationCollector collector,
            IEnumerable<string> appliedCountermeasureIds,
            IEnumerable<CountermeasureRule> catalog,
            int maxActiveCountermeasures = M3MaxActiveCountermeasures)
        {
            if (collector == null) throw new ArgumentNullException(nameof(collector));
            return TryFinalizeRun(
                collector.RunOrdinal,
                collector.GetSortedTags(),
                appliedCountermeasureIds,
                catalog,
                maxActiveCountermeasures);
        }

        /// <summary>
        /// Atomically finalizes a completed run and computes active countermeasures for runOrdinal + 1.
        /// Returns false without mutating state if runOrdinal &lt;= LastCompletedRunOrdinal.
        /// </summary>
        public bool TryFinalizeRun(
            int runOrdinal,
            IEnumerable<string> observedEscapeTags,
            IEnumerable<string> appliedCountermeasureIds,
            IEnumerable<CountermeasureRule> catalog,
            int maxActiveCountermeasures = M3MaxActiveCountermeasures)
        {
            if (catalog == null) throw new ArgumentNullException(nameof(catalog));
            if (maxActiveCountermeasures < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(maxActiveCountermeasures), "Max active countermeasures must be >= 0.");
            }

            if (runOrdinal <= LastCompletedRunOrdinal)
            {
                return false;
            }

            HashSet<string> runTags = CollectUniqueNonEmptyStrings(observedEscapeTags, nameof(observedEscapeTags));
            HashSet<string> appliedIds = CollectUniqueNonEmptyStrings(appliedCountermeasureIds, nameof(appliedCountermeasureIds));
            List<CountermeasureRule> catalogRules = ValidateCatalog(catalog);

            int minRetainedRunOrdinal = runOrdinal - ObservationWindowRuns + 1;
            var nextObservations = new List<FarmObservation>();
            var seenObservations = new HashSet<FarmObservation>();
            for (int i = 0; i < _observations.Count; i++)
            {
                FarmObservation obs = _observations[i];
                if (obs.ObservedRunOrdinal >= minRetainedRunOrdinal && seenObservations.Add(obs))
                {
                    nextObservations.Add(obs);
                }
            }
            foreach (string tag in runTags)
            {
                var obs = new FarmObservation(tag, runOrdinal);
                if (seenObservations.Add(obs))
                {
                    nextObservations.Add(obs);
                }
            }
            nextObservations.Sort(CompareObservation);

            var lastAppliedMap = new Dictionary<string, int>(StringComparer.Ordinal);
            for (int i = 0; i < _lastApplied.Count; i++)
            {
                CountermeasureApplication entry = _lastApplied[i];
                if (!lastAppliedMap.TryGetValue(entry.Id, out int existing) || entry.RunOrdinal > existing)
                {
                    lastAppliedMap[entry.Id] = entry.RunOrdinal;
                }
            }
            foreach (string appliedId in appliedIds)
            {
                lastAppliedMap[appliedId] = runOrdinal;
            }

            var nextLastApplied = new List<CountermeasureApplication>(lastAppliedMap.Count);
            foreach (KeyValuePair<string, int> kv in lastAppliedMap)
            {
                nextLastApplied.Add(new CountermeasureApplication(kv.Key, kv.Value));
            }
            nextLastApplied.Sort(CompareApplication);

            int nextRunOrdinal = runOrdinal + 1;
            var nextCountermeasures = new List<ActiveCountermeasure>();
            var activeIds = new HashSet<string>(StringComparer.Ordinal);
            for (int i = 0; i < _countermeasures.Count; i++)
            {
                ActiveCountermeasure existing = _countermeasures[i];
                if (existing.IsActiveAt(nextRunOrdinal) && activeIds.Add(existing.Id))
                {
                    nextCountermeasures.Add(existing);
                }
            }

            if (nextCountermeasures.Count < maxActiveCountermeasures && runTags.Count > 0)
            {
                var candidates = RankCandidates(catalogRules, runTags, activeIds, lastAppliedMap, runOrdinal);

                for (int i = 0; i < candidates.Count && nextCountermeasures.Count < maxActiveCountermeasures; i++)
                {
                    CountermeasureRule chosen = candidates[i];
                    nextCountermeasures.Add(new ActiveCountermeasure(
                        chosen.Id,
                        nextRunOrdinal,
                        nextRunOrdinal + chosen.DurationRuns));
                    activeIds.Add(chosen.Id);
                }
            }

            nextCountermeasures.Sort(CompareActiveCountermeasure);

            LastCompletedRunOrdinal = runOrdinal;
            _observations = nextObservations;
            _lastApplied = nextLastApplied;
            _countermeasures = nextCountermeasures;
            return true;
        }

        /// <summary>
        /// At run start the litter may have changed. Reconsider all M3 triggers from N-1 in
        /// rotation order before spending the single slot. Never rewrite the saved schedule.
        /// </summary>
        internal IReadOnlyList<ActiveCountermeasure> M3CandidatesForNextRun(IEnumerable<CountermeasureRule> catalog)
        {
            var rules = ValidateCatalog(catalog);
            // A disabled budget or expired schedule must not be revived from retained observations.
            var scheduled = GetActiveCountermeasuresForRun(NextRunOrdinal);
            if (scheduled.Count == 0) return Array.Empty<ActiveCountermeasure>();
            if (scheduled.Count > M3MaxActiveCountermeasures)
                throw new InvalidOperationException("Too many active countermeasures for M3.");

            var tags = new HashSet<string>(StringComparer.Ordinal);
            foreach (var observation in _observations)
                if (observation.ObservedRunOrdinal == LastCompletedRunOrdinal)
                    tags.Add(observation.EscapeTag);

            var lastApplied = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (var application in _lastApplied)
                lastApplied.Add(application.Id, application.RunOrdinal);

            var ranked = RankCandidates(rules, tags, new HashSet<string>(StringComparer.Ordinal),
                lastApplied, LastCompletedRunOrdinal);
            return ranked.ConvertAll(rule => rule.Id == scheduled[0].Id ? scheduled[0] :
                new ActiveCountermeasure(rule.Id, NextRunOrdinal, checked(NextRunOrdinal + rule.DurationRuns)));
        }

        private static List<CountermeasureRule> RankCandidates(List<CountermeasureRule> rules,
            HashSet<string> tags, HashSet<string> activeIds, Dictionary<string, int> lastApplied, int completedRun)
        {
            var candidates = new List<CountermeasureRule>();
            foreach (var rule in rules)
            {
                if (!tags.Contains(rule.TriggerEscapeTag) || activeIds.Contains(rule.Id)) continue;
                if (lastApplied.TryGetValue(rule.Id, out int lastRun) && lastRun == completedRun) continue;
                candidates.Add(rule);
            }
            candidates.Sort((a, b) => CompareCandidate(a, b, lastApplied));
            return candidates;
        }

        private static HashSet<string> CollectUniqueNonEmptyStrings(IEnumerable<string> items, string paramName)
        {
            var set = new HashSet<string>(StringComparer.Ordinal);
            if (items == null) return set;

            foreach (string item in items)
            {
                if (string.IsNullOrWhiteSpace(item))
                {
                    throw new ArgumentException("Collection cannot contain null or whitespace entries.", paramName);
                }
                set.Add(item);
            }
            return set;
        }

        private static List<CountermeasureRule> ValidateCatalog(IEnumerable<CountermeasureRule> catalog)
        {
            var list = new List<CountermeasureRule>();
            var seenIds = new HashSet<string>(StringComparer.Ordinal);
            foreach (CountermeasureRule rule in catalog)
            {
                if (string.IsNullOrWhiteSpace(rule.Id) || string.IsNullOrWhiteSpace(rule.TriggerEscapeTag) || rule.DurationRuns < 1)
                {
                    throw new ArgumentException("Catalog contains an uninitialized or invalid CountermeasureRule.", nameof(catalog));
                }
                if (!seenIds.Add(rule.Id))
                {
                    throw new ArgumentException("Duplicate countermeasure id in catalog: " + rule.Id, nameof(catalog));
                }
                list.Add(rule);
            }
            return list;
        }

        private static List<FarmObservation> NormalizeObservations(
            IEnumerable<FarmObservation> observations,
            int lastCompletedRunOrdinal)
        {
            var result = new List<FarmObservation>();
            if (observations == null) return result;

            int minRetained = lastCompletedRunOrdinal - ObservationWindowRuns + 1;
            var seen = new HashSet<FarmObservation>();
            foreach (FarmObservation obs in observations)
            {
                if (obs.ObservedRunOrdinal <= lastCompletedRunOrdinal &&
                    obs.ObservedRunOrdinal >= minRetained &&
                    seen.Add(obs))
                {
                    result.Add(obs);
                }
            }
            result.Sort(CompareObservation);
            return result;
        }

        private static List<ActiveCountermeasure> NormalizeCountermeasures(IEnumerable<ActiveCountermeasure> countermeasures)
        {
            var result = new List<ActiveCountermeasure>();
            if (countermeasures == null) return result;

            var seenIds = new HashSet<string>(StringComparer.Ordinal);
            foreach (ActiveCountermeasure cm in countermeasures)
            {
                if (seenIds.Add(cm.Id))
                {
                    result.Add(cm);
                }
            }
            result.Sort(CompareActiveCountermeasure);
            return result;
        }

        private static List<CountermeasureApplication> NormalizeLastApplied(IEnumerable<CountermeasureApplication> lastApplied)
        {
            var map = new Dictionary<string, int>(StringComparer.Ordinal);
            if (lastApplied != null)
            {
                foreach (CountermeasureApplication entry in lastApplied)
                {
                    if (!map.TryGetValue(entry.Id, out int existing) || entry.RunOrdinal > existing)
                    {
                        map[entry.Id] = entry.RunOrdinal;
                    }
                }
            }

            var result = new List<CountermeasureApplication>(map.Count);
            foreach (KeyValuePair<string, int> kv in map)
            {
                result.Add(new CountermeasureApplication(kv.Key, kv.Value));
            }
            result.Sort(CompareApplication);
            return result;
        }

        private static int CompareCandidate(
            CountermeasureRule a,
            CountermeasureRule b,
            Dictionary<string, int> lastAppliedMap)
        {
            int aLast = lastAppliedMap.TryGetValue(a.Id, out int aRun) ? aRun : int.MinValue;
            int bLast = lastAppliedMap.TryGetValue(b.Id, out int bRun) ? bRun : int.MinValue;
            int cmp = aLast.CompareTo(bLast);
            return cmp != 0 ? cmp : string.CompareOrdinal(a.Id, b.Id);
        }

        private static int CompareObservation(FarmObservation a, FarmObservation b)
        {
            int cmp = a.ObservedRunOrdinal.CompareTo(b.ObservedRunOrdinal);
            return cmp != 0 ? cmp : string.CompareOrdinal(a.EscapeTag, b.EscapeTag);
        }

        private static int CompareActiveCountermeasure(ActiveCountermeasure a, ActiveCountermeasure b) =>
            string.CompareOrdinal(a.Id, b.Id);

        private static int CompareApplication(CountermeasureApplication a, CountermeasureApplication b) =>
            string.CompareOrdinal(a.Id, b.Id);

        internal static int StableStringHash(string value)
        {
            ulong h = StableHash.Fnv1a64(value ?? string.Empty);
            return (int)h ^ (int)(h >> 32);
        }
    }
}
