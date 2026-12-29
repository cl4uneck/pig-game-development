using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Solo pauses the simulation; online pause is a local overlay (killtest-spec R27).</summary>
    public enum SleepSessionMode
    {
        Solo = 0,
        Online = 1
    }

    public enum SleepSessionStatus
    {
        /// <summary>Day goes on, no sleep vote is open.</summary>
        Day = 0,
        /// <summary>Coop sleep vote is open (at least one yes).</summary>
        Voting = 1,
        /// <summary>Decision "sleep" taken; all participating pigs are asleep and recovered.</summary>
        Asleep = 2
    }

    public enum SleepActionResult
    {
        /// <summary>Unknown slot, NPC, or the session is already asleep.</summary>
        Rejected = 0,
        /// <summary>The sum of day_cycle.phases_seconds.* has not elapsed yet (R14).</summary>
        TooEarly = 1,
        /// <summary>Solo: lying down started sleep immediately (R14).</summary>
        Slept = 2,
        /// <summary>Online: the vote was recorded or withdrawn (R15).</summary>
        VoteRecorded = 3,
        /// <summary>Refusal changed nothing; the day goes on with no forced end (R17).</summary>
        DayContinues = 4
    }

    /// <summary>
    /// Deterministic end-of-day sleep session (killtest-spec R14, R15, R17, R26, R27, section 10; ZR-11).
    /// Solo: "lie down" after the day phases sleeps at once. Online: "lie down" is a yes vote counted
    /// by a thin copy of the R26 rules with injected numbers; NPCs never vote. On success every
    /// participating pig, abstainers and NPCs included, falls asleep and recovers sleep_recovery fatigue.
    /// The save itself (NightSaveTransition) is outside: the session only reports the "sleep" decision.
    /// All timers run in simulation ticks at <see cref="SimTick.Hz"/>.
    /// </summary>
    public sealed class SleepSession
    {
        // Defaults: content/tunables/day_cycle/** (ZR-11 tunables v0) converted to ticks.
        public const long DefaultFeedingTicks = 90L * SimTick.Hz;
        public const long DefaultInspectionTicks = 90L * SimTick.Hz;
        public const long DefaultFreedomTicks = 240L * SimTick.Hz;
        public const long DefaultCleaningTicks = 90L * SimTick.Hz;
        public const long DefaultSilenceTicks = 30L * SimTick.Hz;
        public const long DefaultSlowCountdownTicks = 10L * SimTick.Hz;
        public const long DefaultUnanimousCountdownTicks = 3L * SimTick.Hz;
        public const int DefaultMinimumYes = 1;
        public const double DefaultSleepRecovery = 60.0;

        private sealed class PigState
        {
            public readonly bool IsNpc;
            public double Fatigue;
            public VoteChoice Choice;
            public bool Abstained;
            public long WindowStartTick;
            public bool Asleep;

            public PigState(bool isNpc, double fatigue, long windowStartTick)
            {
                IsNpc = isNpc;
                Fatigue = fatigue;
                WindowStartTick = windowStartTick;
            }
        }

        private readonly SortedDictionary<int, PigState> _pigs = new SortedDictionary<int, PigState>();
        private readonly DayPhaseClock _dayClock;
        private readonly long _silenceTicks;
        private readonly long _slowCountdownTicks;
        private readonly long _unanimousCountdownTicks;
        private readonly int _minimumYes;
        private readonly double _sleepRecovery;

        // A sleep decision belongs to one run day, even if the host rebuilds its write pipeline.
        internal SleepRunOrigin? AcceptedOrigin { get; private set; }

        internal void BindAcceptedOrigin(SleepRunOrigin origin) => AcceptedOrigin ??= origin;

        internal double Recovery => _sleepRecovery;

        internal DayPhaseClock DayClock => _dayClock;

        /// <summary>Recovered participant fatigue values in deterministic SortedDictionary slot order.</summary>
        internal double[] GetRecoveredFatigueValues()
        {
            var values = new double[_pigs.Count];
            int i = 0;
            foreach (PigState pig in _pigs.Values)
            {
                values[i++] = pig.Fatigue;
            }
            return values;
        }

        public SleepSessionMode Mode { get; }
        public SleepSessionStatus Status { get; private set; } = SleepSessionStatus.Day;
        public long SleepUnlockTicks { get; }
        /// <summary>Ticks since the start of the day; stops while solo is paused and after sleep.</summary>
        public long ElapsedDayTicks { get; private set; }
        public VoteCountdownMode CountdownMode { get; private set; } = VoteCountdownMode.None;
        public long RemainingCountdownTicks { get; private set; }

        public SleepSession(
            SleepSessionMode mode,
            long feedingTicks,
            long inspectionTicks,
            long freedomTicks,
            long cleaningTicks,
            long silenceTicks,
            long slowCountdownTicks,
            long unanimousCountdownTicks,
            int minimumYes,
            double sleepRecovery,
            long elapsedDayTicks = 0)
        {
            _dayClock = new DayPhaseClock(feedingTicks, inspectionTicks, freedomTicks, cleaningTicks);
            if (silenceTicks <= 0) throw new ArgumentOutOfRangeException(nameof(silenceTicks));
            if (slowCountdownTicks <= 0) throw new ArgumentOutOfRangeException(nameof(slowCountdownTicks));
            if (unanimousCountdownTicks <= 0) throw new ArgumentOutOfRangeException(nameof(unanimousCountdownTicks));
            if (minimumYes < 1) throw new ArgumentOutOfRangeException(nameof(minimumYes));
            if (double.IsNaN(sleepRecovery) || double.IsInfinity(sleepRecovery) || sleepRecovery < 0.0)
                throw new ArgumentOutOfRangeException(nameof(sleepRecovery));
            if (elapsedDayTicks < 0) throw new ArgumentOutOfRangeException(nameof(elapsedDayTicks));

            Mode = mode;
            SleepUnlockTicks = checked(feedingTicks + inspectionTicks + freedomTicks + cleaningTicks);
            _silenceTicks = silenceTicks;
            _slowCountdownTicks = slowCountdownTicks;
            _unanimousCountdownTicks = unanimousCountdownTicks;
            _minimumYes = minimumYes;
            _sleepRecovery = sleepRecovery;
            ElapsedDayTicks = elapsedDayTicks;
        }

        public static SleepSession CreateDefault(SleepSessionMode mode, long elapsedDayTicks = 0)
        {
            return new SleepSession(
                mode,
                DefaultFeedingTicks,
                DefaultInspectionTicks,
                DefaultFreedomTicks,
                DefaultCleaningTicks,
                DefaultSilenceTicks,
                DefaultSlowCountdownTicks,
                DefaultUnanimousCountdownTicks,
                DefaultMinimumYes,
                DefaultSleepRecovery,
                elapsedDayTicks);
        }

        /// <summary>True once the sum of the day phases has elapsed (R14): exactly 510 s is allowed.</summary>
        public bool CanLieDown => _dayClock.GetState(ElapsedDayTicks).CanSleep;

        /// <summary>
        /// Adds a participating pig. A human joining an open vote becomes a voter with a fresh silence
        /// window and the countdown is recalculated (section 10). NPC pigs sleep but never vote.
        /// </summary>
        public void AddPig(int slot, bool isNpc, double fatigue)
        {
            if (Status == SleepSessionStatus.Asleep)
            {
                throw new InvalidOperationException("The session is already asleep; a late join waits for the next day session.");
            }
            ValidateFatigue(fatigue, nameof(fatigue));
            if (_pigs.ContainsKey(slot)) throw new ArgumentException("Slot is already registered.", nameof(slot));
            _pigs[slot] = new PigState(isNpc, fatigue, ElapsedDayTicks);
            if (Status == SleepSessionStatus.Voting && !isNpc) ReevaluateCountdown();
        }

        /// <summary>Removes a pig (disconnect); an open vote is recalculated.</summary>
        public bool RemovePig(int slot)
        {
            if (!_pigs.Remove(slot)) return false;
            if (Status == SleepSessionStatus.Voting) AfterVoteChange();
            return true;
        }

        public void SetFatigue(int slot, double fatigue)
        {
            ValidateFatigue(fatigue, nameof(fatigue));
            GetPig(slot).Fatigue = fatigue;
        }

        public double GetFatigue(int slot) => GetPig(slot).Fatigue;

        public bool IsAsleep(int slot) => _pigs.TryGetValue(slot, out PigState pig) && pig.Asleep;

        public bool IsEligibleVoter(int slot) => _pigs.TryGetValue(slot, out PigState pig) && !pig.IsNpc;

        public bool IsAbstained(int slot) => _pigs.TryGetValue(slot, out PigState pig) && pig.Abstained;

        public VoteChoice GetVote(int slot) => _pigs.TryGetValue(slot, out PigState pig) ? pig.Choice : VoteChoice.None;

        public int VotingPoolCount
        {
            get
            {
                int pool = 0;
                foreach (PigState pig in _pigs.Values)
                {
                    if (!pig.IsNpc && !pig.Abstained) pool++;
                }
                return pool;
            }
        }

        public int YesCount
        {
            get
            {
                int yes = 0;
                foreach (PigState pig in _pigs.Values)
                {
                    if (!pig.IsNpc && !pig.Abstained && pig.Choice == VoteChoice.Yes) yes++;
                }
                return yes;
            }
        }

        /// <summary>"Lie down": solo sleeps at once (R14), online casts or keeps a yes vote (R15).</summary>
        public SleepActionResult LieDown(int slot)
        {
            PigState? pig = FindVoter(slot);
            if (pig == null) return SleepActionResult.Rejected;
            if (!CanLieDown) return SleepActionResult.TooEarly;

            if (Mode == SleepSessionMode.Solo)
            {
                FallAsleep();
                return SleepActionResult.Slept;
            }

            if (Status == SleepSessionStatus.Day) OpenVote();
            SetChoice(pig, VoteChoice.Yes);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>"Stand up": withdraws the player's vote; a lost condition resets the countdown (R15, R26).</summary>
        public SleepActionResult StandUp(int slot)
        {
            PigState? pig = FindVoter(slot);
            if (pig == null) return SleepActionResult.Rejected;
            if (Mode == SleepSessionMode.Solo || Status != SleepSessionStatus.Voting) return SleepActionResult.DayContinues;

            SetChoice(pig, VoteChoice.None);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>
        /// Refusal: solo just continues the day (R17); online casts "no" into an open vote, which also
        /// returns a silent player to the pool (R26). Game time is not touched.
        /// </summary>
        public SleepActionResult Refuse(int slot)
        {
            PigState? pig = FindVoter(slot);
            if (pig == null) return SleepActionResult.Rejected;
            if (Mode == SleepSessionMode.Solo || Status != SleepSessionStatus.Voting) return SleepActionResult.DayContinues;

            SetChoice(pig, VoteChoice.No);
            return SleepActionResult.VoteRecorded;
        }

        /// <summary>
        /// Advances one simulation tick. <paramref name="paused"/> comes from outside: in solo it stops the
        /// day clock and timers; online it is a local overlay and is ignored (R27).
        /// </summary>
        public SleepSessionStatus Step(bool paused = false)
        {
            if (Status == SleepSessionStatus.Asleep) return Status;
            if (paused && Mode == SleepSessionMode.Solo) return Status;

            ElapsedDayTicks = checked(ElapsedDayTicks + 1);
            if (Status == SleepSessionStatus.Voting) StepVote();
            return Status;
        }

        private void OpenVote()
        {
            Status = SleepSessionStatus.Voting;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PigState pig in _pigs.Values)
            {
                pig.Choice = VoteChoice.None;
                pig.Abstained = false;
                pig.WindowStartTick = ElapsedDayTicks;
            }
        }

        private void CloseVote()
        {
            Status = SleepSessionStatus.Day;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PigState pig in _pigs.Values)
            {
                pig.Choice = VoteChoice.None;
                pig.Abstained = false;
            }
        }

        private void SetChoice(PigState pig, VoteChoice choice)
        {
            pig.Choice = choice;
            pig.Abstained = false;
            pig.WindowStartTick = ElapsedDayTicks;
            AfterVoteChange();
        }

        /// <summary>No yes votes left: the vote closes and the day goes on (R17).</summary>
        private void AfterVoteChange()
        {
            if (YesCount == 0)
            {
                CloseVote();
                return;
            }
            ReevaluateCountdown();
        }

        private void StepVote()
        {
            bool poolChanged = false;
            foreach (PigState pig in _pigs.Values)
            {
                if (!pig.IsNpc &&
                    !pig.Abstained &&
                    pig.Choice == VoteChoice.None &&
                    ElapsedDayTicks - pig.WindowStartTick >= _silenceTicks)
                {
                    pig.Abstained = true;
                    poolChanged = true;
                }
            }

            if (poolChanged && ReevaluateCountdown()) return;
            if (CountdownMode == VoteCountdownMode.None) return;

            if (RemainingCountdownTicks > 0) RemainingCountdownTicks--;
            if (RemainingCountdownTicks == 0) FallAsleep();
        }

        /// <summary>Thin copy of R26 (same rules as CoopVoteSession) with injected numbers and minimum_yes.</summary>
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

        private VoteCountdownMode ComputeDesiredCountdownMode()
        {
            int pool = VotingPoolCount;
            int yes = YesCount;
            if (pool == 0 || yes < 1 || yes < _minimumYes) return VoteCountdownMode.None;
            if (yes == pool) return VoteCountdownMode.Unanimous;
            if (yes * 2 > pool) return VoteCountdownMode.Slow;
            return VoteCountdownMode.None;
        }

        private void FallAsleep()
        {
            Status = SleepSessionStatus.Asleep;
            CountdownMode = VoteCountdownMode.None;
            RemainingCountdownTicks = 0;
            foreach (PigState pig in _pigs.Values)
            {
                pig.Asleep = true;
                double recovered = pig.Fatigue - _sleepRecovery;
                pig.Fatigue = recovered <= PigFatigueModel.MinFatigue ? PigFatigueModel.MinFatigue : recovered;
            }
        }

        /// <summary>Returns the human voter in this slot, or null for unknown slots, NPCs and after sleep.</summary>
        private PigState? FindVoter(int slot)
        {
            if (Status == SleepSessionStatus.Asleep) return null;
            if (!_pigs.TryGetValue(slot, out PigState pig) || pig.IsNpc) return null;
            return pig;
        }

        private PigState GetPig(int slot)
        {
            if (!_pigs.TryGetValue(slot, out PigState pig))
                throw new ArgumentOutOfRangeException(nameof(slot), slot, "Unknown pig slot.");
            return pig;
        }

        private static void ValidateFatigue(double fatigue, string paramName)
        {
            if (double.IsNaN(fatigue) || double.IsInfinity(fatigue) ||
                fatigue < PigFatigueModel.MinFatigue || fatigue > PigFatigueModel.MaxFatigue)
            {
                throw new ArgumentOutOfRangeException(paramName, fatigue,
                    $"Fatigue must be finite and within [{PigFatigueModel.MinFatigue}, {PigFatigueModel.MaxFatigue}].");
            }
        }
    }
}
