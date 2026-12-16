#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Hub boar choice card data (ZR-12): which traits and abilities a breed offers at a given
    /// number of unique discoveries. Pure rule: no UI, no save writes, no file reads.
    /// </summary>
    public sealed class BoarChoiceCard
    {
        /// <summary>The card never promises more than one boar trait.</summary>
        public const int MaxSelectableTraits = 1;

        /// <summary>The card never promises more than one generation ability.</summary>
        public const int MaxSelectableAbilities = 1;

        public string BreedId { get; }
        public int UniqueDiscoveries { get; }
        public BreedCatalogCapacity Capacity { get; }

        /// <summary>Offered boar trait ids, ordinal order, at most <see cref="BreedCatalogCapacity.TraitCatalogMax"/>.</summary>
        public IReadOnlyList<string> TraitOptions { get; }

        /// <summary>Offered ability ids, ordinal order, at most <see cref="BreedCatalogCapacity.AbilityCatalogMax"/>.</summary>
        public IReadOnlyList<string> AbilityOptions { get; }

        /// <summary>False at 0 discoveries: the first life has no generation ability.</summary>
        public bool GrantsGenerationAbility { get; }

        public int SelectableTraitCount => Math.Min(MaxSelectableTraits, TraitOptions.Count);

        public int SelectableAbilityCount =>
            GrantsGenerationAbility ? Math.Min(MaxSelectableAbilities, AbilityOptions.Count) : 0;

        private BoarChoiceCard(
            string breedId,
            int uniqueDiscoveries,
            BreedCatalogCapacity capacity,
            IReadOnlyList<string> traitOptions,
            IReadOnlyList<string> abilityOptions,
            bool grantsGenerationAbility)
        {
            BreedId = breedId;
            UniqueDiscoveries = uniqueDiscoveries;
            Capacity = capacity;
            TraitOptions = traitOptions;
            AbilityOptions = abilityOptions;
            GrantsGenerationAbility = grantsGenerationAbility;
        }

        public static BoarChoiceCard Build(
            string breedId,
            int uniqueDiscoveries,
            IEnumerable<string> availableTraitIds,
            IEnumerable<string> availableAbilityIds)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));
            if (availableTraitIds == null) throw new ArgumentNullException(nameof(availableTraitIds));
            if (availableAbilityIds == null) throw new ArgumentNullException(nameof(availableAbilityIds));

            BreedCatalogCapacity capacity = BreedLoadoutEvaluator.GetCatalogCapacity(uniqueDiscoveries);
            IReadOnlyList<string> traits = Normalize(availableTraitIds, capacity.TraitCatalogMax);
            IReadOnlyList<string> abilities = Normalize(availableAbilityIds, capacity.AbilityCatalogMax);

            return new BoarChoiceCard(
                breedId, uniqueDiscoveries, capacity, traits, abilities, uniqueDiscoveries >= 1);
        }

        private static IReadOnlyList<string> Normalize(IEnumerable<string> ids, int max)
        {
            var set = new List<string>();
            foreach (string id in ids)
            {
                if (!string.IsNullOrWhiteSpace(id)) set.Add(id);
            }

            set.Sort(StringComparer.Ordinal);
            var result = new List<string>();
            foreach (string id in set)
            {
                if (result.Count >= max) break;
                if (result.Count > 0 && string.Equals(result[result.Count - 1], id, StringComparison.Ordinal))
                    continue;
                result.Add(id);
            }

            return result.AsReadOnly();
        }
    }
}
