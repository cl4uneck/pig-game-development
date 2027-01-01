using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Mutually prioritized coop vote categories (RA-9, ZR-15, killtest-spec R25).
    /// Lower numeric value means higher priority.
    /// </summary>
    public enum VoteCategory
    {
        StageTransition = 0,
        IrreversibleFork = 1,
        GroupEnding = 2,
        AbandonRun = 3,
        IrreversibleSharedAction = 4
    }

    public enum VoteChoice
    {
        None = 0,
        Yes = 1,
        No = 2
    }

    public enum VoteCountdownMode
    {
        None = 0,
        Slow = 1,
        Unanimous = 2
    }

    public enum VoteStatus
    {
        Idle = 0,
        Active = 1,
        Passed = 2,
        Cancelled = 3
    }

    public readonly struct VoteProposal : IEquatable<VoteProposal>
    {
        public readonly VoteCategory Category;
        public readonly string TargetId;

        public VoteProposal(VoteCategory category, string targetId)
        {
            Category = category;
            TargetId = targetId ?? string.Empty;
        }

        public bool Equals(VoteProposal other) =>
            Category == other.Category && string.Equals(TargetId, other.TargetId, StringComparison.Ordinal);

        public override bool Equals(object obj) => obj is VoteProposal other && Equals(other);

        public override int GetHashCode()
        {
            unchecked
            {
                ulong h = StableHash.Fnv1a64(TargetId);
                return ((int)Category * 397) ^ (int)(h ^ (h >> 32));
            }
        }

        public override string ToString() => $"{Category}:{TargetId}";
    }

    public readonly struct VoteSnapshot
    {
        public readonly VoteStatus Status;
        public readonly VoteProposal Proposal;
        public readonly VoteCountdownMode CountdownMode;
        public readonly int RemainingCountdownTicks;
        public readonly int EligibleCount;
        public readonly int VotingPoolCount;
        public readonly int YesCount;
        public readonly int NoCount;
        public readonly int SilentCount;
        public readonly int AbstainedCount;
        public readonly long OpenedAtTick;

        public VoteSnapshot(
            VoteStatus status,
            VoteProposal proposal,
            VoteCountdownMode countdownMode,
            int remainingCountdownTicks,
            int eligibleCount,
            int votingPoolCount,
            int yesCount,
            int noCount,
            int silentCount,
            int abstainedCount,
            long openedAtTick)
        {
            Status = status;
            Proposal = proposal;
            CountdownMode = countdownMode;
            RemainingCountdownTicks = remainingCountdownTicks;
            EligibleCount = eligibleCount;
            VotingPoolCount = votingPoolCount;
            YesCount = yesCount;
            NoCount = noCount;
            SilentCount = silentCount;
            AbstainedCount = abstainedCount;
            OpenedAtTick = openedAtTick;
        }
    }

    /// <summary>
    /// Deterministic state of an irreversible fork (ZR-15, killtest-spec R28).
    /// Opens only when all active human players are in the safe area, locks one branch once,
    /// and never closes the chosen branch behind the first player.
    /// </summary>
    public sealed class IrreversibleForkState
    {
        private readonly HashSet<string> _branches;
        private readonly SortedSet<int> _playersPassedThrough = new SortedSet<int>();

        public string ForkId { get; }
        public bool IsOpened { get; private set; }
        public bool IsLocked => !string.IsNullOrEmpty(LockedBranchId);
        public string LockedBranchId { get; private set; } = string.Empty;

        public IrreversibleForkState(string forkId, params string[] branchIds)
        {
            if (string.IsNullOrEmpty(forkId)) throw new ArgumentException("Fork id must not be empty.", nameof(forkId));
            if (branchIds == null || branchIds.Length < 2)
                throw new ArgumentException("At least two branches are required.", nameof(branchIds));

            ForkId = forkId;
            _branches = new HashSet<string>(StringComparer.Ordinal);
            foreach (string branchId in branchIds)
            {
                if (string.IsNullOrEmpty(branchId))
                    throw new ArgumentException("Branch id must not be empty.", nameof(branchIds));
                _branches.Add(branchId);
            }

            if (_branches.Count < 2)
                throw new ArgumentException("At least two distinct branches are required.", nameof(branchIds));
        }

        /// <summary>
        /// Opens the fork choice only when every active player is in the safe area.
        /// Once opened, it stays open until a branch is locked.
        /// </summary>
        public bool TryOpen(bool allActivePlayersInSafeArea)
        {
            if (IsLocked) return false;
            if (!allActivePlayersInSafeArea) return false;
            IsOpened = true;
            return true;
        }

        /// <summary>
        /// Locks the chosen branch once. Subsequent lock calls are rejected.
        /// </summary>
        public bool TryLockBranch(string branchId)
        {
            if (!IsOpened || IsLocked) return false;
            if (string.IsNullOrEmpty(branchId) || !_branches.Contains(branchId)) return false;
            LockedBranchId = branchId;
            return true;
        }

        /// <summary>
        /// Restores an already committed branch lock for the current generation and stage.
        /// </summary>
        internal void RestoreLockedBranch(string branchId)
        {
            if (string.IsNullOrEmpty(branchId) || !_branches.Contains(branchId))
                throw new ArgumentException("Branch id must match a declared branch.", nameof(branchId));
            if (IsLocked && !string.Equals(LockedBranchId, branchId, StringComparison.Ordinal))
                throw new InvalidOperationException($"Fork '{ForkId}' is already locked to '{LockedBranchId}'.");
            IsOpened = true;
            LockedBranchId = branchId;
        }

        /// <summary>
        /// Returns true if the given branch is open for passage.
        /// Before locking, no branch is locked-in; after locking, only the chosen branch is open,
        /// and it remains open for all players (never locks out trailing players).
        /// </summary>
        public bool IsBranchOpen(string branchId)
        {
            if (!IsLocked) return false;
            return string.Equals(LockedBranchId, branchId, StringComparison.Ordinal);
        }

        /// <summary>
        /// Records a player traversing the locked branch without closing it for other players.
        /// </summary>
        public bool TryPassThrough(int playerSlot, string branchId)
        {
            if (!IsBranchOpen(branchId)) return false;
            _playersPassedThrough.Add(playerSlot);
            return true;
        }

        public bool HasPlayerPassed(int playerSlot) => _playersPassedThrough.Contains(playerSlot);

        internal ulong AppendPassageHash(ulong hash)
        {
            Span<byte> bytes = stackalloc byte[4];
            BinaryPrimitives.WriteInt32LittleEndian(bytes, _playersPassedThrough.Count);
            hash = StableHash.Fnv1a64(bytes, hash);
            foreach (int slot in _playersPassedThrough)
            {
                BinaryPrimitives.WriteInt32LittleEndian(bytes, slot);
                hash = StableHash.Fnv1a64(bytes, hash);
            }
            return hash;
        }
    }

    /// <summary>
    /// Deterministic tick-based coop vote state machine (RA-9, ZR-15, ZR-11, killtest-spec R25-R28).
    /// All timers run at <see cref="SimTick.Hz"/> (30 Hz).
    /// </summary>
    public sealed class CoopVoteSession
    {
        public const int SilenceTimeoutTicks = 30 * SimTick.Hz; // 900 ticks (30 s)
        public const int SlowCountdownTicks = 10 * SimTick.Hz;  // 300 ticks (10 s)
        public const int UnanimousCountdownTicks = 3 * SimTick.Hz; // 90 ticks (3 s)

        private sealed class ParticipantState
        {
            public readonly int PlayerSlot;
            public VoteChoice Choice;
            public bool Abstained;
            public bool Disconnected;
            public long WindowStartTick;

            public ParticipantState(int playerSlot, long windowStartTick)
            {
                PlayerSlot = playerSlot;
                Choice = VoteChoice.None;
                Abstained = false;
                Disconnected = false;
                WindowStartTick = windowStartTick;
            }
        }

        private readonly SortedDictionary<int, ParticipantState> _participants = new SortedDictionary<int, ParticipantState>();
        private readonly HashSet<int> _npcSlots = new HashSet<int>();
        private readonly SortedDictionary<long, SortedDictionary<int, VoteChoice>> _queuedVotes = new SortedDictionary<long, SortedDictionary<int, VoteChoice>>();
        private long _currentTick;

        public VoteStatus Status { get; private set; } = VoteStatus.Idle;
        public VoteProposal CurrentProposal { get; private set; }
        public VoteCountdownMode CountdownMode { get; private set; } = VoteCountdownMode.None;
        public int RemainingCountdownTicks { get; private set; }
        public long OpenedAtTick { get; private set; }

        public CoopVoteSession(long initialTick = 0)
        {
            if (initialTick < 0) throw new ArgumentOutOfRangeException(nameof(initialTick));
            _currentTick = initialTick;
        }

        /// <summary>
        /// Resolves the single highest-priority category when an action matches multiple categories (R25, ZR-15).
        /// </summary>
        public static VoteCategory ResolveHighestPriorityCategory(IReadOnlyList<VoteCategory> candidates)
        {
            if (candidates == null || candidates.Count == 0)
                throw new ArgumentException("At least one candidate category is required.", nameof(candidates));

            VoteCategory best = candidates[0];
            if (!ValidCategory(best))
                throw new ArgumentOutOfRangeException(nameof(candidates), best, "Unknown VoteCategory value.");

            for (int i = 1; i < candidates.Count; i++)
            {
                VoteCategory candidate = candidates[i];
                if (!ValidCategory(candidate))
                    throw new ArgumentOutOfRangeException(nameof(candidates), candidate, "Unknown VoteCategory value.");

                if (HasHigherPriority(candidate, best))
                {
                    best = candidate;
                }
            }
            return best;
        }

        public static bool HasHigherPriority(VoteCategory candidate, VoteCategory current)
        {
            return (int)candidate < (int)current;
        }

        /// <summary>
        /// Registers or removes an active human player or NPC.
        /// NPCs (<paramref name="isNpc"/> = true) are never added to the voting pool.
        /// Adding a human player during an active vote recalculates and resets countdown if the condition changes.
        /// </summary>
        public void SetParticipant(int playerSlot, bool isNpc, bool isActive = true)
        {
            if (isNpc || !isActive)
            {
                if (isNpc) _npcSlots.Add(playerSlot);
                else _npcSlots.Remove(playerSlot);

                RemoveQueuedVotesForParticipant(playerSlot);
                if (_participants.Remove(playerSlot) && Status == VoteStatus.Active)
                {
                    ReevaluateCountdown();
                }
                return;
            }

            _npcSlots.Remove(playerSlot);
            if (_participants.ContainsKey(playerSlot)) return;

            _participants[playerSlot] = new ParticipantState(playerSlot, _currentTick);
            if (Status == VoteStatus.Active)
            {
                ReevaluateCountdown();
            }
        }

        internal static bool IsActiveParticipantKind(ControllerKind kind, string paramName) => kind switch
        {
            ControllerKind.Local => true,
            ControllerKind.Remote => true,
            ControllerKind.Bot => true,
            ControllerKind.Ai => false,
            _ => throw new ArgumentOutOfRangeException(paramName, kind, "Unknown ControllerKind value.")
        };

        public void SetParticipant(int playerSlot, ControllerKind controllerKind, bool isActive = true)
        {
            bool isNpc = !IsActiveParticipantKind(controllerKind, nameof(controllerKind));
            SetParticipant(playerSlot, isNpc, isActive);
        }

        public bool IsEligibleVoter(int playerSlot) => _participants.ContainsKey(playerSlot);

        public bool IsDisconnected(int playerSlot)
        {
            return _participants.TryGetValue(playerSlot, out ParticipantState state) && state.Disconnected;
        }

        /// <summary>
        /// Marks a human participant as disconnected while preserving their seat in the current vote (F6).
        /// Silence timeout continues from vote opening, and any already-cast vote remains valid until the vote ends.
        /// Disconnected participants cannot cast or queue new votes.
        /// </summary>
        public bool DisconnectParticipant(int playerSlot)
        {
            if (_npcSlots.Contains(playerSlot)) return false;
            if (!_participants.TryGetValue(playerSlot, out ParticipantState state) || state.Disconnected)
            {
                return false;
            }

            state.Disconnected = true;
            RemoveQueuedVotesForParticipant(playerSlot);
            return true;
        }

        /// <summary>Host confirmed the same seat returned. Keep its choice and silence window (F6).</summary>
        public bool ReconnectParticipant(int playerSlot)
        {
            if (!_participants.TryGetValue(playerSlot, out ParticipantState state) || !state.Disconnected)
                return false;

            state.Disconnected = false;
            return true;
        }

        public bool IsAbstained(int playerSlot)
        {
            return _participants.TryGetValue(playerSlot, out ParticipantState state) && state.Abstained;
        }

        public VoteChoice GetVote(int playerSlot)
        {
            return _participants.TryGetValue(playerSlot, out ParticipantState state) ? state.Choice : VoteChoice.None;
        }

        private static bool ValidChoice(VoteChoice choice) =>
            choice == VoteChoice.None || choice == VoteChoice.Yes || choice == VoteChoice.No;

        private static bool ValidCategory(VoteCategory category) =>
            category >= VoteCategory.StageTransition && category <= VoteCategory.IrreversibleSharedAction;

        private static bool ValidCategories(IReadOnlyList<VoteCategory> categories)
        {
            if (categories == null || categories.Count == 0) return false;
            for (int i = 0; i < categories.Count; i++)
                if (!ValidCategory(categories[i])) return false;
            return true;
        }

        /// <summary>
        /// Starts a vote if idle or if the new proposal has strictly higher category priority than the active vote.
        /// </summary>
        public bool TryStartVote(VoteProposal proposal)
        {
            if (!ValidCategory(proposal.Category)) return false;
            if (Status == VoteStatus.Active && !HasHigherPriority(proposal.Category, CurrentProposal.Category))
            {
                return false;
            }

            StartProposal(proposal);
            return true;
        }

        public bool TryStartVote(IReadOnlyList<VoteCategory> matchingCategories, string targetId)
        {
            if (!ValidCategories(matchingCategories)) return false;
            VoteCategory resolved = ResolveHighestPriorityCategory(matchingCategories);
            return TryStartVote(new VoteProposal(resolved, targetId));
        }

        /// <summary>
        /// Explicitly closes the active proposal without committing it and opens a new proposal
        /// with all participant votes and silence timers reset (F3).
        /// </summary>
        public bool TryRevote(VoteProposal proposal)
        {
            if (!ValidCategory(proposal.Category)) return false;
            if (Status != VoteStatus.Active) return false;
            if (HasHigherPriority(CurrentProposal.Category, proposal.Category))
            {
                return false;
            }

            StartProposal(proposal);
            return true;
        }

        public bool TryRevote(IReadOnlyList<VoteCategory> matchingCategories, string targetId)
        {
            if (!ValidCategories(matchingCategories)) return false;
            VoteCategory resolved = ResolveHighestPriorityCategory(matchingCategories);
            return TryRevote(new VoteProposal(resolved, targetId));
        }

        public bool CancelVote()
        {
            if (Status != VoteStatus.Active) return false;
            Status = VoteStatus.Cancelled;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            _queuedVotes.Clear();
            return true;
        }

        /// <summary>
        /// Records or updates a player's vote immediately at the current tick.
        /// NPCs, disconnected, and inactive/unknown slots are ignored.
        /// Voting No immediately returns an abstained player to the voting pool.
        /// Withdrawing (<see cref="VoteChoice.None"/>) clears the player's vote and resets countdown if condition is lost.
        /// </summary>
        public bool CastVote(int playerSlot, VoteChoice choice)
        {
            if (!ValidChoice(choice)) return false;
            if (!CanAcceptVote(playerSlot, out ParticipantState state)) return false;
            if (choice == VoteChoice.None && state.Choice == VoteChoice.None && !state.Abstained) return false;

            if (ApplyVoteInternal(playerSlot, choice))
            {
                ReevaluateCountdown();
            }

            return true;
        }

        /// <summary>
        /// Queues a host-accepted vote to be applied on future tick <paramref name="tick"/> (F4).
        /// Queued votes on a tick are applied in deterministic slot order before silence exclusion
        /// and single condition reevaluation for that tick.
        /// </summary>
        public bool QueueVote(int playerSlot, VoteChoice choice, long tick)
        {
            if (!ValidChoice(choice)) return false;
            if (tick <= _currentTick) return false;
            if (!CanAcceptVote(playerSlot, out _)) return false;

            if (!_queuedVotes.TryGetValue(tick, out SortedDictionary<int, VoteChoice> tickVotes))
            {
                tickVotes = new SortedDictionary<int, VoteChoice>();
                _queuedVotes[tick] = tickVotes;
            }

            tickVotes[playerSlot] = choice;
            return true;
        }

        /// <summary>
        /// Advances the simulation to <paramref name="tick"/> (must be strictly increasing).
        /// Applies silence timeouts (30 s = 900 ticks) and ticks down active countdowns (10 s / 3 s).
        /// </summary>
        public VoteSnapshot Step(long tick)
        {
            if (tick <= _currentTick)
                throw new ArgumentOutOfRangeException(nameof(tick), "Tick must advance monotonically.");

            while (_currentTick < tick)
            {
                _currentTick++;
                if (Status == VoteStatus.Active)
                {
                    StepOneTick();
                }
            }

            return GetSnapshot();
        }

        public VoteSnapshot GetSnapshot()
        {
            int yes = 0;
            int no = 0;
            int silent = 0;
            int abstained = 0;

            foreach (ParticipantState state in _participants.Values)
            {
                if (state.Abstained)
                {
                    abstained++;
                    continue;
                }

                switch (state.Choice)
                {
                    case VoteChoice.Yes:
                        yes++;
                        break;
                    case VoteChoice.No:
                        no++;
                        break;
                    default:
                        silent++;
                        break;
                }
            }

            int eligible = _participants.Count;
            int votingPool = eligible - abstained;

            return new VoteSnapshot(
                Status,
                CurrentProposal,
                CountdownMode,
                RemainingCountdownTicks,
                eligible,
                votingPool,
                yes,
                no,
                silent,
                abstained,
                OpenedAtTick);
        }

        internal void ResetForGathering() => ResetProposal(default, VoteStatus.Idle);

        private void StartProposal(VoteProposal proposal) => ResetProposal(proposal, VoteStatus.Active);

        private void ResetProposal(VoteProposal proposal, VoteStatus status)
        {
            Status = status;
            CurrentProposal = proposal;
            OpenedAtTick = status == VoteStatus.Active ? _currentTick : 0;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            _queuedVotes.Clear();

            foreach (ParticipantState state in _participants.Values)
            {
                state.Choice = VoteChoice.None;
                state.Abstained = false;
                state.WindowStartTick = _currentTick;
            }
        }

        // VoteSnapshot contains totals only. Hash the inputs that distinguish future ticks
        // in slot order, then queued votes in (tick, slot) order. Ignore expired timers.
        internal ulong AppendParticipantHash(ulong hash)
        {
            Span<byte> bytes = stackalloc byte[16];
            BinaryPrimitives.WriteInt64LittleEndian(bytes, _currentTick);
            hash = StableHash.Fnv1a64(bytes.Slice(0, 8), hash);
            foreach (ParticipantState state in _participants.Values)
            {
                BinaryPrimitives.WriteInt32LittleEndian(bytes, state.PlayerSlot);
                bytes[4] = (byte)state.Choice;
                bytes[5] = state.Abstained ? (byte)1 : (byte)0;
                bytes[6] = state.Disconnected ? (byte)1 : (byte)0;
                bytes[7] = 0;
                bool silent = Status == VoteStatus.Active && state.Choice == VoteChoice.None && !state.Abstained;
                BinaryPrimitives.WriteInt64LittleEndian(bytes.Slice(8), silent ? state.WindowStartTick : 0);
                hash = StableHash.Fnv1a64(bytes, hash);
            }

            foreach (var queued in _queuedVotes)
            {
                BinaryPrimitives.WriteInt64LittleEndian(bytes, queued.Key);
                foreach (var input in queued.Value)
                {
                    BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(8), input.Key);
                    BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(12), (int)input.Value);
                    hash = StableHash.Fnv1a64(bytes, hash);
                }
            }
            return hash;
        }

        private bool CanAcceptVote(int playerSlot, out ParticipantState state)
        {
            if (Status != VoteStatus.Active || _npcSlots.Contains(playerSlot))
            {
                state = null!;
                return false;
            }

            if (!_participants.TryGetValue(playerSlot, out ParticipantState? found) || found.Disconnected)
            {
                state = null!;
                return false;
            }

            state = found;
            return true;
        }

        private bool ApplyVoteInternal(int playerSlot, VoteChoice choice)
        {
            if (!CanAcceptVote(playerSlot, out ParticipantState state)) return false;

            if (choice == VoteChoice.None)
            {
                if (state.Choice == VoteChoice.None && !state.Abstained) return false;
                state.Choice = VoteChoice.None;
                state.Abstained = false;
                state.WindowStartTick = _currentTick;
                return true;
            }

            bool changed = state.Choice != choice || state.Abstained;
            state.Choice = choice;
            state.Abstained = false;
            state.WindowStartTick = _currentTick;
            return changed;
        }

        private void RemoveQueuedVotesForParticipant(int playerSlot)
        {
            if (_queuedVotes.Count == 0) return;
            foreach (SortedDictionary<int, VoteChoice> tickVotes in _queuedVotes.Values)
            {
                tickVotes.Remove(playerSlot);
            }
        }

        private void StepOneTick()
        {
            bool stateChanged = false;

            if (_queuedVotes.TryGetValue(_currentTick, out SortedDictionary<int, VoteChoice> tickVotes))
            {
                _queuedVotes.Remove(_currentTick);
                foreach (KeyValuePair<int, VoteChoice> entry in tickVotes)
                {
                    if (ApplyVoteInternal(entry.Key, entry.Value))
                    {
                        stateChanged = true;
                    }
                }
            }

            foreach (ParticipantState state in _participants.Values)
            {
                if (!state.Abstained &&
                    state.Choice == VoteChoice.None &&
                    _currentTick - state.WindowStartTick >= SilenceTimeoutTicks)
                {
                    state.Abstained = true;
                    stateChanged = true;
                }
            }

            bool countdownChanged = false;
            if (stateChanged)
            {
                countdownChanged = ReevaluateCountdown();
            }

            if (CountdownMode == VoteCountdownMode.None || countdownChanged) return;

            if (RemainingCountdownTicks > 0)
            {
                RemainingCountdownTicks--;
            }

            if (RemainingCountdownTicks == 0)
            {
                Status = VoteStatus.Passed;
                _queuedVotes.Clear();
            }
        }

        private bool ReevaluateCountdown()
        {
            VoteCountdownMode desired = ComputeDesiredCountdownMode();
            if (desired == CountdownMode) return false;

            CountdownMode = desired;
            switch (desired)
            {
                case VoteCountdownMode.Unanimous:
                    RemainingCountdownTicks = UnanimousCountdownTicks;
                    break;
                case VoteCountdownMode.Slow:
                    RemainingCountdownTicks = SlowCountdownTicks;
                    break;
                default:
                    RemainingCountdownTicks = 0;
                    break;
            }
            return true;
        }

        private VoteCountdownMode ComputeDesiredCountdownMode()
        {
            int yes = 0;
            int votingPool = 0;

            foreach (ParticipantState state in _participants.Values)
            {
                if (state.Abstained) continue;
                votingPool++;
                if (state.Choice == VoteChoice.Yes) yes++;
            }

            if (yes < 1 || votingPool == 0) return VoteCountdownMode.None;
            if (yes == votingPool) return VoteCountdownMode.Unanimous;
            if (yes * 2 > votingPool) return VoteCountdownMode.Slow;
            return VoteCountdownMode.None;
        }
    }
}
