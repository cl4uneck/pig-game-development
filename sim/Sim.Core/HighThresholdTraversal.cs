using System;

namespace Sim.Core
{
    /// <summary>
    /// Tick-driven traversal over a <see cref="PassageTags.HighThreshold"/> edge (R7-R10, R32).
    /// Applies <c>trait.low_profile.high_threshold_time_mult</c> for <c>low_profile</c> while
    /// ignoring small-gap acceleration, <c>squeeze</c>, <c>lever</c>, and <c>broad_snout</c> bonuses.
    /// </summary>
    public sealed class HighThresholdTraversal
    {
        private readonly IntVector3Mm _exitMm;
        private readonly StageNoiseReceipt _receipt;
        private readonly string _eventId;
        private readonly NoiseSourceCell _source;
        private int _lastTick;
        private int _remainingTicks;
        private decimal _noise;

        public IntVector3Mm PositionMm { get; private set; }
        public bool IsComplete { get; private set; }

        public HighThresholdTraversal(
            IntVector3Mm entryMm,
            IntVector3Mm exitMm,
            StageNoiseReceipt receipt,
            string eventId,
            NoiseSourceCell source)
        {
            if (string.IsNullOrWhiteSpace(eventId))
                throw new ArgumentException("Event ID is required.", nameof(eventId));
            _receipt = receipt ?? throw new ArgumentNullException(nameof(receipt));
            _eventId = eventId;
            _source = source;
            _exitMm = exitMm;
            PositionMm = entryMm;
        }

        public bool TryStart(
            int tick,
            PassageEdgeSpec edge,
            PigPassageProfile profile,
            PassageWorldContext world,
            ResolvedLoadout loadout,
            PigResourceState resources,
            float baseDurationSeconds,
            float baseNoise,
            float lowProfileHighThresholdTimeMult)
        {
            if (IsComplete || _remainingTicks > 0) return false;
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
            if (edge == null) throw new ArgumentNullException(nameof(edge));
            if (profile == null) throw new ArgumentNullException(nameof(profile));
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (loadout == null) throw new ArgumentNullException(nameof(loadout));
            if (resources == null) throw new ArgumentNullException(nameof(resources));
            if (float.IsNaN(baseDurationSeconds) || float.IsInfinity(baseDurationSeconds) || baseDurationSeconds < 0f)
                throw new ArgumentOutOfRangeException(nameof(baseDurationSeconds), baseDurationSeconds, "Base duration must be finite and >= 0.");
            if (float.IsNaN(baseNoise) || float.IsInfinity(baseNoise) || baseNoise < 0f)
                throw new ArgumentOutOfRangeException(nameof(baseNoise), baseNoise, "Base noise must be finite and >= 0.");
            if (float.IsNaN(lowProfileHighThresholdTimeMult) || float.IsInfinity(lowProfileHighThresholdTimeMult) || lowProfileHighThresholdTimeMult <= 0f)
                throw new ArgumentOutOfRangeException(nameof(lowProfileHighThresholdTimeMult), lowProfileHighThresholdTimeMult, "Multiplier must be finite and > 0.");

            if (!PassageCompatibility.CheckPassage(edge, profile, world).IsPassable || !IsHighThreshold(edge))
                return false;

            ResolvedLoadout effectiveLoadout = LoadoutForHighThreshold(loadout, lowProfileHighThresholdTimeMult);
            ActionEvaluationResult action = BreedLoadoutEvaluator.EvaluateAction(
                effectiveLoadout,
                baseDurationSeconds,
                baseNoise,
                useActiveAbility: false);

            if (float.IsNaN(action.DurationSeconds) || float.IsInfinity(action.DurationSeconds))
                throw new ArgumentOutOfRangeException(nameof(baseDurationSeconds), "Evaluated duration must be finite.");
            if (float.IsNaN(action.Noise) || float.IsInfinity(action.Noise))
                throw new ArgumentOutOfRangeException(nameof(baseNoise), "Evaluated noise must be finite.");

            // Keep float multiplication before ceiling to match SmallGapTraversal and SnoutLatchInteraction.
            int ticks = Math.Max(1, checked((int)Math.Ceiling(action.DurationSeconds * SimTick.Hz)));
            decimal noise = (decimal)action.Noise;
            if (ticks > int.MaxValue - tick) throw new ArgumentOutOfRangeException(nameof(tick));

            _lastTick = tick;
            _remainingTicks = ticks;
            _noise = noise;
            return true;
        }

        public bool Tick(int tick)
        {
            if (_remainingTicks == 0 || tick <= _lastTick) return false;
            _lastTick = tick;
            _remainingTicks--;
            if (_remainingTicks > 0) return false;

            PositionMm = _exitMm;
            IsComplete = true;
            _receipt.Confirm(_eventId, _source, tick, _noise);
            return true;
        }

        private static bool IsHighThreshold(PassageEdgeSpec edge)
        {
            for (int i = 0; i < edge.Requirements.Count; i++)
            {
                if (string.Equals(edge.Requirements[i].TagId, PassageTags.HighThreshold, StringComparison.Ordinal))
                    return true;
            }
            return false;
        }

        private static ResolvedLoadout LoadoutForHighThreshold(
            ResolvedLoadout loadout,
            float lowProfileHighThresholdTimeMult)
        {
            if (loadout.Mode == MetaProgressionMode.Off || loadout.Generation == 1)
            {
                return new ResolvedLoadout(
                    loadout.BreedId,
                    loadout.Generation,
                    loadout.Mode,
                    new[] { TraitDefinition.Neutral() },
                    activeAbility: null,
                    inheritedAncestorTrait: null);
            }

            var traits = new TraitDefinition[loadout.ActiveTraits.Count];
            for (int i = 0; i < traits.Length; i++)
            {
                TraitDefinition trait = loadout.ActiveTraits[i];
                if (!trait.IsNeutral && IsLowProfile(trait.Id))
                {
                    traits[i] = new TraitDefinition(
                        trait.Id,
                        trait.ExclusiveGroup,
                        isNeutral: false,
                        durationMultiplier: lowProfileHighThresholdTimeMult,
                        noiseMultiplier: 1.0f,
                        staminaCostMultiplier: trait.StaminaCostMultiplier,
                        cooldownMultiplier: trait.CooldownMultiplier,
                        bonusCenti: trait.BonusCenti);
                }
                else if (!trait.IsNeutral && IsBroadSnout(trait.Id))
                {
                    traits[i] = TraitDefinition.Neutral(trait.Id);
                }
                else
                {
                    traits[i] = trait;
                }
            }

            return new ResolvedLoadout(
                loadout.BreedId,
                loadout.Generation,
                loadout.Mode,
                Array.AsReadOnly(traits),
                activeAbility: null,
                inheritedAncestorTrait: loadout.InheritedAncestorTrait);
        }

        private static bool IsLowProfile(string traitId) =>
            string.Equals(traitId, "low_profile", StringComparison.Ordinal) ||
            string.Equals(traitId, "trait.low_profile", StringComparison.Ordinal);

        private static bool IsBroadSnout(string traitId) =>
            string.Equals(traitId, "broad_snout", StringComparison.Ordinal) ||
            string.Equals(traitId, "trait.broad_snout", StringComparison.Ordinal);
    }
}
