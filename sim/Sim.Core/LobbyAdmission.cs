#nullable enable
using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Host-local capacity verdict. The wire reasons and NPC slot count stay unchanged.</summary>
    public readonly struct LobbyAdmissionResult
    {
        public ulong PeerId { get; }
        public SafeJoinDecision Decision { get; }
        public bool SessionFull { get; }

        internal LobbyAdmissionResult(ulong peerId, SafeJoinDecision decision, int free, bool sessionFull = false)
        {
            PeerId = peerId;
            Decision = new SafeJoinDecision(decision.Status, sessionFull ? SafeJoinReason.None : decision.Reason,
                free, decision.WaitedTicks, decision.RequiresSiblingChoice);
            SessionFull = sessionFull;
        }
    }

    /// <summary>
    /// One queue per committed litter, driven serially on the host simulation thread.
    /// Route all joins through this queue and call Leave on actual disconnect, even
    /// when PlayerLifecycle has already released the guest's relay controller.
    /// </summary>
    public sealed class LobbyAdmission
    {
        private readonly LitterStartCommit _litter;
        private readonly LitterRelayState _relay;
        private readonly ulong _hostPeerId;
        private readonly SafeJoinGate _gate;
        private readonly HashSet<ulong> _connected = new HashSet<ulong>();

        public int ConnectedCount
        {
            get
            {
                // Include seats claimed directly in the shared litter. A connected peer
                // without a relay seat (DeathClip or elimination) still counts exactly once.
                int count = _litter.OccupiedSeats;
                foreach (ulong peer in _connected)
                    if (!IsSeated(peer)) count++;
                return count;
            }
        }
        public int PendingCount => _gate.PendingCount;

        public LobbyAdmission(LitterStartCommit litter, ulong hostPeerId,
            long maxWaitTicks = SafeJoinGate.DefaultMaxWaitTicks,
            SafeJoinTimeoutPolicy timeoutPolicy = SafeJoinTimeoutPolicy.Admit)
        {
            _litter = litter ?? throw new ArgumentNullException(nameof(litter));
            _relay = litter.Relay ?? throw new ArgumentException("Expected a committed litter.", nameof(litter));
            if (!litter.TryGetAssignedPigId(hostPeerId, out _))
                throw new ArgumentException("Host must be a starting player.", nameof(hostPeerId));

            _hostPeerId = hostPeerId;
            _gate = new SafeJoinGate(maxWaitTicks, timeoutPolicy);
            foreach (var assignment in litter.ActiveAssignments)
                _connected.Add(assignment.PeerId);
        }

        public LobbyAdmissionResult Request(ulong peerId, long requestTick, bool returningToLiveNpc = false)
        {
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            int free = _litter.LobbyFreeSlots;
            bool seated = IsSeated(peerId);
            if (!seated && _connected.Contains(peerId))
            {
                // The lifecycle owns the transition after death. A retry must not
                // open a second choice, enqueue the victim or bypass elimination.
                var rejected = _gate.Request(peerId, requestTick, 0);
                if (free > 0)
                    rejected = new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.None, free, 0, false);
                return new LobbyAdmissionResult(peerId, rejected, free);
            }

            // A retry keeps the original queue position and deadline. An admitted peer
            // awaiting choice already occupies a seat in the relay.
            if (!seated && !_gate.IsPending(peerId) &&
                ConnectedCount + PendingCount >= LitterSpawn.MaxPlayers)
            {
                // Refuse with zero admission capacity through the same monotonic gate clock.
                var rejected = _gate.Request(peerId, requestTick, 0);
                return new LobbyAdmissionResult(peerId, rejected, free, sessionFull: true);
            }

            var decision = _litter.RequestLobbyJoin(_gate, peerId, requestTick, returningToLiveNpc);
            if (decision.Status == SafeJoinStatus.Admitted) _connected.Add(peerId);
            return new LobbyAdmissionResult(peerId, decision, free);
        }

        public IReadOnlyList<LobbyAdmissionResult> Tick(long currentTick, JoinUnsafeFlags unsafeFlags)
        {
            // Keep the clock monotonic without scanning the litter on idle ticks.
            if (PendingCount == 0)
            {
                _gate.Tick(currentTick, unsafeFlags, 0);
                return Array.Empty<LobbyAdmissionResult>();
            }

            // The whole FIFO batch sees the lobby snapshot at tick start. JoinableSlots
            // already excludes pending choices. The gate spends this budget in order.
            int free = _litter.LobbyFreeSlots;
            int capacity = Math.Min(_litter.JoinableSlots, Math.Max(0, LitterSpawn.MaxPlayers - ConnectedCount));
            var results = _gate.Tick(currentTick, unsafeFlags, capacity);
            if (results.Count == 0) return Array.Empty<LobbyAdmissionResult>();

            // The gate reports both capacity limits as NoFreeSiblings. Earlier FIFO
            // admissions may have claimed the last seat during this very tick.
            bool full = ConnectedCount >= LitterSpawn.MaxPlayers;
            var displayed = new LobbyAdmissionResult[results.Count];
            for (int i = 0; i < results.Count; i++)
            {
                var result = results[i];
                if (result.Decision.Status == SafeJoinStatus.Admitted) _connected.Add(result.PeerId);
                displayed[i] = new LobbyAdmissionResult(result.PeerId, result.Decision, free,
                    sessionFull: full && result.Decision.Reason == SafeJoinReason.NoFreeSiblings);
            }
            return displayed;
        }

        public bool Cancel(ulong peerId) => _gate.Cancel(peerId);

        public bool Leave(ulong peerId)
        {
            if (peerId == _hostPeerId) return false;
            bool cancelled = Cancel(peerId);
            bool connected = _connected.Remove(peerId);
            return _relay.DisconnectPlayer(peerId) || connected || cancelled;
        }

        private bool IsSeated(ulong peerId) =>
            _relay.IsAwaitingChoice(peerId) || _relay.GetControlledPigId(peerId).HasValue;
    }
}
