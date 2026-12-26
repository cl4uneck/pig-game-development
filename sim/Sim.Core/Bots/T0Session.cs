using System;
using System.Collections.Generic;
using Sim.Core.LevelGen;
using Sim.Core.Validator;

namespace Sim.Core.Bots
{
    /// <summary>
    /// Connection point of the layout validator for the Test API command <c>validate</c> and for generation.
    /// Returns null when the layout passes.
    /// </summary>
    public interface ILayoutValidator
    {
        /// <summary>Stable name that reports print next to each verdict.</summary>
        string Name { get; }

        LayoutRejection? Validate(LayoutDescriptor layout);
    }

    /// <summary>
    /// Binds the same L1 traversal context to generation, descriptor loading and Test API validation. With the
    /// countermeasure catalog it reads the applied measures from the layout itself: a slot holding a replacement variation
    /// (never a base candidate) is passed to L1 as a countermeasure slot, so a saved or generated layout with an active
    /// measure is checked the same way everywhere (R33, ADR-004 ZR-13).
    /// </summary>
    public sealed class T0LevelValidator : ILayoutValidator
    {
        private readonly LevelValidatorL1 _validator;
        private readonly ValidationContext _context;
        private readonly Dictionary<(string ModuleId, string VariationId), CountermeasureVariant> _byReplacement =
            new Dictionary<(string, string), CountermeasureVariant>();
        private readonly Dictionary<string, CountermeasureVariant> _byId =
            new Dictionary<string, CountermeasureVariant>(StringComparer.Ordinal);
        private readonly bool _requireConditionIds;

        public T0LevelValidator(LevelValidatorL1 validator, ValidationContext context,
            IEnumerable<CountermeasureVariant>? countermeasures = null, bool requireConditionIds = false)
        {
            _validator = validator ?? throw new ArgumentNullException(nameof(validator));
            _context = context ?? throw new ArgumentNullException(nameof(context));
            _requireConditionIds = requireConditionIds;
            foreach (CountermeasureVariant measure in countermeasures ?? Array.Empty<CountermeasureVariant>())
            {
                var key = (measure.ModuleId, measure.ReplacementVariationId);
                if (_byReplacement.TryGetValue(key, out CountermeasureVariant? known) && known.BaseVariationId != measure.BaseVariationId)
                    throw new ArgumentException("Replacement " + measure.ModuleId + "/" + measure.ReplacementVariationId +
                        " has two base variations");
                _byReplacement[key] = measure;
                if (measure.Id != null)
                {
                    if (_byId.ContainsKey(measure.Id))
                        throw new ArgumentException("Duplicate countermeasure id " + measure.Id);
                    _byId.Add(measure.Id, measure);
                    _requireConditionIds = true;
                }
            }
        }

        public string Name => ValidationReport.ValidatorVersion;

        public LayoutRejection? Validate(LayoutDescriptor layout)
        {
            if (_requireConditionIds)
            {
                LayoutRejection? conditionError = ValidateConditions(layout);
                if (conditionError != null) return conditionError;
            }
            return _validator.Validate(layout, ContextFor(layout)).ToRejection();
        }

        private LayoutRejection? ValidateConditions(LayoutDescriptor layout)
        {
            foreach (LayoutCondition condition in layout.Conditions)
            {
                if (condition.Id == LayoutCondition.WeatherRainId) continue;
                if (!_byId.TryGetValue(condition.Id, out CountermeasureVariant? measure))
                    return new LayoutRejection("Unknown countermeasure condition " + condition.Id, condition.SlotId);
                if (measure.StageId != null && layout.StageId != measure.StageId)
                    return new LayoutRejection("Countermeasure " + condition.Id + " targets stage " + measure.StageId +
                        ", not " + layout.StageId, condition.SlotId);

                SlotPlacement? slot = null;
                foreach (SlotPlacement p in layout.Slots)
                {
                    if (p.SlotId == condition.SlotId)
                    {
                        slot = p;
                        break;
                    }
                }
                if (slot == null)
                    return new LayoutRejection("Countermeasure " + condition.Id + " references missing slot " + condition.SlotId,
                        condition.SlotId);
                if (slot.ModuleId != measure.ModuleId)
                    return new LayoutRejection("Countermeasure " + condition.Id + " requires module " + measure.ModuleId +
                        " in slot " + condition.SlotId + ", found " + slot.ModuleId, condition.SlotId);
                if (slot.VariationId != measure.ReplacementVariationId)
                    return new LayoutRejection("Countermeasure " + condition.Id + " requires variation " + measure.ReplacementVariationId +
                        " in slot " + condition.SlotId + ", found " + slot.VariationId, condition.SlotId);
            }

            foreach (SlotPlacement p in layout.Slots)
            {
                if (!_byReplacement.TryGetValue((p.ModuleId, p.VariationId), out CountermeasureVariant? measure) || measure.Id == null)
                    continue;
                bool declared = false;
                foreach (LayoutCondition condition in layout.Conditions)
                {
                    if (condition.Id == measure.Id && condition.SlotId == p.SlotId)
                    {
                        declared = true;
                        break;
                    }
                }
                if (!declared)
                    return new LayoutRejection("Replacement variation " + p.ModuleId + "/" + p.VariationId +
                        " in slot " + p.SlotId + " requires condition " + measure.Id, p.SlotId);
            }
            return null;
        }

        /// <summary>The bound context plus the countermeasure slots actually applied in <paramref name="layout"/>.</summary>
        public ValidationContext ContextFor(LayoutDescriptor layout)
        {
            if (_byReplacement.Count == 0) return _context;
            var applied = new List<CountermeasureSlot>(_context.CountermeasureSlots);
            foreach (SlotPlacement p in layout.Slots)
                if (_byReplacement.TryGetValue((p.ModuleId, p.VariationId), out CountermeasureVariant? measure) &&
                    !applied.Exists(s => s.SlotId == p.SlotId))
                    applied.Add(new CountermeasureSlot(p.SlotId, measure.BaseVariationId));
            return applied.Count == _context.CountermeasureSlots.Count ? _context : _context.WithCountermeasures(applied);
        }
    }

    /// <summary>
    /// Structural check only: every skeleton slot appears once, in ordinal order, with an allowed
    /// module, a known variation and an allowed rotation. It does not check passages, tags or reachability.
    /// </summary>
    public sealed class CatalogLayoutCheck : ILayoutValidator
    {
        private readonly (string SlotId, int Rotation, string[] AllowedModuleIds)[] _slots;
        private readonly IReadOnlyDictionary<string, (string VariationId, int[] AllowedRotations)[]> _modules;
        private readonly string _stageId;

        public string Name => "catalog-stub";

        public CatalogLayoutCheck(string stageId, IEnumerable<(string SlotId, int Rotation, string[] AllowedModuleIds)> skeleton,
            IReadOnlyDictionary<string, (string VariationId, int[] AllowedRotations)[]> modules)
        {
            _stageId = stageId;
            var slots = new List<(string, int, string[])>(skeleton);
            slots.Sort((a, b) => string.CompareOrdinal(a.Item1, b.Item1));
            _slots = slots.ToArray();
            _modules = modules;
        }

        public LayoutRejection? Validate(LayoutDescriptor layout)
        {
            if (layout.StageId != _stageId) return new LayoutRejection("Unexpected stage " + layout.StageId);
            if (layout.Slots.Count != _slots.Length) return new LayoutRejection("Slot count differs from the skeleton");
            for (int i = 0; i < _slots.Length; i++)
            {
                var (id, rotation, allowed) = _slots[i];
                SlotPlacement p = layout.Slots[i];
                if (p.SlotId != id) return new LayoutRejection("Missing or unordered slot " + id);
                if (p.Rotation != rotation || Array.IndexOf(allowed, p.ModuleId) < 0 ||
                    !_modules.TryGetValue(p.ModuleId, out var variations) || !HasVariation(variations, p.VariationId, rotation))
                    return new LayoutRejection("Unexpected placement", id);
            }
            return null;
        }

        private static bool HasVariation((string VariationId, int[] AllowedRotations)[] variations, string id, int rotation)
        {
            foreach (var v in variations)
                if (v.VariationId == id && Array.IndexOf(v.AllowedRotations, rotation) >= 0) return true;
            return false;
        }
    }

    /// <summary>Stage catalog the Test API loads from: skeleton frames, module graphs, generator, validator.</summary>
    public sealed class T0Stage
    {
        public string StageId { get; }
        public string ContentVersion { get; }
        public string ContextHash { get; }
        public LayoutGenerator Generator { get; }
        public ILayoutValidator Validator { get; private set; }
        private readonly IReadOnlyDictionary<string, (int X, int Z)> _origins;
        private readonly IReadOnlyDictionary<(string ModuleId, string VariationId), ModuleGraph> _graphs;
        private readonly Func<int, string>? _contextHashForPlayers;
        private readonly string _entrySlotId;
        private readonly string _exitSlotId;

        public T0Stage(string stageId, string contentVersion, string contextHash, LayoutGenerator generator,
            ILayoutValidator validator, IReadOnlyDictionary<string, (int X, int Z)> slotOrigins,
            IReadOnlyDictionary<(string ModuleId, string VariationId), ModuleGraph> graphs, string entrySlotId, string exitSlotId,
            Func<int, string>? contextHashForPlayers = null)
        {
            StageId = stageId;
            ContentVersion = contentVersion;
            ContextHash = contextHash;
            _contextHashForPlayers = contextHashForPlayers;
            Generator = generator ?? throw new ArgumentNullException(nameof(generator));
            Validator = validator ?? throw new ArgumentNullException(nameof(validator));
            _origins = slotOrigins;
            _graphs = graphs;
            _entrySlotId = entrySlotId;
            _exitSlotId = exitSlotId;
        }

        /// <summary>Swap in another validator before starting a session.</summary>
        public void UseValidator(ILayoutValidator validator) =>
            Validator = validator ?? throw new ArgumentNullException(nameof(validator));

        public (LayoutDescriptor Layout, int Attempts, bool UsedReserve) Generate(ulong seed) =>
            Generator.Generate(seed, ContextHash, Validator.Validate);

        // Stages with a fixed, externally supplied context keep their original hash.
        internal LayoutDescriptor GenerateForPlayers(ulong seed, int players) =>
            Generator.Generate(seed, _contextHashForPlayers?.Invoke(players) ?? ContextHash, Validator.Validate).Layout;

        public T0Map BuildMap(LayoutDescriptor layout) => T0Map.Build(layout, _origins, _graphs, _entrySlotId, _exitSlotId);
    }

    /// <summary>
    /// Game Test API T0 (ADR-008): <c>seed</c>, <c>load</c>, <c>state</c>, <c>step</c>, <c>input</c>,
    /// <c>bot</c>, <c>validate</c>. The host (Sim.Runner) maps JSON lines or CLI flags onto these calls.
    /// </summary>
    public sealed class T0Session
    {
        private readonly IReadOnlyDictionary<string, T0Stage> _stages;
        private T0Config _config;

        public ulong Seed { get; private set; } = 1;
        public T0World? World { get; private set; }
        public LayoutDescriptor? Layout { get; private set; }
        public T0Stage? Stage { get; private set; }

        public T0Session(IEnumerable<T0Stage> stages, T0Config? config = null)
        {
            var map = new Dictionary<string, T0Stage>(StringComparer.Ordinal);
            foreach (T0Stage stage in stages) map.Add(stage.StageId, stage);
            _stages = map;
            _config = config ?? new T0Config();
        }

        public T0Config Config => _config;

        /// <summary><c>seed</c>: run seed for the next <c>load</c>.</summary>
        public void SetSeed(ulong seed) => Seed = seed;

        /// <summary><c>load(stageId)</c>: generate the layout for the current seed and start a world at tick 0.</summary>
        public T0World Load(string stageId, T0Config? config = null)
        {
            T0Stage stage = FindStage(stageId);
            config ??= _config;
            LayoutDescriptor layout = stage.GenerateForPlayers(Seed, config.Players);
            return Start(stage, layout, config);
        }

        /// <summary>
        /// <c>load(layoutDescriptor)</c>: check the catalog version, validate the given layout and start a world on it
        /// with the descriptor's run seed, so a saved descriptor replays its run (ADR-004).
        /// </summary>
        public T0World Load(LayoutDescriptor layout, T0Config? config = null)
        {
            T0Stage stage = FindStage(layout.StageId);
            LayoutRejection? rejection = Check(stage, layout);
            if (rejection != null)
                throw new ArgumentException($"Layout rejected by {stage.Validator.Name}: {rejection.Reason}" +
                    (rejection.SlotId == null ? "" : " (slot " + rejection.SlotId + ")"));
            return Start(stage, layout, config);
        }

        private T0World Start(T0Stage stage, LayoutDescriptor layout, T0Config? config)
        {
            config ??= _config;
            var world = new T0World(stage.BuildMap(layout), layout.RunSeed, config);
            (_config, Stage, Layout, World, Seed) = (config, stage, layout, world, layout.RunSeed);
            return world;
        }

        /// <summary>
        /// A layout built for another catalog is not the current one (ADR-004): its content version must match
        /// the stage before the validator sees it.
        /// </summary>
        private static LayoutRejection? Check(T0Stage stage, LayoutDescriptor layout) =>
            layout.ContentVersion != stage.ContentVersion
                ? new LayoutRejection("Content version " + layout.ContentVersion + " differs from the catalog " + stage.ContentVersion)
                : stage.Validator.Validate(layout);

        /// <summary><c>step(n)</c>.</summary>
        public long Step(int n)
        {
            RequireWorld().Step(n);
            return World!.Tick;
        }

        /// <summary><c>input(controllerId, commands, atTick)</c>: false when a command is rejected.</summary>
        public bool Input(int controllerId, long atTick, IEnumerable<(int Kind, int Arg0, int Arg1)> commands)
        {
            T0World world = RequireWorld();
            bool all = true;
            foreach (var c in commands) all &= world.TryEnqueueInput(controllerId, atTick, c.Kind, c.Arg0, c.Arg1);
            return all;
        }

        /// <summary><c>bot(controllerId, policy, params)</c>: policy <c>none</c> removes the controller.</summary>
        public void Bot(int controllerId, string policy, IReadOnlyDictionary<string, string>? parameters = null,
            BotRoster? roster = null)
        {
            T0World world = RequireWorld();
            world.SetController(controllerId, policy == "none" ? null : new T0Bot(world, controllerId, policy, parameters, roster: roster));
        }

        /// <summary><c>validate(layout)</c>: the current layout when layout is null.</summary>
        public (string Validator, LayoutRejection? Rejection) Validate(LayoutDescriptor? layout = null)
        {
            layout ??= Layout ?? throw new InvalidOperationException("No layout loaded");
            T0Stage stage = FindStage(layout.StageId);
            return (stage.Validator.Name, Check(stage, layout));
        }

        private T0Stage FindStage(string stageId) =>
            _stages.TryGetValue(stageId, out T0Stage? stage) ? stage : throw new ArgumentException("Unknown stage " + stageId);

        private T0World RequireWorld() => World ?? throw new InvalidOperationException("No world loaded; call load first");
    }
}
