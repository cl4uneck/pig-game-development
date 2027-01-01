#nullable enable
using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Deterministic sleep eligibility and coop vote gate (killtest-spec R14, R15, R17, R26; ZR-11).
    /// Blocks lying down until the sum of day_cycle.phases_seconds.* has elapsed, lets solo sleep
    /// immediately once unlocked, and in coop runs a vote over active human players (NPCs never vote)
    /// requiring minimum_yes votes while keeping the day open on refusal or insufficient yes votes.
    /// </summary>
    public sealed class SleepEligibilityGate
    {
        public const long DefaultFeedingTicks = SleepSession.DefaultFeedingTicks;
        public const long DefaultInspectionTicks = SleepSession.DefaultInspectionTicks;
        public const long DefaultFreedomTicks = SleepSession.DefaultFreedomTicks;
        public const long DefaultCleaningTicks = SleepSession.DefaultCleaningTicks;
        public const long DefaultSilenceTicks = SleepSession.DefaultSilenceTicks;
        public const long DefaultSlowCountdownTicks = SleepSession.DefaultSlowCountdownTicks;
        public const long DefaultUnanimousCountdownTicks = SleepSession.DefaultUnanimousCountdownTicks;
        public const int DefaultMinimumYes = SleepSession.DefaultMinimumYes;

        private sealed class PlayerState
        {
            public bool IsNpc;
            public bool Active;
            public VoteChoice Choice;
            public bool Abstained;
            public long WindowStartTick;
            public bool Asleep;

            public PlayerState(bool isNpc, bool active, long windowStartTick)
            {
                IsNpc = isNpc;
                Active = active;
                WindowStartTick = windowStartTick;
            }
        }

        private readonly SortedDictionary<int, PlayerState> _players = new SortedDictionary<int, PlayerState>();
        private readonly DayPhaseClock _dayClock;
        private readonly long _feedingTicks;
        private readonly long _inspectionTicks;
        private readonly long _freedomTicks;
        private readonly long _cleaningTicks;
        private readonly long _silenceTicks;
        private readonly long _slowCountdownTicks;
        private readonly long _unanimousCountdownTicks;

        private HostDayClock? _host;
        private int _generation;
        private int _day;
        private long _openedAtTick;
        private bool _decisionConsumed;

        public SleepSessionMode Mode { get; }
        public SleepSessionStatus Status { get; private set; } = SleepSessionStatus.Day;
        public long SleepUnlockTicks { get; }
        public long ElapsedDayTicks { get; private set; }
        public DayPhaseState DayPhaseState => _dayClock.GetState(ElapsedDayTicks);
        public bool CanLieDown => DayPhaseState.CanSleep && (_host == null ||
            (ElapsedDayTicks == _host.ElapsedDayTicks && HostAllowsSleep(_host)));
        public VoteCountdownMode CountdownMode { get; private set; } = VoteCountdownMode.None;
        public long RemainingCountdownTicks { get; private set; }
        public int MinimumYes { get; }

        public SleepEligibilityGate(
            SleepSessionMode mode,
            long feedingTicks,
            long inspectionTicks,
            long freedomTicks,
            long cleaningTicks,
            long silenceTicks,
            long slowCountdownTicks,
            long unanimousCountdownTicks,
            int minimumYes,
            long elapsedDayTicks = 0)
            : this(mode, CreateClock(feedingTicks, inspectionTicks, freedomTicks, cleaningTicks),
                silenceTicks, slowCountdownTicks, unanimousCountdownTicks, minimumYes, elapsedDayTicks)
        {
        }

        private static DayPhaseClock CreateClock(long feedingTicks, long inspectionTicks, long freedomTicks, long cleaningTicks)
        {
            try
            {
                return new DayPhaseClock(feedingTicks, inspectionTicks, freedomTicks, cleaningTicks);
            }
            catch (OverflowException)
            {
                throw new ArgumentOutOfRangeException(nameof(feedingTicks), "Total day phase duration exceeds long.MaxValue.");
            }
        }

        private SleepEligibilityGate(SleepSessionMode mode, DayPhaseClock dayClock,
            long silenceTicks, long slowCountdownTicks, long unanimousCountdownTicks, int minimumYes, long elapsedDayTicks)
        {
            if (!Enum.IsDefined(typeof(SleepSessionMode), mode))
                throw new ArgumentOutOfRangeException(nameof(mode));
            if (silenceTicks <= 0) throw new ArgumentOutOfRangeException(nameof(silenceTicks));
            if (slowCountdownTicks <= 0) throw new ArgumentOutOfRangeException(nameof(slowCountdownTicks));
            if (unanimousCountdownTicks <= 0) throw new ArgumentOutOfRangeException(nameof(unanimousCountdownTicks));
            if (minimumYes < 1) throw new ArgumentOutOfRangeException(nameof(minimumYes));
            if (elapsedDayTicks < 0) throw new ArgumentOutOfRangeException(nameof(elapsedDayTicks));

            Mode = mode;
            _dayClock = dayClock;
            // Hash the four durations in the same order for hosts and standalone observers.
            var edges = DayPhaseEdges.Collect(dayClock, 0, long.MaxValue);
            _feedingTicks = edges[0].Tick;
            _inspectionTicks = edges[1].Tick - edges[0].Tick;
            _freedomTicks = edges[2].Tick - edges[1].Tick;
            _cleaningTicks = edges[3].Tick - edges[2].Tick;
            SleepUnlockTicks = edges[3].Tick;
            _silenceTicks = silenceTicks;
            _slowCountdownTicks = slowCountdownTicks;
            _unanimousCountdownTicks = unanimousCountdownTicks;
            MinimumYes = minimumYes;
            ElapsedDayTicks = elapsedDayTicks;
        }

        public static SleepEligibilityGate CreateDefault(SleepSessionMode mode, long elapsedDayTicks = 0)
        {
            return new SleepEligibilityGate(
                mode,
                DefaultFeedingTicks,
                DefaultInspectionTicks,
                DefaultFreedomTicks,
                DefaultCleaningTicks,
                DefaultSilenceTicks,
                DefaultSlowCountdownTicks,
                DefaultUnanimousCountdownTicks,
                DefaultMinimumYes,
                elapsedDayTicks);
        }

        /// <summary>
        /// Bind one gate to one host day. Advance it to the host's elapsed day ticks before
        /// handling commands. The host's run clock identifies the vote across day resets.
        /// </summary>
        public static SleepEligibilityGate CreateForHost(SleepSessionMode mode, HostDayClock host)
        {
            if (host == null) throw new ArgumentNullException(nameof(host));
            var gate = new SleepEligibilityGate(mode, host.PhaseClock, DefaultSilenceTicks,
                DefaultSlowCountdownTicks, DefaultUnanimousCountdownTicks, DefaultMinimumYes, host.ElapsedDayTicks);
            gate._host = host;
            gate._generation = host.Flow.Generation;
            gate._day = host.Flow.Day;
            return gate;
        }

        private bool IsCurrentDay(HostDayClock host) =>
            host.Flow.Generation == _generation && host.Flow.Day == _day;

        private bool HostAllowsSleep(HostDayClock host) =>
            IsCurrentDay(host) && RunFlow.Apply(host.Flow, RunFlowInput.SleepAccepted()).Accepted;

        public int EligibleVoterCount
        {
            get
            {
                int count = 0;
                foreach (PlayerState player in _players.Values)
                {
                    if (!player.IsNpc && player.Active) count++;
                }
                return count;
            }
        }

        public int NpcCount
        {
            get
            {
                int count = 0;
                foreach (PlayerState player in _players.Values)
                {
                    if (player.IsNpc && player.Active) count++;
                }
                return count;
            }
        }

        public int VotingPoolCount
        {
            get
            {
                int count = 0;
                foreach (PlayerState player in _players.Values)
                {
                    if (!player.IsNpc && player.Active && !player.Abstained) count++;
                }
                return count;
            }
        }

        public int YesCount => CountChoice(VoteChoice.Yes);

        public int NoCount => CountChoice(VoteChoice.No);

        public bool HasPlayer(int slot) => _players.ContainsKey(slot);

        public bool IsActiveVoter(int slot) =>
            _players.TryGetValue(slot, out PlayerState? player) && !player.IsNpc && player.Active;

        public bool IsAbstained(int slot) =>
            _players.TryGetValue(slot, out PlayerState? player) && !player.IsNpc && player.Active && player.Abstained;

        public bool IsAsleep(int slot) =>
            _players.TryGetValue(slot, out PlayerState? player) && player.Asleep;

        public VoteChoice GetVote(int slot) =>
            _players.TryGetValue(slot, out PlayerState? player) ? player.Choice : VoteChoice.None;

        /// <summary>
        /// Registers or updates a slot's NPC/active status. Idempotent when unchanged;
        /// recalculates an open coop vote when eligible human voters change.
        /// </summary>
        public void SetPlayer(int slot, bool isNpc, bool active = true)
        {
            if (Status == SleepSessionStatus.Asleep)
            {
                throw new InvalidOperationException("The session is already asleep; roster cannot change.");
            }

            if (!_players.TryGetValue(slot, out PlayerState? player))
            {
                _players[slot] = new PlayerState(isNpc, active, ElapsedDayTicks);
                if (Status == SleepSessionStatus.Voting && !isNpc && active)
                {
                    ReevaluateCountdown();
                }
                return;
            }

            if (player.IsNpc == isNpc && player.Active == active) return;

            bool wasEligible = !player.IsNpc && player.Active;
            bool isEligible = !isNpc && active;
            player.IsNpc = isNpc;
            player.Active = active;
            player.Choice = VoteChoice.None;
            player.Abstained = false;
            player.WindowStartTick = ElapsedDayTicks;

            if (Status == SleepSessionStatus.Voting && wasEligible != isEligible)
            {
                if (wasEligible)
                {
                    AfterVoteChange();
                }
                else
                {
                    ReevaluateCountdown();
                }
            }
        }

        /// <summary>
        /// Requests lying down: rejected before cleaning ends (R14), sleeps immediately in solo,
        /// or records a yes vote in online coop (R15).
        /// </summary>
        public SleepActionResult LieDown(int slot)
        {
            PlayerState? player = FindActiveVoter(slot);
            if (player == null) return SleepActionResult.Rejected;
            if (!DayPhaseState.CanSleep) return SleepActionResult.TooEarly;
            if (!CanLieDown) return SleepActionResult.Rejected;

            if (Mode == SleepSessionMode.Solo)
            {
                FallAsleep();
                return SleepActionResult.Slept;
            }

            if (Status == SleepSessionStatus.Day)
            {
                OpenVote();
            }

            SetChoice(player, VoteChoice.Yes);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>
        /// Withdraws the player's vote (R15); losing the threshold resets the countdown.
        /// </summary>
        public SleepActionResult StandUp(int slot)
        {
            PlayerState? player = FindActiveVoter(slot);
            if (player == null) return SleepActionResult.Rejected;
            if (Mode == SleepSessionMode.Solo || Status != SleepSessionStatus.Voting)
            {
                return SleepActionResult.DayContinues;
            }

            SetChoice(player, VoteChoice.None);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>
        /// Explicit refusal: keeps the day running in solo or records a "no" vote in coop (R17).
        /// </summary>
        public SleepActionResult Refuse(int slot)
        {
            PlayerState? player = FindActiveVoter(slot);
            if (player == null) return SleepActionResult.Rejected;
            if (Mode == SleepSessionMode.Solo || Status != SleepSessionStatus.Voting)
            {
                return SleepActionResult.DayContinues;
            }

            SetChoice(player, VoteChoice.No);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>
        /// Advances the gate deterministically to <paramref name="targetDayTicks"/>.
        /// Repeating the same or an earlier tick is idempotent and leaves state and hash unchanged.
        /// </summary>
        public SleepSessionStatus AdvanceTo(long targetDayTicks)
        {
            if (targetDayTicks < 0) throw new ArgumentOutOfRangeException(nameof(targetDayTicks));
            if (Status == SleepSessionStatus.Asleep || targetDayTicks <= ElapsedDayTicks) return Status;

            if (_host != null && targetDayTicks > _host.ElapsedDayTicks)
                throw new ArgumentOutOfRangeException(nameof(targetDayTicks), "Cannot advance ahead of the host.");

            // The day clock can keep running through a death tag or a fork vote.
            if (Status == SleepSessionStatus.Voting && _host != null && !HostAllowsSleep(_host))
                CloseVote();

            if (Status == SleepSessionStatus.Day)
            {
                ElapsedDayTicks = targetDayTicks;
                return Status;
            }

            while (Status == SleepSessionStatus.Voting && ElapsedDayTicks < targetDayTicks)
            {
                long? nextEventTick = FindNextVoteEventTick(targetDayTicks);
                long jumpEnd = nextEventTick.HasValue ? nextEventTick.Value - 1 : targetDayTicks;

                if (jumpEnd > ElapsedDayTicks)
                {
                    long jump = jumpEnd - ElapsedDayTicks;
                    ElapsedDayTicks = jumpEnd;
                    if (CountdownMode != VoteCountdownMode.None)
                    {
                        RemainingCountdownTicks = Math.Max(0L, RemainingCountdownTicks - jump);
                    }
                }

                if (nextEventTick.HasValue)
                {
                    ElapsedDayTicks++;
                    StepVoteTick();
                }
            }

            return Status;
        }

        /// <summary>
        /// Applies SleepAccepted to the bound host exactly once. On success the host is already
        /// in NightWrite. Forward the returned vote to the writer and let it own write retries.
        /// A rejected transition cancels the attempt so players can make a fresh decision.
        /// </summary>
        public bool TryConsumeSleepDecision(out VoteSnapshot? vote) =>
            TryConsumeSleepDecision(out vote, out _);

        /// <summary>
        /// Same as <see cref="TryConsumeSleepDecision(out VoteSnapshot?)"/> and additionally returns the
        /// <see cref="SleepDecisionToken"/> of the concrete decision. Present it to
        /// <see cref="SleepFlowCommit.AcceptSleep(HostDayClock, NightSaveTransition, IReadOnlyList{double}, VoteSnapshot?, SleepDecisionToken?)"/>
        /// so late events from another day, gate or recreated host clock are rejected.
        /// </summary>
        public bool TryConsumeSleepDecision(out VoteSnapshot? vote, out SleepDecisionToken? token)
        {
            vote = null;
            token = null;
            if (_host == null)
                throw new InvalidOperationException("Use CreateForHost to deliver a sleep decision.");
            if (Status != SleepSessionStatus.Asleep || _decisionConsumed) return false;

            if (!IsCurrentDay(_host) || !_host.Apply(RunFlowInput.SleepAccepted()).Accepted)
            {
                CloseVote();
                return false;
            }

            _decisionConsumed = true;
            SleepVoteBinding? voteBinding = null;
            if (Mode == SleepSessionMode.Online)
            {
                int pool = VotingPoolCount;
                int eligible = EligibleVoterCount;
                int yes = YesCount;
                int no = NoCount;
                vote = new VoteSnapshot(VoteStatus.Passed,
                    new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget),
                    CountdownMode, 0, eligible, pool, yes, no, pool - yes - no, eligible - pool, _openedAtTick);
                voteBinding = new SleepVoteBinding(vote.Value);
            }
            token = _host.RecordSleepGateDecision(Mode == SleepSessionMode.Online, voteBinding).Token;
            return true;
        }

        /// <summary>
        /// Hash shared by host and observers. Delivery bookkeeping belongs to the host only.
        /// </summary>
        public ulong ComputeHash()
        {
            Span<byte> buf = stackalloc byte[8];
            ulong hash = StableHash.FnvOffsetBasis;

            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)Mode);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), MinimumYes);
            hash = StableHash.Fnv1a64(buf, hash);

            hash = HashInt64(_feedingTicks, buf, hash);
            hash = HashInt64(_inspectionTicks, buf, hash);
            hash = HashInt64(_freedomTicks, buf, hash);
            hash = HashInt64(_cleaningTicks, buf, hash);
            hash = HashInt64(_silenceTicks, buf, hash);
            hash = HashInt64(_slowCountdownTicks, buf, hash);
            hash = HashInt64(_unanimousCountdownTicks, buf, hash);

            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)Status);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), (int)CountdownMode);
            hash = StableHash.Fnv1a64(buf, hash);

            hash = HashInt64(ElapsedDayTicks, buf, hash);
            hash = HashInt64(RemainingCountdownTicks, buf, hash);

            DayPhaseState phaseState = DayPhaseState;
            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)phaseState.Phase);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), phaseState.CanSleep ? 1 : 0);
            hash = StableHash.Fnv1a64(buf, hash);

            BinaryPrimitives.WriteInt32LittleEndian(buf, _players.Count);
            hash = StableHash.Fnv1a64(buf.Slice(0, 4), hash);

            foreach (KeyValuePair<int, PlayerState> entry in _players)
            {
                PlayerState player = entry.Value;
                BinaryPrimitives.WriteInt32LittleEndian(buf, entry.Key);
                buf[4] = player.IsNpc ? (byte)1 : (byte)0;
                buf[5] = player.Active ? (byte)1 : (byte)0;
                buf[6] = player.Asleep ? (byte)1 : (byte)0;
                buf[7] = (byte)(((int)player.Choice & 0x0F) | (player.Abstained ? 0x10 : 0x00));
                hash = StableHash.Fnv1a64(buf, hash);

                long activeWindowStart =
                    Status == SleepSessionStatus.Voting &&
                    !player.IsNpc &&
                    player.Active &&
                    !player.Abstained &&
                    player.Choice == VoteChoice.None
                        ? player.WindowStartTick
                        : 0L;
                hash = HashInt64(activeWindowStart, buf, hash);
            }

            return hash;
        }

        private int CountChoice(VoteChoice choice)
        {
            int count = 0;
            foreach (PlayerState player in _players.Values)
            {
                if (!player.IsNpc && player.Active && !player.Abstained && player.Choice == choice)
                {
                    count++;
                }
            }
            return count;
        }

        private long? FindNextVoteEventTick(long targetDayTicks)
        {
            long? earliest = null;

            foreach (PlayerState player in _players.Values)
            {
                if (!player.IsNpc && player.Active && !player.Abstained && player.Choice == VoteChoice.None)
                {
                    long? silenceAt = player.WindowStartTick <= long.MaxValue - _silenceTicks
                        ? (long?)(player.WindowStartTick + _silenceTicks)
                        : null;
                    earliest = SelectEarlierEventTick(earliest, silenceAt, targetDayTicks);
                }
            }

            if (CountdownMode != VoteCountdownMode.None)
            {
                long? countdownZeroAt = RemainingCountdownTicks <= long.MaxValue - ElapsedDayTicks
                    ? (long?)(ElapsedDayTicks + RemainingCountdownTicks)
                    : null;
                earliest = SelectEarlierEventTick(earliest, countdownZeroAt, targetDayTicks);
            }

            return earliest;
        }

        private long? SelectEarlierEventTick(long? earliest, long? candidate, long targetDayTicks)
        {
            if (!candidate.HasValue) return earliest;
            long eventTick = candidate.Value <= ElapsedDayTicks ? ElapsedDayTicks + 1 : candidate.Value;
            if (eventTick > targetDayTicks) return earliest;
            if (!earliest.HasValue || eventTick < earliest.Value) return eventTick;
            return earliest;
        }

        private void OpenVote()
        {
            _openedAtTick = _host?.TotalTicks ?? ElapsedDayTicks;
            Status = SleepSessionStatus.Voting;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PlayerState player in _players.Values)
            {
                player.Choice = VoteChoice.None;
                player.Abstained = false;
                player.WindowStartTick = ElapsedDayTicks;
            }
        }

        private void CloseVote()
        {
            Status = SleepSessionStatus.Day;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PlayerState player in _players.Values)
            {
                player.Choice = VoteChoice.None;
                player.Abstained = false;
                player.Asleep = false;
            }
        }

        private void SetChoice(PlayerState player, VoteChoice choice)
        {
            if (player.Choice == choice && !player.Abstained) return;

            player.Choice = choice;
            player.Abstained = false;
            player.WindowStartTick = ElapsedDayTicks;
            AfterVoteChange();
        }

        private void AfterVoteChange()
        {
            if (YesCount == 0)
            {
                CloseVote();
                return;
            }
            ReevaluateCountdown();
        }

        private void StepVoteTick()
        {
            bool poolChanged = false;
            foreach (PlayerState player in _players.Values)
            {
                if (!player.IsNpc &&
                    player.Active &&
                    !player.Abstained &&
                    player.Choice == VoteChoice.None &&
                    ElapsedDayTicks - player.WindowStartTick >= _silenceTicks)
                {
                    player.Abstained = true;
                    poolChanged = true;
                }
            }

            if (poolChanged && ReevaluateCountdown()) return;
            if (CountdownMode == VoteCountdownMode.None) return;

            if (RemainingCountdownTicks > 0) RemainingCountdownTicks--;
            if (RemainingCountdownTicks == 0) FallAsleep();
        }

        private bool ReevaluateCountdown()
        {
            VoteCountdownMode desired = ComputeDesiredCountdownMode();
            if (desired == CountdownMode) return false;

            CountdownMode = desired;
            switch (desired)
            {
                case VoteCountdownMode.Unanimous:
                    RemainingCountdownTicks = _unanimousCountdownTicks;
                    break;
                case VoteCountdownMode.Slow:
                    RemainingCountdownTicks = _slowCountdownTicks;
                    break;
                default:
                    RemainingCountdownTicks = 0;
                    break;
            }
            return true;
        }

        private VoteCountdownMode ComputeDesiredCountdownMode() =>
            ComputeCountdownMode(VotingPoolCount, YesCount, MinimumYes);

        /// <summary>
        /// Shared R26 countdown mode rule matching CoopVoteSession and SleepSession.
        /// </summary>
        internal static VoteCountdownMode ComputeCountdownMode(int votingPool, int yesCount, int minimumYes = 1)
        {
            if (votingPool == 0 || yesCount < 1 || yesCount < minimumYes) return VoteCountdownMode.None;
            if (yesCount == votingPool) return VoteCountdownMode.Unanimous;
            if (yesCount * 2 > votingPool) return VoteCountdownMode.Slow;
            return VoteCountdownMode.None;
        }

        private void FallAsleep()
        {
            Status = SleepSessionStatus.Asleep;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PlayerState player in _players.Values)
            {
                player.Asleep = player.Active;
            }
        }

        private PlayerState? FindActiveVoter(int slot)
        {
            if (Status == SleepSessionStatus.Asleep) return null;
            if (!_players.TryGetValue(slot, out PlayerState? player) || player.IsNpc || !player.Active) return null;
            return player;
        }

        private static ulong HashInt64(long value, Span<byte> buf, ulong hash)
        {
            BinaryPrimitives.WriteInt64LittleEndian(buf, value);
            return StableHash.Fnv1a64(buf, hash);
        }
    }
}
