#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Connects controller changes to snout holds (killtest-spec R18–R22, snout.md rows
    /// "death of the controlled pig", "sibling choice", "guest return"). Pass this bridge to
    /// <see cref="PlayerLifecycle"/> in place of the host assignments: death, sibling choice,
    /// guest leave and guest return all schedule a controller change, and every accepted change
    /// cancels the pig's unfinished latch hold at once, the same as lost input. Until the change
    /// takes effect the old controller's hold input for that pig is ignored, so the new
    /// controller starts with no active hold and needs a fresh full hold over the same target.
    /// </summary>
    public sealed class SnoutHoldLifecycleBridge : IControllerAssignments
    {
        private readonly IControllerAssignments _inner;
        private readonly Func<int, PigResourceState?> _resourcesForPig;
        private readonly List<SnoutLatchInteraction> _latches = new List<SnoutLatchInteraction>();
        private readonly Dictionary<int, long> _holdBlockedUntilTick = new Dictionary<int, long>();

        public SnoutHoldLifecycleBridge(IControllerAssignments inner, Func<int, PigResourceState?> resourcesForPig)
        {
            _inner = inner ?? throw new ArgumentNullException(nameof(inner));
            _resourcesForPig = resourcesForPig ?? throw new ArgumentNullException(nameof(resourcesForPig));
        }

        /// <summary>Registers a latch whose holds controller changes must cancel.</summary>
        public void Track(SnoutLatchInteraction latch)
        {
            if (latch == null) throw new ArgumentNullException(nameof(latch));
            if (!_latches.Contains(latch)) _latches.Add(latch);
        }

        public bool Untrack(SnoutLatchInteraction latch) => _latches.Remove(latch);

        public IController GetController(int pigId) => _inner.GetController(pigId);

        /// <summary>
        /// Forwards the change unchanged. When the host accepts it, cancels the pig's holds on every
        /// tracked latch and blocks its hold input until the change's tick. A rejected change cancels
        /// nothing, because the lifecycle then leaves the player where they were.
        /// </summary>
        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (!_inner.TryScheduleControllerChange(tick, pigId, controllerPeerId, controller)) return false;

            if (!_holdBlockedUntilTick.TryGetValue(pigId, out long until) || until < tick)
                _holdBlockedUntilTick[pigId] = tick;

            PigResourceState? resources = _resourcesForPig(pigId);
            if (resources != null)
            {
                foreach (SnoutLatchInteraction latch in _latches)
                    latch.CancelHold(resources);
            }
            return true;
        }

        /// <summary>
        /// Hold input that the host may pass to snout actions (latch, nudge, root) for this pig on
        /// this tick. False while a controller change of the pig is pending: the old controller
        /// enters its death clip or leaves and no longer acts.
        /// </summary>
        public bool FilterHeld(int pigId, long tick, bool held) => held && !IsHoldBlocked(pigId, tick);

        public bool IsHoldBlocked(int pigId, long tick) =>
            _holdBlockedUntilTick.TryGetValue(pigId, out long until) && tick < until;
    }
}
