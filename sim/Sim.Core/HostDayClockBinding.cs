using System;

namespace Sim.Core
{
    /// <summary>Binds day_cycle timings and tick-stamped pause inputs to the host clock (R13, R27).</summary>
    public static class HostDayClockBinding
    {
        /// <summary>
        /// Starts a host clock at tick zero using day_cycle.phases_seconds values.
        /// A supplied vote session must also be at tick zero and advanced only by this clock.
        /// Each duration is rounded down to whole simulation ticks before accumulating boundaries.
        /// </summary>
        public static HostDayClock FromPhaseSeconds(
            double feedingSeconds, double inspectionSeconds, double freedomSeconds, double cleaningSeconds,
            RunFlowSnapshot initialFlow, CoopVoteSession? voteSession = null)
        {
            if (initialFlow == null) throw new ArgumentNullException(nameof(initialFlow));
            var schedule = new DayPhaseClock(
                DurationTicks(feedingSeconds, nameof(feedingSeconds)),
                DurationTicks(inspectionSeconds, nameof(inspectionSeconds)),
                DurationTicks(freedomSeconds, nameof(freedomSeconds)),
                DurationTicks(cleaningSeconds, nameof(cleaningSeconds)));
            return new HostDayClock(schedule, initialFlow: initialFlow, voteSession: voteSession);
        }

        /// <summary>
        /// Input.Tick identifies the total host tick before the step, including during solo pause.
        /// HostDayClock applies PausePolicy once and drives votes and DayPhaseDriver for the same interval.
        /// </summary>
        public static HostDayClockStepResult Step(this HostDayClock clock, PauseInput input, long ticks = 1)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (input.Tick != clock.TotalTicks)
                throw new ArgumentException("Pause input must match the current host tick.", nameof(input));

            return clock.Step(input.Mode, input.OverlayOpen, ticks);
        }

        /// <summary>
        /// Advances the host and records farm events from the first running step of each day.
        /// Reuse the same ledger across steps. For a vote owned by another coordinator, construct
        /// the clock without a vote session and pass e.g. tick => fork.Step(tick). The owner
        /// receives the absolute tick once per advancing step, never on pause or a zero-tick poll.
        /// Read that vote from its owner. Its errors propagate after the host step has committed.
        /// </summary>
        public static HostDayClockStepResult StepAndCommit(
            this HostDayClock clock, PauseInput input, PhaseEventCommit events, string stage, int playerCount,
            long ticks = 1, Action<long>? advanceVoteOwner = null)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (events == null) throw new ArgumentNullException(nameof(events));
            if (string.IsNullOrEmpty(stage)) throw new ArgumentException("Stage must be non-empty.", nameof(stage));
            if (clock.VoteSession != null && advanceVoteOwner != null)
                throw new InvalidOperationException("Choose either the clock or an external vote owner.");

            bool running = HostDayClock.IsDayClockRunningState(clock.Flow.State);
            bool startsDay = running && clock.ElapsedDayTicks == 0;
            if (running && !startsDay && events.Day != clock.Flow.Day)
                throw new InvalidOperationException("The event ledger must be open for the current day.");

            var step = clock.Step(input, ticks);
            if (step.AdvancedTicks == 0) return step;

            var mode = input.Mode == PlayMode.Solo ? StageEventPlayMode.Solo : StageEventPlayMode.Coop;
            if (startsDay)
                events.BeginDay(step.Flow.Day, input.Tick, stage, playerCount, mode);
            events.Commit(step, stage, playerCount, mode);
            advanceVoteOwner?.Invoke(step.TotalTicks);
            return step;
        }

        private static long DurationTicks(double seconds, string name)
        {
            // Reject non-finite and out-of-range values before SimTick's floating-point cast.
            double ticks = seconds * SimTick.Hz;
            if (!(ticks >= 1 && ticks < (double)long.MaxValue))
                throw new ArgumentOutOfRangeException(name);
            return SimTick.FromSeconds(seconds);
        }
    }
}
