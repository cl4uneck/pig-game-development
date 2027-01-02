using System;
using System.Buffers.Binary;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Immutable next-morning data for the host to include in RunSave.</summary>
    public sealed class NightSave
    {
        public long Attempt { get; }
        public int Day { get; }
        public DayPhase Phase => DayPhase.Feeding;
        public IReadOnlyList<double> Fatigue { get; }
        // Delivery identity belongs to this transition only, never to the save format or hash.
        internal long? LastSleepVoteTick { get; }

        internal NightSave(long attempt, int day, IReadOnlyList<double> fatigue, double recovery, long? sleepVoteTick)
        {
            Attempt = attempt;
            Day = day;
            LastSleepVoteTick = sleepVoteTick;
            var recovered = new double[fatigue.Count];
            for (int i = 0; i < recovered.Length; i++)
            {
                double value = fatigue[i];
                if (double.IsNaN(value) || value < 0 || value > PigFatigueModel.MaxFatigue)
                    throw new ArgumentOutOfRangeException(nameof(fatigue));

                recovered[i] = Math.Max(0, value - recovery);
            }
            Fatigue = Array.AsReadOnly(recovered);
        }

        /// <summary>Hashes game data in participant order, independent of write retries.</summary>
        public ulong ComputeHash()
        {
            Span<byte> bytes = stackalloc byte[8];
            BinaryPrimitives.WriteInt32LittleEndian(bytes, Day);
            BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(4), (int)Phase);
            ulong hash = StableHash.Fnv1a64(bytes);
            foreach (double value in Fatigue)
            {
                BinaryPrimitives.WriteInt64LittleEndian(bytes, BitConverter.DoubleToInt64Bits(value));
                hash = StableHash.Fnv1a64(bytes, hash);
            }
            return hash;
        }
    }

    /// <summary>R14-R17. The host writes Pending and reports the result via CompleteWrite.</summary>
    public sealed class NightSaveTransition
    {
        public const string SleepVoteTarget = "sleep";

        private readonly bool _isCoop;
        private readonly DayPhaseClock _clock;
        private readonly double _recovery;
        private long _attempt;

        internal double Recovery => _recovery;

        internal bool IsCoop => _isCoop;

        internal DayPhaseClock Clock => _clock;
        public int Day { get; private set; }
        public NightSave? Pending { get; private set; }

        /// <summary>Last successfully written morning, unchanged on failure.</summary>
        public NightSave? Confirmed { get; private set; }

        public NightSaveTransition(int day, bool isCoop, DayPhaseClock? clock = null,
            double recovery = PigFatigueModel.SleepRecovery)
        {
            if (day < 0) throw new ArgumentOutOfRangeException(nameof(day));
            if (double.IsNaN(recovery) || double.IsInfinity(recovery) || recovery < 0)
                throw new ArgumentOutOfRangeException(nameof(recovery));

            Day = day;
            _isCoop = isCoop;
            _clock = clock ?? new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz,
                240 * SimTick.Hz, 90 * SimTick.Hz);
            _recovery = recovery;
        }

        /// <summary>
        /// Supply current-day ticks and all participating pigs in stable slot order, including abstainers.
        /// In coop the caller forwards the current sleep vote. OpenedAtTick uses the host's
        /// increasing run clock, not the current-day clock. Only a true return requests a write.
        /// </summary>
        public bool TrySleep(long elapsedTicks, IReadOnlyList<double> fatigue,
            VoteSnapshot? vote = null, bool wantsSleep = true)
        {
            if (Pending != null || !wantsSleep || !_clock.GetState(elapsedTicks).CanSleep)
                return false;
            // Roster changes can alter a passed vote's counts. Only a successful
            // CompleteWrite promotes its opening tick from Pending to Confirmed.
            long? sleepVoteTick = Confirmed?.LastSleepVoteTick;
            if (vote.HasValue && vote.Value.Status == VoteStatus.Passed &&
                vote.Value.Proposal.TargetId == SleepVoteTarget && vote.Value.YesCount >= 1)
            {
                if (vote.Value.OpenedAtTick <= sleepVoteTick) return false;
                sleepVoteTick = vote.Value.OpenedAtTick;
            }
            else if (_isCoop) return false;

            if (fatigue == null) throw new ArgumentNullException(nameof(fatigue));
            if (fatigue.Count == 0) throw new ArgumentException("No participating pigs.", nameof(fatigue));

            Pending = new NightSave(checked(_attempt + 1), checked(Day + 1), fatigue, _recovery, sleepVoteTick);
            _attempt = Pending.Attempt;
            return true;
        }

        /// <summary>Returns whether this result matched the pending request, even for a failed write.</summary>
        public bool CompleteWrite(long attempt, bool success)
        {
            if (Pending == null || Pending.Attempt != attempt) return false;

            if (success)
            {
                Confirmed = Pending;
                Day = Pending.Day;
            }
            Pending = null;
            return true;
        }
    }
}
