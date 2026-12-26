#nullable enable
using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Moments when a guest must not enter the run (killtest-spec R20, ADR-002 "Подключение").
    /// The host sim raises the flags; any non-zero value means "unsafe now".
    /// </summary>
    [Flags]
    public enum JoinUnsafeFlags
    {
        None = 0,
        Chase = 1 << 0,
        DeathClip = 1 << 1,
        Vote = 1 << 2,
        NightSave = 1 << 3,
        StageTransition = 1 << 4,
    }

    /// <summary>What happens to a guest whose wait reached <see cref="SafeJoinGate.MaxWaitTicks"/>.</summary>
    public enum SafeJoinTimeoutPolicy
    {
        /// <summary>Force the entry even though the moment is still unsafe (default).</summary>
        Admit = 0,
        /// <summary>Refuse the entry with reason <see cref="SafeJoinReason.Timeout"/>.</summary>
        Reject = 1,
    }

    public enum SafeJoinStatus
    {
        Waiting = 0,
        Admitted = 1,
        Rejected = 2,
    }

    public enum SafeJoinReason
    {
        None = 0,
        SafeMoment = 1,
        Timeout = 2,
        NoFreeSiblings = 3,
        ReturningToOwnPig = 4,
    }

    public readonly struct SafeJoinDecision
    {
        public SafeJoinStatus Status { get; }
        public SafeJoinReason Reason { get; }

        /// <summary>Free seats shown in the lobby at the moment of the decision (= free siblings, R21).</summary>
        public int FreeSlots { get; }

        /// <summary>Ticks between the first request and the decision (or the current tick while waiting).</summary>
        public long WaitedTicks { get; }

        /// <summary>True when the admitted guest still has to pick a sibling (R19/R20).</summary>
        public bool RequiresSiblingChoice { get; }

        public SafeJoinDecision(
            SafeJoinStatus status,
            SafeJoinReason reason,
            int freeSlots,
            long waitedTicks,
            bool requiresSiblingChoice)
        {
            Status = status;
            Reason = reason;
            FreeSlots = freeSlots;
            WaitedTicks = waitedTicks;
            RequiresSiblingChoice = requiresSiblingChoice;
        }
    }

    public readonly struct SafeJoinResolution
    {
        public ulong PeerId { get; }
        public SafeJoinDecision Decision { get; }

        public SafeJoinResolution(ulong peerId, SafeJoinDecision decision)
        {
            PeerId = peerId;
            Decision = decision;
        }
    }

    /// <summary>
    /// Pure, tick-based gate for a guest joining mid-run (killtest-spec R20, R21; ADR-002).
    /// <list type="bullet">
    /// <item>A new guest waits for a safe moment (no flags in <see cref="JoinUnsafeFlags"/>)
    /// no longer than <see cref="MaxWaitTicks"/>; at exactly that wait the <see cref="TimeoutPolicy"/> applies.</item>
    /// <item>An empty sibling pool rejects at once with <see cref="SafeJoinReason.NoFreeSiblings"/>.</item>
    /// <item>A returning guest whose own pig is alive as an NPC passes at once, without a choice.</item>
    /// <item>Waiting guests are served in request order; a repeated request is idempotent.</item>
    /// </list>
    /// Standalone requests only decide admission. Lobby requests can bind a seat claim
    /// to their queue entry so Tick commits it before publishing an admission.
    /// All times are in <see cref="SimTick.Hz"/> ticks.
    /// </summary>
    public sealed class SafeJoinGate
    {
        /// <summary>killtest-spec section 6 <c>coop.safe_join_wait_max_s</c>; contract <c>connection.safeJoinWaitMaxSeconds</c>.</summary>
        public const int DefaultSafeJoinWaitMaxSeconds = 10;

        public const long DefaultMaxWaitTicks = DefaultSafeJoinWaitMaxSeconds * SimTick.Hz; // 300 ticks

        private static readonly IReadOnlyList<SafeJoinResolution> NoResolutions = Array.Empty<SafeJoinResolution>();

        // FIFO in request order; a list keeps iteration order deterministic.
        private readonly List<PendingJoin> _queue = new List<PendingJoin>();
        private long _lastTick = long.MinValue;

        public long MaxWaitTicks { get; }
        public SafeJoinTimeoutPolicy TimeoutPolicy { get; }
        public int PendingCount => _queue.Count;

        public SafeJoinGate(
            long maxWaitTicks = DefaultMaxWaitTicks,
            SafeJoinTimeoutPolicy timeoutPolicy = SafeJoinTimeoutPolicy.Admit)
        {
            if (maxWaitTicks <= 0) throw new ArgumentOutOfRangeException(nameof(maxWaitTicks));
            if (timeoutPolicy != SafeJoinTimeoutPolicy.Admit && timeoutPolicy != SafeJoinTimeoutPolicy.Reject)
                throw new ArgumentOutOfRangeException(nameof(timeoutPolicy));

            MaxWaitTicks = maxWaitTicks;
            TimeoutPolicy = timeoutPolicy;
        }

        /// <summary>Lobby seat count: one seat per free sibling in the shared litter pool (R21).</summary>
        public static int FreeSlots(int freeSiblingCount)
        {
            if (freeSiblingCount < 0) throw new ArgumentOutOfRangeException(nameof(freeSiblingCount));
            return freeSiblingCount;
        }

        public bool IsPending(ulong peerId) => IndexOf(peerId) >= 0;

        /// <summary>Drops a waiting guest (for example, the guest disconnected while waiting).</summary>
        public bool Cancel(ulong peerId)
        {
            int index = IndexOf(peerId);
            if (index < 0) return false;
            _queue.RemoveAt(index);
            return true;
        }

        /// <summary>
        /// Registers a join request. Returns an immediate decision for an empty pool or a returning guest,
        /// otherwise <see cref="SafeJoinStatus.Waiting"/>; the guest is then resolved by <see cref="Tick"/>.
        /// A repeated request from a waiting guest keeps its original place and start tick.
        /// </summary>
        public SafeJoinDecision Request(ulong peerId, long requestTick, int freeSiblingCount, bool returningToLiveNpc = false) =>
            Request(peerId, requestTick, freeSiblingCount, returningToLiveNpc, null);

        internal SafeJoinDecision Request(ulong peerId, long requestTick, int freeSiblingCount,
            bool returningToLiveNpc, Func<ulong, long, JoinResult>? claimOnAdmission)
        {
            int freeSlots = FreeSlots(freeSiblingCount);
            AdvanceClock(requestTick, nameof(requestTick));

            int index = IndexOf(peerId);
            if (index >= 0)
            {
                PendingJoin pending = _queue[index];
                if (pending.ClaimOnAdmission == null && claimOnAdmission != null)
                    _queue[index] = new PendingJoin(peerId, pending.RequestTick, claimOnAdmission);
                long waited = requestTick - pending.RequestTick;
                return new SafeJoinDecision(SafeJoinStatus.Waiting, SafeJoinReason.None, freeSlots, waited, false);
            }

            if (returningToLiveNpc)
                return new SafeJoinDecision(SafeJoinStatus.Admitted, SafeJoinReason.ReturningToOwnPig, freeSlots, 0, false);

            if (freeSlots == 0)
                return new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.NoFreeSiblings, 0, 0, false);

            _queue.Add(new PendingJoin(peerId, requestTick, claimOnAdmission));
            return new SafeJoinDecision(SafeJoinStatus.Waiting, SafeJoinReason.None, freeSlots, 0, false);
        }

        /// <summary>
        /// Resolves waiting guests on <paramref name="currentTick"/> in request order.
        /// A safe tick admits everyone; guests whose wait reached <see cref="MaxWaitTicks"/> are resolved
        /// by <see cref="TimeoutPolicy"/> first, even if the tick is safe. An empty pool rejects immediately.
        /// Each admitted guest takes one free seat, so later guests may get <see cref="SafeJoinReason.NoFreeSiblings"/>.
        /// </summary>
        public IReadOnlyList<SafeJoinResolution> Tick(long currentTick, JoinUnsafeFlags unsafeFlags, int freeSiblingCount)
        {
            int freeSlots = FreeSlots(freeSiblingCount);
            AdvanceClock(currentTick, nameof(currentTick));
            if (_queue.Count == 0) return NoResolutions;

            bool safe = unsafeFlags == JoinUnsafeFlags.None;
            List<SafeJoinResolution>? resolved = null;

            int i = 0;
            while (i < _queue.Count)
            {
                PendingJoin pending = _queue[i];
                long waited = currentTick - pending.RequestTick;
                bool timedOut = waited >= MaxWaitTicks;

                // Empty pool wins over waiting and timeout (R21): reject at once.
                // Otherwise a reached MaxWaitTicks is handled before the safe moment.
                if (freeSlots > 0 && safe == false && !timedOut)
                {
                    i++;
                    continue;
                }

                SafeJoinDecision decision;
                if (freeSlots == 0)
                {
                    decision = new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.NoFreeSiblings, 0, waited, false);
                }
                else if (timedOut && TimeoutPolicy == SafeJoinTimeoutPolicy.Reject)
                {
                    decision = new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.Timeout, freeSlots, waited, false);
                }
                else
                {
                    SafeJoinReason reason = timedOut ? SafeJoinReason.Timeout : SafeJoinReason.SafeMoment;
                    // Recheck the live pool at resolution. A previous pig may be free again,
                    // or the last seat may have gone to a return since the caller counted it.
                    JoinResult? claim = pending.ClaimOnAdmission?.Invoke(pending.PeerId, currentTick);
                    if (claim?.Outcome == JoinOutcome.RejectedPoolEmpty)
                    {
                        decision = new SafeJoinDecision(SafeJoinStatus.Rejected, SafeJoinReason.NoFreeSiblings, 0, waited, false);
                    }
                    else
                    {
                        bool needsChoice = claim?.AssignedPigId == null;
                        if (!needsChoice) reason = SafeJoinReason.ReturningToOwnPig;
                        decision = new SafeJoinDecision(SafeJoinStatus.Admitted, reason, freeSlots, waited, needsChoice);
                        if (claim?.Outcome != JoinOutcome.AlreadyActive) freeSlots--;
                    }
                }

                resolved ??= new List<SafeJoinResolution>();
                resolved.Add(new SafeJoinResolution(pending.PeerId, decision));
                _queue.RemoveAt(i);
            }

            return resolved ?? NoResolutions;
        }

        private void AdvanceClock(long tick, string paramName)
        {
            if (tick < 0 || tick < _lastTick) throw new ArgumentOutOfRangeException(paramName);
            _lastTick = tick;
        }

        private int IndexOf(ulong peerId)
        {
            for (int i = 0; i < _queue.Count; i++)
            {
                if (_queue[i].PeerId == peerId) return i;
            }

            return -1;
        }

        private readonly struct PendingJoin
        {
            public readonly ulong PeerId;
            public readonly long RequestTick;
            public readonly Func<ulong, long, JoinResult>? ClaimOnAdmission;

            public PendingJoin(ulong peerId, long requestTick, Func<ulong, long, JoinResult>? claimOnAdmission)
            {
                PeerId = peerId;
                RequestTick = requestTick;
                ClaimOnAdmission = claimOnAdmission;
            }
        }
    }
}
