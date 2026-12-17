using System;
using System.Collections.Generic;
using System.IO;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    public sealed class PassageMarkup
    {
        public string CountermeasureId { get; }
        public string EscapeTag { get; }
        public string StageId { get; }
        public string ModuleId { get; }
        public string VariationId { get; }
        public IReadOnlyList<string> PassageEdgeIds { get; }

        public PassageMarkup(
            string countermeasureId,
            string escapeTag,
            string stageId,
            string moduleId,
            string variationId,
            IEnumerable<string> passageEdgeIds)
        {
            CountermeasureId = RequireText(countermeasureId, nameof(countermeasureId));
            EscapeTag = RequireText(escapeTag, nameof(escapeTag));
            StageId = RequireText(stageId, nameof(stageId));
            ModuleId = RequireText(moduleId, nameof(moduleId));
            VariationId = RequireText(variationId, nameof(variationId));
            if (passageEdgeIds == null) throw new ArgumentNullException(nameof(passageEdgeIds));

            var edges = new List<string>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (string edgeId in passageEdgeIds)
            {
                RequireText(edgeId, nameof(passageEdgeIds));
                if (!seen.Add(edgeId))
                    throw new ArgumentException("Duplicate passage edge id: " + edgeId, nameof(passageEdgeIds));
                edges.Add(edgeId);
            }
            if (edges.Count == 0)
                throw new ArgumentException("At least one passage edge is required.", nameof(passageEdgeIds));
            PassageEdgeIds = Array.AsReadOnly(edges.ToArray());
        }

        internal bool Matches(string stageId, string moduleId, string variationId, string edgeId)
        {
            if (!string.Equals(StageId, stageId, StringComparison.Ordinal)
                || !string.Equals(ModuleId, moduleId, StringComparison.Ordinal)
                || !string.Equals(VariationId, variationId, StringComparison.Ordinal))
                return false;

            for (int i = 0; i < PassageEdgeIds.Count; i++)
                if (string.Equals(PassageEdgeIds[i], edgeId, StringComparison.Ordinal))
                    return true;
            return false;
        }

        private static string RequireText(string value, string paramName)
        {
            if (string.IsNullOrWhiteSpace(value))
                throw new ArgumentException("Value must be non-empty.", paramName);
            return value;
        }
    }

    public enum PassageTransitionOutcome
    {
        Crossed = 0,
        LatchOpenedWithoutCrossing = 1,
        Denied = 2
    }

    /// <summary>A confirmed traversal fact reported by gameplay for one placed layout slot.</summary>
    public readonly struct PassageTransition : IEquatable<PassageTransition>
    {
        public PassageAddress Address { get; }
        public string ModuleId { get; }
        public string VariationId { get; }
        public PassageTransitionOutcome Outcome { get; }
        public string SlotId => Address.SlotId;
        public string EdgeId => Address.EdgeId;

        public PassageTransition(
            string slotId,
            string moduleId,
            string variationId,
            string edgeId,
            PassageTransitionOutcome outcome)
        {
            if (string.IsNullOrWhiteSpace(slotId)) throw new ArgumentException("Slot id must be non-empty.", nameof(slotId));
            if (string.IsNullOrWhiteSpace(moduleId)) throw new ArgumentException("Module id must be non-empty.", nameof(moduleId));
            if (string.IsNullOrWhiteSpace(variationId)) throw new ArgumentException("Variation id must be non-empty.", nameof(variationId));
            if (string.IsNullOrWhiteSpace(edgeId)) throw new ArgumentException("Edge id must be non-empty.", nameof(edgeId));
            if (!Enum.IsDefined(typeof(PassageTransitionOutcome), outcome))
                throw new ArgumentOutOfRangeException(nameof(outcome));

            Address = new PassageAddress(slotId, edgeId);
            ModuleId = moduleId;
            VariationId = variationId;
            Outcome = outcome;
        }

        public static PassageTransition Crossed(string slotId, string moduleId, string variationId, string edgeId) =>
            new PassageTransition(slotId, moduleId, variationId, edgeId, PassageTransitionOutcome.Crossed);

        public static PassageTransition LatchOpenedWithoutCrossing(
            string slotId, string moduleId, string variationId, string edgeId) =>
            new PassageTransition(slotId, moduleId, variationId, edgeId, PassageTransitionOutcome.LatchOpenedWithoutCrossing);

        public static PassageTransition Denied(string slotId, string moduleId, string variationId, string edgeId) =>
            new PassageTransition(slotId, moduleId, variationId, edgeId, PassageTransitionOutcome.Denied);

        public bool Equals(PassageTransition other) =>
            Address.Equals(other.Address)
            && string.Equals(ModuleId, other.ModuleId, StringComparison.Ordinal)
            && string.Equals(VariationId, other.VariationId, StringComparison.Ordinal)
            && Outcome == other.Outcome;

        public override bool Equals(object? obj) => obj is PassageTransition other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = FarmMemoryLedger.StableStringHash(SlotId);
                hash = hash * 397 ^ FarmMemoryLedger.StableStringHash(EdgeId);
                hash = hash * 397 ^ FarmMemoryLedger.StableStringHash(ModuleId);
                hash = hash * 397 ^ FarmMemoryLedger.StableStringHash(VariationId);
                return hash * 397 ^ (int)Outcome;
            }
        }

        public static bool operator ==(PassageTransition left, PassageTransition right) => left.Equals(right);
        public static bool operator !=(PassageTransition left, PassageTransition right) => !left.Equals(right);
        public override string ToString() => $"{Address} {ModuleId}/{VariationId} {Outcome}";
    }

    /// <summary>
    /// Collects escape tags from confirmed crossed passages that match the active layout placement
    /// and the countermeasure catalog markup, and stores pending observations in the run snapshot.
    /// </summary>
    public sealed class PassageObservations
    {
        public const string SectionKey = "farm.passage_observations.v1";

        private readonly LayoutDescriptor _layout;
        private readonly PassageMarkup[] _markup;

        public LayoutDescriptor Layout => _layout;
        public RunObservationCollector Collector { get; }
        public int RunOrdinal => Collector.RunOrdinal;
        public int Count => Collector.Count;
        public IReadOnlyList<string> GetSortedTags() => Collector.GetSortedTags();

        public PassageObservations(LayoutDescriptor layout, IEnumerable<PassageMarkup> markup, int runOrdinal)
            : this(layout, markup, new RunObservationCollector(runOrdinal))
        {
        }

        public PassageObservations(LayoutDescriptor layout, IEnumerable<PassageMarkup> markup, RunObservationCollector collector)
        {
            _layout = layout ?? throw new ArgumentNullException(nameof(layout));
            Collector = collector ?? throw new ArgumentNullException(nameof(collector));
            if (markup == null) throw new ArgumentNullException(nameof(markup));

            var entries = new List<PassageMarkup>();
            foreach (PassageMarkup entry in markup)
            {
                if (entry == null) throw new ArgumentException("Markup entry is null.", nameof(markup));
                entries.Add(entry);
            }
            _markup = entries.ToArray();
        }

        /// <summary>
        /// Records the catalog escape tags for a confirmed crossing. Returns true only when at least
        /// one new tag was added for this run; refused or non-crossed transitions add nothing.
        /// </summary>
        public bool TryRecord(PassageTransition transition)
        {
            if (transition.Outcome != PassageTransitionOutcome.Crossed)
                return false;

            SlotPlacement? placement = null;
            for (int i = 0; i < _layout.Slots.Count; i++)
            {
                SlotPlacement slot = _layout.Slots[i];
                if (!string.Equals(slot.SlotId, transition.SlotId, StringComparison.Ordinal)) continue;
                placement = slot;
                break;
            }
            if (placement == null)
                return false;
            if (!string.Equals(placement.ModuleId, transition.ModuleId, StringComparison.Ordinal)
                || !string.Equals(placement.VariationId, transition.VariationId, StringComparison.Ordinal))
                return false;

            bool recorded = false;
            for (int i = 0; i < _markup.Length; i++)
            {
                PassageMarkup entry = _markup[i];
                if (!entry.Matches(_layout.StageId, placement.ModuleId, placement.VariationId, transition.EdgeId))
                    continue;
                if (Collector.TryRecordEscapeTag(entry.EscapeTag))
                    recorded = true;
            }
            return recorded;
        }

        public void StoreIn(SimWorldState world)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            world.SetPrivateState(SectionKey, CanonicalBytes(Collector));
        }

        public static PassageObservations Restore(
            SimSnapshot snapshot, LayoutDescriptor layout, IEnumerable<PassageMarkup> markup)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (layout == null) throw new ArgumentNullException(nameof(layout));
            if (markup == null) throw new ArgumentNullException(nameof(markup));

            foreach (SimStateSection section in snapshot.PrivateState)
            {
                if (section.Key != SectionKey) continue;
                RunObservationCollector collector = ReadCollector(section.Data);
                if (!section.Data.Span.SequenceEqual(CanonicalBytes(collector)))
                    throw new FormatException("Non-canonical passage observations section.");
                return new PassageObservations(layout, markup, collector);
            }
            throw new FormatException("Missing passage observations snapshot.");
        }

        private static RunObservationCollector ReadCollector(ReadOnlyMemory<byte> data)
        {
            try
            {
                using var reader = new BinaryReader(new MemoryStream(data.ToArray()), SnapshotRules.Utf8);
                int runOrdinal = reader.ReadInt32();
                int count = reader.ReadInt32();
                if (count < 0) throw new FormatException("Negative passage observation count.");
                var collector = new RunObservationCollector(runOrdinal);
                for (int i = 0; i < count; i++)
                {
                    string tag = reader.ReadString();
                    if (!collector.TryRecordEscapeTag(tag))
                        throw new FormatException("Duplicate passage observation tag.");
                }
                if (reader.BaseStream.Position != reader.BaseStream.Length)
                    throw new FormatException("Trailing bytes in passage observations section.");
                return collector;
            }
            catch (Exception error) when (error is ArgumentException || error is IOException)
            {
                throw new FormatException("Invalid passage observations snapshot.", error);
            }
        }

        private static byte[] CanonicalBytes(RunObservationCollector collector)
        {
            using var stream = new MemoryStream();
            using (var writer = new BinaryWriter(stream, SnapshotRules.Utf8))
            {
                writer.Write(collector.RunOrdinal);
                IReadOnlyList<string> tags = collector.GetSortedTags();
                writer.Write(tags.Count);
                for (int i = 0; i < tags.Count; i++)
                    writer.Write(tags[i]);
            }
            return stream.ToArray();
        }
    }
}
