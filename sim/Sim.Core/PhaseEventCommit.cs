using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>One phase boundary committed by <see cref="PhaseEventCommit"/> and the farm event it started, if any.</summary>
    public readonly struct PhaseEventStart : IEquatable<PhaseEventStart>
    {
        /// <summary>Day the boundary belongs to.</summary>
        public int Day { get; }

        /// <summary>Phase that begins at the boundary.</summary>
        public DayPhase Phase { get; }

        /// <summary>Phase id passed to <see cref="StageEventScheduler"/> (see <see cref="PhaseEventCommit.PhaseId"/>).</summary>
        public string PhaseId { get; }

        /// <summary>Boundary tick since the start of the day.</summary>
        public long DayTick { get; }

        /// <summary>Absolute simulation tick of the boundary; the event starts exactly here.</summary>
        public long Tick { get; }

        /// <summary>Started event, or null when nothing was eligible at the boundary (missed for this day).</summary>
        public StageEventDefinition? Event { get; }

        public bool Started => Event != null;

        internal PhaseEventStart(int day, DayPhase phase, string phaseId, long dayTick, long tick, StageEventDefinition? started)
        {
            Day = day;
            Phase = phase;
            PhaseId = phaseId;
            DayTick = dayTick;
            Tick = tick;
            Event = started;
        }

        public bool Equals(PhaseEventStart other) =>
            Day == other.Day && Phase == other.Phase && DayTick == other.DayTick && Tick == other.Tick &&
            StringComparer.Ordinal.Equals(Event?.Id, other.Event?.Id);

        public override bool Equals(object obj) => obj is PhaseEventStart other && Equals(other);

        public override int GetHashCode() =>
            unchecked((int)StableHash.Mix64(StableHash.Mix64(StableHash.Mix64((ulong)Day) ^ (ulong)(int)Phase) ^ (ulong)Tick));

        public override string ToString() =>
            $"day {Day} {PhaseId}@{Tick} -> {(Event == null ? "none" : Event.Id)}";
    }

    /// <summary>
    /// Host-side glue between day-phase boundaries and <see cref="StageEventScheduler"/> (R13, ADR-003 §3).
    /// Every boundary of the current day asks the scheduler exactly once, at the boundary tick, with the day,
    /// phase, stage and party size; the answer follows the scheduler's SelectionMode and weights.
    /// The start does not wait for player actions. A boundary that was already committed this day, whether it
    /// started an event or found none, is never asked again on a later tick of the same day, and later phases
    /// exclude IDs already started today before selection. Only <see cref="BeginDay"/> opens a new day.
    /// </summary>
    public sealed class PhaseEventCommit
    {
        /// <summary>Condition variable with the current day (event.schema.json).</summary>
        public const string DayVariable = "run.day";

        /// <summary>Condition variable with the number of players (event.schema.json).</summary>
        public const string PlayersVariable = "run.players";

        private const int PhaseCount = 5;

        private readonly StageEventScheduler _scheduler;
        private readonly Func<string, object?>? _variables;
        private readonly bool[] _committed = new bool[PhaseCount];
        private readonly List<PhaseEventStart> _dayLog = new List<PhaseEventStart>(PhaseCount);

        private int _day;
        private long _dayBeginTick;
        private bool _dayOpen;

        /// <param name="scheduler">Scheduler with the registered stage events; owned by the host.</param>
        /// <param name="variables">
        /// Optional resolver for other condition variables (farm.*, herd.*, player.*). <see cref="DayVariable"/>
        /// and <see cref="PlayersVariable"/> are always answered from the commit context.
        /// </param>
        public PhaseEventCommit(StageEventScheduler scheduler, Func<string, object?>? variables = null)
        {
            _scheduler = scheduler ?? throw new ArgumentNullException(nameof(scheduler));
            _variables = variables;
        }

        /// <summary>Current day, or 0 before the first <see cref="BeginDay"/>.</summary>
        public int Day => _dayOpen ? _day : 0;

        /// <summary>Boundaries committed for the current day, in commit order.</summary>
        public IReadOnlyList<PhaseEventStart> DayLog => _dayLog;

        /// <summary>Maps a day phase to the phase id used by event data (event.schema.json time_of_day).</summary>
        /// <remarks>FreeTime has no event phase in the schema; it maps to "free_time", which no data event lists.</remarks>
        public static string PhaseId(DayPhase phase)
        {
            switch (phase)
            {
                case DayPhase.Feeding: return "feeding";
                case DayPhase.Inspection: return "inspection";
                case DayPhase.Freedom: return "free_window";
                case DayPhase.Cleaning: return "cleaning";
                case DayPhase.FreeTime: return "free_time";
                default: throw new ArgumentOutOfRangeException(nameof(phase));
            }
        }

        /// <summary>True when the boundary into <paramref name="phase"/> was already committed this day.</summary>
        public bool IsCommitted(DayPhase phase)
        {
            int index = (int)phase;
            if (index < 0 || index >= PhaseCount) throw new ArgumentOutOfRangeException(nameof(phase));
            return _dayOpen && _committed[index];
        }

        /// <summary>
        /// Opens a new day: resets per-day scheduler counters and the boundary ledger, then commits the
        /// night-to-feeding boundary at day tick 0 (absolute tick <paramref name="dayStartTick"/>).
        /// Repeating the call for the open day at the same tick is a no-op and returns null, so the
        /// feeding boundary is not asked twice. A new litter that restarts the day number begins at a later tick
        /// and therefore opens a new day.
        /// </summary>
        /// <returns>The committed feeding boundary, or null when this day was already begun at this tick.</returns>
        /// <exception cref="ArgumentOutOfRangeException">day is below 1, or dayStartTick is negative.</exception>
        public PhaseEventStart? BeginDay(int day, long dayStartTick, string stage, int playerCount, StageEventPlayMode playMode)
        {
            if (day < 1) throw new ArgumentOutOfRangeException(nameof(day));
            if (dayStartTick < 0) throw new ArgumentOutOfRangeException(nameof(dayStartTick));
            ValidateParty(stage, playMode);
            if (_dayOpen && day == _day && dayStartTick == _dayBeginTick) return null;

            _scheduler.OnNewDay();
            Array.Clear(_committed, 0, _committed.Length);
            _dayLog.Clear();
            _day = day;
            _dayBeginTick = dayStartTick;
            _dayOpen = true;

            return CommitBoundary(DayPhase.Feeding, 0, dayStartTick, stage, playerCount, playMode);
        }

        /// <summary>
        /// Commits the boundaries from one day-clock step (<see cref="DayPhaseDriver"/> or <see cref="HostDayClock"/>)
        /// in tick order. Boundaries already committed this day are skipped without asking the scheduler.
        /// </summary>
        /// <param name="edges">Boundaries crossed by the step, ticks since the start of the day.</param>
        /// <param name="elapsedDayTicks">Day ticks at the end of the step.</param>
        /// <param name="totalTicks">Absolute simulation tick at the end of the step.</param>
        /// <returns>Newly committed boundaries only; an empty list when every boundary repeats.</returns>
        /// <exception cref="InvalidOperationException">No day is open.</exception>
        /// <exception cref="ArgumentOutOfRangeException">An edge has an unknown destination phase or a tick outside (0, elapsedDayTicks].</exception>
        public IReadOnlyList<PhaseEventStart> Commit(
            IReadOnlyList<DayPhaseEdge> edges,
            long elapsedDayTicks,
            long totalTicks,
            string stage,
            int playerCount,
            StageEventPlayMode playMode)
        {
            if (edges == null) throw new ArgumentNullException(nameof(edges));
            if (elapsedDayTicks < 0) throw new ArgumentOutOfRangeException(nameof(elapsedDayTicks));
            if (totalTicks < elapsedDayTicks) throw new ArgumentOutOfRangeException(nameof(totalTicks));
            if (edges.Count == 0) return Array.Empty<PhaseEventStart>();
            if (!_dayOpen) throw new InvalidOperationException("BeginDay must open a day before boundaries are committed.");
            ValidateParty(stage, playMode);

            // Validate the whole step first so a bad edge leaves the ledger untouched.
            for (int i = 0; i < edges.Count; i++)
            {
                DayPhaseEdge edge = edges[i];
                int destination = (int)edge.To;
                if (destination < 0 || destination >= PhaseCount)
                {
                    throw new ArgumentOutOfRangeException(nameof(edges), $"Unknown destination phase {destination} at edge {i}.");
                }
                long edgeTick = edge.Tick;
                if (edgeTick <= 0 || edgeTick > elapsedDayTicks)
                {
                    throw new ArgumentOutOfRangeException(nameof(edges), $"Edge tick {edgeTick} is outside (0, {elapsedDayTicks}].");
                }
                if (i > 0 && edgeTick <= edges[i - 1].Tick)
                {
                    throw new ArgumentException("Edges must be in strictly increasing tick order.", nameof(edges));
                }
            }

            // Day and simulation ticks advance together inside one step, so the boundary keeps its exact
            // absolute tick even when the step overshoots it.
            long stepDayStart = totalTicks - elapsedDayTicks;
            List<PhaseEventStart>? started = null;
            for (int i = 0; i < edges.Count; i++)
            {
                DayPhaseEdge edge = edges[i];
                if (_committed[(int)edge.To]) continue;

                started ??= new List<PhaseEventStart>(edges.Count);
                started.Add(CommitBoundary(edge.To, edge.Tick, stepDayStart + edge.Tick, stage, playerCount, playMode));
            }

            return started ?? (IReadOnlyList<PhaseEventStart>)Array.Empty<PhaseEventStart>();
        }

        /// <summary>Commits the boundaries reported by one <see cref="HostDayClock.Step"/>.</summary>
        /// <exception cref="InvalidOperationException">No day is open, or the step belongs to another day.</exception>
        public IReadOnlyList<PhaseEventStart> Commit(HostDayClockStepResult step, string stage, int playerCount, StageEventPlayMode playMode)
        {
            if (step.Edges == null || step.Edges.Count == 0) return Array.Empty<PhaseEventStart>();
            if (_dayOpen && step.Flow != null && step.Flow.Day != _day)
            {
                throw new InvalidOperationException($"Step is on day {step.Flow.Day}, but the open day is {_day}; call BeginDay first.");
            }

            return Commit(step.Edges, step.ElapsedDayTicks, step.TotalTicks, stage, playerCount, playMode);
        }

        private PhaseEventStart CommitBoundary(DayPhase phase, long dayTick, long tick, string stage, int playerCount, StageEventPlayMode playMode)
        {
            string phaseId = PhaseId(phase);
            int day = _day;
            Func<string, object?>? external = _variables;
            var context = new StageEventContext(tick, stage, phaseId, playerCount, playMode, name =>
            {
                if (StringComparer.Ordinal.Equals(name, DayVariable)) return day;
                if (StringComparer.Ordinal.Equals(name, PlayersVariable)) return playerCount;
                return external?.Invoke(name);
            });

            // The boundary is marked before asking, so a miss is final for this day as well.
            _committed[(int)phase] = true;
            var result = new PhaseEventStart(day, phase, phaseId, dayTick, tick,
                _scheduler.SelectAndStart(context, excludePlayedToday: true));
            _dayLog.Add(result);
            return result;
        }

        private static void ValidateParty(string stage, StageEventPlayMode playMode)
        {
            if (string.IsNullOrEmpty(stage)) throw new ArgumentException("Stage must be non-empty.", nameof(stage));
            if (playMode != StageEventPlayMode.Solo && playMode != StageEventPlayMode.Coop)
            {
                throw new ArgumentOutOfRangeException(nameof(playMode), "Play mode must be Solo or Coop.");
            }
        }
    }
}
