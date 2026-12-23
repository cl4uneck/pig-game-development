using System;

namespace Sim.Core
{
    /// <summary>
    /// Host-side, single-use binding between a run snapshot and a live vote (R24–R26).
    /// Keep the handle while the countdown runs. Any accepted flow transition invalidates it,
    /// including a new run with the same generation and identical serialized state.
    /// </summary>
    public sealed class RunVoteActions
    {
        private readonly RunFlowSnapshot _origin;
        private readonly CoopVoteSession _session;
        private readonly VoteProposal _proposal;
        private readonly long _openedAtTick;
        private readonly long _openedRevision;
        private readonly RunFlowInput _input;
        private bool _closed;

        private RunVoteActions(RunFlowSnapshot origin, CoopVoteSession session, RunFlowInput input)
        {
            _origin = origin;
            _session = session;
            _proposal = session.CurrentProposal;
            _openedAtTick = session.OpenedAtTick;
            _openedRevision = session.OpenedRevision;
            _input = input;
        }

        public static bool TryStart(RunFlowSnapshot current, CoopVoteSession session,
            VoteProposal proposal, out RunVoteActions action)
        {
            if (current == null) throw new ArgumentNullException(nameof(current));
            if (session == null) throw new ArgumentNullException(nameof(session));
            action = null!;

            // Exact event IDs from content/sim/vote.events.json. Sleep and forks have other owners.
            RunFlowInput input;
            if (proposal.Category == VoteCategory.AbandonRun && proposal.TargetId == "abandon_run"
                && RunFlow.IsGameState(current.State))
                input = RunFlowInput.AbandonRunAccepted();
            else if (proposal.Category == VoteCategory.GroupEnding && proposal.TargetId == "group_ending"
                && current.State == RunFlowState.StageDay)
                input = RunFlowInput.GroupEndingAccepted();
            else
                return false;

            if (!session.TryStartVote(proposal)) return false;
            action = new RunVoteActions(current, session, input);
            return true;
        }

        /// <summary>Poll the actual session. Only an unchanged active vote is retryable.</summary>
        public RunFlowStep Apply(RunFlowSnapshot current)
        {
            if (current == null) throw new ArgumentNullException(nameof(current));
            if (!_closed && ReferenceEquals(current, _origin)
                && _session.OpenedRevision == _openedRevision
                && _session.OpenedAtTick == _openedAtTick
                && _session.CurrentProposal.Equals(_proposal))
            {
                if (_session.Status == VoteStatus.Passed)
                {
                    _closed = true;
                    return RunFlow.Apply(current, _input);
                }
                _closed = _session.Status != VoteStatus.Active;
            }
            else
            {
                _closed = true;
            }

            return new RunFlowStep(current, RunFlowRejection.NotAllowedInState, Array.Empty<RunFlowOutput>());
        }
    }
}
