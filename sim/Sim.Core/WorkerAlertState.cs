using System;
using System.Numerics;

namespace Sim.Core
{
    public enum WorkerAlertPhase
    {
        Patrol,
        Suspicion,
        Alert,
        Reset,
    }

    public enum WorkerStimulusKind
    {
        None,
        Heard,
        Seen,
        ConfirmedSight,
    }

    /// <summary>A local stimulus selected and classified by the caller for this tick.</summary>
    public readonly struct WorkerStimulus
    {
        public WorkerStimulus(WorkerStimulusKind kind, Vector3 position)
        {
            if (kind < WorkerStimulusKind.None || kind > WorkerStimulusKind.ConfirmedSight)
                throw new ArgumentOutOfRangeException(nameof(kind));

            Kind = kind;
            Position = position;
        }

        public WorkerStimulusKind Kind { get; }
        public Vector3 Position { get; }
    }

    /// <summary>One worker's local reaction, advanced once per simulation tick.</summary>
    public sealed class WorkerAlertState
    {
        private readonly int _suspicionTicks;
        private readonly int _alertTicks;

        public WorkerAlertState(int suspicionTicks, int alertTicks)
        {
            if (suspicionTicks <= 0) throw new ArgumentOutOfRangeException(nameof(suspicionTicks));
            if (alertTicks <= 0) throw new ArgumentOutOfRangeException(nameof(alertTicks));

            _suspicionTicks = suspicionTicks;
            _alertTicks = alertTicks;
        }

        public WorkerAlertPhase Phase { get; private set; }

        /// <summary>Local reaction target. During Patrol and Reset, navigation supplies the route target.</summary>
        public Vector3? Target { get; private set; }

        /// <summary>Consecutive quiet ticks still required to enter Reset, or zero outside a reaction.</summary>
        public int RemainingTicks { get; private set; }

        /// <summary>
        /// A local stimulus refreshes the reaction window and takes precedence over reaching the route,
        /// except local sound during Alert, which neither moves the target nor extends the alert timer.
        /// Route arrival is used only when the worker is already in Reset.
        /// </summary>
        public void Advance(WorkerStimulus stimulus = default, bool reachedPatrolRoute = false)
        {
            if (stimulus.Kind != WorkerStimulusKind.None
                && !(Phase == WorkerAlertPhase.Alert && stimulus.Kind == WorkerStimulusKind.Heard))
            {
                if (stimulus.Kind == WorkerStimulusKind.ConfirmedSight)
                    Phase = WorkerAlertPhase.Alert;
                else if (Phase != WorkerAlertPhase.Alert)
                    Phase = WorkerAlertPhase.Suspicion;

                Target = stimulus.Position;
                RemainingTicks = Phase == WorkerAlertPhase.Alert ? _alertTicks : _suspicionTicks;
                return;
            }

            if (RemainingTicks > 0)
            {
                RemainingTicks--;
                if (RemainingTicks == 0)
                {
                    Phase = WorkerAlertPhase.Reset;
                    Target = null;
                }
            }
            else if (Phase == WorkerAlertPhase.Reset && reachedPatrolRoute)
            {
                Phase = WorkerAlertPhase.Patrol;
            }
        }
    }
}
