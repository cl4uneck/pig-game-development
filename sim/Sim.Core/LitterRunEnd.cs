#nullable enable

using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of one <see cref="LitterRunEnd.Step"/> call at the end of a tick.</summary>
    public readonly struct LitterRunEndStep
    {
        /// <summary>The flow snapshot after this step, or the input snapshot when nothing changed.</summary>
        public RunFlowSnapshot Flow { get; }

        /// <summary>RunFlow steps attempted in order; empty when the run is still running.</summary>
        public IReadOnlyList<RunFlowStep> FlowSteps { get; }

        /// <summary>RunEndEvaluator result; RunEnded is true only on the tick that entered the terminal state.</summary>
        public RunEndResult EndResult { get; }

        public RunEndReason? Reason => EndResult.Reason;
        public bool RunEnded => EndResult.RunEnded;

        internal LitterRunEndStep(RunFlowSnapshot flow, IReadOnlyList<RunFlowStep> flowSteps, RunEndResult endResult)
        {
            Flow = flow;
            FlowSteps = flowSteps;
            EndResult = endResult;
        }
    }

    /// <summary>
    /// Connects player lifecycle and litter exhaustion to the host run flow at the end of a tick
    /// (killtest-spec R21-R24, section 4). Keep one instance per run. Pass the current
    /// <see cref="RunFlowSnapshot"/> on every call and keep the returned <see cref="LitterRunEndStep.Flow"/>.
    /// </summary>
    public sealed class LitterRunEnd
    {
        private static readonly IReadOnlyList<RunFlowStep> NoSteps = Array.Empty<RunFlowStep>();
        private readonly PlayerLifecycle _lifecycle;
        private readonly LitterRelayState _litter;
        private readonly PlayerLifecycle.Player[] _players;
        private RunEndReason? _previousReason;
        private RunFlowSnapshot? _endedFlow;

        public LitterRunEnd(PlayerLifecycle lifecycle, LitterRelayState litter,
            IEnumerable<PlayerLifecycle.Player> players)
        {
            _lifecycle = lifecycle ?? throw new ArgumentNullException(nameof(lifecycle));
            _litter = litter ?? throw new ArgumentNullException(nameof(litter));
            if (players == null) throw new ArgumentNullException(nameof(players));

            var ordered = new List<PlayerLifecycle.Player>();
            foreach (PlayerLifecycle.Player player in players)
            {
                if (player == null)
                    throw new ArgumentException("Players cannot contain null.", nameof(players));
                ordered.Add(player);
            }
            ordered.Sort((a, b) => a.PlayerSlot.CompareTo(b.PlayerSlot));
            _players = ordered.ToArray();
        }

        /// <summary>
        /// Maps a player's real lifecycle state to a RunEndEvaluator participant. Players who have not
        /// entered the run (Lobby) or have left it (AwayFromSession) are NPCs and never count as players.
        /// </summary>
        public static RunParticipant ToParticipant(PlayerLifecycleState state)
        {
            switch (state)
            {
                case PlayerLifecycleState.Controlling:
                    return RunParticipant.Alive;
                case PlayerLifecycleState.ChoosingSibling:
                case PlayerLifecycleState.DeathClip:
                    return RunParticipant.Dead;
                case PlayerLifecycleState.Eliminated:
                case PlayerLifecycleState.RunEndTag:
                    return RunParticipant.Eliminated;
                case PlayerLifecycleState.Lobby:
                case PlayerLifecycleState.AwayFromSession:
                    return RunParticipant.Npc;
                default:
                    throw new ArgumentOutOfRangeException(nameof(state), state, "Unknown player lifecycle state.");
            }
        }

        /// <summary>Current RunEndEvaluator input built from the registered players, ordered by slot.</summary>
        public RunParticipant[] BuildParticipants()
        {
            var participants = new RunParticipant[_players.Length];
            for (int i = 0; i < _players.Length; i++)
            {
                participants[i] = ToParticipant(_players[i].State);
            }
            return participants;
        }

        /// <summary>
        /// Evaluates the run end after all tick transitions. Pass <paramref name="escaped"/> when a
        /// successful escape outcome is ready to complete, <paramref name="abandonRunAccepted"/> for an
        /// accepted abandon_run vote, and <paramref name="hostExited"/> for host exit (R22). Same-tick
        /// priority stays with RunEndEvaluator: escape, abandonment, then exhausted litter.
        /// </summary>
        public LitterRunEndStep Step(RunFlowSnapshot flow, bool escaped = false,
            bool abandonRunAccepted = false, bool hostExited = false)
        {
            if (flow == null) throw new ArgumentNullException(nameof(flow));

            // Host exit closes the session without a run-end outcome, even if the litter is exhausted.
            if (hostExited)
            {
                RunFlowStep exitStep = RunFlow.Apply(flow, RunFlowInput.HostExited());
                _lifecycle.EndRun();
                return new LitterRunEndStep(exitStep.Snapshot, new[] { exitStep }, default);
            }

            // Repeated ticks after this instance ended the run stay idempotent, even with a stale snapshot.
            if (_previousReason.HasValue && flow.State != RunFlowState.RunEnded &&
                flow.State != RunFlowState.SessionClosed)
            {
                _lifecycle.EndRun();
                return new LitterRunEndStep(_endedFlow ?? flow, NoSteps,
                    new RunEndResult(_previousReason, false));
            }

            if (flow.State == RunFlowState.RunEnded)
            {
                _lifecycle.EndRun();
                RunEndReason? existing = _previousReason ?? flow.EndReason;
                if (!existing.HasValue) return new LitterRunEndStep(flow, NoSteps, default);
                _previousReason = existing;
                _endedFlow ??= flow;
                return new LitterRunEndStep(flow, NoSteps, new RunEndResult(existing, false));
            }

            if (flow.State == RunFlowState.SessionClosed)
            {
                _lifecycle.EndRun();
                return new LitterRunEndStep(flow, NoSteps,
                    _previousReason.HasValue ? new RunEndResult(_previousReason, false) : default);
            }

            RunEndResult end = RunEndEvaluator.Evaluate(BuildParticipants(), _litter.FreeSiblingCount,
                escaped, abandonRunAccepted, _previousReason);
            if (!end.RunEnded)
            {
                return new LitterRunEndStep(flow, NoSteps, end);
            }

            var steps = new List<RunFlowStep>(2);
            RunFlowSnapshot current = flow;
            RunFlowStep step;
            switch (end.Reason!.Value)
            {
                case RunEndReason.Escaped:
                    if (current.State == RunFlowState.EscapeAttempt)
                    {
                        step = RunFlow.Apply(current, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped));
                        steps.Add(step);
                        if (!step.Accepted)
                            return new LitterRunEndStep(flow, steps, new RunEndResult(end.Reason, false));
                        current = step.Snapshot;
                    }
                    step = RunFlow.Apply(current, RunFlowInput.EndingCompleted());
                    steps.Add(step);
                    if (!step.Accepted)
                        return new LitterRunEndStep(flow, steps, new RunEndResult(end.Reason, false));
                    current = step.Snapshot;
                    break;
                case RunEndReason.Abandoned:
                    step = RunFlow.Apply(current, RunFlowInput.AbandonRunAccepted());
                    steps.Add(step);
                    if (!step.Accepted)
                        return new LitterRunEndStep(flow, steps, new RunEndResult(end.Reason, false));
                    current = step.Snapshot;
                    break;
                case RunEndReason.AllDead:
                    step = RunFlow.Apply(current, RunFlowInput.AllPigsDeadPoolEmpty());
                    steps.Add(step);
                    if (!step.Accepted)
                        return new LitterRunEndStep(flow, steps, new RunEndResult(end.Reason, false));
                    current = step.Snapshot;
                    break;
                default:
                    throw new ArgumentOutOfRangeException(nameof(flow), end.Reason, "Unknown run end reason.");
            }

            _previousReason = end.Reason;
            _endedFlow = current;
            _lifecycle.EndRun();
            return new LitterRunEndStep(current, steps, end);
        }
    }
}
