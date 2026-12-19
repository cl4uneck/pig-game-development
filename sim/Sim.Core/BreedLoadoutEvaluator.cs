using System;
using System.Collections.Generic;

namespace Sim.Core
{
    public enum DiscoveryKind
    {
        Route = 0,
        Ending = 1
    }

    public enum MetaProgressionMode
    {
        Full = 0,
        Reduced = 1,
        Off = 2
    }

    public enum AbilityActivationFailure
    {
        None = 0,
        NoAbility = 1,
        OnCooldown = 2,
        InsufficientWeight = 3,
        InsufficientStamina = 4,
        InvalidInput = 5,
        Busy = 6
    }

    public readonly struct DiscoveryKey : IEquatable<DiscoveryKey>
    {
        public DiscoveryKind Kind { get; }
        public string BreedId { get; }
        public string TargetId { get; }

        public DiscoveryKey(DiscoveryKind kind, string breedId, string targetId)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));
            if (string.IsNullOrWhiteSpace(targetId))
                throw new ArgumentException("TargetId must not be empty.", nameof(targetId));

            Kind = kind;
            BreedId = breedId;
            TargetId = targetId;
        }

        public bool Equals(DiscoveryKey other) =>
            Kind == other.Kind &&
            string.Equals(BreedId, other.BreedId, StringComparison.Ordinal) &&
            string.Equals(TargetId, other.TargetId, StringComparison.Ordinal);

        public override bool Equals(object? obj) => obj is DiscoveryKey other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                ulong h = StableHash.Fnv1a64(BreedId);
                h = StableHash.Mix64(h ^ (ulong)Kind);
                h ^= StableHash.Fnv1a64(TargetId);
                h = StableHash.Mix64(h);
                return (int)(h ^ (h >> 32));
            }
        }
    }

    public readonly struct BreedCatalogCapacity : IEquatable<BreedCatalogCapacity>
    {
        public int TraitCatalogMax { get; }
        public int AbilityCatalogMax { get; }

        public BreedCatalogCapacity(int traitCatalogMax, int abilityCatalogMax)
        {
            TraitCatalogMax = traitCatalogMax;
            AbilityCatalogMax = abilityCatalogMax;
        }

        public bool Equals(BreedCatalogCapacity other) =>
            TraitCatalogMax == other.TraitCatalogMax &&
            AbilityCatalogMax == other.AbilityCatalogMax;

        public override bool Equals(object? obj) => obj is BreedCatalogCapacity other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                return (TraitCatalogMax * 397) ^ AbilityCatalogMax;
            }
        }
    }

    public sealed class TraitDefinition
    {
        public string Id { get; }
        public string ExclusiveGroup { get; }
        public bool IsNeutral { get; }
        public int BonusCenti { get; }
        public float DurationMultiplier { get; }
        public float NoiseMultiplier { get; }
        public float StaminaCostMultiplier { get; }
        public float CooldownMultiplier { get; }

        public TraitDefinition(
            string id,
            string exclusiveGroup = "",
            bool isNeutral = false,
            float durationMultiplier = 1.0f,
            float noiseMultiplier = 1.0f,
            float staminaCostMultiplier = 1.0f,
            float cooldownMultiplier = 1.0f,
            int bonusCenti = 0)
        {
            if (string.IsNullOrWhiteSpace(id))
                throw new ArgumentException("Trait id must not be empty.", nameof(id));

            ValidatePositiveFinite(durationMultiplier, nameof(durationMultiplier));
            ValidatePositiveFinite(noiseMultiplier, nameof(noiseMultiplier));
            ValidatePositiveFinite(staminaCostMultiplier, nameof(staminaCostMultiplier));
            ValidatePositiveFinite(cooldownMultiplier, nameof(cooldownMultiplier));

            Id = id;
            ExclusiveGroup = exclusiveGroup ?? string.Empty;
            if (bonusCenti < 0 || (isNeutral && bonusCenti != 0))
                throw new ArgumentOutOfRangeException(nameof(bonusCenti));
            BonusCenti = bonusCenti;
            IsNeutral = isNeutral;
            DurationMultiplier = durationMultiplier;
            NoiseMultiplier = noiseMultiplier;
            StaminaCostMultiplier = staminaCostMultiplier;
            CooldownMultiplier = cooldownMultiplier;
        }

        public static TraitDefinition Neutral(string id = "trait.neutral") =>
            new TraitDefinition(id, exclusiveGroup: string.Empty, isNeutral: true);

        private static void ValidatePositiveFinite(float value, string paramName)
        {
            if (float.IsNaN(value) || float.IsInfinity(value) || value <= 0f)
                throw new ArgumentOutOfRangeException(paramName, value, "Multiplier must be finite and > 0.");
        }
    }

    public sealed class AbilityDefinition
    {
        public string Id { get; }
        public float WeightCostKg { get; }
        public float StaminaCost { get; }
        public float FullCooldownSeconds { get; }
        public float ReducedCooldownSeconds { get; }
        public float? OverrideDurationSeconds { get; }
        public float? OverrideNoise { get; }

        public AbilityDefinition(
            string id,
            float weightCostKg = 0.5f,
            float staminaCost = 20.0f,
            float fullCooldownSeconds = 30.0f,
            float reducedCooldownSeconds = 60.0f,
            float? overrideDurationSeconds = null,
            float? overrideNoise = null)
        {
            if (string.IsNullOrWhiteSpace(id))
                throw new ArgumentException("Ability id must not be empty.", nameof(id));

            ValidateNonNegativeFinite(weightCostKg, nameof(weightCostKg));
            ValidateNonNegativeFinite(staminaCost, nameof(staminaCost));
            ValidateNonNegativeFinite(fullCooldownSeconds, nameof(fullCooldownSeconds));
            ValidateNonNegativeFinite(reducedCooldownSeconds, nameof(reducedCooldownSeconds));

            if (overrideDurationSeconds.HasValue)
                ValidateNonNegativeFinite(overrideDurationSeconds.Value, nameof(overrideDurationSeconds));
            if (overrideNoise.HasValue)
                ValidateNonNegativeFinite(overrideNoise.Value, nameof(overrideNoise));

            Id = id;
            WeightCostKg = weightCostKg;
            StaminaCost = staminaCost;
            FullCooldownSeconds = fullCooldownSeconds;
            ReducedCooldownSeconds = reducedCooldownSeconds;
            OverrideDurationSeconds = overrideDurationSeconds;
            OverrideNoise = overrideNoise;
        }

        private static void ValidateNonNegativeFinite(float value, string paramName)
        {
            if (float.IsNaN(value) || float.IsInfinity(value) || value < 0f)
                throw new ArgumentOutOfRangeException(paramName, value, "Value must be finite and >= 0.");
        }
    }

    public sealed class BreedProgressState
    {
        private readonly HashSet<DiscoveryKey> _discoveries = new HashSet<DiscoveryKey>();

        public int TotalUniqueDiscoveries => _discoveries.Count;

        public bool RecordDiscovery(DiscoveryKind kind, string breedId, string targetId)
        {
            var key = new DiscoveryKey(kind, breedId, targetId);
            return _discoveries.Add(key);
        }

        public bool HasDiscovery(DiscoveryKind kind, string breedId, string targetId)
        {
            var key = new DiscoveryKey(kind, breedId, targetId);
            return _discoveries.Contains(key);
        }

        public int GetUniqueDiscoveryCount(string breedId)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));

            int count = 0;
            foreach (DiscoveryKey key in _discoveries)
            {
                if (string.Equals(key.BreedId, breedId, StringComparison.Ordinal))
                    count++;
            }
            return count;
        }

        public BreedCatalogCapacity GetCatalogCapacity(string breedId) =>
            BreedLoadoutEvaluator.GetCatalogCapacity(GetUniqueDiscoveryCount(breedId));
    }

    public sealed class ResolvedLoadout
    {
        public string BreedId { get; }
        public int Generation { get; }
        public MetaProgressionMode Mode { get; }
        public IReadOnlyList<TraitDefinition> ActiveTraits { get; }
        public AbilityDefinition? ActiveAbility { get; }
        public TraitDefinition? InheritedAncestorTrait { get; }

        public int TraitMultCenti => ComputeTraitMult(CaptureTraits());

        // ResolveLoadout already handles exclusive groups and ancestor replacement.
        internal Dictionary<string, int> CaptureTraits()
        {
            var bonuses = new Dictionary<string, int>(StringComparer.Ordinal);
            if (Mode == MetaProgressionMode.Off || Generation == 1) return bonuses;

            int slots = Mode == MetaProgressionMode.Reduced
                ? BreedLoadoutEvaluator.MaxActiveTraitsReduced : BreedLoadoutEvaluator.MaxActiveTraitsFull;
            for (int i = 0; i < Math.Min(slots, ActiveTraits.Count); i++)
            {
                var trait = ActiveTraits[i];
                if (!trait.IsNeutral) bonuses[trait.Id] = trait.BonusCenti;
            }
            return bonuses;
        }

        internal static int ComputeTraitMult(Dictionary<string, int> bonuses)
        {
            const int maxCenti = 120;
            long total = 100;
            foreach (int bonus in bonuses.Values) total += bonus;
            return (int)Math.Min(maxCenti, total);
        }

        public ResolvedLoadout(
            string breedId,
            int generation,
            MetaProgressionMode mode,
            IReadOnlyList<TraitDefinition> activeTraits,
            AbilityDefinition? activeAbility,
            TraitDefinition? inheritedAncestorTrait)
        {
            BreedId = breedId;
            Generation = generation;
            Mode = mode;
            ActiveTraits = activeTraits;
            ActiveAbility = activeAbility;
            InheritedAncestorTrait = inheritedAncestorTrait;
        }
    }

    public readonly struct ActionEvaluationResult
    {
        public float DurationSeconds { get; }
        public float Noise { get; }
        public float AbilityStaminaCost { get; }
        public float AbilityWeightCostKg { get; }
        public float AbilityCooldownSeconds { get; }

        public ActionEvaluationResult(
            float durationSeconds,
            float noise,
            float abilityStaminaCost,
            float abilityWeightCostKg,
            float abilityCooldownSeconds)
        {
            DurationSeconds = durationSeconds;
            Noise = noise;
            AbilityStaminaCost = abilityStaminaCost;
            AbilityWeightCostKg = abilityWeightCostKg;
            AbilityCooldownSeconds = abilityCooldownSeconds;
        }
    }

    public sealed class PigResourceState
    {
        private readonly AbilityResourceBinding? _binding;
        private float _weightKg;
        private float _stamina;
        private readonly float _maxStamina;
        private float _cooldownRemainingSeconds;

        internal AbilityResourceBinding? Binding => _binding;

        public float WeightKg => _binding != null ? (float)_binding.Body.Weight : _weightKg;
        public float Stamina => _binding != null ? (float)_binding.Body.Stamina : _stamina;
        public float MaxStamina => _binding != null ? (float)_binding.Body.StaminaMax : _maxStamina;
        public float CooldownRemainingSeconds => _binding != null
            ? (float)SimTick.ToSeconds(_binding.Body.CooldownTicksRemaining)
            : _cooldownRemainingSeconds;

        public PigResourceState(float weightKg, float stamina, float maxStamina = 100.0f, float cooldownRemainingSeconds = 0.0f)
        {
            if (float.IsNaN(maxStamina) || float.IsInfinity(maxStamina) || maxStamina <= 0f)
                throw new ArgumentOutOfRangeException(nameof(maxStamina), maxStamina, "MaxStamina must be finite and > 0.");
            if (float.IsNaN(weightKg) || float.IsInfinity(weightKg) || weightKg < 0f)
                throw new ArgumentOutOfRangeException(nameof(weightKg), weightKg, "WeightKg must be finite and >= 0.");
            if (float.IsNaN(stamina) || float.IsInfinity(stamina) || stamina < 0f || stamina > maxStamina)
                throw new ArgumentOutOfRangeException(nameof(stamina), stamina, "Stamina must be in [0, MaxStamina].");
            if (float.IsNaN(cooldownRemainingSeconds) || float.IsInfinity(cooldownRemainingSeconds) || cooldownRemainingSeconds < 0f)
                throw new ArgumentOutOfRangeException(nameof(cooldownRemainingSeconds), cooldownRemainingSeconds, "Cooldown must be finite and >= 0.");

            _weightKg = weightKg;
            _stamina = stamina;
            _maxStamina = maxStamina;
            _cooldownRemainingSeconds = cooldownRemainingSeconds;
        }

        internal PigResourceState(AbilityResourceBinding binding)
        {
            _binding = binding ?? throw new ArgumentNullException(nameof(binding));
        }

        public void TickCooldown(float deltaSeconds)
        {
            if (float.IsNaN(deltaSeconds) || float.IsInfinity(deltaSeconds) || deltaSeconds < 0f)
                throw new ArgumentOutOfRangeException(nameof(deltaSeconds), deltaSeconds, "DeltaSeconds must be finite and >= 0.");

            if (_binding != null)
            {
                double rawTicks = Math.Round((double)deltaSeconds * SimTick.Hz);
                int remaining = _binding.Body.CooldownTicksRemaining;
                int ticks = rawTicks >= remaining ? remaining : (int)rawTicks;
                _binding.Body.AdvanceCooldownTicks(ticks);
                return;
            }

            _cooldownRemainingSeconds = Math.Max(0f, _cooldownRemainingSeconds - deltaSeconds);
        }

        internal void ApplyAbilityCost(float weightCostKg, float staminaCost, float cooldownSeconds)
        {
            _weightKg = Math.Max(0f, _weightKg - weightCostKg);
            _stamina = Math.Max(0f, _stamina - staminaCost);
            _cooldownRemainingSeconds = cooldownSeconds;
        }
    }

    public readonly struct AbilityActivationResult
    {
        public bool Succeeded { get; }
        public AbilityActivationFailure Failure { get; }
        public float WeightCostKg { get; }
        public float StaminaCost { get; }
        public float CooldownSeconds { get; }

        private AbilityActivationResult(
            bool succeeded,
            AbilityActivationFailure failure,
            float weightCostKg,
            float staminaCost,
            float cooldownSeconds)
        {
            Succeeded = succeeded;
            Failure = failure;
            WeightCostKg = weightCostKg;
            StaminaCost = staminaCost;
            CooldownSeconds = cooldownSeconds;
        }

        public static AbilityActivationResult Success(float weightCostKg, float staminaCost, float cooldownSeconds) =>
            new AbilityActivationResult(true, AbilityActivationFailure.None, weightCostKg, staminaCost, cooldownSeconds);

        public static AbilityActivationResult Failed(AbilityActivationFailure failure) =>
            new AbilityActivationResult(false, failure, 0f, 0f, 0f);
    }

    /// <summary>
    /// Pure deterministic evaluator for breed progression, generation inheritance,
    /// R32 time-acceleration non-multiplication, and ability resource/cooldown rules (ЗР-12).
    /// </summary>
    public static class BreedLoadoutEvaluator
    {
        public const float AncestorTraitChance = 0.3f;
        public const int MaxActiveTraitsFull = 2;
        public const int MaxActiveTraitsReduced = 1;
        public const int MaxActiveAbilities = 1;
        public const int MaxTraitCatalog = 4;
        public const int MaxAbilityCatalog = 3;

        public static BreedCatalogCapacity GetCatalogCapacity(int uniqueDiscoveries)
        {
            if (uniqueDiscoveries < 0)
                throw new ArgumentOutOfRangeException(nameof(uniqueDiscoveries), uniqueDiscoveries, "Unique discoveries cannot be negative.");

            if (uniqueDiscoveries == 0) return new BreedCatalogCapacity(1, 1);
            if (uniqueDiscoveries == 1) return new BreedCatalogCapacity(2, 2);
            return new BreedCatalogCapacity(MaxTraitCatalog, MaxAbilityCatalog);
        }

        public static ResolvedLoadout ResolveLoadout(
            string breedId,
            int generation,
            MetaProgressionMode mode,
            TraitDefinition? boarTrait,
            IReadOnlyList<TraitDefinition>? ancestorTraitPool,
            AbilityDefinition? selectedAbility,
            Pcg32 rng)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));
            if (generation < 1)
                throw new ArgumentOutOfRangeException(nameof(generation), generation, "Generation must be >= 1.");
            if (rng == null)
                throw new ArgumentNullException(nameof(rng));

            if (mode == MetaProgressionMode.Off || generation == 1)
            {
                return new ResolvedLoadout(
                    breedId,
                    generation,
                    mode,
                    new[] { TraitDefinition.Neutral() },
                    activeAbility: null,
                    inheritedAncestorTrait: null);
            }

            TraitDefinition primary = boarTrait ?? TraitDefinition.Neutral();

            if (mode == MetaProgressionMode.Reduced)
            {
                return new ResolvedLoadout(
                    breedId,
                    generation,
                    mode,
                    new[] { primary },
                    activeAbility: selectedAbility,
                    inheritedAncestorTrait: null);
            }

            // Full mode (generation >= 2)
            TraitDefinition? inherited = null;
            if (rng.NextFloat01() < AncestorTraitChance && ancestorTraitPool != null && ancestorTraitPool.Count > 0)
            {
                int index = rng.NextInt(ancestorTraitPool.Count);
                inherited = ancestorTraitPool[index];
            }

            IReadOnlyList<TraitDefinition> activeTraits = MergeTraits(primary, inherited);

            return new ResolvedLoadout(
                breedId,
                generation,
                mode,
                activeTraits,
                activeAbility: selectedAbility,
                inheritedAncestorTrait: inherited);
        }

        public static ActionEvaluationResult EvaluateAction(
            ResolvedLoadout loadout,
            float baseDurationSeconds,
            float baseNoise,
            bool useActiveAbility)
        {
            if (loadout == null)
                throw new ArgumentNullException(nameof(loadout));
            if (float.IsNaN(baseDurationSeconds) || float.IsInfinity(baseDurationSeconds) || baseDurationSeconds < 0f)
                throw new ArgumentOutOfRangeException(nameof(baseDurationSeconds), baseDurationSeconds, "Base duration must be finite and >= 0.");
            if (float.IsNaN(baseNoise) || float.IsInfinity(baseNoise) || baseNoise < 0f)
                throw new ArgumentOutOfRangeException(nameof(baseNoise), baseNoise, "Base noise must be finite and >= 0.");

            AbilityDefinition? ability = useActiveAbility ? loadout.ActiveAbility : null;

            // R32: Positive time accelerations on the same axis do not multiply;
            // pick the minimum allowed positive duration first, then apply all penalties (> 1.0).
            float bestPositiveDuration = baseDurationSeconds;
            if (ability != null && ability.OverrideDurationSeconds.HasValue)
            {
                bestPositiveDuration = Math.Min(bestPositiveDuration, ability.OverrideDurationSeconds.Value);
            }

            float durationPenaltyProduct = 1.0f;
            float noiseMultiplierProduct = 1.0f;
            float staminaCostMultiplierProduct = 1.0f;
            float cooldownMultiplierProduct = 1.0f;

            for (int i = 0; i < loadout.ActiveTraits.Count; i++)
            {
                TraitDefinition trait = loadout.ActiveTraits[i];
                if (trait.DurationMultiplier < 1.0f)
                {
                    bestPositiveDuration = Math.Min(bestPositiveDuration, baseDurationSeconds * trait.DurationMultiplier);
                }
                else if (trait.DurationMultiplier > 1.0f)
                {
                    durationPenaltyProduct *= trait.DurationMultiplier;
                }

                noiseMultiplierProduct *= trait.NoiseMultiplier;
                staminaCostMultiplierProduct *= trait.StaminaCostMultiplier;
                cooldownMultiplierProduct *= trait.CooldownMultiplier;
            }

            float finalDuration = bestPositiveDuration * durationPenaltyProduct;

            float startingNoise = ability != null && ability.OverrideNoise.HasValue
                ? ability.OverrideNoise.Value
                : baseNoise;
            float finalNoise = startingNoise * noiseMultiplierProduct;

            float staminaCost = 0f;
            float weightCost = 0f;
            float cooldown = 0f;

            if (ability != null)
            {
                staminaCost = ability.StaminaCost * staminaCostMultiplierProduct;
                weightCost = ability.WeightCostKg;
                float baseCooldown = loadout.Mode == MetaProgressionMode.Reduced
                    ? ability.ReducedCooldownSeconds
                    : ability.FullCooldownSeconds;
                cooldown = baseCooldown * cooldownMultiplierProduct;
            }

            return new ActionEvaluationResult(
                finalDuration,
                finalNoise,
                staminaCost,
                weightCost,
                cooldown);
        }

        public static AbilityActivationResult TryActivateAbility(
            ResolvedLoadout loadout,
            PigResourceState resources)
        {
            if (loadout == null)
                throw new ArgumentNullException(nameof(loadout));
            if (resources == null)
                throw new ArgumentNullException(nameof(resources));

            double costMultiplier = resources.Binding != null ? resources.Binding.CostMultiplier : 1.0;
            return TryActivateAbility(loadout, resources, costMultiplier);
        }

        public static AbilityActivationResult TryActivateAbility(
            ResolvedLoadout loadout,
            PigResourceState resources,
            double staminaCostMultiplier)
        {
            if (loadout == null)
                throw new ArgumentNullException(nameof(loadout));
            if (resources == null)
                throw new ArgumentNullException(nameof(resources));

            AbilityResourceBinding? binding = resources.Binding;
            if (binding != null)
            {
                binding.Body.ValidateCostMultiplier(staminaCostMultiplier);
            }
            else if (double.IsNaN(staminaCostMultiplier) || double.IsInfinity(staminaCostMultiplier) || staminaCostMultiplier < 0.0)
            {
                throw new ArgumentOutOfRangeException(nameof(staminaCostMultiplier), staminaCostMultiplier,
                    "Multiplier must be finite and non-negative.");
            }

            if (loadout.ActiveAbility == null)
                return AbilityActivationResult.Failed(AbilityActivationFailure.NoAbility);

            if (binding != null)
                return TryActivateBoundAbility(loadout, binding.Body, staminaCostMultiplier);

            if (resources.CooldownRemainingSeconds > 0f)
                return AbilityActivationResult.Failed(AbilityActivationFailure.OnCooldown);

            ActionEvaluationResult eval = EvaluateAction(
                loadout,
                baseDurationSeconds: 0f,
                baseNoise: 0f,
                useActiveAbility: true);

            double scaledStamina = (double)eval.AbilityStaminaCost * staminaCostMultiplier;
            float staminaCost = (float)scaledStamina;
            if (!IsValidAbilityEval(eval) || double.IsNaN(scaledStamina) || double.IsInfinity(scaledStamina) ||
                float.IsNaN(staminaCost) || float.IsInfinity(staminaCost) || staminaCost < 0f)
            {
                return AbilityActivationResult.Failed(AbilityActivationFailure.InvalidInput);
            }

            if (resources.WeightKg < eval.AbilityWeightCostKg)
                return AbilityActivationResult.Failed(AbilityActivationFailure.InsufficientWeight);

            if (resources.Stamina < staminaCost)
                return AbilityActivationResult.Failed(AbilityActivationFailure.InsufficientStamina);

            resources.ApplyAbilityCost(eval.AbilityWeightCostKg, staminaCost, eval.AbilityCooldownSeconds);
            return AbilityActivationResult.Success(eval.AbilityWeightCostKg, staminaCost, eval.AbilityCooldownSeconds);
        }

        private static AbilityActivationResult TryActivateBoundAbility(
            ResolvedLoadout loadout,
            BodyResources body,
            double staminaCostMultiplier)
        {
            if (body.IsActing)
                return AbilityActivationResult.Failed(AbilityActivationFailure.Busy);

            if (body.CooldownTicksRemaining > 0)
                return AbilityActivationResult.Failed(AbilityActivationFailure.OnCooldown);

            ActionEvaluationResult eval = EvaluateAction(
                loadout,
                baseDurationSeconds: 0f,
                baseNoise: 0f,
                useActiveAbility: true);

            if (!IsValidAbilityEval(eval))
                return AbilityActivationResult.Failed(AbilityActivationFailure.InvalidInput);

            double weightCostKg = (double)eval.AbilityWeightCostKg;
            double staminaCost = (double)eval.AbilityStaminaCost * staminaCostMultiplier;
            double rawCooldownTicks = Math.Round((double)eval.AbilityCooldownSeconds * SimTick.Hz);

            if (double.IsNaN(staminaCost) || double.IsInfinity(staminaCost) || staminaCost < 0.0 ||
                double.IsNaN(rawCooldownTicks) || double.IsInfinity(rawCooldownTicks) ||
                rawCooldownTicks < 0.0 || rawCooldownTicks > int.MaxValue)
            {
                return AbilityActivationResult.Failed(AbilityActivationFailure.InvalidInput);
            }

            if (body.StrictPaidAbility && (weightCostKg <= 0.0 || staminaCost <= 0.0))
                return AbilityActivationResult.Failed(AbilityActivationFailure.InvalidInput);

            int cooldownTicks = (int)rawCooldownTicks;
            BodyActionResult result = body.TryApplyAbilityCost(weightCostKg, staminaCost, cooldownTicks);
            switch (result)
            {
                case BodyActionResult.Started:
                    return AbilityActivationResult.Success(
                        eval.AbilityWeightCostKg,
                        (float)staminaCost,
                        (float)SimTick.ToSeconds(cooldownTicks));
                case BodyActionResult.Busy:
                    return AbilityActivationResult.Failed(AbilityActivationFailure.Busy);
                case BodyActionResult.OnCooldown:
                    return AbilityActivationResult.Failed(AbilityActivationFailure.OnCooldown);
                case BodyActionResult.NotEnoughWeight:
                    return AbilityActivationResult.Failed(AbilityActivationFailure.InsufficientWeight);
                case BodyActionResult.NotEnoughStamina:
                    return AbilityActivationResult.Failed(AbilityActivationFailure.InsufficientStamina);
                default:
                    return AbilityActivationResult.Failed(AbilityActivationFailure.InvalidInput);
            }
        }

        private static bool IsValidAbilityEval(ActionEvaluationResult eval) =>
            !float.IsNaN(eval.AbilityWeightCostKg) && !float.IsInfinity(eval.AbilityWeightCostKg) && eval.AbilityWeightCostKg >= 0f &&
            !float.IsNaN(eval.AbilityStaminaCost) && !float.IsInfinity(eval.AbilityStaminaCost) && eval.AbilityStaminaCost >= 0f &&
            !float.IsNaN(eval.AbilityCooldownSeconds) && !float.IsInfinity(eval.AbilityCooldownSeconds) && eval.AbilityCooldownSeconds >= 0f;

        private static IReadOnlyList<TraitDefinition> MergeTraits(TraitDefinition boarTrait, TraitDefinition? ancestorTrait)
        {
            if (ancestorTrait == null)
                return new[] { boarTrait };

            if (boarTrait.IsNeutral)
                return new[] { ancestorTrait };

            bool sameId = string.Equals(boarTrait.Id, ancestorTrait.Id, StringComparison.Ordinal);
            bool sameGroup = !string.IsNullOrEmpty(boarTrait.ExclusiveGroup) &&
                             string.Equals(boarTrait.ExclusiveGroup, ancestorTrait.ExclusiveGroup, StringComparison.Ordinal);

            // Conflict on exclusiveGroup or identical trait: ancestor replaces boar trait completely.
            if (sameId || sameGroup)
                return new[] { ancestorTrait };

            if (ancestorTrait.IsNeutral)
                return new[] { boarTrait };

            return new[] { boarTrait, ancestorTrait };
        }
    }
}
