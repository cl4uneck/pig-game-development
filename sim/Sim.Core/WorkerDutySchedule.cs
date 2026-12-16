using System;

namespace Sim.Core
{
    /// <summary>
    /// Immutable planned worker goals, selected by the current day phase.
    /// Movement, completion and distractions are owned by the caller; missed duties are never queued.
    /// </summary>
    public sealed class WorkerDutySchedule
    {
        private readonly DayPhaseClock _clock;
        private readonly string _feedingGoalId;
        private readonly string _inspectionGoalId;
        private readonly string _freedomGoalId;
        private readonly string _cleaningGoalId;
        private readonly string _freeTimeGoalId;

        /// <summary>Assigns a caller-defined goal identifier to each of the five day phases.</summary>
        /// <exception cref="ArgumentNullException">The clock is null.</exception>
        /// <exception cref="ArgumentException">A goal identifier is null, empty or whitespace.</exception>
        public WorkerDutySchedule(DayPhaseClock clock, string feedingGoalId, string inspectionGoalId,
            string freedomGoalId, string cleaningGoalId, string freeTimeGoalId)
        {
            _clock = clock ?? throw new ArgumentNullException(nameof(clock));
            _feedingGoalId = ValidateGoal(feedingGoalId, nameof(feedingGoalId));
            _inspectionGoalId = ValidateGoal(inspectionGoalId, nameof(inspectionGoalId));
            _freedomGoalId = ValidateGoal(freedomGoalId, nameof(freedomGoalId));
            _cleaningGoalId = ValidateGoal(cleaningGoalId, nameof(cleaningGoalId));
            _freeTimeGoalId = ValidateGoal(freeTimeGoalId, nameof(freeTimeGoalId));
        }

        /// <summary>
        /// Gets the planned goal at a zero-based simulation tick since the current day began.
        /// Query again after a distraction to resume the current phase's goal. FreeTime lasts
        /// until the caller starts a new day and resets elapsed ticks; queries never advance time.
        /// </summary>
        public string GetGoal(long elapsedTicks)
        {
            return _clock.GetState(elapsedTicks).Phase switch
            {
                DayPhase.Feeding => _feedingGoalId,
                DayPhase.Inspection => _inspectionGoalId,
                DayPhase.Freedom => _freedomGoalId,
                DayPhase.Cleaning => _cleaningGoalId,
                DayPhase.FreeTime => _freeTimeGoalId,
                _ => throw new InvalidOperationException("Unknown day phase."),
            };
        }

        private static string ValidateGoal(string goalId, string parameter)
        {
            if (string.IsNullOrWhiteSpace(goalId))
                throw new ArgumentException("A goal identifier is required for every phase.", parameter);
            return goalId;
        }
    }
}
