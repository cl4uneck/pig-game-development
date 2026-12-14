using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Outcome of one day-clock step: the crossed boundaries and RunFlow's answer to each.</summary>
    public readonly struct DayPhaseDriverResult
    {
        /// <summary>Snapshot after all boundaries of the step were applied in order.</summary>
        public RunFlowSnapshot Snapshot { get; }

        /// <summary>Boundaries b with from &lt; b &lt;= to, in tick order.</summary>
        public IReadOnlyList<DayPhaseEdge> Edges { get; }

        /// <summary>RunFlow's answer for each edge, same order and length as <see cref="Edges"/>, kept as is.</summary>
        public IReadOnlyList<RunFlowStep> Steps { get; }

        internal DayPhaseDriverResult(RunFlowSnapshot snapshot, IReadOnlyList<DayPhaseEdge> edges,
            IReadOnlyList<RunFlowStep> steps)
        {
            Snapshot = snapshot;
            Edges = edges;
            Steps = steps;
        }
    }

    /// <summary>
    /// Pure glue between <see cref="DayPhaseEdges"/> and <see cref="RunFlow"/>: for a tick step (from, to]
    /// of one day it feeds <see cref="RunFlowInput.PhaseBoundary"/> per crossed boundary, in order.
    /// Ticks count from the start of the day; the caller resets them after SaveWritten.
    /// </summary>
    public static class DayPhaseDriver
    {
        /// <exception cref="ArgumentNullException">clock or snapshot is null.</exception>
        /// <exception cref="ArgumentOutOfRangeException">A tick is negative, or the interval runs backwards.</exception>
        public static DayPhaseDriverResult Step(DayPhaseClock clock, RunFlowSnapshot snapshot,
            long fromExclusive, long toInclusive)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));

            var edges = DayPhaseEdges.Collect(clock, fromExclusive, toInclusive);
            var steps = new List<RunFlowStep>(edges.Count);
            var current = snapshot;
            for (int i = 0; i < edges.Count; i++)
            {
                // Rejections (any state where RunFlow refuses a boundary) leave the snapshot unchanged.
                var step = RunFlow.Apply(current, RunFlowInput.PhaseBoundary(edges[i].To));
                steps.Add(step);
                current = step.Snapshot;
            }

            return new DayPhaseDriverResult(current, edges, steps);
        }
    }
}
