using System;

namespace Sim.Core
{
    public sealed class SmallGapTraversal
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

        public SmallGapTraversal(IntVector3Mm entryMm, IntVector3Mm exitMm,
            StageNoiseReceipt receipt, string eventId, NoiseSourceCell source)
        {
            if (string.IsNullOrWhiteSpace(eventId)) throw new ArgumentException("Event ID is required.", nameof(eventId));
            _receipt = receipt ?? throw new ArgumentNullException(nameof(receipt));
            _eventId = eventId;
            _source = source;
            _exitMm = exitMm;
            PositionMm = entryMm;
        }

        public bool TryStart(int tick, PassageEdgeSpec edge, PigPassageProfile profile,
            PassageWorldContext world, ResolvedLoadout loadout, PigResourceState resources,
            bool useSqueeze, float baseDurationSeconds, float baseNoise)
        {
            if (IsComplete || _remainingTicks > 0) return false;
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
            if (loadout == null) throw new ArgumentNullException(nameof(loadout));
            if (resources == null) throw new ArgumentNullException(nameof(resources));
            if (!PassageCompatibility.CheckPassage(edge, profile, world).IsPassable || !IsSmallGap(edge))
                return false;
            if (useSqueeze && loadout.ActiveAbility?.Id != "squeeze") return false;

            var action = BreedLoadoutEvaluator.EvaluateAction(loadout, baseDurationSeconds, baseNoise, useSqueeze);
            int ticks = Math.Max(1, checked((int)Math.Ceiling(action.DurationSeconds * SimTick.Hz)));
            decimal noise = (decimal)action.Noise;
            if (ticks > int.MaxValue - tick) throw new ArgumentOutOfRangeException(nameof(tick));
            if (useSqueeze && !BreedLoadoutEvaluator.TryActivateAbility(loadout, resources).Succeeded)
                return false;

            _lastTick = tick;
            _remainingTicks = ticks;
            _noise = noise;
            return true;
        }

        private static bool IsSmallGap(PassageEdgeSpec edge)
        {
            foreach (var requirement in edge.Requirements)
                if (requirement.TagId == PassageTags.NarrowGap) return true;
            return false;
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
    }
}
