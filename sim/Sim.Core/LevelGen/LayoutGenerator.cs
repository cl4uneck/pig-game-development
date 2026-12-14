using System;
using System.Collections.Generic;
using System.Linq;

namespace Sim.Core.LevelGen
{
    public sealed class LayoutGenerationException : Exception
    {
        public ulong Seed { get; }
        internal LayoutGenerationException(ulong seed, string lastFailure, string fallbackFailure)
            : base($"Seed {seed}: {lastFailure}. Reserve layout: {fallbackFailure}") => Seed = seed;
    }

    /// <summary>A rejected slot can be redrawn independently. No slot means retry the whole stage.</summary>
    public sealed class LayoutRejection
    {
        public string Reason { get; }
        public string? SlotId { get; }
        public LayoutRejection(string reason, string? slotId = null) => (Reason, SlotId) = (reason, slotId);
    }

    /// <summary>
    /// Host-side selection over a validated catalog. Supply one reserve placement per skeleton slot
    /// and every compatible placement (allowed family, sockets and rotation) for those slots.
    /// </summary>
    public sealed class LayoutGenerator
    {
        private readonly string _stage;
        private readonly string _version;
        private readonly SlotPlacement[][] _choices;
        private readonly SlotPlacement[] _reserve;

        /// <summary>Join the skeleton to prevalidated module families without depending on a JSON reader.
        /// Pairs in <paramref name="excludedFromBasePool"/> (countermeasure replacement variations) are never base candidates.</summary>
        public static LayoutGenerator FromSkeleton(string stageId, string contentVersion,
            IEnumerable<(string SlotId, int Rotation, string[] AllowedModuleIds)> skeleton,
            IReadOnlyDictionary<string, (string VariationId, int[] AllowedRotations)[]> modules,
            IEnumerable<SlotPlacement> reserve,
            IEnumerable<(string ModuleId, string VariationId)>? excludedFromBasePool = null)
        {
            var excluded = excludedFromBasePool == null ? null : new HashSet<(string, string)>(excludedFromBasePool);
            var candidates = new List<SlotPlacement>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var slot in skeleton)
            {
                if (!seen.Add(slot.SlotId)) throw new ArgumentException("Duplicate slot " + slot.SlotId);
                int before = candidates.Count;
                foreach (string id in slot.AllowedModuleIds)
                {
                    if (!modules.TryGetValue(id, out var variations)) throw new ArgumentException("Unknown module " + id);
                    foreach (var variation in variations)
                        if (excluded?.Contains((id, variation.VariationId)) != true &&
                            Array.IndexOf(variation.AllowedRotations, slot.Rotation) >= 0)
                            candidates.Add(new SlotPlacement(slot.SlotId, id, variation.VariationId, slot.Rotation));
                }
                if (before == candidates.Count) throw new ArgumentException("No compatible placement for " + slot.SlotId);
            }
            return new LayoutGenerator(stageId, contentVersion, candidates, reserve);
        }

        public LayoutGenerator(string stageId, string contentVersion,
            IEnumerable<SlotPlacement> candidates, IEnumerable<SlotPlacement> reserve)
        {
            _stage = SlotPlacement.Require(stageId, @"stage(\.[a-z0-9_]+)+");
            _version = SlotPlacement.Require(contentVersion, "[0-9a-f]{64}");
            _reserve = reserve.OrderBy(p => p.SlotId, StringComparer.Ordinal).ToArray();
            var groups = candidates.ToLookup(p => p.SlotId, StringComparer.Ordinal);
            if (_reserve.Length == 0 || groups.Count != _reserve.Length)
                throw new ArgumentException("Reserve must cover exactly the candidate slots.");
            _choices = new SlotPlacement[_reserve.Length][];
            for (int i = 0; i < _reserve.Length; i++)
            {
                var slot = _reserve[i];
                var choices = groups[slot.SlotId].OrderBy(p => p.ModuleId, StringComparer.Ordinal)
                    .ThenBy(p => p.VariationId, StringComparer.Ordinal).ThenBy(p => p.Rotation).ToArray();
                if ((i > 0 && slot.SlotId == _reserve[i - 1].SlotId) ||
                    choices.Any(p => p.Rotation != slot.Rotation) ||
                    choices.Select(p => (p.ModuleId, p.VariationId)).Distinct().Count() != choices.Length ||
                    !choices.Any(p => p.ModuleId == slot.ModuleId && p.VariationId == slot.VariationId))
                    throw new ArgumentException("Inconsistent candidates or reserve for " + slot.SlotId);
                _choices[i] = choices;
            }
        }

        /// <summary>Validation returns null on success. Every attempt, including the reserve, uses the same context.</summary>
        public (LayoutDescriptor Layout, int Attempts, bool UsedReserve) Generate(ulong seed,
            string contextHash, Func<LayoutDescriptor, LayoutRejection?> validate, int? rainIntensity = null)
        {
            SlotPlacement.Require(contextHash, "[0-9a-f]{64}");
            var slots = new SlotPlacement[_choices.Length];
            int attempts = 0;
            string lastFailure = "";
            LayoutDescriptor Snapshot() => new LayoutDescriptor(seed, _stage, _version, contextHash, slots, rainIntensity);
            for (int stage = 0; stage < 16; stage++)
            {
                var draws = new int[slots.Length];
                void Draw(int i)
                {
                    string stream = FormattableString.Invariant($"levelgen/{_stage}/{stage}/{_reserve[i].SlotId}/{draws[i]++}");
                    var choices = _choices[i];
                    slots[i] = choices[RngStreams.Create(seed, stream).NextInt(choices.Length)];
                }

                for (int i = 0; i < slots.Length; i++) Draw(i);
                while (true)
                {
                    var layout = Snapshot();
                    attempts++;
                    var failure = validate(layout);
                    if (failure == null) return (layout, attempts, false);
                    lastFailure = failure.Reason;
                    if (failure.SlotId == null) break;
                    int index = Array.FindIndex(slots, p => p.SlotId == failure.SlotId);
                    if (index < 0) throw new ArgumentException("Validator rejected unknown slot " + failure.SlotId);
                    if (draws[index] >= 8) break;
                    Draw(index);
                }
            }

            slots = _reserve;
            var fallback = Snapshot();
            var rejected = validate(fallback);
            if (rejected != null) throw new LayoutGenerationException(seed, lastFailure, rejected.Reason);
            return (fallback, attempts + 1, true);
        }
    }
}
