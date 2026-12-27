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

        /// <summary>RunFlow steps attempted in order, including any rejection.</summary>
        public IReadOnlyList<RunFlowStep> FlowSteps { get; }

        /// <summary>Accepted outcome. RunEnded is true only on the tick that ended the run.</summary>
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
        private RunFlowSnapshot? _terminal;

        public LitterRunEnd(PlayerLifecycle lifecycle)
        {
            _lifecycle = lifecycle ?? throw new ArgumentNullException(nameof(lifecycle));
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
            IReadOnlyCollection<PlayerLifecycle.Player> players = _lifecycle.Players;
            var participants = new RunParticipant[players.Count];
            int i = 0;
            foreach (PlayerLifecycle.Player player in players)
            {
                // Auto-selection reserves a living sibling before controller binding can be retried.
                bool reserved = player.State == PlayerLifecycleState.ChoosingSibling &&
                    player.PendingAutomaticPigId is int pigId &&
                    _lifecycle.Litter.GetSibling(pigId) is { IsAlive: true } pig &&
                    pig.ControllerPeerId == player.PeerId;
                participants[i++] = reserved ? RunParticipant.Alive : ToParticipant(player.State);
            }
            return participants;
        }

        /// <summary>
        /// Evaluates the run end after all tick transitions. Set <paramref name="escaped"/> when
        /// the ending completes. For a personal escape, pass the successful <paramref name="escapeCommit"/>
        /// and its exact Snapshot as flow. Only a group ending needs no crossing. The host retains
        /// the run's EscapeAttemptCommit for saving and deduplication (R24, R30).
        /// </summary>
        public LitterRunEndStep Step(RunFlowSnapshot flow, bool escaped = false,
            bool abandonRunAccepted = false, bool hostExited = false,
            EscapeAttemptCommitResult? escapeCommit = null)
        {
            if (flow == null) throw new ArgumentNullException(nameof(flow));

            // Remember terminal snapshots even when supplied by the host. Session closure is final,
            // including when a stale pre-exit tick is replayed without the hostExited flag.
            if (flow.State == RunFlowState.SessionClosed ||
                (_terminal == null && flow.State == RunFlowState.RunEnded))
                CloseControl(flow);

            if (_terminal != null && (!hostExited || _terminal.State == RunFlowState.SessionClosed))
                return new LitterRunEndStep(_terminal, NoSteps, new RunEndResult(_terminal.EndReason, false));

            if (hostExited)
            {
                RunFlowStep exit = RunFlow.Apply(_terminal ?? flow, RunFlowInput.HostExited());
                CloseControl(exit.Snapshot);
                return new LitterRunEndStep(exit.Snapshot, new[] { exit },
                    new RunEndResult(exit.Snapshot.EndReason, false));
            }

            // Commit owns both crossing and resolution. A completion signal cannot roll an
            // attempt, replay EndingStarted, or promote a stale/duplicate result to a win.
            bool completed = escaped && flow.State == RunFlowState.Ending &&
                (flow.GroupEnding ? escapeCommit == null :
                    escapeCommit?.Attempt?.Outcome == EscapeAttemptOutcome.Escaped &&
                    ReferenceEquals(escapeCommit.Snapshot, flow));
            RunEndResult end = RunEndEvaluator.Evaluate(BuildParticipants(), _lifecycle.Litter.FreeSiblingCount,
                completed, abandonRunAccepted);
            if (!end.RunEnded) return new LitterRunEndStep(flow, NoSteps, end);

            RunFlowInput input = end.Reason switch
            {
                RunEndReason.Escaped => RunFlowInput.EndingCompleted(),
                RunEndReason.Abandoned => RunFlowInput.AbandonRunAccepted(),
                RunEndReason.AllDead => RunFlowInput.AllPigsDeadPoolEmpty(),
                _ => throw new InvalidOperationException("Unknown run end reason.")
            };
            RunFlowStep step = RunFlow.Apply(flow, input);
            if (!step.Accepted) return new LitterRunEndStep(flow, new[] { step }, default);

            CloseControl(step.Snapshot);
            return new LitterRunEndStep(step.Snapshot, new[] { step }, end);
        }

        private void CloseControl(RunFlowSnapshot terminal)
        {
            if (_terminal == null) _lifecycle.EndRun();
            _terminal = terminal;
        }
    }
}
