#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Gates scheduled controller changes (guest join, guest return, sibling choice, leave, death)
    /// while a pig has an active snout hold/grab or while <see cref="SnoutHoldLifecycleBridge"/>
    /// reports a hold block (R10, R20). Rejected attempts leave ownership unchanged and create no
    /// deferred transitions; once the hold is released, interrupted, or cleared by death, a
    /// subsequent schedule proceeds as a single <see cref="IController"/> transition.
    /// </summary>
    public sealed class SnoutHoldControllerGate : IControllerAssignments
    {
        private readonly SnoutHoldLifecycleBridge _bridge;
        private readonly Func<int, bool>? _isHoldActive;
        private readonly HashSet<int> _activeHoldPigs = new HashSet<int>();
        private readonly HashSet<int> _clearedExternalHolds = new HashSet<int>();

        public SnoutHoldControllerGate(
            SnoutHoldLifecycleBridge bridge,
            Func<int, bool>? isHoldActive = null)
        {
            _bridge = bridge ?? throw new ArgumentNullException(nameof(bridge));
            _isHoldActive = isHoldActive;
        }

        public IController GetController(int pigId) => _bridge.GetController(pigId);

        /// <summary>Marks an active snout hold/grab for <paramref name="pigId"/>.</summary>
        public bool BeginHold(int pigId)
        {
            _clearedExternalHolds.Remove(pigId);
            return _activeHoldPigs.Add(pigId);
        }

        /// <summary>Lifts the hold block after normal release.</summary>
        public bool ReleaseHold(int pigId) => ClearHold(pigId);

        /// <summary>Lifts the hold block after hold interruption.</summary>
        public bool InterruptHold(int pigId) => ClearHold(pigId);

        /// <summary>Lifts the hold block on pig death so ownership can transition once to AI.</summary>
        public bool NotifyDeath(int pigId) => ClearHold(pigId);

        /// <summary>Whether <paramref name="pigId"/> currently has an active, un-cleared hold/grab.</summary>
        public bool IsHoldActive(int pigId)
        {
            if (_activeHoldPigs.Contains(pigId))
                return true;

            if (_isHoldActive == null)
                return false;

            if (!_isHoldActive(pigId))
            {
                _clearedExternalHolds.Remove(pigId);
                return false;
            }

            return !_clearedExternalHolds.Contains(pigId);
        }

        /// <summary>
        /// True while a hold/grab is active or <see cref="SnoutHoldLifecycleBridge.IsHoldBlocked"/>
        /// reports a hold block for <paramref name="pigId"/> at <paramref name="tick"/>.
        /// </summary>
        public bool IsBlocked(int pigId, long tick) =>
            IsHoldActive(pigId) || _bridge.IsHoldBlocked(pigId, tick);

        /// <summary>
        /// Passes the held input through the bridge. Called every tick before the latch advances, so
        /// an external hold that already ended (predicate false) drops its "cleared" mark here and a
        /// new hold that starts without an intermediate poll is not treated as the released one.
        /// </summary>
        public bool FilterHeld(int pigId, long tick, bool held)
        {
            if (_isHoldActive != null && !_isHoldActive(pigId))
                _clearedExternalHolds.Remove(pigId);

            return _bridge.FilterHeld(pigId, tick, held);
        }

        /// <summary>
        /// Rejects controller changes without queuing duplicates while blocked; otherwise forwards
        /// once to the underlying <see cref="IControllerAssignments"/>.
        /// </summary>
        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            if (IsBlocked(pigId, tick)) return false;

            if (!_bridge.TryScheduleControllerChange(tick, pigId, controllerPeerId, controller))
                return false;

            if (_isHoldActive == null || !_isHoldActive(pigId))
                _clearedExternalHolds.Remove(pigId);

            return true;
        }

        private bool ClearHold(int pigId)
        {
            bool wasExplicit = _activeHoldPigs.Remove(pigId);
            bool wasExternal = _isHoldActive != null && _isHoldActive(pigId) && _clearedExternalHolds.Add(pigId);
            return wasExplicit || wasExternal;
        }
    }
}
