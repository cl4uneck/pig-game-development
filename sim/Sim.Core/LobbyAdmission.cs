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
    /// Create once at spawn and serialize requests on the host simulation thread.
    /// Each peer holds one seat from enqueue through admission, even before choosing a pig.
    /// Pig assignment and disconnection in the relay remain the caller's responsibility.
    /// </summary>
    public sealed class LobbyAdmission
    {
        private readonly LitterSpawnResult _litter;
        private readonly ulong _hostPeerId;
        private readonly SafeJoinGate _gate;
        private readonly HashSet<ulong> _connected = new HashSet<ulong>();

        public int ConnectedCount => _connected.Count;
        public int PendingCount => _gate.PendingCount;

        public LobbyAdmission(LitterSpawnResult litter, ulong hostPeerId,
            long maxWaitTicks = SafeJoinGate.DefaultMaxWaitTicks,
            SafeJoinTimeoutPolicy timeoutPolicy = SafeJoinTimeoutPolicy.Admit)
        {
            _litter = litter ?? throw new ArgumentNullException(nameof(litter));
            if (!litter.IsSpawned || litter.Relay == null)
                throw new ArgumentException("Expected a spawned litter.", nameof(litter));

            foreach (int id in litter.ActivePigIds)
            {
                ulong peer = litter.Relay.GetSibling(id)?.ControllerPeerId ?? 0;
                if (peer == 0 || !_connected.Add(peer))
                    throw new ArgumentException("Expected the initial litter controllers.", nameof(litter));
            }
            if (!_connected.Contains(hostPeerId))
                throw new ArgumentException("Host must be a starting player.", nameof(hostPeerId));

            _hostPeerId = hostPeerId;
            _gate = new SafeJoinGate(maxWaitTicks, timeoutPolicy);
        }

        public LobbyAdmissionResult Request(ulong peerId, long requestTick, bool returningToLiveNpc = false)
        {
            if (peerId == 0) throw new ArgumentOutOfRangeException(nameof(peerId));
            _gate.AdvanceClock(requestTick, nameof(requestTick));
            int free = _litter.LobbyFreeSlots;
            if (_connected.Contains(peerId))
                return new LobbyAdmissionResult(new SafeJoinDecision(
                    SafeJoinStatus.Admitted, SafeJoinReason.None, free, 0, false));

            // LitterSpawn.MaxPlayers is simulation.sessionPlayersMax, including the host.
            // A retry must reach the gate to preserve the original deadline.
            if (!_gate.IsPending(peerId) && ConnectedCount + PendingCount >= LitterSpawn.MaxPlayers)
                return new LobbyAdmissionResult(new SafeJoinDecision(
                    SafeJoinStatus.Rejected, SafeJoinReason.None, free, 0, false), sessionFull: true);

            var decision = _gate.Request(peerId, requestTick, free, returningToLiveNpc);
            if (decision.Status == SafeJoinStatus.Admitted)
                _connected.Add(peerId);
            return new LobbyAdmissionResult(decision);
        }

        public IReadOnlyList<SafeJoinResolution> Tick(long currentTick, JoinUnsafeFlags unsafeFlags)
        {
            var results = _gate.Tick(currentTick, unsafeFlags, _litter.LobbyFreeSlots);
            foreach (var result in results)
            {
                if (result.Decision.Status == SafeJoinStatus.Admitted)
                    _connected.Add(result.PeerId);
            }
            return results;
        }

        public bool Cancel(ulong peerId) => _gate.Cancel(peerId);

        public bool Leave(ulong peerId) =>
            peerId != _hostPeerId && (Cancel(peerId) || _connected.Remove(peerId));
    }
}
