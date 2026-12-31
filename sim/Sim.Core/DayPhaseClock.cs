using System;

namespace Sim.Core
{
    public enum DayPhase
    {
        Feeding,
        Inspection,
        Freedom,
        Cleaning,
        FreeTime,
    }

    public readonly struct DayPhaseState
    {
        public DayPhase Phase { get; }

        /// <summary>Ticks until the next scheduled phase, or null during open-ended free time.</summary>
        public long? TicksUntilNextBoundary { get; }

        public bool CanSleep => Phase == DayPhase.FreeTime;

        internal DayPhaseState(DayPhase phase, long? ticksUntilNextBoundary)
        {
            Phase = phase;
            TicksUntilNextBoundary = ticksUntilNextBoundary;
        }
    }

    /// <summary>Immutable day schedule. Queries depend only on elapsed simulation ticks.</summary>
    public sealed class DayPhaseClock
    {
        private readonly long _feedingEnd;
        private readonly long _inspectionEnd;
        private readonly long _freedomEnd;
        private readonly long _cleaningEnd;

        /// <summary>Builds a schedule from four positive durations in simulation ticks.</summary>
        /// <exception cref="ArgumentOutOfRangeException">A duration is zero or negative.</exception>
        /// <exception cref="OverflowException">The total duration exceeds <see cref="long.MaxValue"/>.</exception>
        public DayPhaseClock(long feedingTicks, long inspectionTicks, long freedomTicks, long cleaningTicks)
        {
            if (feedingTicks <= 0) throw new ArgumentOutOfRangeException(nameof(feedingTicks));
            if (inspectionTicks <= 0) throw new ArgumentOutOfRangeException(nameof(inspectionTicks));
            if (freedomTicks <= 0) throw new ArgumentOutOfRangeException(nameof(freedomTicks));
            if (cleaningTicks <= 0) throw new ArgumentOutOfRangeException(nameof(cleaningTicks));

            _feedingEnd = feedingTicks;
            _inspectionEnd = checked(_feedingEnd + inspectionTicks);
            _freedomEnd = checked(_inspectionEnd + freedomTicks);
            _cleaningEnd = checked(_freedomEnd + cleaningTicks);
        }

        /// <summary>Gets the phase at a zero-based tick since the start of the current day.</summary>
        public DayPhaseState GetState(long elapsedTicks)
        {
            if (elapsedTicks < 0) throw new ArgumentOutOfRangeException(nameof(elapsedTicks));

            if (elapsedTicks < _feedingEnd)
                return new DayPhaseState(DayPhase.Feeding, _feedingEnd - elapsedTicks);
            if (elapsedTicks < _inspectionEnd)
                return new DayPhaseState(DayPhase.Inspection, _inspectionEnd - elapsedTicks);
            if (elapsedTicks < _freedomEnd)
                return new DayPhaseState(DayPhase.Freedom, _freedomEnd - elapsedTicks);
            if (elapsedTicks < _cleaningEnd)
                return new DayPhaseState(DayPhase.Cleaning, _cleaningEnd - elapsedTicks);

            return new DayPhaseState(DayPhase.FreeTime, null);
        }

        internal bool HasSameSchedule(DayPhaseClock other) =>
            other != null &&
            _feedingEnd == other._feedingEnd &&
            _inspectionEnd == other._inspectionEnd &&
            _freedomEnd == other._freedomEnd &&
            _cleaningEnd == other._cleaningEnd;
    }
}
