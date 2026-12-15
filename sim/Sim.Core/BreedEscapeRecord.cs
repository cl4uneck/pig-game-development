#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Ending of one completed litter. Only <see cref="LitterEnding.Escape"/> touches the
    /// breed escape record; death, slaughter and a returned run leave it unchanged (§14, R10).
    /// </summary>
    public enum LitterEnding
    {
        Escape = 0,
        Death = 1,
        Slaughter = 2,
        Returned = 3
    }

    /// <summary>
    /// The record fixed at litter start: the best confirmed escape stage among previous
    /// completed litters of this breed. Immutable after <see cref="BreedEscapeRecord.StartLitter"/>,
    /// so save loading during a litter cannot change the current litter's multiplier choice (§14).
    /// </summary>
    public readonly struct LitterEscapeSnapshot : IEquatable<LitterEscapeSnapshot>
    {
        public string BreedId { get; }
        public int BestStage { get; }

        public LitterEscapeSnapshot(string breedId, int bestStage)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));
            BreedEscapeRecord.ValidateStage(bestStage, nameof(bestStage));

            BreedId = breedId;
            BestStage = bestStage;
        }

        /// <summary>generation_mult_centi for this litter, independent of the meta mode (§14).</summary>
        public int GenerationMultCenti => BreedEscapeRecord.MultCentiForStage(BestStage);

        public bool Equals(LitterEscapeSnapshot other) =>
            BestStage == other.BestStage &&
            string.Equals(BreedId, other.BreedId, StringComparison.Ordinal);

        public override bool Equals(object? obj) => obj is LitterEscapeSnapshot other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = (int)StableHash.Fnv1a64(BreedId);
                return (hash * 397) ^ BestStage;
            }
        }

        public override string ToString() => $"{BreedId}@{BestStage}";
    }

    /// <summary>
    /// Best confirmed escape stage per breed (§14 of m4-economy-progression-invariants,
    /// Q1 accepted at base#174; ЗР-12; killtest-spec R10–R12). The record is read only from
    /// previous completed litters of the same breed: <see cref="StartLitter"/> fixes the value
    /// for a new litter, and <see cref="CompleteLitter"/> applies max(best, s) afterwards, so
    /// the update reaches the following litters only. A record outside 0..4 is rejected, never
    /// extrapolated (R12). The multiplier is selected by the record in every meta mode: Off
    /// disables hereditary effects, not achievement accounting.
    /// Pure in-memory C# without UnityEngine; persistence stays outside this type.
    /// </summary>
    public sealed class BreedEscapeRecord
    {
        public const int MinStage = 0;
        public const int MaxStage = 4;

        private static readonly int[] CentiByStage = { 100, 102, 104, 106, 110 };

        private readonly Dictionary<string, int> _bestByBreed = new Dictionary<string, int>(StringComparer.Ordinal);

        /// <summary>Stored record of the breed: the best confirmed escape stage so far, 0 when none.</summary>
        public int GetBestStage(string breedId)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));

            return _bestByBreed.TryGetValue(breedId, out int best) ? best : MinStage;
        }

        /// <summary>
        /// Litter start: the record is fixed from previous completed litters of this breed and
        /// cannot change until the litter ends, even if the store is updated or reloaded meanwhile.
        /// </summary>
        public LitterEscapeSnapshot StartLitter(string breedId) =>
            new LitterEscapeSnapshot(breedId, GetBestStage(breedId));

        /// <summary>
        /// Litter end: an escape at stage s sets the record to max(best, s) for the following
        /// litters; death, slaughter and a returned run leave the record as it was.
        /// </summary>
        public void CompleteLitter(LitterEscapeSnapshot snapshot, LitterEnding ending, int escapedStage = MinStage)
        {
            if (snapshot.BreedId == null)
                throw new ArgumentException("Snapshot must come from StartLitter.", nameof(snapshot));

            switch (ending)
            {
                case LitterEnding.Escape:
                    ValidateStage(escapedStage, nameof(escapedStage));
                    if (escapedStage > GetBestStage(snapshot.BreedId))
                        _bestByBreed[snapshot.BreedId] = escapedStage;
                    break;
                case LitterEnding.Death:
                case LitterEnding.Slaughter:
                case LitterEnding.Returned:
                    break;
                default:
                    throw new ArgumentOutOfRangeException(nameof(ending), ending, "Unknown litter ending.");
            }
        }

        /// <summary>
        /// Restores a saved record without re-simulating its litters. Values outside 0..4 are
        /// rejected, not extrapolated (R12). Loaded values affect only litters started after
        /// the load; a snapshot already taken keeps its own stage.
        /// </summary>
        public void Load(string breedId, int bestStage)
        {
            ValidateStage(bestStage, nameof(bestStage));
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));

            _bestByBreed[breedId] = bestStage;
        }

        /// <summary>generation_mult_centi of the breed in any meta mode, including Off (§14).</summary>
        public int GetGenerationMultCenti(string breedId, MetaProgressionMode mode)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));
            if (mode != MetaProgressionMode.Full && mode != MetaProgressionMode.Reduced && mode != MetaProgressionMode.Off)
                throw new ArgumentOutOfRangeException(nameof(mode), mode, "Unknown meta progression mode.");

            // The record changes only the score, in all three modes; Off switches off hereditary
            // effects such as trait_mult, not achievement accounting.
            return MultCentiForStage(GetBestStage(breedId));
        }

        /// <summary>Table lookup: 0→100, 1→102, 2→104, 3→106, 4→110 centi. Out of 0..4 is an error.</summary>
        public static int MultCentiForStage(int stage)
        {
            ValidateStage(stage, nameof(stage));
            return CentiByStage[stage];
        }

        internal static void ValidateStage(int stage, string paramName)
        {
            if (stage < MinStage || stage > MaxStage)
                throw new ArgumentOutOfRangeException(
                    paramName, stage, $"Escape stage must be within {MinStage}..{MaxStage}, no extrapolation.");
        }
    }
}
