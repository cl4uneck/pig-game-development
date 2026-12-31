using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of one gather or tick step of <see cref="ForkZoneFlowCommit"/>.</summary>
    public readonly struct ForkZoneFlowCommitResult
    {
        public RunFlowSnapshot Flow { get; }
        public VoteSnapshot Vote { get; }

        /// <summary>Accepted ForkZoneGathered step when the safe zone completed on this call, otherwise null.</summary>
        public RunFlowStep? ZoneStep { get; }

        /// <summary>Accepted VoteResolved step when the fork vote ended on this call, otherwise null.</summary>
        public RunFlowStep? ResolveStep { get; }

        public bool Opened { get; }
        public bool Committed { get; }
        public bool IsNoOp => !ZoneStep.HasValue && !ResolveStep.HasValue;

        internal ForkZoneFlowCommitResult(RunFlowSnapshot flow, VoteSnapshot vote,
            RunFlowStep? zoneStep = null, RunFlowStep? resolveStep = null, bool opened = false,
            bool committed = false)
        {
            Flow = flow;
            Vote = vote;
            ZoneStep = zoneStep;
            ResolveStep = resolveStep;
            Opened = opened;
            Committed = committed;
        }
    }

    /// <summary>
    /// Host-side coordinator of the single M3 irreversible fork fork.m3.feed_yard (R25-R28):
    /// opens the fork only when every active human player stands in the safe zone of node feed_yard.choice,
    /// votes irreversible_fork for one of the two branches, commits the passed vote through
    /// <see cref="FeedYardVoteCommit"/> and reports VoteResolved to <see cref="RunFlow"/>.
    /// Once a branch is locked the other entrance stays closed and repeated zone gathering or re-voting
    /// never reopens the fork.
    /// </summary>
    public sealed class ForkZoneFlowCommit
    {
        public const string ForkId = "fork.m3.feed_yard";
        public const string SafeZoneNodeId = "feed_yard.choice";
        public const string ServiceBranchId = "service";
        public const string YardBranchId = "yard";
        public const string ServiceTargetId = ForkId + ":" + ServiceBranchId;
        public const string YardTargetId = ForkId + ":" + YardBranchId;

        private readonly IrreversibleForkState _fork;
        private readonly CoopVoteSession _vote;
        private readonly SortedSet<int> _activePlayers = new SortedSet<int>();
        private readonly SortedSet<int> _inSafeZone = new SortedSet<int>();
        private readonly int _generation;
        private readonly int _day;
        private readonly int _stage;
        private HostDayClock? _host;
        private RunFlowSnapshot _flow;
        private long _tick;
        private bool _gathered;
        private object? _pendingVoteId;

        /// <summary>Live host flow when created with <see cref="CreateForHost"/>, otherwise the last synchronized snapshot.</summary>
        public RunFlowSnapshot Flow => _host != null ? _host.Flow : _flow;
        public VoteSnapshot Vote => _vote.GetSnapshot();
        public string LockedBranchId => _fork.LockedBranchId;

        /// <summary>True once the underlying fork has been opened; remains true after cancellation or lock.</summary>
        public bool IsOpened => _fork.IsOpened;

        /// <summary>True only while an active fork vote is open in the current run's ForkVote state and unlocked.</summary>
        public bool IsVoteOpen =>
            OwnsVote(Flow) && !IsLocked && _vote.Status == VoteStatus.Active;

        public bool IsLocked => _fork.IsLocked;

        /// <summary>True only when there is at least one active human player and all of them are in the safe zone.</summary>
        public bool AllActivePlayersInSafeZone =>
            _activePlayers.Count > 0 && _activePlayers.IsSubsetOf(_inSafeZone);

        public ForkZoneFlowCommit(RunFlowSnapshot flow, long initialTick = 0)
        {
            _flow = flow ?? throw new ArgumentNullException(nameof(flow));
            if (initialTick < 0) throw new ArgumentOutOfRangeException(nameof(initialTick));
            _generation = flow.Generation;
            _day = flow.Day;
            _stage = flow.Stage;
            _tick = initialTick;
            _vote = new CoopVoteSession(initialTick);
            _fork = new IrreversibleForkState(ForkId, ServiceBranchId, YardBranchId);
            SyncStageForkLock(flow);
        }

        /// <summary>
        /// Binds the fork coordinator to a <see cref="HostDayClock"/> for one stage and day so phase boundaries
        /// and external flow transitions remain authoritative on the host clock. Restores any branch already
        /// locked for the host's current generation and stage.
        /// </summary>
        public static ForkZoneFlowCommit CreateForHost(HostDayClock host)
        {
            if (host == null) throw new ArgumentNullException(nameof(host));
            var commit = new ForkZoneFlowCommit(host.Flow, host.TotalTicks)
            {
                _host = host
            };
            return commit;
        }

        private void SyncStageForkLock(RunFlowSnapshot flow)
        {
            if (_fork.IsLocked || !IsCurrentRun(flow)) return;
            var locked = flow.StageForkLock;
            if (locked.HasValue && string.Equals(locked.Value.ForkId, ForkId, StringComparison.Ordinal))
                _fork.RestoreLockedBranch(locked.Value.BranchId);
        }

        private bool IsCurrentRun(RunFlowSnapshot flow) =>
            flow.Generation == _generation && flow.Day == _day && flow.Stage == _stage;

        private bool OwnsVote(RunFlowSnapshot flow) =>
            _pendingVoteId != null && ReferenceEquals(_pendingVoteId, flow.ForkVoteId) &&
            flow.State == RunFlowState.ForkVote && IsCurrentRun(flow);

        private RunFlowStep ApplyFlow(RunFlowSnapshot flow, RunFlowInput input) =>
            _host != null ? _host.Apply(input) : RunFlow.Apply(flow, input);

        private bool SyncFlow(ref RunFlowSnapshot flow, out bool externalDeparture)
        {
            externalDeparture = false;
            SyncStageForkLock(flow);
            if (_host == null)
            {
                if (_fork.IsLocked && !flow.StageForkLock.HasValue &&
                    flow.Generation == _generation && flow.Stage == _stage)
                {
                    flow = flow.WithForkLock(ForkId, _fork.LockedBranchId);
                }
                _flow = flow;
            }

            bool currentRun = IsCurrentRun(flow);
            if (_pendingVoteId != null && !OwnsVote(flow))
            {
                _pendingVoteId = null;
                _gathered = false;
                _vote.CancelVote();
                externalDeparture = true;
            }

            return currentRun;
        }

        /// <summary>
        /// Registers an active participant (<see cref="ControllerKind.Local"/>, <see cref="ControllerKind.Remote"/>,
        /// or <see cref="ControllerKind.Bot"/>, matching <see cref="FarmBoundaryCrossing"/>) or an NPC
        /// (<see cref="ControllerKind.Ai"/>). NPCs never count as active participants and never vote.
        /// Unknown <see cref="ControllerKind"/> values throw <see cref="ArgumentOutOfRangeException"/>.
        /// Removing a participant also drops its safe-zone mark. A new seat outside the zone
        /// invalidates the gathering immediately, even if removed again before the next Step.
        /// </summary>
        public void SetParticipant(int playerSlot, ControllerKind kind, bool isActive = true)
        {
            bool isNpc = !CoopVoteSession.IsActiveParticipantKind(kind, nameof(kind));
            if (_host != null && OwnsVote(Flow)) AdvanceVote(_host.TotalTicks);
            _vote.SetParticipant(playerSlot, kind, isActive);
            if (isNpc || !isActive)
            {
                _activePlayers.Remove(playerSlot);
                _inSafeZone.Remove(playerSlot);
                ResetGatherIfIncomplete();
                return;
            }
            _activePlayers.Add(playerSlot);
            ResetGatherIfIncomplete();
        }

        /// <summary>
        /// Reports presence at feed_yard.choice. Leaving before the deadline cancels the vote
        /// even if the player returns before Step. Step resolves the loss before a new gathering.
        /// </summary>
        public void SetInSafeZone(int playerSlot, bool inSafeZone)
        {
            if (inSafeZone && _activePlayers.Contains(playerSlot))
            {
                _inSafeZone.Add(playerSlot);
            }
            else if (_inSafeZone.Remove(playerSlot))
            {
                // Honor a deadline already reached at exit before invalidating the gathering.
                if (_host != null && OwnsVote(Flow)) AdvanceVote(_host.TotalTicks);
            }
            ResetGatherIfIncomplete();
        }

        private void ResetGatherIfIncomplete()
        {
            if (AllActivePlayersInSafeZone) return;
            _gathered = false;
            // Another roster update can advance the host clock before Step publishes the loss.
            // Cancel only an active countdown, preserving a vote that already passed.
            _vote.CancelVote();
        }

        public bool IsEligibleVoter(int playerSlot) => _vote.IsEligibleVoter(playerSlot);
        public bool IsDisconnected(int playerSlot) => _vote.IsDisconnected(playerSlot);
        public bool IsAbstained(int playerSlot) => _vote.IsAbstained(playerSlot);
        public VoteChoice GetVote(int playerSlot) => _vote.GetVote(playerSlot);

        public bool DisconnectParticipant(int playerSlot)
        {
            if (_host != null && OwnsVote(Flow)) AdvanceVote(_host.TotalTicks);
            return _vote.DisconnectParticipant(playerSlot);
        }

        /// <summary>Confirm same-seat return independently of position. Voting still requires gathering.</summary>
        public bool ReconnectParticipant(int playerSlot)
        {
            if (_host != null && OwnsVote(Flow)) AdvanceVote(_host.TotalTicks);
            return _vote.ReconnectParticipant(playerSlot);
        }

        private bool CanChoose(int playerSlot) =>
            OwnsVote(Flow) && _gathered && _fork.IsOpened &&
            !_fork.IsLocked && AllActivePlayersInSafeZone && _inSafeZone.Contains(playerSlot) &&
            !_vote.IsDisconnected(playerSlot);

        private void AdvanceVote(long tick)
        {
            if (tick <= _tick) return;
            _vote.Step(tick);
            _tick = tick;
        }

        // Process elapsed ticks (including queued deadline input) before immediate input.
        // Only Step publishes a resolution to RunFlow.
        private bool PrepareChoice(int playerSlot)
        {
            if (!CanChoose(playerSlot)) return false;
            if (_host != null) AdvanceVote(_host.TotalTicks);
            return true;
        }

        /// <summary>The first choice proposes a branch. Later choices support or oppose that proposal.</summary>
        public bool ChooseBranch(int playerSlot, string branchId)
        {
            string? target = BranchTarget(branchId);
            if (target == null || !PrepareChoice(playerSlot)) return false;
            if (_vote.Status == VoteStatus.Idle &&
                !_vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, target)))
                return false;

            return _vote.CastVote(playerSlot, ChoiceFor(target));
        }

        private VoteChoice ChoiceFor(string target) =>
            _vote.CurrentProposal.TargetId == target ? VoteChoice.Yes : VoteChoice.No;

        /// <summary>Queue input for the active proposal only. Cancellation and revote discard it.</summary>
        public bool QueueBranchChoice(int playerSlot, string branchId, long tick)
        {
            string? target = BranchTarget(branchId);
            return target != null && PrepareChoice(playerSlot) && _vote.QueueVote(playerSlot, ChoiceFor(target), tick);
        }

        public bool WithdrawVote(int playerSlot) =>
            PrepareChoice(playerSlot) && _vote.CastVote(playerSlot, VoteChoice.None);

        /// <summary>Start a fresh proposal without carrying over any choices, including the initiator's.</summary>
        public bool TryRevote(int playerSlot, string branchId)
        {
            string? target = BranchTarget(branchId);
            return target != null && PrepareChoice(playerSlot) &&
                _vote.TryRevote(new VoteProposal(VoteCategory.IrreversibleFork, target));
        }

        public bool CancelVote()
        {
            if (!IsVoteOpen) return false;
            if (_host != null) AdvanceVote(_host.TotalTicks);
            return _vote.CancelVote();
        }

        /// <summary>
        /// Opens the fork and moves RunFlow through ForkZoneGathered when the zone just completed,
        /// synchronizing against the provided external <paramref name="snapshot"/>.
        /// Cannot be used when bound to a <see cref="HostDayClock"/>.
        /// </summary>
        public ForkZoneFlowCommitResult TryGatherZone(RunFlowSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (_host != null)
                throw new InvalidOperationException("Use TryGatherZone() when bound to a HostDayClock.");
            return TryGatherZoneCore(snapshot);
        }

        public ForkZoneFlowCommitResult TryGatherZone() => TryGatherZoneCore(Flow);

        private ForkZoneFlowCommitResult TryGatherZoneCore(RunFlowSnapshot flow)
        {
            bool currentRun = SyncFlow(ref flow, out bool externalDeparture);
            VoteSnapshot vote = _vote.GetSnapshot();
            if (!AllActivePlayersInSafeZone)
            {
                _gathered = false;
                return new ForkZoneFlowCommitResult(flow, vote);
            }

            if (externalDeparture || !currentRun || _fork.IsLocked || _gathered || flow.State != RunFlowState.StageDay)
                return new ForkZoneFlowCommitResult(flow, vote);

            RunFlowStep zoneStep = ApplyFlow(flow, RunFlowInput.ForkZoneGathered());
            if (!zoneStep.Accepted)
                return new ForkZoneFlowCommitResult(flow, vote);

            if (_host != null) AdvanceVote(_host.TotalTicks);
            _vote.ResetForGathering();
            _fork.TryOpen(allActivePlayersInSafeArea: true);
            if (_host == null)
                _flow = zoneStep.Snapshot;
            _gathered = true;
            _pendingVoteId = zoneStep.Snapshot.ForkVoteId;
            return new ForkZoneFlowCommitResult(zoneStep.Snapshot, _vote.GetSnapshot(), zoneStep: zoneStep, opened: true);
        }

        /// <summary>
        /// Advances the host tick against the provided external <paramref name="snapshot"/> without
        /// rolling back phase boundaries or non-fork transitions. Cannot be used when bound to a <see cref="HostDayClock"/>.
        /// </summary>
        public ForkZoneFlowCommitResult Step(RunFlowSnapshot snapshot, long tick)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (_host != null)
                throw new InvalidOperationException("Use Step(long tick) when bound to a HostDayClock.");
            return StepCore(snapshot, tick);
        }

        /// <summary>
        /// Advances the host tick: attempts the zone gathering, steps the vote to <paramref name="tick"/>
        /// and, when the vote passed, locks exactly one branch through <see cref="FeedYardVoteCommit"/>
        /// and sends VoteResolved to <see cref="RunFlow"/>. A cancelled or uncommittable passed vote
        /// returns the flow with VoteResolved(false). Equal ticks poll the state without advancing.
        /// Host-bound callers must supply the current HostDayClock.TotalTicks.
        /// </summary>
        public ForkZoneFlowCommitResult Step(long tick) => StepCore(Flow, tick);

        private ForkZoneFlowCommitResult StepCore(RunFlowSnapshot flow, long tick)
        {
            if (_host != null && tick != _host.TotalTicks)
                throw new ArgumentOutOfRangeException(nameof(tick), "Tick must match the host clock.");
            if (tick < _tick)
                throw new ArgumentOutOfRangeException(nameof(tick), "Tick must not go backwards.");

            SyncFlow(ref flow, out bool externalDeparture);
            ForkZoneFlowCommitResult gathered = externalDeparture
                ? new ForkZoneFlowCommitResult(flow, _vote.GetSnapshot())
                : TryGatherZoneCore(flow);
            flow = gathered.Flow;
            RunFlowStep? zoneStep = gathered.ZoneStep;
            bool opened = gathered.Opened;

            bool voting = OwnsVote(flow) && _fork.IsOpened && !_fork.IsLocked;
            bool zoneLostBeforeCommit = voting && !_gathered && _vote.Status != VoteStatus.Passed;

            AdvanceVote(tick);

            RunFlowStep? resolveStep = null;
            bool committed = false;

            VoteSnapshot snapshot = _vote.GetSnapshot();
            if (voting && (zoneLostBeforeCommit || snapshot.Status == VoteStatus.Passed ||
                           snapshot.Status == VoteStatus.Cancelled))
            {
                committed = !zoneLostBeforeCommit && FeedYardVoteCommit.TryCommit(_fork, snapshot);
                RunFlowStep resolved = ApplyFlow(flow, RunFlowInput.VoteResolved(committed));
                if (resolved.Accepted)
                {
                    flow = resolved.Snapshot;
                    if (committed)
                    {
                        if (_host != null)
                        {
                            _host.LockForkBranch(_generation, _stage, ForkId, _fork.LockedBranchId);
                            flow = _host.Flow;
                        }
                        else
                        {
                            flow = flow.WithForkLock(ForkId, _fork.LockedBranchId);
                        }
                        resolved = resolved.WithSnapshot(flow);
                    }
                    if (_host == null)
                        _flow = flow;
                    _pendingVoteId = null;
                    resolveStep = resolved;
                }
            }

            return new ForkZoneFlowCommitResult(flow, snapshot, zoneStep, resolveStep, opened, committed);
        }

        /// <summary>True only for the locked branch; the other branch stays closed until the end of the stage.</summary>
        public bool IsBranchOpen(string branchId) => _fork.IsBranchOpen(branchId);

        public bool TryPassThrough(int playerSlot, string branchId) => _fork.TryPassThrough(playerSlot, branchId);

        public bool HasPlayerPassed(int playerSlot) => _fork.HasPlayerPassed(playerSlot);

        /// <summary>Platform-stable FNV-1a 64-bit hash of flow, fork, vote, zone, and live host tick state.</summary>
        public ulong ComputeHash()
        {
            Span<byte> buf = stackalloc byte[16];
            RunFlowSnapshot flow = Flow;
            ulong hash = flow.ComputeHash();

            BinaryPrimitives.WriteInt32LittleEndian(buf, _generation);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), _day);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), _stage);
            // Hash the binding relationship, never the process-local token itself.
            buf[12] = IsCurrentRun(flow) ? (byte)1 : (byte)0;
            buf[13] = OwnsVote(flow) ? (byte)1 : (byte)0;
            hash = StableHash.Fnv1a64(buf.Slice(0, 14), hash);

            buf[0] = _fork.IsOpened ? (byte)1 : (byte)0;
            buf[1] = _fork.IsLocked ? (byte)1 : (byte)0;
            buf[2] = _gathered ? (byte)1 : (byte)0;
            buf[3] = AllActivePlayersInSafeZone ? (byte)1 : (byte)0;
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), _activePlayers.Count);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), _inSafeZone.Count);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(12), _pendingVoteId != null ? 1 : 0);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteUInt64LittleEndian(buf.Slice(0, 8), StableHash.Fnv1a64(_fork.LockedBranchId));
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), 0);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(12), 0);
            hash = StableHash.Fnv1a64(buf, hash);

            VoteSnapshot v = _vote.GetSnapshot();
            buf[0] = (byte)v.Status;
            buf[1] = (byte)v.CountdownMode;
            buf[2] = (byte)v.Proposal.Category;
            buf[3] = 0;
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.RemainingCountdownTicks);
            BinaryPrimitives.WriteInt64LittleEndian(buf.Slice(8), v.OpenedAtTick);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteInt32LittleEndian(buf, v.EligibleCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.VotingPoolCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), v.YesCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(12), v.NoCount);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteInt32LittleEndian(buf, v.SilentCount);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), v.AbstainedCount);
            BinaryPrimitives.WriteUInt64LittleEndian(buf.Slice(8), StableHash.Fnv1a64(v.Proposal.TargetId ?? string.Empty));
            hash = StableHash.Fnv1a64(buf, hash);

            foreach (int slot in _activePlayers)
            {
                BinaryPrimitives.WriteInt32LittleEndian(buf, slot);
                BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), _inSafeZone.Contains(slot) ? 1 : 0);
                hash = StableHash.Fnv1a64(buf.Slice(0, 8), hash);
            }

            hash = _vote.AppendParticipantHash(hash);
            hash = _fork.AppendPassageHash(hash);
            BinaryPrimitives.WriteInt64LittleEndian(buf, _tick);
            if (_host != null)
            {
                buf[8] = 1;
                buf[9] = 0;
                buf[10] = 0;
                buf[11] = 0;
                hash = StableHash.Fnv1a64(buf.Slice(0, 12), hash);
                BinaryPrimitives.WriteInt64LittleEndian(buf, _host.TotalTicks);
                hash = StableHash.Fnv1a64(buf.Slice(0, 8), hash);
            }
            else
            {
                buf[8] = 0;
                hash = StableHash.Fnv1a64(buf.Slice(0, 9), hash);
            }
            return hash;
        }

        private static string? BranchTarget(string? branchId)
        {
            switch (branchId)
            {
                case ServiceBranchId:
                    return ServiceTargetId;
                case YardBranchId:
                    return YardTargetId;
                default:
                    return null;
            }
        }
    }
}
