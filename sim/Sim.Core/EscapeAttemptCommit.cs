using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>One immutable capture of the accepted IDs and the position after the last resolution.</summary>
    internal sealed class EscapeAttemptHistory : ReadOnlyCollection<long>
    {
        internal ulong? Position { get; }

        internal EscapeAttemptHistory(IList<long> ids, ulong? position) : base(ids) => Position = position;
    }

    /// <summary>The host snapshot and the RunFlow steps to publish in boundary, then resolution order.</summary>
    public sealed class EscapeAttemptCommitResult
    {
        // Replay can recreate the result object. Keep the host's attempt ID internal.
        internal long AttemptId { get; }
        public RunFlowSnapshot Snapshot { get; }

        /// <summary>Null for a duplicate. On rejection this step carries the RunFlow rejection.</summary>
        public RunFlowStep? BoundaryStep { get; }

        public RunFlowStep? ResolutionStep { get; }
        public EscapeAttemptResult? Attempt { get; }
        public bool IsDuplicate => !BoundaryStep.HasValue;

        internal EscapeAttemptCommitResult(long attemptId, RunFlowSnapshot snapshot, RunFlowStep? boundaryStep = null,
            RunFlowStep? resolutionStep = null, EscapeAttemptResult? attempt = null)
        {
            AttemptId = attemptId;
            Snapshot = snapshot;
            BoundaryStep = boundaryStep;
            ResolutionStep = resolutionStep;
            Attempt = attempt;
        }
    }

    /// <summary>
    /// Commits R30 boundary crossings on the authoritative simulation thread. Keep one instance per run
    /// with the host's RNG streams, and supply the latest snapshot on each call.
    /// </summary>
    public sealed class EscapeAttemptCommit
    {
        private readonly RngStreams _streams;
        private readonly RunScoringCalculator _scoring;
        private readonly HashSet<long> _committedAttempts = new HashSet<long>();
        private ulong? _committedPosition;

        public EscapeAttemptCommit(RngStreams streams, RunScoringCalculator? scoring = null)
        {
            _streams = streams ?? throw new ArgumentNullException(nameof(streams));
            _scoring = scoring ?? new RunScoringCalculator();
        }

        private EscapeAttemptCommit(RngStreams streams, RunScoringCalculator? scoring,
            EscapeRunSnapshot snapshot) : this(streams, scoring)
        {
            foreach (long attemptId in snapshot.CommittedAttemptIds) _committedAttempts.Add(attemptId);
            _committedPosition = snapshot.CommittedPosition;
        }

        /// <summary>Accepted attempt IDs in ascending order, matching the set saved in <see cref="EscapeRunSnapshot"/>.</summary>
        public IReadOnlyList<long> CommittedAttemptIds
        {
            get
            {
                var ids = new List<long>(_committedAttempts);
                ids.Sort();
                return new EscapeAttemptHistory(ids, _committedPosition);
            }
        }

        /// <summary>Binds a commit to the restored world's RNG streams with the saved attempt IDs.</summary>
        public static EscapeAttemptCommit Restore(SimWorldState world, EscapeRunSnapshot snapshot,
            RunScoringCalculator? scoring = null)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (world.Rng == null)
                throw new ArgumentException("Restored world has no shared RNG streams.", nameof(world));
            if (!snapshot.MatchesPosition(world.Rng))
                throw new ArgumentException("Escape RNG does not match the saved attempts.", nameof(snapshot));
            return new EscapeAttemptCommit(world.Rng, scoring, snapshot);
        }

        /// <summary>Use the same attempt ID for redelivery and a fresh ID for each new crossing.</summary>
        public EscapeAttemptCommitResult Commit(RunFlowSnapshot snapshot, long attemptId)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (_committedAttempts.Contains(attemptId))
                return new EscapeAttemptCommitResult(attemptId, snapshot);

            var boundary = RunFlow.Apply(snapshot, RunFlowInput.FarmBoundaryCrossed());
            if (!boundary.Accepted)
                return new EscapeAttemptCommitResult(attemptId, snapshot, boundary);

            var rng = _streams.Get(RunScoringCalculator.DefaultEscapeStreamName);
            ulong previousRngState = rng.State;
            // Once attempts start, only this commit may advance the run's escape stream.
            // PCG states are not ordered. Require exact continuity before consuming any draws.
            if (_committedPosition.HasValue && previousRngState != _committedPosition.Value)
                throw new InvalidOperationException("Escape RNG changed since the last committed position.");
            try
            {
                var inProgress = boundary.Snapshot;
                var attempt = _scoring.ResolveEscapeAttempt(inProgress.Stage, inProgress.Wariness, rng);
                var resolution = RunFlow.Apply(inProgress, RunFlowInput.EscapeResolved(attempt.Outcome));
                var result = new EscapeAttemptCommitResult(attemptId, resolution.Snapshot, boundary, resolution, attempt);
                _committedAttempts.Add(attemptId);
                _committedPosition = rng.State;
                return result;
            }
            catch
            {
                rng.Restore(previousRngState);
                throw;
            }
        }
    }
}
