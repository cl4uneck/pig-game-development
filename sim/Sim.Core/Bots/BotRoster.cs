using System;
using System.Collections.Generic;

namespace Sim.Core.Bots
{
    /// <summary>One immutable corpus assignment (balance_corpus.py, generation 3, full progression).</summary>
    public sealed class BotSlot
    {
        public string BreedId { get; }
        public string Role { get; }
        public IReadOnlyList<string> TraitSet { get; }
        public string Ability { get; }
        internal int Speed { get; }
        internal int PauseQuarters { get; }
        private readonly TraitDefinition[] _traits;
        private readonly AbilityDefinition _ability;

        public BotSlot(string breedId, IReadOnlyList<string> traitSet, string ability, string role)
        {
            // Base speed from content/data/breeds.json, relative to landrace (5).
            Speed = breedId switch
            {
                "breed.landrace" => 5,
                "breed.large_white" or "breed.mangalica" => 4,
                "breed.pot_bellied" => 6,
                _ => throw new ArgumentException("Unknown breed: " + breedId)
            };
            // T0 models formation spacing as additional observation time after an action.
            PauseQuarters = role switch
            {
                "primary" or "runner" => 0,
                "scout" => 1,
                "shared_generalist" => 2,
                "support" => 3,
                "heavy" => 4,
                _ => throw new ArgumentException("Unknown role: " + role)
            };
            BreedId = breedId;
            Role = role;
            Ability = ability;
            _ability = ability switch
            {
                "A" => new AbilityDefinition(ability, overrideDurationSeconds: 8,
                    overrideNoise: breedId == "breed.pot_bellied" ? 10 : 25),
                "B" => new AbilityDefinition(ability, overrideDurationSeconds: 2, overrideNoise: 40),
                "C" => new AbilityDefinition(ability, overrideDurationSeconds: 8, overrideNoise: 0),
                _ => throw new ArgumentException("Unknown ability: " + ability)
            };
            if (traitSet == null || traitSet.Count < 1 || traitSet.Count > BreedLoadoutEvaluator.MaxActiveTraitsFull)
                throw new ArgumentException("Expected one or two traits.");
            var ids = new List<string>(traitSet);
            ids.Sort(StringComparer.Ordinal);
            TraitSet = ids.AsReadOnly();
            _traits = ids.ConvertAll(Trait).ToArray();
            if (_traits.Length == 2 && (_traits[0].IsNeutral || _traits[1].IsNeutral ||
                _traits[0].ExclusiveGroup == _traits[1].ExclusiveGroup))
                throw new ArgumentException("Conflicting traits.");
        }

        // T0 uses a generic key-point action as a proxy for the breed-specific obstacle.
        private TraitDefinition Trait(string id) => id switch
        {
            "neutral" => TraitDefinition.Neutral(id),
            "T1" => new TraitDefinition(id, "tempo", durationMultiplier: 0.8f,
                noiseMultiplier: 1.25f, bonusCenti: 10),
            "T2" => new TraitDefinition(id, "tempo", durationMultiplier: 1.25f,
                noiseMultiplier: 0.8f, bonusCenti: 10),
            "T3" => new TraitDefinition(id, "stamina", staminaCostMultiplier: 0.8f,
                cooldownMultiplier: 1.25f, bonusCenti: 5),
            _ => throw new ArgumentException("Unknown trait: " + id)
        };

        internal ResolvedLoadout Resolve(Pcg32 rng)
        {
            var resolved = BreedLoadoutEvaluator.ResolveLoadout(BreedId, 3, MetaProgressionMode.Full,
                _traits[0], null, _ability, rng);
            // Corpus pairs already specify the inherited trait. Do not roll inheritance a second time.
            return _traits.Length == 1 ? resolved : new ResolvedLoadout(BreedId, resolved.Generation,
                resolved.Mode, Array.AsReadOnly(_traits), resolved.ActiveAbility, _traits[1]);
        }

        internal void WriteState(T0StateWriter writer)
        {
            writer.Write(BreedId);
            writer.Write(Role);
            writer.Write(Ability);
            writer.Write(TraitSet.Count);
            foreach (string id in TraitSet) writer.Write(id);
        }
    }

    /// <summary>Assignments in one-based player slot order. Omit the roster for legacy T0 policies.</summary>
    public sealed class BotRoster
    {
        private readonly BotSlot[] _slots;
        public int Count => _slots.Length;
        public BotSlot this[int playerSlot] => _slots[playerSlot - 1];

        public BotRoster(params BotSlot[] slots)
        {
            if (slots == null || slots.Length < 1 || slots.Length > T0Config.MaxPlayers)
                throw new ArgumentException("Expected 1..4 player assignments.");
            _slots = (BotSlot[])slots.Clone();
            foreach (var slot in _slots)
                if (slot == null || (slot.Role == "primary") != (Count == 1))
                    throw new ArgumentException("Only a solo player uses primary.");
        }

        internal void Validate(int players)
        {
            if (Count != players) throw new ArgumentException("Roster must cover every player slot.");
        }
    }
}
