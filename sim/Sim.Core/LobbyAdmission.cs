#nullable enable
using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Host-local capacity verdict. The wire reasons and NPC slot count stay unchanged.</summary>
    public readonly struct LobbyAdmissionResult
    {
        public SafeJoinDecision Decision { get; }
        public bool SessionFull { get; }

        internal LobbyAdmissionResult(SafeJoinDecision decision, bool sessionFull = false)
        {
            Decision = decision;
            SessionFull = sessionFull;
        }
    }

    /// <summary>
    /// One queue per committed litter, driven serially on the host simulation thread.
    /// Route requests through this queue. Admission claims a seat in the shared relay
    /// before the guest can select a sibling. Leave also releases that claim.
    /// </summary>
    public sealed class LobbyAdmission
    {
        private readonly LitterStartCommit _litter;
        private readonly LitterRelayState _relay;
        private readonly ulong _hostPeerId;
        private readonly SafeJoinGate _gate;

        // The host remains in the session even if eliminated from the litter.
        public int ConnectedCount => _litter.OccupiedSeats + (IsSeated(_hostPeerId) ? 0 : 1);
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
        }

        public LobbyAdmissionResult Request(ulong peerId, long requestTick, bool returningToLiveNpc = false)
        {
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            int free = _litter.LobbyFreeSlots;
            // A retry keeps the original queue position and deadline. An admitted peer
            // awaiting choice already occupies a seat in the relay.
            if (!IsSeated(peerId) && !_gate.IsPending(peerId) &&
                ConnectedCount + PendingCount >= LitterSpawn.MaxPlayers)
            {
                // Refuse with zero admission capacity through the same monotonic gate clock.
                _gate.Request(peerId, requestTick, 0);
                return new LobbyAdmissionResult(new SafeJoinDecision(
                    SafeJoinStatus.Rejected, SafeJoinReason.None, free, 0, false), sessionFull: true);
            }

            var decision = _litter.RequestLobbyJoin(_gate, peerId, requestTick, returningToLiveNpc);
            return new LobbyAdmissionResult(WithFreeSlots(decision, free));
        }

        public IReadOnlyList<SafeJoinResolution> Tick(long currentTick, JoinUnsafeFlags unsafeFlags)
        {
            // Keep the clock monotonic without scanning the litter on idle ticks.
            if (PendingCount == 0) return _gate.Tick(currentTick, unsafeFlags, 0);

            // The whole FIFO batch sees the lobby snapshot at tick start. JoinableSlots
            // already excludes pending choices. The gate spends this budget in order.
            int free = _litter.LobbyFreeSlots;
            int capacity = _litter.JoinableSlots;
            if (!IsSeated(_hostPeerId))
                capacity = Math.Min(capacity, Math.Max(0, LitterSpawn.MaxPlayers - ConnectedCount));
            var results = _gate.Tick(currentTick, unsafeFlags, capacity);
            if (results.Count == 0) return results;

            var displayed = new SafeJoinResolution[results.Count];
            for (int i = 0; i < results.Count; i++)
                displayed[i] = new SafeJoinResolution(results[i].PeerId, WithFreeSlots(results[i].Decision, free));
            return displayed;
        }

        public bool Cancel(ulong peerId) => _gate.Cancel(peerId);

        public bool Leave(ulong peerId)
        {
            if (peerId == _hostPeerId) return false;
            bool cancelled = Cancel(peerId);
            return _relay.DisconnectPlayer(peerId) || cancelled;
        }

        private bool IsSeated(ulong peerId) =>
            _relay.IsAwaitingChoice(peerId) || _relay.GetControlledPigId(peerId).HasValue;

        private static SafeJoinDecision WithFreeSlots(SafeJoinDecision decision, int free) =>
            new SafeJoinDecision(decision.Status, decision.Reason, free, decision.WaitedTicks, decision.RequiresSiblingChoice);
    }
}
