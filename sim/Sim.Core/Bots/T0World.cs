using System;
using System.Collections.Generic;

namespace Sim.Core.Bots
{
    /// <summary>
    /// How siblings outside player control are simulated (ADR-003 section 2, roadmap 2.2, RA-11 R23).
    /// Both models are measured by Sim.Runner; the choice is revisited after M3.
    /// </summary>
    public enum SiblingModel
    {
        /// <summary>Every NPC sibling is a full pig: AI controller, paths, movement and its own feeding each tick.</summary>
        FullSimulation = 0,

        /// <summary>NPC siblings stay off-screen and grow by <see cref="LitterRelayState"/> as a share of the player's feeding.</summary>
        Accumulator = 1,
    }

    /// <summary>T0 command kinds carried by <see cref="SimCommand.Kind"/>.</summary>
    public static class T0CommandKind
    {
        /// <summary>Arg0, Arg1: goal X and Z in world millimetres.</summary>
        public const int MoveTo = 1;

        /// <summary>Eat at the feeder cell the pig stands on.</summary>
        public const int Eat = 2;

        public const int Stop = 3;

        /// <summary>Perform the assigned interaction at the current key point.</summary>
        public const int Interact = 4;
    }

    /// <summary>
    /// Game command kinds beyond movement (fork choice, mission systems) on the one T0 command path
    /// (ADR-003, ADR-008): <see cref="T0World.TryEnqueueInput"/> (player input of the Test API) and
    /// <see cref="IController.CollectCommands"/> (bots, AI) put them on the same queue, the world drains it in the
    /// canonical order and hands each command of a registered kind to its handler. A command the handler refuses,
    /// or of a kind without a handler, counts in <see cref="T0World.RejectedCommands"/>.
    /// A handler that also implements <see cref="IT0StatefulController"/> writes its state into the state hash.
    /// </summary>
    public interface IT0CommandHandler
    {
        /// <summary>Applies one drained command of a registered kind for a pig on a player slot; false rejects it.</summary>
        bool TryApply(T0Pig pig, SimCommand command, long tick);

        /// <summary>Runs once per tick after commands and movement: timers, votes, triggers on pig positions.</summary>
        void Step(long tick);
    }

    /// <summary>
    /// T0 world parameters. Defaults follow content tunables (body.move_speed_mps, body.feed_weight_gain_kg,
    /// sibling.offscreen_growth_factor). Values marked as placeholders wait for answers of roadmap 2.12a.
    /// </summary>
    public sealed class T0Config
    {
        public const int MaxPlayers = 4;

        public BotRoster? Roster { get; }
        private readonly SortedDictionary<string, T0ActionContext> _contexts =
            new SortedDictionary<string, T0ActionContext>(StringComparer.Ordinal);

        internal T0ActionContext ContextAt(string id) =>
            _contexts.TryGetValue(id, out var context) ? context : T0ActionContext.Ordinary;

        internal void WriteContexts(T0StateWriter writer)
        {
            if (_contexts.Count == 0) return;
            writer.Write("contexts");
            writer.Write(_contexts.Count);
            foreach (var entry in _contexts)
            {
                writer.Write(entry.Key);
                writer.Write((int)entry.Value);
            }
        }
        public int Players { get; }
        public int Siblings { get; }
        public SiblingModel Model { get; }
        public int MoveSpeedMmPerTick { get; }
        public float FeedGainKg { get; }
        public float OffscreenGrowthFactor { get; }

        /// <summary>Placeholder until 2.12a: minimum ticks between two meals of one pig.</summary>
        public long EatCooldownTicks { get; }

        /// <summary>Placeholder until 2.12a: litter start weight; each pig adds a seeded 0..1 kg.</summary>
        public float StartWeightKg { get; }

        public T0Config(int players = 1, int siblings = 7, SiblingModel model = SiblingModel.Accumulator,
            float moveSpeedMps = 1.0f, float feedGainKg = 1.0f, float offscreenGrowthFactor = LitterRelayState.DefaultOffscreenGrowthFactor,
            long eatCooldownTicks = 30L * SimTick.Hz, float startWeightKg = 10f, BotRoster? roster = null,
            IReadOnlyDictionary<string, T0ActionContext>? actionContexts = null)
        {
            if (players < 1 || players > MaxPlayers) throw new ArgumentOutOfRangeException(nameof(players));
            if (siblings < 0 || siblings > 1000) throw new ArgumentOutOfRangeException(nameof(siblings));
            if (model != SiblingModel.FullSimulation && model != SiblingModel.Accumulator)
                throw new ArgumentOutOfRangeException(nameof(model));
            if (!(moveSpeedMps > 0f) || float.IsInfinity(moveSpeedMps)) throw new ArgumentOutOfRangeException(nameof(moveSpeedMps));
            if (!(feedGainKg >= 0f) || float.IsInfinity(feedGainKg)) throw new ArgumentOutOfRangeException(nameof(feedGainKg));
            if (!(offscreenGrowthFactor >= 0f) || float.IsInfinity(offscreenGrowthFactor))
                throw new ArgumentOutOfRangeException(nameof(offscreenGrowthFactor));
            if (eatCooldownTicks < 1) throw new ArgumentOutOfRangeException(nameof(eatCooldownTicks));
            if (!(startWeightKg > 0f) || float.IsInfinity(startWeightKg)) throw new ArgumentOutOfRangeException(nameof(startWeightKg));
            roster?.Validate(players);
            Roster = roster;
            if (actionContexts != null)
                foreach (var entry in actionContexts)
                    _contexts.Add(entry.Key, entry.Value);
            Players = players;
            Siblings = siblings;
            Model = model;
            MoveSpeedMmPerTick = Math.Max(1, (int)Math.Round(moveSpeedMps * 1000.0 / SimTick.Hz));
            FeedGainKg = feedGainKg;
            OffscreenGrowthFactor = offscreenGrowthFactor;
            EatCooldownTicks = eatCooldownTicks;
            StartWeightKg = startWeightKg;
        }

        public T0Config With(int? players = null, int? siblings = null, SiblingModel? model = null) =>
            new T0Config(players ?? Players, siblings ?? Siblings, model ?? Model, MoveSpeedMmPerTick * SimTick.Hz / 1000f,
                FeedGainKg, OffscreenGrowthFactor, EatCooldownTicks, StartWeightKg, Roster, _contexts);
    }

    /// <summary>One pig of the litter. Players hold slots 1..Players, NPC siblings slots 100 + index.</summary>
    public sealed class T0Pig
    {
        internal readonly List<(int X, int Z)> Path = new List<(int X, int Z)>();
        internal int PathIndex;

        public int Id { get; }
        public int Slot { get; }
        public bool IsPlayer { get; }
        public int X { get; internal set; }
        public int Z { get; internal set; }
        public float WeightKg { get; internal set; }
        public float Stamina { get; internal set; } = 100f;
        public float ActionNoise { get; internal set; }
        public long ActionEndTick { get; internal set; }
        internal BotSlot? Assignment { get; private set; }
        internal ResolvedLoadout? Loadout { get; private set; }

        internal void Assign(BotSlot assignment, ulong seed)
        {
            if (ReferenceEquals(Assignment, assignment)) return;
            Assignment = assignment;
            Loadout = assignment.Resolve(seed, Slot);
        }

        public long NextAbilityTick { get; internal set; }
        public long NextEatTick { get; internal set; }
        public long MovedMm { get; internal set; }
        public int Meals { get; internal set; }
        public bool IsMoving => PathIndex < Path.Count;
        public int PathRemaining => Path.Count - PathIndex;

        internal T0Pig(int id, int slot, bool isPlayer, int x, int z, float weightKg)
        {
            (Id, Slot, IsPlayer, X, Z, WeightKg) = (id, slot, isPlayer, x, z, weightKg);
        }
    }

    /// <summary>
    /// Pure T0 world for the Game Test API (ADR-008): a litter on a layout map, controllers on the shared
    /// <see cref="IController"/> interface, a tick-stamped <see cref="CommandQueue"/> and a canonical state
    /// encoding whose hash is the run fingerprint. No engine, no clock, no unordered iteration.
    /// </summary>
    public sealed class T0World
    {
        public const int FirstSiblingSlot = 100;
        private const uint ApiSequenceBase = 0x8000_0000u;

        private readonly List<T0Pig> _pigs = new List<T0Pig>();
        private readonly Dictionary<int, T0Pig> _bySlot = new Dictionary<int, T0Pig>();
        private readonly SortedDictionary<int, IController> _controllers = new SortedDictionary<int, IController>();
        private readonly SortedDictionary<int, IT0CommandHandler> _handlers = new SortedDictionary<int, IT0CommandHandler>();
        private readonly List<IT0CommandHandler> _stepped = new List<IT0CommandHandler>();
        private readonly SortedDictionary<int, uint> _apiSequence = new SortedDictionary<int, uint>();
        private readonly CommandQueue _queue = new CommandQueue();
        private readonly List<SimCommand> _drained = new List<SimCommand>();
        private readonly List<SimCommand> _pendingInputs = new List<SimCommand>();
        private readonly List<string> _route = new List<string>();
        private readonly HashSet<string> _visited = new HashSet<string>(StringComparer.Ordinal);
        private readonly LitterRelayState? _relay;
        private int _offscreenMealsApplied;

        public T0Map Map { get; }
        public T0Config Config { get; }
        public ulong Seed { get; }
        public long Tick { get; private set; }
        public IReadOnlyList<T0Pig> Pigs => _pigs;

        /// <summary>Key points reached by the first player in first-visit order.</summary>
        public IReadOnlyList<string> Route => _route;

        public bool Escaped { get; private set; }
        public int UnreachableGoals { get; private set; }
        public int RejectedCommands { get; private set; }
        public long CommandsApplied { get; private set; }

        public T0World(T0Map map, ulong seed, T0Config config)
        {
            Map = map ?? throw new ArgumentNullException(nameof(map));
            Config = config ?? throw new ArgumentNullException(nameof(config));
            Seed = seed;

            Pcg32 spawn = RngStreams.Create(seed, "t0.spawn");
            int count = config.Players + config.Siblings;
            var litter = new List<SiblingSeed>(count);
            for (int i = 0; i < count; i++)
            {
                bool player = i < config.Players;
                int slot = player ? i + 1 : FirstSiblingSlot + i - config.Players;
                // Players start at the spawn; siblings start on a seeded walkable key point of the layout.
                T0KeyPoint at = player ? map.Spawn : map.KeyPoints[spawn.NextInt(map.KeyPoints.Count)];
                float weight = config.StartWeightKg + spawn.NextFloat01();
                var pig = new T0Pig(i + 1, slot, player, at.X, at.Z, weight);
                if (player && config.Roster != null) pig.Assign(config.Roster[slot], seed);
                _pigs.Add(pig);
                _bySlot.Add(slot, pig);
                litter.Add(new SiblingSeed(pig.Id, weight));
            }

            if (config.Model == SiblingModel.Accumulator)
            {
                _relay = new LitterRelayState(litter, seed, offscreenGrowthFactor: config.OffscreenGrowthFactor);
                for (int i = 0; i < config.Players; i++)
                {
                    ulong peer = (ulong)(i + 1);
                    _relay.JoinPlayer(peer, 0);
                    if (!_relay.TrySelectSibling(peer, _pigs[i].Id))
                        throw new InvalidOperationException("Litter relay rejected player pig " + _pigs[i].Id);
                }
            }
            else
            {
                foreach (T0Pig pig in _pigs)
                    if (!pig.IsPlayer)
                        _controllers.Add(pig.Slot, new T0Bot(this, pig.Slot, T0Bot.Forage, null, ControllerKind.Ai));
            }
            VisitKeyPoint(_pigs[0]);
        }

        public T0Pig? GetPigBySlot(int slot) => _bySlot.TryGetValue(slot, out T0Pig? pig) ? pig : null;

        public IController? GetController(int slot) => _controllers.TryGetValue(slot, out IController? c) ? c : null;

        /// <summary>
        /// Puts a controller on a player slot (bot, scripted or remote). Siblings keep their AI in the full model.
        /// The controller's PlayerSlot must equal the slot.
        /// </summary>
        public void SetController(int slot, IController? controller)
        {
            T0Pig pig = GetPigBySlot(slot) ?? throw new ArgumentException("Unknown controller slot " + slot);
            if (!pig.IsPlayer) throw new ArgumentException("Slot " + slot + " is a sibling slot, not a player slot");
            if (controller == null)
            {
                _controllers.Remove(slot);
                return;
            }
            if (controller.PlayerSlot != slot) throw new ArgumentException("Controller slot mismatch");
            // A session can supply the roster when attaching a bot. Keep it on the pig for replay.
            if (controller is T0Bot bot && bot.Assignment != null)
                pig.Assign(bot.Assignment, Seed);
            _controllers[slot] = controller;
        }

        /// <summary>
        /// Registers the handler of a game command kind beyond movement (see <see cref="IT0CommandHandler"/>);
        /// null removes it. Built-in kinds of <see cref="T0CommandKind"/> keep their handling.
        /// </summary>
        public void SetCommandHandler(int kind, IT0CommandHandler? handler)
        {
            if (kind <= T0CommandKind.Interact) throw new ArgumentOutOfRangeException(nameof(kind), "Built-in or invalid command kind " + kind);
            if (handler == null) _handlers.Remove(kind);
            else _handlers[kind] = handler;
        }

        private bool IsKnownKind(int kind) =>
            (kind >= T0CommandKind.MoveTo && kind <= T0CommandKind.Interact) || _handlers.ContainsKey(kind);

        /// <summary>
        /// Test API input: queue a command for a future tick. False for unknown slots, past ticks, kinds without
        /// handling and off-screen siblings of the accumulator model, which neither move nor eat and keep no path
        /// in the state.
        /// </summary>
        public bool TryEnqueueInput(int slot, long atTick, int kind, int arg0 = 0, int arg1 = 0)
        {
            if (!_bySlot.TryGetValue(slot, out T0Pig? pig) || IsOffscreen(pig) || atTick <= Tick || !IsKnownKind(kind))
                return false;
            _apiSequence.TryGetValue(slot, out uint next);
            var command = new SimCommand(atTick, slot, ApiSequenceBase + next, kind, arg0, arg1);
            if (!_queue.TryEnqueue(command)) return false;
            _apiSequence[slot] = next + 1;
            int index = _pendingInputs.BinarySearch(command, CommandQueue.Order);
            _pendingInputs.Insert(index < 0 ? ~index : index, command);
            return true;
        }

        /// <summary>Advances n ticks: collect controller commands, apply the canonical command order, move.</summary>
        public void Step(int n = 1)
        {
            if (n < 0) throw new ArgumentOutOfRangeException(nameof(n));
            for (int i = 0; i < n; i++) StepOnce();
        }

        private void StepOnce()
        {
            long tick = ++Tick;
            foreach (KeyValuePair<int, IController> entry in _controllers)
                entry.Value.CollectCommands(tick, _queue);

            _drained.Clear();
            _queue.DrainThrough(tick, _drained);
            if (_pendingInputs.Count > 0) _pendingInputs.RemoveAll(c => c.Tick <= tick);
            foreach (SimCommand command in _drained)
            {
                if (!_bySlot.TryGetValue(command.PlayerSlot, out T0Pig? pig) || IsOffscreen(pig))
                {
                    RejectedCommands++;
                    continue;
                }
                Apply(pig, command, tick);
            }

            foreach (T0Pig pig in _pigs)
            {
                if (IsOffscreen(pig) || !pig.IsMoving) continue;
                Move(pig);
                if (!pig.IsMoving && pig.IsPlayer && pig.Slot == 1) VisitKeyPoint(pig);
            }

            if (_handlers.Count == 0) return;
            _stepped.Clear();
            foreach (KeyValuePair<int, IT0CommandHandler> entry in _handlers)
            {
                if (_stepped.Contains(entry.Value)) continue; // one handler of several kinds steps once
                _stepped.Add(entry.Value);
                entry.Value.Step(tick);
            }
        }

        /// <summary>An NPC sibling of the accumulator model: grows from the relay only and takes no commands.</summary>
        private bool IsOffscreen(T0Pig pig) => !pig.IsPlayer && Config.Model == SiblingModel.Accumulator;

        private void Apply(T0Pig pig, SimCommand command, long tick)
        {
            CommandsApplied++;
            switch (command.Kind)
            {
                case T0CommandKind.MoveTo:
                    pig.PathIndex = 0;
                    if (!Map.TryFindPath(pig.X, pig.Z, command.Arg0, command.Arg1, 0, pig.Path))
                    {
                        pig.Path.Clear();
                        UnreachableGoals++;
                    }
                    break;
                case T0CommandKind.Interact:
                    if (!TryInteract(pig, tick)) RejectedCommands++;
                    break;
                case T0CommandKind.Eat:
                    T0KeyPoint? at = Map.KeyPointAt(pig.X, pig.Z);
                    if (at == null || at.Type != "objective" || tick < pig.NextEatTick || pig.IsMoving)
                    {
                        RejectedCommands++;
                        break;
                    }
                    Feed(pig, tick);
                    break;
                case T0CommandKind.Stop:
                    pig.Path.Clear();
                    pig.PathIndex = 0;
                    break;
                default:
                    if (pig.IsPlayer && _handlers.TryGetValue(command.Kind, out IT0CommandHandler? handler) &&
                        handler.TryApply(pig, command, tick))
                        break;
                    RejectedCommands++;
                    break;
            }
        }

        private bool TryInteract(T0Pig pig, long tick)
        {
            var assignment = pig.Assignment;
            var basis = pig.Loadout;
            var point = Map.KeyPointAt(pig.X, pig.Z);
            if (assignment == null || basis == null || pig.IsMoving || tick < pig.ActionEndTick ||
                point == null || point.Type == "exit") return false;

            var context = Config.ContextAt(point.Id);
            var resources = new PigResourceState(pig.WeightKg, pig.Stamina);
            var loadout = assignment.ForAction(basis, context, true);
            bool activated = tick >= pig.NextAbilityTick && assignment.CanActivate(context) &&
                BreedLoadoutEvaluator.TryActivateAbility(loadout, resources).Succeeded;
            if (activated)
            {
                pig.WeightKg = resources.WeightKg;
                pig.Stamina = resources.Stamina;
                pig.NextAbilityTick = tick + (long)Math.Ceiling(resources.CooldownRemainingSeconds * SimTick.Hz);
            }
            else loadout = assignment.ForAction(basis, context, false);

            var action = BreedLoadoutEvaluator.EvaluateAction(loadout, 12f, 20f, activated);
            pig.ActionNoise = action.Noise;
            pig.ActionEndTick = tick + (long)Math.Ceiling(action.DurationSeconds * SimTick.Hz);
            return true;
        }

        private void Feed(T0Pig pig, long tick)
        {
            float gain = Config.FeedGainKg;
            pig.WeightKg += gain;
            pig.Meals++;
            pig.NextEatTick = tick + Config.EatCooldownTicks;
            if (_relay == null || !pig.IsPlayer) return;

            _relay.TryAddControlledPigWeight(pig.Id, gain);
            // R7 (sibling-skills.md): off-screen siblings grow once per meal schedule, not once per player feeding.
            if (pig.Meals <= _offscreenMealsApplied) return;
            _offscreenMealsApplied = pig.Meals;
            _relay.ApplyOffscreenGrowthFromPlayerGain(gain);
            foreach (T0Pig sibling in _pigs)
            {
                if (sibling.IsPlayer) continue;
                SiblingState? state = _relay.GetSibling(sibling.Id);
                if (state != null) sibling.WeightKg = state.WeightKg;
            }
        }

        private void Move(T0Pig pig)
        {
            long budget = Config.MoveSpeedMmPerTick;
            if (pig.Assignment != null)
                budget = Math.Max(1L, budget * pig.Assignment.Speed / 5);
            while (budget > 0 && pig.IsMoving)
            {
                var target = pig.Path[pig.PathIndex];
                long dx = target.X - pig.X, dz = target.Z - pig.Z;
                // Math.Sqrt is correctly rounded (IEEE 754), so the same inputs give the same step everywhere.
                long length = (long)Math.Sqrt(dx * dx + dz * dz);
                if (length <= budget)
                {
                    pig.X = target.X;
                    pig.Z = target.Z;
                    pig.MovedMm += length;
                    budget -= length;
                    pig.PathIndex++;
                    continue;
                }
                pig.X += (int)(dx * budget / length);
                pig.Z += (int)(dz * budget / length);
                pig.MovedMm += budget;
                budget = 0;
            }
            if (!pig.IsMoving)
            {
                pig.Path.Clear();
                pig.PathIndex = 0;
            }
        }

        private void VisitKeyPoint(T0Pig pig)
        {
            T0KeyPoint? kp = Map.KeyPointAt(pig.X, pig.Z);
            if (kp == null) return;
            if (_visited.Add(kp.Id)) _route.Add(kp.Id);
            if (kp.Type == "exit" && kp.SlotId == Map.Exits[0].SlotId) Escaped = true;
        }

        /// <summary>
        /// Canonical little-endian encoding of everything that decides future ticks: tick, seed, config,
        /// layout, pigs with their paths, controller state, route. It is the save-size proxy of the sibling
        /// models and the input of <see cref="StateHash"/>.
        /// </summary>
        public byte[] ExportState()
        {
            var w = new T0StateWriter();
            w.Write("t0.state.v1");
            w.Write(Tick);
            w.Write(Seed);
            w.Write(Map.LayoutHash);
            w.Write((int)Config.Model);
            w.Write(Config.Players);
            w.Write(Config.MoveSpeedMmPerTick);
            w.Write(Config.FeedGainKg);
            w.Write(Config.OffscreenGrowthFactor);
            w.Write(Config.EatCooldownTicks);
            Config.WriteContexts(w);
            w.Write(_pigs.Count);
            foreach (T0Pig pig in _pigs)
                WritePig(w, pig);
            w.Write(_controllers.Count);
            foreach (KeyValuePair<int, IController> entry in _controllers)
            {
                w.Write(entry.Key);
                w.Write((int)entry.Value.Kind);
                if (entry.Value is IT0StatefulController stateful) stateful.WriteState(w);
                else w.Write(entry.Value.GetType().FullName ?? "");
            }
            // Even after the queue drains, the next API command uses the sequence of its slot.
            if (_apiSequence.Count > 0)
            {
                w.Write("apiSequence");
                w.Write(_apiSequence.Count);
                foreach (KeyValuePair<int, uint> entry in _apiSequence)
                {
                    w.Write(entry.Key);
                    w.Write(entry.Value);
                }
            }
            w.Write(_pendingInputs.Count);
            foreach (SimCommand c in _pendingInputs)
            {
                w.Write(c.Tick);
                w.Write(c.PlayerSlot);
                w.Write(c.Sequence);
                w.Write(c.Kind);
                w.Write(c.Arg0);
                w.Write(c.Arg1);
            }
            w.Write(_route.Count);
            foreach (string id in _route) w.Write(id);
            w.Write(Escaped ? 1 : 0);
            w.Write(UnreachableGoals);
            w.Write(RejectedCommands);
            // Worlds without handlers keep the encoding (and the hashes) they had before handlers existed.
            if (_handlers.Count > 0)
            {
                w.Write("handlers");
                w.Write(_handlers.Count);
                foreach (KeyValuePair<int, IT0CommandHandler> entry in _handlers)
                {
                    w.Write(entry.Key);
                    if (entry.Value is IT0StatefulController stateful) stateful.WriteState(w);
                    else w.Write(entry.Value.GetType().FullName ?? "");
                }
            }
            return w.ToArray();
        }

        private void WritePig(T0StateWriter w, T0Pig pig)
        {
            w.Write(pig.Id);
            w.Write(pig.Slot);
            w.Write(pig.WeightKg);
            w.Write(pig.Meals);
            if (pig.Assignment != null)
            {
                w.Write("assignment");
                pig.Assignment.WriteState(w);
                w.Write(pig.ActionEndTick);
            }
            if (pig.NextAbilityTick != 0 || pig.ActionNoise != 0)
            {
                w.Write("resources");
                w.Write(pig.Stamina);
                w.Write(pig.ActionNoise);
                w.Write(pig.NextAbilityTick);
            }
            // Off-screen accumulator siblings never move or eat: position and timers are constants of the run.
            if (IsOffscreen(pig)) return;
            w.Write(pig.X);
            w.Write(pig.Z);
            w.Write(pig.NextEatTick);
            w.Write(pig.MovedMm);
            w.Write(pig.PathRemaining);
            for (int i = pig.PathIndex; i < pig.Path.Count; i++)
            {
                w.Write(pig.Path[i].X);
                w.Write(pig.Path[i].Z);
            }
        }

        /// <summary>Hash of <see cref="ExportState"/>: stable FNV-1a 64 with a final mix.</summary>
        public ulong StateHash() => StableHash.Mix64(StableHash.Fnv1a64(ExportState()));
    }
}
