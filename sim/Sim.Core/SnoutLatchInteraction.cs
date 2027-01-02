using System;
using System.Linq;
using Sim.Core.Validator;

namespace Sim.Core
{
    /// <summary>A confirmed latch opening and its one contribution to stage noise.</summary>
    public readonly struct SnoutLatchOpening
    {
        public float Noise { get; }

        internal SnoutLatchOpening(float noise) => Noise = noise;
    }

    /// <summary>
    /// Tunable durations, noise, and contact grace window for a <see cref="SnoutLatchInteraction"/>.
    /// Defaults match ZR-12 (<c>action.latch.base_s</c> = 12 s, <c>action.base_noise</c> = 20) and
    /// ADR-004 (<c>latch_splint</c> preparation = 12 s, noise = 20) with a 0.30 s contact grace window.
    /// </summary>
    public sealed class SnoutLatchConfig
    {
        public const float DefaultBaseDurationSeconds = 12f;
        public const float DefaultBaseNoise = 20f;
        public const float DefaultPreparationDurationSeconds = 12f;
        public const float DefaultPreparationNoise = 20f;
        public const int DefaultContactGraceTicks = 9;

        public static readonly SnoutLatchConfig Default = new SnoutLatchConfig();

        public float BaseDurationSeconds { get; }
        public float BaseNoise { get; }
        public float PreparationDurationSeconds { get; }
        public float PreparationNoise { get; }
        public int ContactGraceTicks { get; }
        internal int PreparationTicks { get; }

        public SnoutLatchConfig(
            float baseDurationSeconds = DefaultBaseDurationSeconds,
            float baseNoise = DefaultBaseNoise,
            float preparationDurationSeconds = DefaultPreparationDurationSeconds,
            float preparationNoise = DefaultPreparationNoise,
            int contactGraceTicks = DefaultContactGraceTicks)
        {
            RequirePositiveFinite(baseDurationSeconds, nameof(baseDurationSeconds));
            RequireNonNegativeFinite(baseNoise, nameof(baseNoise));
            RequirePositiveFinite(preparationDurationSeconds, nameof(preparationDurationSeconds));
            RequireNonNegativeFinite(preparationNoise, nameof(preparationNoise));
            if (contactGraceTicks < 0)
                throw new ArgumentOutOfRangeException(nameof(contactGraceTicks), contactGraceTicks, "Contact grace ticks must be non-negative.");

            BaseDurationSeconds = baseDurationSeconds;
            BaseNoise = baseNoise;
            PreparationDurationSeconds = preparationDurationSeconds;
            PreparationNoise = preparationNoise;
            ContactGraceTicks = contactGraceTicks;
            // Keep the multiplication at float precision before rounding to whole ticks.
            PreparationTicks = ToRequiredTicks(preparationDurationSeconds, nameof(preparationDurationSeconds));
        }

        internal static int ToRequiredTicks(float durationSeconds, string paramName)
        {
            double rawTicks = Math.Ceiling(durationSeconds * SimTick.Hz);
            if (double.IsNaN(rawTicks) || double.IsInfinity(rawTicks) || rawTicks > int.MaxValue)
                throw new ArgumentOutOfRangeException(paramName, durationSeconds, "Duration exceeds representable tick count.");

            return Math.Max(1, (int)rawTicks);
        }

        private static void RequirePositiveFinite(float value, string paramName)
        {
            if (float.IsNaN(value) || float.IsInfinity(value) || value <= 0f)
                throw new ArgumentOutOfRangeException(paramName, value, "Value must be finite and > 0.");
        }

        private static void RequireNonNegativeFinite(float value, string paramName)
        {
            if (float.IsNaN(value) || float.IsInfinity(value) || value < 0f)
                throw new ArgumentOutOfRangeException(paramName, value, "Value must be finite and >= 0.");
        }
    }

    /// <summary>Host-side pry state for a single latch (ZR-12).</summary>
    public sealed class SnoutLatchInteraction
    {
        private const string LeverAbilityId = "lever";

        private bool _pinNeedsPreparation;
        private PigResourceState? _holder;
        private bool _usingLever;
        private int _requiredTicks;
        private float _openingNoise;

        public SnoutLatchConfig Config { get; }
        public bool IsOpen { get; private set; }
        public int HeldTicks { get; private set; }
        public int MissedContactTicks { get; private set; }
        public event Action<float>? PinPrepared;

        public SnoutLatchInteraction(bool hasInstalledPin = false)
            : this(hasInstalledPin, SnoutLatchConfig.Default)
        {
        }

        public SnoutLatchInteraction(bool hasInstalledPin, SnoutLatchConfig config)
        {
            Config = config ?? throw new ArgumentNullException(nameof(config));
            _pinNeedsPreparation = hasInstalledPin;
        }

        public static SnoutLatchInteraction FromEdge(EdgeDef edge) =>
            FromEdge(edge, SnoutLatchConfig.Default);

        public static SnoutLatchInteraction FromEdge(EdgeDef edge, SnoutLatchConfig config)
        {
            if (edge == null) throw new ArgumentNullException(nameof(edge));
            if (config == null) throw new ArgumentNullException(nameof(config));
            var latch = edge.Requirements.Single(requirement => requirement.TagId == RequirementDef.LatchTag);
            return new SnoutLatchInteraction(latch.LatchSplint, config);
        }

        /// <summary>
        /// Advances one tick with the host's selected holder. Valid contact includes the
        /// underside angle and eligibility for this target. Return the opening once, on
        /// the completing tick. Releasing <paramref name="held"/> cancels the hold immediately;
        /// brief loss of contact or free travel while held (up to
        /// <see cref="SnoutLatchConfig.ContactGraceTicks"/>) preserves <see cref="HeldTicks"/>,
        /// and exceeding the grace window resets the hold. When <paramref name="useLever"/> is true,
        /// ability availability is validated on start without spending resources and the cost is
        /// charged once on the completing opening tick. The host suppresses stamina regeneration
        /// on ticks that advance the hold (including the opening tick).
        /// </summary>
        public SnoutLatchOpening? Tick(
            bool held,
            bool hasValidContact,
            bool hasFreeTravel,
            ResolvedLoadout loadout,
            PigResourceState resources,
            bool useLever = false)
        {
            if (IsOpen || !held)
            {
                ResetHold();
                return null;
            }

            if (!hasValidContact || !hasFreeTravel)
            {
                if (_holder != null &&
                    ReferenceEquals(_holder, resources) &&
                    MissedContactTicks < Config.ContactGraceTicks)
                {
                    MissedContactTicks++;
                    return null;
                }

                ResetHold();
                return null;
            }

            if (loadout == null) throw new ArgumentNullException(nameof(loadout));
            if (resources == null) throw new ArgumentNullException(nameof(resources));

            if (!ReferenceEquals(_holder, resources) || _usingLever != useLever)
            {
                ResetHold();
                if (useLever && !string.Equals(loadout.ActiveAbility?.Id, LeverAbilityId, StringComparison.Ordinal))
                    return null;

                if (_pinNeedsPreparation)
                {
                    _requiredTicks = Config.PreparationTicks;
                    _openingNoise = Config.PreparationNoise;
                }
                else if (!TryStartOpening(loadout, resources, useLever))
                {
                    return null;
                }

                _holder = resources;
                _usingLever = useLever;
            }

            MissedContactTicks = 0;
            HeldTicks++;
            if (HeldTicks < _requiredTicks)
                return null;

            if (_pinNeedsPreparation)
            {
                float preparationNoise = Config.PreparationNoise;
                ResetHold();
                _pinNeedsPreparation = false;
                PinPrepared?.Invoke(preparationNoise);
                return null;
            }

            if (_usingLever)
            {
                if (!string.Equals(loadout.ActiveAbility?.Id, LeverAbilityId, StringComparison.Ordinal) ||
                    !BreedLoadoutEvaluator.TryActivateAbility(loadout, resources).Succeeded)
                {
                    ResetHold();
                    return null;
                }
            }

            float openingNoise = _openingNoise;
            ResetHold();
            IsOpen = true;
            return new SnoutLatchOpening(openingNoise);
        }

        private bool TryStartOpening(ResolvedLoadout loadout, PigResourceState resources, bool useLever)
        {
            var profile = BreedLoadoutEvaluator.EvaluateAction(
                loadout, Config.BaseDurationSeconds, Config.BaseNoise, useLever);
            // Keep the multiplication at the evaluator's float precision before rounding to whole ticks.
            int requiredTicks = SnoutLatchConfig.ToRequiredTicks(profile.DurationSeconds, nameof(loadout));
            if (float.IsNaN(profile.Noise) || float.IsInfinity(profile.Noise))
                throw new ArgumentOutOfRangeException(nameof(loadout), "Evaluated noise must be finite.");

            // Validate lever availability without charging on start; cost is charged on completion
            // so interrupted holds never lose weight, stamina, or cooldown.
            if (useLever && !CanActivateLever(loadout, resources))
                return false;

            _requiredTicks = requiredTicks;
            _openingNoise = profile.Noise;
            return true;
        }

        private static bool CanActivateLever(ResolvedLoadout loadout, PigResourceState resources)
        {
            if (loadout.ActiveAbility == null)
                return false;

            AbilityResourceBinding? binding = resources.Binding;
            double staminaCostMultiplier = binding != null ? binding.CostMultiplier : 1.0;
            if (binding != null)
            {
                BodyResources body = binding.Body;
                body.ValidateCostMultiplier(staminaCostMultiplier);
                if (body.IsActing || body.CooldownTicksRemaining > 0)
                    return false;

                ActionEvaluationResult eval = BreedLoadoutEvaluator.EvaluateAction(
                    loadout, baseDurationSeconds: 0f, baseNoise: 0f, useActiveAbility: true);
                if (!IsValidAbilityEval(eval))
                    return false;

                double weightCostKg = eval.AbilityWeightCostKg;
                double staminaCost = (double)eval.AbilityStaminaCost * staminaCostMultiplier;
                double rawCooldownTicks = Math.Round((double)eval.AbilityCooldownSeconds * SimTick.Hz);
                if (double.IsNaN(staminaCost) || double.IsInfinity(staminaCost) || staminaCost < 0.0 ||
                    double.IsNaN(rawCooldownTicks) || double.IsInfinity(rawCooldownTicks) ||
                    rawCooldownTicks < 0.0 || rawCooldownTicks > int.MaxValue)
                    return false;

                if (body.StrictPaidAbility && (weightCostKg <= 0.0 || staminaCost <= 0.0))
                    return false;

                return body.Weight >= weightCostKg && body.Stamina >= staminaCost;
            }

            if (resources.CooldownRemainingSeconds > 0f)
                return false;

            ActionEvaluationResult unboundEval = BreedLoadoutEvaluator.EvaluateAction(
                loadout, baseDurationSeconds: 0f, baseNoise: 0f, useActiveAbility: true);
            double scaledStamina = (double)unboundEval.AbilityStaminaCost * staminaCostMultiplier;
            float unboundStaminaCost = (float)scaledStamina;
            if (!IsValidAbilityEval(unboundEval) ||
                double.IsNaN(scaledStamina) || double.IsInfinity(scaledStamina) ||
                float.IsNaN(unboundStaminaCost) || float.IsInfinity(unboundStaminaCost) || unboundStaminaCost < 0f)
                return false;

            return resources.WeightKg >= unboundEval.AbilityWeightCostKg &&
                   resources.Stamina >= unboundStaminaCost;
        }

        private static bool IsValidAbilityEval(ActionEvaluationResult eval) =>
            !float.IsNaN(eval.AbilityWeightCostKg) && !float.IsInfinity(eval.AbilityWeightCostKg) && eval.AbilityWeightCostKg >= 0f &&
            !float.IsNaN(eval.AbilityStaminaCost) && !float.IsInfinity(eval.AbilityStaminaCost) && eval.AbilityStaminaCost >= 0f &&
            !float.IsNaN(eval.AbilityCooldownSeconds) && !float.IsInfinity(eval.AbilityCooldownSeconds) && eval.AbilityCooldownSeconds >= 0f;

        /// <summary>
        /// Immediately cancels an unfinished hold of this pig (no grace window): the latch stays in
        /// its last confirmed state, no lever resources are spent, and the next hold starts from zero.
        /// Returns false when the pig is not holding this latch.
        /// </summary>
        public bool CancelHold(PigResourceState resources)
        {
            if (resources == null) throw new ArgumentNullException(nameof(resources));
            if (!ReferenceEquals(_holder, resources)) return false;
            ResetHold();
            return true;
        }

        private void ResetHold()
        {
            _holder = null;
            HeldTicks = 0;
            MissedContactTicks = 0;
        }
    }
}
