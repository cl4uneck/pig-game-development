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

    /// <summary>Host-side pry state for a single latch (ZR-12).</summary>
    public sealed class SnoutLatchInteraction
    {
        private const float BaseDurationSeconds = 12f;
        private const float BaseNoise = 20f;
        private const int PreparationTicks = 12 * SimTick.Hz;
        private const float PreparationNoise = 20f;
        private const string LeverAbilityId = "lever";

        private bool _pinNeedsPreparation;
        private PigResourceState? _holder;
        private bool _usingLever;
        private int _requiredTicks;
        private float _openingNoise;

        public bool IsOpen { get; private set; }
        public int HeldTicks { get; private set; }
        public event Action<float>? PinPrepared;

        public SnoutLatchInteraction(bool hasInstalledPin = false)
        {
            _pinNeedsPreparation = hasInstalledPin;
        }

        public static SnoutLatchInteraction FromEdge(EdgeDef edge)
        {
            if (edge == null) throw new ArgumentNullException(nameof(edge));
            var latch = edge.Requirements.Single(requirement => requirement.TagId == RequirementDef.LatchTag);
            return new SnoutLatchInteraction(latch.LatchSplint);
        }

        /// <summary>
        /// Advances one tick with the host's selected holder. Valid contact includes the
        /// underside angle and eligibility for this target. Return the opening once, on
        /// the completing tick. The host suppresses stamina regeneration on ticks that
        /// advance the hold (including the opening tick).
        /// </summary>
        public SnoutLatchOpening? Tick(
            bool held,
            bool hasValidContact,
            bool hasFreeTravel,
            ResolvedLoadout loadout,
            PigResourceState resources,
            bool useLever = false)
        {
            if (IsOpen || !held || !hasValidContact || !hasFreeTravel)
            {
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
                    _requiredTicks = PreparationTicks;
                else if (!TryStartOpening(loadout, resources, useLever))
                    return null;

                _holder = resources;
                _usingLever = useLever;
            }

            HeldTicks++;
            if (HeldTicks < _requiredTicks)
                return null;

            ResetHold();
            if (_pinNeedsPreparation)
            {
                _pinNeedsPreparation = false;
                PinPrepared?.Invoke(PreparationNoise);
                return null;
            }

            IsOpen = true;
            return new SnoutLatchOpening(_openingNoise);
        }

        private bool TryStartOpening(ResolvedLoadout loadout, PigResourceState resources, bool useLever)
        {
            var profile = BreedLoadoutEvaluator.EvaluateAction(loadout, BaseDurationSeconds, BaseNoise, useLever);
            // Keep the multiplication at the evaluator's float precision before rounding to whole ticks.
            int requiredTicks = Math.Max(1, checked((int)Math.Ceiling(profile.DurationSeconds * SimTick.Hz)));
            if (float.IsNaN(profile.Noise) || float.IsInfinity(profile.Noise))
                throw new ArgumentOutOfRangeException(nameof(loadout), "Evaluated noise must be finite.");

            // Activating lever spends resources at the start; dropping contact cancels the hold.
            if (useLever && !BreedLoadoutEvaluator.TryActivateAbility(loadout, resources).Succeeded)
                return false;

            _requiredTicks = requiredTicks;
            _openingNoise = profile.Noise;
            return true;
        }

        /// <summary>
        /// Cancels an unfinished hold of this pig exactly as lost input does: the latch stays in
        /// its last confirmed state and the next hold starts from zero. Returns false when the
        /// pig is not holding this latch.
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
        }
    }
}
