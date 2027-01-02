using System;
using System.Collections.Generic;
using System.Globalization;

namespace Sim.Core
{
    /// <summary>How an eligible event competes in a selection pass.</summary>
    public enum StageEventSelectionMode
    {
        Weighted = 0,
        Guaranteed = 1
    }

    /// <summary>Supported play modes for a stage event.</summary>
    [Flags]
    public enum StageEventPlayMode
    {
        None = 0,
        Solo = 1,
        Coop = 2,
        Both = Solo | Coop
    }

    /// <summary>Comparison operators supported by event condition predicates (event.schema.json).</summary>
    public enum StageEventConditionOp
    {
        LessThan = 0,
        LessOrEqual = 1,
        Equal = 2,
        NotEqual = 3,
        GreaterOrEqual = 4,
        GreaterThan = 5
    }

    /// <summary>Single predicate over simulation state variables (e.g. run.day, farm.alert_level, player.trait).</summary>
    public sealed class StageEventCondition
    {
        public string Variable { get; }
        public StageEventConditionOp Operator { get; }
        public object? ExpectedValue { get; }

        public StageEventCondition(string variable, StageEventConditionOp op, object? expectedValue)
        {
            if (string.IsNullOrEmpty(variable))
            {
                throw new ArgumentException("Condition variable must be non-empty.", nameof(variable));
            }

            Variable = variable;
            Operator = op;
            ExpectedValue = expectedValue;
        }

        public static StageEventConditionOp ParseOperator(string op)
        {
            switch (op)
            {
                case "<": return StageEventConditionOp.LessThan;
                case "<=": return StageEventConditionOp.LessOrEqual;
                case "==": return StageEventConditionOp.Equal;
                case "!=": return StageEventConditionOp.NotEqual;
                case ">=": return StageEventConditionOp.GreaterOrEqual;
                case ">": return StageEventConditionOp.GreaterThan;
                default:
                    throw new ArgumentException($"Unsupported condition operator '{op}'.", nameof(op));
            }
        }

        public bool Evaluate(StageEventContext context)
        {
            if (context == null) throw new ArgumentNullException(nameof(context));

            if (!context.TryGetVariable(Variable, out object? actual))
            {
                return false;
            }

            if (actual == null || ExpectedValue == null)
            {
                if (Operator == StageEventConditionOp.Equal) return actual == null && ExpectedValue == null;
                if (Operator == StageEventConditionOp.NotEqual) return (actual == null) != (ExpectedValue == null);
                return false;
            }

            if (actual is string actualStr && ExpectedValue is string expectedStr)
            {
                if (Operator == StageEventConditionOp.Equal) return StringComparer.Ordinal.Equals(actualStr, expectedStr);
                if (Operator == StageEventConditionOp.NotEqual) return !StringComparer.Ordinal.Equals(actualStr, expectedStr);
                return false;
            }

            if (actual is bool actualBool && ExpectedValue is bool expectedBool)
            {
                if (Operator == StageEventConditionOp.Equal) return actualBool == expectedBool;
                if (Operator == StageEventConditionOp.NotEqual) return actualBool != expectedBool;
                return false;
            }

            if (TryToDouble(actual, out double actualNum) && TryToDouble(ExpectedValue, out double expectedNum))
            {
                if (double.IsNaN(actualNum) || double.IsNaN(expectedNum))
                {
                    return false;
                }

                switch (Operator)
                {
                    case StageEventConditionOp.LessThan: return actualNum < expectedNum;
                    case StageEventConditionOp.LessOrEqual: return actualNum <= expectedNum;
                    case StageEventConditionOp.Equal: return actualNum == expectedNum;
                    case StageEventConditionOp.NotEqual: return actualNum != expectedNum;
                    case StageEventConditionOp.GreaterOrEqual: return actualNum >= expectedNum;
                    case StageEventConditionOp.GreaterThan: return actualNum > expectedNum;
                    default: return false;
                }
            }

            return false;
        }

        private static bool TryToDouble(object value, out double result)
        {
            switch (value)
            {
                case sbyte v: result = v; return true;
                case byte v: result = v; return true;
                case short v: result = v; return true;
                case ushort v: result = v; return true;
                case int v: result = v; return true;
                case uint v: result = v; return true;
                case long v: result = v; return true;
                case ulong v: result = v; return true;
                case float v: result = v; return true;
                case double v: result = v; return true;
                case decimal v: result = Convert.ToDouble(v, CultureInfo.InvariantCulture); return true;
                default:
                    result = 0.0;
                    return false;
            }
        }
    }

    /// <summary>Immutable definition of a stage event used by <see cref="StageEventScheduler"/>.</summary>
    public sealed class StageEventDefinition
    {
        public string Id { get; }
        public string Stage { get; }
        public IReadOnlyList<string> Phases { get; }
        public int MinPlayers { get; }
        public int MaxPlayers { get; }
        public StageEventPlayMode PlayModes { get; }
        public StageEventSelectionMode SelectionMode { get; }
        public double Weight { get; }
        public string? ExclusiveGroup { get; }
        public long CooldownTicks { get; }
        public int? MaxPerDay { get; }
        public int? MaxPerStage { get; }
        public int? MaxPerRun { get; }
        public IReadOnlyList<StageEventCondition> Conditions { get; }

        public StageEventDefinition(
            string id,
            string stage,
            IReadOnlyList<string> phases,
            int minPlayers = 1,
            int maxPlayers = 4,
            StageEventPlayMode playModes = StageEventPlayMode.Both,
            StageEventSelectionMode selectionMode = StageEventSelectionMode.Weighted,
            double weight = 1.0,
            string? exclusiveGroup = null,
            long cooldownTicks = 0,
            int? maxPerDay = null,
            int? maxPerStage = null,
            int? maxPerRun = null,
            IReadOnlyList<StageEventCondition>? conditions = null)
        {
            if (string.IsNullOrEmpty(id)) throw new ArgumentException("Event id must be non-empty.", nameof(id));
            if (string.IsNullOrEmpty(stage)) throw new ArgumentException("Stage must be non-empty.", nameof(stage));
            if (phases == null || phases.Count == 0) throw new ArgumentException("Phases must be non-empty.", nameof(phases));
            if (minPlayers < 1 || minPlayers > 4) throw new ArgumentOutOfRangeException(nameof(minPlayers));
            if (maxPlayers < minPlayers || maxPlayers > 4) throw new ArgumentOutOfRangeException(nameof(maxPlayers));
            if (playModes == StageEventPlayMode.None) throw new ArgumentException("PlayModes must allow at least one mode.", nameof(playModes));
            if (weight < 0.0 || double.IsNaN(weight) || double.IsInfinity(weight))
            {
                throw new ArgumentOutOfRangeException(nameof(weight), "Weight must be a finite non-negative number.");
            }
            if (cooldownTicks < 0) throw new ArgumentOutOfRangeException(nameof(cooldownTicks));
            if (maxPerDay.HasValue && maxPerDay.Value < 0) throw new ArgumentOutOfRangeException(nameof(maxPerDay));
            if (maxPerStage.HasValue && maxPerStage.Value < 0) throw new ArgumentOutOfRangeException(nameof(maxPerStage));
            if (maxPerRun.HasValue && maxPerRun.Value < 0) throw new ArgumentOutOfRangeException(nameof(maxPerRun));

            string[] phaseCopy = new string[phases.Count];
            for (int i = 0; i < phases.Count; i++)
            {
                if (string.IsNullOrEmpty(phases[i]))
                {
                    throw new ArgumentException("Phase id must be non-empty.", nameof(phases));
                }
                phaseCopy[i] = phases[i];
            }

            StageEventCondition[] conditionCopy;
            if (conditions == null || conditions.Count == 0)
            {
                conditionCopy = Array.Empty<StageEventCondition>();
            }
            else
            {
                conditionCopy = new StageEventCondition[conditions.Count];
                for (int i = 0; i < conditions.Count; i++)
                {
                    conditionCopy[i] = conditions[i] ?? throw new ArgumentNullException(nameof(conditions));
                }
            }

            Id = id;
            Stage = stage;
            Phases = phaseCopy;
            MinPlayers = minPlayers;
            MaxPlayers = maxPlayers;
            PlayModes = playModes;
            SelectionMode = selectionMode;
            Weight = weight;
            ExclusiveGroup = string.IsNullOrEmpty(exclusiveGroup) ? null : exclusiveGroup;
            CooldownTicks = cooldownTicks;
            MaxPerDay = maxPerDay;
            MaxPerStage = maxPerStage;
            MaxPerRun = maxPerRun;
            Conditions = conditionCopy;
        }
    }

    /// <summary>Simulation snapshot passed to <see cref="StageEventScheduler.SelectAndStart"/> on a tick.</summary>
    public sealed class StageEventContext
    {
        private readonly IReadOnlyDictionary<string, object?>? _variables;
        private readonly Func<string, object?>? _variableResolver;

        public long Tick { get; }
        public string Stage { get; }
        public string Phase { get; }
        public int PlayerCount { get; }
        public StageEventPlayMode PlayMode { get; }

        public StageEventContext(
            long tick,
            string stage,
            string phase,
            int playerCount,
            StageEventPlayMode playMode,
            IReadOnlyDictionary<string, object?>? variables = null)
        {
            if (string.IsNullOrEmpty(stage)) throw new ArgumentException("Stage must be non-empty.", nameof(stage));
            if (string.IsNullOrEmpty(phase)) throw new ArgumentException("Phase must be non-empty.", nameof(phase));

            Tick = tick;
            Stage = stage;
            Phase = phase;
            PlayerCount = playerCount;
            PlayMode = playMode;
            _variables = variables;
        }

        public StageEventContext(
            long tick,
            string stage,
            string phase,
            int playerCount,
            StageEventPlayMode playMode,
            Func<string, object?>? variableResolver)
        {
            if (string.IsNullOrEmpty(stage)) throw new ArgumentException("Stage must be non-empty.", nameof(stage));
            if (string.IsNullOrEmpty(phase)) throw new ArgumentException("Phase must be non-empty.", nameof(phase));

            Tick = tick;
            Stage = stage;
            Phase = phase;
            PlayerCount = playerCount;
            PlayMode = playMode;
            _variableResolver = variableResolver;
        }

        public bool TryGetVariable(string name, out object? value)
        {
            if (_variables != null && _variables.TryGetValue(name, out value))
            {
                return true;
            }

            if (_variableResolver != null)
            {
                value = _variableResolver(name);
                return value != null;
            }

            value = null;
            return false;
        }
    }

    /// <summary>
    /// Deterministic stage event selector and limit/cooldown tracker (ADR-003 §3).
    /// Candidates are always evaluated in <see cref="StringComparer.Ordinal"/> order of event id.
    /// </summary>
    public sealed class StageEventScheduler
    {
        public const string DefaultStreamName = "stage.events";

        private readonly Pcg32 _rng;
        private readonly Dictionary<string, StageEventDefinition> _eventsById =
            new Dictionary<string, StageEventDefinition>(StringComparer.Ordinal);
        private readonly List<StageEventDefinition> _orderedEvents = new List<StageEventDefinition>();
        private readonly Dictionary<string, int> _dayCounts = new Dictionary<string, int>(StringComparer.Ordinal);
        private readonly Dictionary<string, int> _stageCounts = new Dictionary<string, int>(StringComparer.Ordinal);
        private readonly Dictionary<string, int> _runCounts = new Dictionary<string, int>(StringComparer.Ordinal);
        private readonly Dictionary<string, long> _lastStartTicks = new Dictionary<string, long>(StringComparer.Ordinal);
        private readonly HashSet<string> _activeEvents = new HashSet<string>(StringComparer.Ordinal);
        private readonly Dictionary<string, string> _activeGroups = new Dictionary<string, string>(StringComparer.Ordinal);

        private bool _hasStartedAny;
        private long _lastStartedTick;

        public StageEventScheduler(RngStreams rngStreams, string streamName = DefaultStreamName)
        {
            if (rngStreams == null) throw new ArgumentNullException(nameof(rngStreams));
            if (string.IsNullOrEmpty(streamName)) throw new ArgumentException("Stream name must be non-empty.", nameof(streamName));
            _rng = rngStreams.Get(streamName);
        }

        public StageEventScheduler(Pcg32 rng)
        {
            _rng = rng ?? throw new ArgumentNullException(nameof(rng));
        }

        public void Register(StageEventDefinition definition)
        {
            if (definition == null) throw new ArgumentNullException(nameof(definition));
            if (_eventsById.ContainsKey(definition.Id))
            {
                throw new ArgumentException($"Duplicate stage event id '{definition.Id}'.", nameof(definition));
            }

            _eventsById.Add(definition.Id, definition);
            _orderedEvents.Add(definition);
            _orderedEvents.Sort((a, b) => StringComparer.Ordinal.Compare(a.Id, b.Id));
        }

        public void RegisterRange(IEnumerable<StageEventDefinition> definitions)
        {
            if (definitions == null) throw new ArgumentNullException(nameof(definitions));
            foreach (StageEventDefinition def in definitions)
            {
                Register(def);
            }
        }

        /// <summary>
        /// Filters eligible events, prioritizes <see cref="StageEventSelectionMode.Guaranteed"/> over
        /// <see cref="StageEventSelectionMode.Weighted"/>, and starts at most one event per tick.
        /// </summary>
        public StageEventDefinition? SelectAndStart(StageEventContext context) =>
            SelectAndStart(context, excludePlayedToday: false);

        internal StageEventDefinition? SelectAndStart(StageEventContext context, bool excludePlayedToday)
        {
            if (context == null) throw new ArgumentNullException(nameof(context));

            if (_hasStartedAny && context.Tick == _lastStartedTick)
            {
                return null;
            }

            if (context.PlayerCount < 1 || context.PlayerCount > 4)
            {
                return null;
            }

            if (context.PlayMode != StageEventPlayMode.Solo && context.PlayMode != StageEventPlayMode.Coop)
            {
                return null;
            }

            StageEventDefinition? firstGuaranteed = null;
            List<StageEventDefinition>? weightedCandidates = null;
            double totalWeight = 0.0;
            double maxWeight = 0.0;

            for (int i = 0; i < _orderedEvents.Count; i++)
            {
                StageEventDefinition def = _orderedEvents[i];
                if (excludePlayedToday && GetDayCount(def.Id) > 0) continue;
                if (!IsEligible(def, context))
                {
                    continue;
                }

                if (def.SelectionMode == StageEventSelectionMode.Guaranteed)
                {
                    firstGuaranteed = def;
                    break;
                }

                if (double.IsFinite(def.Weight) && def.Weight > 0.0)
                {
                    if (weightedCandidates == null)
                    {
                        weightedCandidates = new List<StageEventDefinition>();
                    }
                    weightedCandidates.Add(def);
                    if (def.Weight > maxWeight)
                    {
                        maxWeight = def.Weight;
                    }
                    totalWeight += def.Weight;
                }
            }

            StageEventDefinition? selected = firstGuaranteed;
            if (selected == null)
            {
                if (weightedCandidates == null || weightedCandidates.Count == 0 || maxWeight <= 0.0 || totalWeight <= 0.0)
                {
                    return null;
                }

                bool normalize = !double.IsFinite(totalWeight);
                double effectiveTotal = totalWeight;
                if (normalize)
                {
                    effectiveTotal = 0.0;
                    for (int i = 0; i < weightedCandidates.Count; i++)
                    {
                        effectiveTotal += weightedCandidates[i].Weight / maxWeight;
                    }
                }

                if (!double.IsFinite(effectiveTotal) || effectiveTotal <= 0.0)
                {
                    return null;
                }

                double roll = _rng.NextFloat01() * effectiveTotal;
                double cumulative = 0.0;
                for (int i = 0; i < weightedCandidates.Count; i++)
                {
                    StageEventDefinition candidate = weightedCandidates[i];
                    cumulative += normalize ? (candidate.Weight / maxWeight) : candidate.Weight;
                    if (roll < cumulative || i == weightedCandidates.Count - 1)
                    {
                        selected = candidate;
                        break;
                    }
                }
            }

            if (selected == null)
            {
                return null;
            }

            IncrementCount(_dayCounts, selected.Id);
            IncrementCount(_stageCounts, selected.Id);
            IncrementCount(_runCounts, selected.Id);
            _lastStartTicks[selected.Id] = context.Tick;
            _lastStartedTick = context.Tick;
            _hasStartedAny = true;
            _activeEvents.Add(selected.Id);

            if (selected.ExclusiveGroup != null)
            {
                _activeGroups[selected.ExclusiveGroup] = selected.Id;
            }

            return selected;
        }

        public bool CompleteEvent(string eventId)
        {
            if (string.IsNullOrEmpty(eventId)) return false;
            if (!_activeEvents.Remove(eventId)) return false;

            if (_eventsById.TryGetValue(eventId, out StageEventDefinition? def) &&
                def.ExclusiveGroup != null &&
                _activeGroups.TryGetValue(def.ExclusiveGroup, out string? owner) &&
                StringComparer.Ordinal.Equals(owner, eventId))
            {
                _activeGroups.Remove(def.ExclusiveGroup);
            }

            return true;
        }

        public bool IsEventActive(string eventId) =>
            !string.IsNullOrEmpty(eventId) && _activeEvents.Contains(eventId);

        public bool IsGroupActive(string groupId) =>
            !string.IsNullOrEmpty(groupId) && _activeGroups.ContainsKey(groupId);

        /// <summary>Resets only per-day counters; stage, run, cooldown, and active states persist.</summary>
        public void OnNewDay() => _dayCounts.Clear();

        /// <summary>Resets only per-stage counters; day, run, cooldown, and active states persist.</summary>
        public void OnStageChanged() => _stageCounts.Clear();

        /// <summary>Resets all counters, cooldowns, and active event tracking for a new run.</summary>
        public void OnNewRun()
        {
            _dayCounts.Clear();
            _stageCounts.Clear();
            _runCounts.Clear();
            _lastStartTicks.Clear();
            _activeEvents.Clear();
            _activeGroups.Clear();
            _hasStartedAny = false;
            _lastStartedTick = 0;
        }

        public int GetDayCount(string eventId) => GetCount(_dayCounts, eventId);
        public int GetStageCount(string eventId) => GetCount(_stageCounts, eventId);
        public int GetRunCount(string eventId) => GetCount(_runCounts, eventId);

        public bool TryGetLastStartTick(string eventId, out long tick) =>
            _lastStartTicks.TryGetValue(eventId, out tick);

        private bool IsEligible(StageEventDefinition def, StageEventContext context)
        {
            if (!StringComparer.Ordinal.Equals(def.Stage, context.Stage)) return false;
            if (!ContainsOrdinal(def.Phases, context.Phase)) return false;
            if (context.PlayerCount < def.MinPlayers || context.PlayerCount > def.MaxPlayers) return false;
            if ((def.PlayModes & context.PlayMode) == 0) return false;
            if (_activeEvents.Contains(def.Id)) return false;
            if (def.ExclusiveGroup != null && _activeGroups.ContainsKey(def.ExclusiveGroup)) return false;

            if (def.MaxPerDay.HasValue && GetCount(_dayCounts, def.Id) >= def.MaxPerDay.Value) return false;
            if (def.MaxPerStage.HasValue && GetCount(_stageCounts, def.Id) >= def.MaxPerStage.Value) return false;
            if (def.MaxPerRun.HasValue && GetCount(_runCounts, def.Id) >= def.MaxPerRun.Value) return false;

            if (_lastStartTicks.TryGetValue(def.Id, out long lastTick) &&
                (context.Tick - lastTick) < def.CooldownTicks)
            {
                return false;
            }

            for (int i = 0; i < def.Conditions.Count; i++)
            {
                if (!def.Conditions[i].Evaluate(context))
                {
                    return false;
                }
            }

            return true;
        }

        private static bool ContainsOrdinal(IReadOnlyList<string> list, string value)
        {
            for (int i = 0; i < list.Count; i++)
            {
                if (StringComparer.Ordinal.Equals(list[i], value)) return true;
            }
            return false;
        }

        private static int GetCount(Dictionary<string, int> counts, string id) =>
            counts.TryGetValue(id, out int count) ? count : 0;

        private static void IncrementCount(Dictionary<string, int> counts, string id) =>
            counts[id] = GetCount(counts, id) + 1;
    }
}
