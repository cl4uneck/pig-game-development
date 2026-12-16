using System;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>Result of one worker step: the phase, the route goal of the day phase and the local reaction target.</summary>
    public readonly struct WorkerStepResult
    {
        public WorkerStepResult(WorkerAlertPhase phase, string scheduleGoalId, Vector3? reactionTarget, bool seesPig)
        {
            Phase = phase;
            ScheduleGoalId = scheduleGoalId;
            ReactionTarget = reactionTarget;
            SeesPig = seesPig;
        }

        public WorkerAlertPhase Phase { get; }

        /// <summary>Goal of the current day phase; the route to follow in Patrol and Reset.</summary>
        public string ScheduleGoalId { get; }

        /// <summary>Position to move to during Suspicion and Alert; null otherwise.</summary>
        public Vector3? ReactionTarget { get; }

        /// <summary>True when this tick had a visual contact.</summary>
        public bool SeesPig { get; }

        /// <summary>True when the worker is following the schedule rather than reacting.</summary>
        public bool FollowsSchedule => ReactionTarget == null;
    }

    /// <summary>
    /// One worker's per-tick step: line-of-sight and sector (WorkerSight) plus an audible position
    /// feed WorkerAlertState, while WorkerDutySchedule supplies the route goal of the current day phase.
    /// Thresholds are constructor parameters. Party composition is not an input, so a guest leaving
    /// cannot reset the state (FSM-08); only the caller-supplied stimuli do.
    /// </summary>
    public sealed class WorkerController
    {
        private readonly WorkerDutySchedule _schedule;
        private readonly WorkerAlertState _alert;
        private readonly float _maxDistance;
        private readonly float _halfAngleDegrees;
        private bool _inContact;

        /// <exception cref="ArgumentNullException">Schedule or alert state is null.</exception>
        public WorkerController(WorkerDutySchedule schedule, WorkerAlertState alert,
            float maxDistance, float halfAngleDegrees)
        {
            _schedule = schedule ?? throw new ArgumentNullException(nameof(schedule));
            _alert = alert ?? throw new ArgumentNullException(nameof(alert));
            if (!float.IsFinite(maxDistance) || maxDistance < 0)
                throw new ArgumentOutOfRangeException(nameof(maxDistance));
            if (!(halfAngleDegrees >= 0 && halfAngleDegrees <= 180))
                throw new ArgumentOutOfRangeException(nameof(halfAngleDegrees));
            _maxDistance = maxDistance;
            _halfAngleDegrees = halfAngleDegrees;
        }

        public WorkerAlertPhase Phase => _alert.Phase;

        /// <summary>Number of separate uninterrupted visual contacts; one continuous contact is one episode.</summary>
        public int ContactEpisodes { get; private set; }

        /// <summary>
        /// Advances the worker by one tick. A visible body point wins over a heard position;
        /// a heard position without line of sight leads to the sound location (Suspicion).
        /// </summary>
        /// <param name="elapsedTicks">Zero-based ticks since the current day began.</param>
        /// <param name="contactPosition">Where the worker goes when a pig is seen.</param>
        /// <param name="heardPosition">Location of a local sound this tick, if any.</param>
        /// <param name="reachedPatrolRoute">The worker has rejoined the route of the current phase.</param>
        public WorkerStepResult Step(long elapsedTicks, IWorldQuery world, Vector3 eye, Vector3 forward,
            ReadOnlySpan<Vector3> bodyPoints, Vector3 contactPosition, Vector3? heardPosition = null,
            bool reachedPatrolRoute = false)
        {
            bool sees = WorkerSight.CanSee(world, eye, forward, _maxDistance, _halfAngleDegrees, bodyPoints);
            if (sees && !_inContact)
                ContactEpisodes++;
            _inContact = sees;

            WorkerStimulus stimulus = sees
                ? new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, contactPosition)
                : heardPosition.HasValue
                    ? new WorkerStimulus(WorkerStimulusKind.Heard, heardPosition.Value)
                    : default;

            _alert.Advance(stimulus, reachedPatrolRoute);

            bool reacting = _alert.Phase == WorkerAlertPhase.Suspicion || _alert.Phase == WorkerAlertPhase.Alert;
            return new WorkerStepResult(_alert.Phase, _schedule.GetGoal(elapsedTicks),
                reacting ? _alert.Target : null, sees);
        }
    }
}
