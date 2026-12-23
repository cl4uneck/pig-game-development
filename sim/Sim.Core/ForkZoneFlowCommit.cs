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
        private long _tick;
        private bool _gathered;
        private VoteSnapshot? _resolvedVote;

        public RunFlowSnapshot Flow { get; private set; }
        public IrreversibleForkState Fork => _fork;
        public CoopVoteSession VoteSession => _vote;
        public string LockedBranchId => _fork.LockedBranchId;
        public bool IsOpened => _fork.IsOpened;
        public bool IsLocked => _fork.IsLocked;

        /// <summary>True only when there is at least one active human player and all of them are in the safe zone.</summary>
        public bool AllActivePlayersInSafeZone =>
            _activePlayers.Count > 0 && _activePlayers.IsSubsetOf(_inSafeZone);

        public ForkZoneFlowCommit(RunFlowSnapshot flow, long initialTick = 0)
        {
            Flow = flow ?? throw new ArgumentNullException(nameof(flow));
            if (initialTick < 0) throw new ArgumentOutOfRangeException(nameof(initialTick));
            _tick = initialTick;
            _vote = new CoopVoteSession(initialTick);
            _fork = new IrreversibleForkState(ForkId, ServiceBranchId, YardBranchId);
        }

        /// <summary>
        /// Registers an active human player or an NPC. NPCs (ControllerKind.Ai) never count as active
        /// players and never vote. Removing a participant also drops its safe-zone mark.
        /// </summary>
        public void SetParticipant(int playerSlot, ControllerKind kind, bool isActive = true)
        {
            bool isNpc = kind == ControllerKind.Ai;
            _vote.SetParticipant(playerSlot, kind, isActive);
            if (isNpc || !isActive)
            {
                _activePlayers.Remove(playerSlot);
                if (!isActive) _inSafeZone.Remove(playerSlot);
                ResetGatherIfIncomplete();
                return;
            }
            _activePlayers.Add(playerSlot);
            ResetGatherIfIncomplete();
        }

        /// <summary>Reports whether the player is inside the safe zone of node feed_yard.choice.</summary>
        public void SetInSafeZone(int playerSlot, bool inSafeZone)
        {
            if (inSafeZone) _inSafeZone.Add(playerSlot);
            else _inSafeZone.Remove(playerSlot);
            ResetGatherIfIncomplete();
        }

        private void ResetGatherIfIncomplete()
        {
            if (Flow.State == RunFlowState.StageDay && !AllActivePlayersInSafeZone)
                _gathered = false;
        }

        /// <summary>
        /// Player picks a branch once the fork is open. Opens the irreversible_fork vote for that branch
        /// target when no vote is running, otherwise votes for the active proposal's target if it matches
        /// the chosen branch and against it if the player chose the other branch. Refused before the fork
        /// opens and after a branch is locked.
        /// </summary>
        public bool ChooseBranch(int playerSlot, string branchId)
        {
            if (!_fork.IsOpened || _fork.IsLocked) return false;
            if (Flow.State != RunFlowState.ForkVote) return false;
            if (!AllActivePlayersInSafeZone) return false;
            string? target = BranchTarget(branchId);
            if (target == null) return false;
            if (!_vote.IsEligibleVoter(playerSlot)) return false;
            if (_vote.Status == VoteStatus.Passed) return false;

            if (_vote.Status == VoteStatus.Idle || _vote.Status == VoteStatus.Cancelled)
            {
                if (!_vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, target)))
                    return false;
            }

            bool forTarget = string.Equals(_vote.CurrentProposal.TargetId, target, StringComparison.Ordinal);
            return _vote.CastVote(playerSlot, forTarget ? VoteChoice.Yes : VoteChoice.No);
        }

        /// <summary>
        /// Opens the fork and moves RunFlow through ForkZoneGathered when the zone just completed.
        /// Repeated calls while everyone stays in the zone, calls before the zone is complete, and calls
        /// after a branch is locked are no-ops.
        /// </summary>
        public ForkZoneFlowCommitResult TryGatherZone()
        {
            VoteSnapshot vote = _vote.GetSnapshot();
            if (!AllActivePlayersInSafeZone)
            {
                _gathered = false;
                return new ForkZoneFlowCommitResult(Flow, vote);
            }

            if (_fork.IsLocked || _gathered || Flow.State != RunFlowState.StageDay)
                return new ForkZoneFlowCommitResult(Flow, vote);

            RunFlowStep zoneStep = RunFlow.Apply(Flow, RunFlowInput.ForkZoneGathered());
            if (!zoneStep.Accepted)
                return new ForkZoneFlowCommitResult(Flow, vote);

            _fork.TryOpen(allActivePlayersInSafeArea: true);
            Flow = zoneStep.Snapshot;
            _gathered = true;
            return new ForkZoneFlowCommitResult(Flow, _vote.GetSnapshot(), zoneStep: zoneStep, opened: true);
        }

        /// <summary>
        /// Advances the host tick: attempts the zone gathering, steps the vote to <paramref name="tick"/>
        /// and, when the vote passed, locks exactly one branch through <see cref="FeedYardVoteCommit"/>
        /// and sends VoteResolved to <see cref="RunFlow"/>. A cancelled or uncommittable passed vote
        /// returns the flow with VoteResolved(false). Equal ticks poll the state without advancing.
        /// </summary>
        public ForkZoneFlowCommitResult Step(long tick)
        {
            if (tick < _tick)
                throw new ArgumentOutOfRangeException(nameof(tick), "Tick must not go backwards.");

            ForkZoneFlowCommitResult gathered = TryGatherZone();
            RunFlowStep? zoneStep = gathered.ZoneStep;
            bool opened = gathered.Opened;

            bool zoneLostBeforeCommit = !_fork.IsLocked && Flow.State == RunFlowState.ForkVote && !AllActivePlayersInSafeZone;
            if (zoneLostBeforeCommit)
            {
                _gathered = false;
                if (_vote.Status == VoteStatus.Active)
                    _vote.CancelVote();
                _resolvedVote = _vote.GetSnapshot();
            }

            if (tick > _tick)
            {
                _vote.Step(tick);
                _tick = tick;
            }

            RunFlowStep? resolveStep = null;
            bool committed = false;

            if (zoneLostBeforeCommit)
            {
                RunFlowStep resolved = RunFlow.Apply(Flow, RunFlowInput.VoteResolved(false));
                if (resolved.Accepted)
                {
                    Flow = resolved.Snapshot;
                    resolveStep = resolved;
                }
            }
            else if (!_fork.IsLocked && Flow.State == RunFlowState.ForkVote)
            {
                VoteSnapshot snapshot = _vote.GetSnapshot();
                bool alreadyResolved = _resolvedVote.HasValue && SameVote(_resolvedVote.Value, snapshot);
                if (!alreadyResolved && snapshot.Status == VoteStatus.Passed)
                {
                    _resolvedVote = snapshot;
                    if (FeedYardVoteCommit.TryCommit(_fork, snapshot)) committed = true;
                    RunFlowStep resolved = RunFlow.Apply(Flow, RunFlowInput.VoteResolved(committed));
                    if (resolved.Accepted)
                    {
                        Flow = resolved.Snapshot;
                        resolveStep = resolved;
                    }
                }
                else if (!alreadyResolved && snapshot.Status == VoteStatus.Cancelled)
                {
                    _resolvedVote = snapshot;
                    RunFlowStep resolved = RunFlow.Apply(Flow, RunFlowInput.VoteResolved(false));
                    if (resolved.Accepted)
                    {
                        Flow = resolved.Snapshot;
                        resolveStep = resolved;
                    }
                }
            }

            return new ForkZoneFlowCommitResult(Flow, _vote.GetSnapshot(), zoneStep, resolveStep, opened, committed);
        }

        /// <summary>True only for the locked branch; the other branch stays closed until the end of the stage.</summary>
        public bool IsBranchOpen(string branchId) => _fork.IsBranchOpen(branchId);

        public bool TryPassThrough(int playerSlot, string branchId) => _fork.TryPassThrough(playerSlot, branchId);

        public bool HasPlayerPassed(int playerSlot) => _fork.HasPlayerPassed(playerSlot);

        /// <summary>Platform-stable FNV-1a 64-bit hash of flow, fork, vote and zone state.</summary>
        public ulong ComputeHash()
        {
            Span<byte> buf = stackalloc byte[16];
            ulong hash = Flow.ComputeHash();

            buf[0] = _fork.IsOpened ? (byte)1 : (byte)0;
            buf[1] = _fork.IsLocked ? (byte)1 : (byte)0;
            buf[2] = _gathered ? (byte)1 : (byte)0;
            buf[3] = AllActivePlayersInSafeZone ? (byte)1 : (byte)0;
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), _activePlayers.Count);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(8), _inSafeZone.Count);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(12), 0);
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
                buf[8] = (byte)_vote.GetVote(slot);
                buf[9] = _vote.IsAbstained(slot) ? (byte)1 : (byte)0;
                buf[10] = 0;
                buf[11] = 0;
                hash = StableHash.Fnv1a64(buf.Slice(0, 12), hash);
            }

            BinaryPrimitives.WriteInt64LittleEndian(buf, _tick);
            hash = StableHash.Fnv1a64(buf.Slice(0, 8), hash);
            return hash;
        }

        private static bool SameVote(VoteSnapshot a, VoteSnapshot b) =>
            a.Status == b.Status &&
            a.Proposal.Equals(b.Proposal) &&
            a.OpenedAtTick == b.OpenedAtTick &&
            a.EligibleCount == b.EligibleCount &&
            a.VotingPoolCount == b.VotingPoolCount &&
            a.YesCount == b.YesCount &&
            a.NoCount == b.NoCount &&
            a.SilentCount == b.SilentCount &&
            a.AbstainedCount == b.AbstainedCount;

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
