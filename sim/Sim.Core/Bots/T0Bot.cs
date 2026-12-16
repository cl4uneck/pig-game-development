using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace Sim.Core.Bots
{
    /// <summary>Little-endian canonical writer for T0 state; floats use canonical bits (-0 equals +0).</summary>
    public sealed class T0StateWriter
    {
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly MemoryStream _stream = new MemoryStream();
        private readonly BinaryWriter _writer;

        public T0StateWriter() => _writer = new BinaryWriter(_stream, Utf8);

        public void Write(int value) => _writer.Write(value);
        public void Write(uint value) => _writer.Write(value);
        public void Write(long value) => _writer.Write(value);
        public void Write(ulong value) => _writer.Write(value);

        public void Write(float value)
        {
            if (float.IsNaN(value) || float.IsInfinity(value)) throw new InvalidOperationException("Non-finite float in T0 state.");
            _writer.Write(value == 0f ? 0 : BitConverter.SingleToInt32Bits(value));
        }

        public void Write(string value)
        {
            byte[] bytes = Utf8.GetBytes(value);
            _writer.Write(bytes.Length);
            _writer.Write(bytes);
        }

        public byte[] ToArray()
        {
            _writer.Flush();
            return _stream.ToArray();
        }
    }

    /// <summary>A controller whose private state decides its future commands and so belongs to the state hash.</summary>
    public interface IT0StatefulController
    {
        void WriteState(T0StateWriter writer);
    }

    /// <summary>
    /// Test bot and NPC sibling AI on the shared controller interface (ADR-003, ADR-008): the same class
    /// drives a bot on a player slot (Kind = Bot) and a fully simulated sibling (Kind = Ai).
    /// Policies:
    /// <list type="bullet">
    /// <item><c>idle</c>: no commands.</item>
    /// <item><c>wander</c>: seeded random key point, dwell, repeat.</item>
    /// <item><c>forage</c>: feeder when the meal cooldown is over, otherwise a seeded hideout; eats on arrival.</item>
    /// <item><c>route</c>: spawn, every objective (eats), then the first exit; idle afterwards.</item>
    /// </list>
    /// Parameter <c>dwell_ticks</c> (default 60) sets the pause at each reached point.
    /// </summary>
    public sealed class T0Bot : IController, IT0StatefulController
    {
        public const string Idle = "idle";
        public const string Wander = "wander";
        public const string Forage = "forage";
        public const string Route = "route";
        public const int DefaultDwellTicks = 60;

        private static readonly string[] Policies = { Idle, Wander, Forage, Route };

        private readonly T0World _world;
        private readonly Pcg32 _rng;
        private readonly int _dwellTicks;
        private uint _sequence;
        private long _waitUntil;
        private bool _travelling;
        private int _routeStep;
        private T0KeyPoint? _target;

        public ControllerKind Kind { get; }
        public int PlayerSlot { get; }
        public string Policy { get; }
        public BotSlot? Assignment { get; }
        private readonly ResolvedLoadout? _loadout;

        public T0Bot(T0World world, int slot, string policy, IReadOnlyDictionary<string, string>? parameters,
            ControllerKind kind = ControllerKind.Bot, BotRoster? roster = null)
        {
            _world = world ?? throw new ArgumentNullException(nameof(world));
            if (Array.IndexOf(Policies, policy) < 0) throw new ArgumentException("Unknown bot policy: " + policy);
            if (world.GetPigBySlot(slot) == null) throw new ArgumentException("Unknown controller slot " + slot);
            roster ??= world.Config.Roster;
            if (roster != null && world.GetPigBySlot(slot)!.IsPlayer)
            {
                roster.Validate(world.Config.Players);
                Assignment = roster[slot];
                _loadout = Assignment.Resolve(world.Seed, slot);
            }
            Policy = policy;
            PlayerSlot = slot;
            Kind = kind;
            _dwellTicks = DefaultDwellTicks;
            if (parameters != null)
            {
                foreach (KeyValuePair<string, string> p in parameters)
                {
                    if (p.Key != "dwell_ticks") throw new ArgumentException("Unknown bot parameter: " + p.Key);
                    if (!int.TryParse(p.Value, NumberStyles.None, CultureInfo.InvariantCulture, out _dwellTicks) ||
                        _dwellTicks > 100_000)
                        throw new ArgumentException("dwell_ticks requires an integer from 0 to 100000");
                }
            }
            _rng = RngStreams.Create(world.Seed, "t0.bot/" + slot.ToString(CultureInfo.InvariantCulture));
        }

        public void CollectCommands(long tick, CommandQueue queue)
        {
            if (Policy == Idle) return;
            T0Pig pig = _world.GetPigBySlot(PlayerSlot)!;
            if (pig.IsMoving || tick < pig.ActionEndTick) return;
            if (Assignment != null && pig.ActionEndTick > 0 &&
                tick < pig.ActionEndTick + _dwellTicks * Assignment.PauseQuarters / 4) return;

            if (_travelling)
            {
                T0KeyPoint? at = _world.Map.KeyPointAt(pig.X, pig.Z);
                if (Policy == Route && _target != null && (at != _target || pig.X != _target.X || pig.Z != _target.Z))
                {
                    if (tick >= _waitUntil) ResumeRoute(pig, at, _target, queue, tick);
                    return;
                }

                _travelling = false;
                bool interact = Assignment != null && at != null && at.Type != "exit";
                if (interact) Send(queue, tick, T0CommandKind.Interact, 0, 0);
                else _waitUntil = tick + _dwellTicks;
                if (at != null && at.Type == "objective" && tick >= pig.NextEatTick && Policy != Wander)
                    Send(queue, tick, T0CommandKind.Eat, 0, 0);
                if (interact) return;
            }
            if (tick < _waitUntil) return;

            T0KeyPoint? next = NextTarget(pig, tick);
            if (next == null) return;
            _target = next;
            _travelling = true;
            Send(queue, tick, T0CommandKind.MoveTo, next.X, next.Z);
        }

        private void ResumeRoute(T0Pig pig, T0KeyPoint? at, T0KeyPoint target, CommandQueue queue, long tick)
        {
            int x = target.X, z = target.Z;
            if (at == target)
            {
                // Stop inside the last cell: a same-cell MoveTo has no waypoints. Re-enter from
                // the approach cell so the world records a completed move (including escape).
                int dx = pig.X - x, dz = pig.Z - z;
                if (Math.Abs(dx) > Math.Abs(dz)) x += Math.Sign(dx) * T0Map.CellMm;
                else z += Math.Sign(dz) * T0Map.CellMm;
            }
            Send(queue, tick, T0CommandKind.MoveTo, x, z);
            // Retry immediately on the first interruption, then bound path queries for an isolated goal.
            _waitUntil = tick + SimTick.Hz;
        }

        /// <summary>Apply the same assignment to the caller's final outcome (M4 corpus runner).</summary>
        public RunScoreBreakdown Score(RunOutcome outcome, int stage, double generationMult = 1.0) =>
            new RunScoringCalculator().CalculateScore(outcome, stage,
                Assignment?.ScoreMult ?? 1.0, generationMult,
                (_loadout?.TraitMultCenti ?? 100) / 100.0);

        private T0KeyPoint? NextTarget(T0Pig pig, long tick)
        {
            T0Map map = _world.Map;
            switch (Policy)
            {
                case Wander:
                    return map.KeyPoints[_rng.NextInt(map.KeyPoints.Count)];
                case Forage:
                    if (tick >= pig.NextEatTick) return map.Feeders[_rng.NextInt(map.Feeders.Count)];
                    return map.Hideouts.Count > 0
                        ? map.Hideouts[_rng.NextInt(map.Hideouts.Count)]
                        : map.KeyPoints[_rng.NextInt(map.KeyPoints.Count)];
                default:
                    int step = _routeStep++;
                    if (step == 0) return map.Spawn;
                    if (step <= map.Feeders.Count) return map.Feeders[step - 1];
                    return step == map.Feeders.Count + 1 ? map.Exits[0] : null;
            }
        }

        private void Send(CommandQueue queue, long tick, int kind, int arg0, int arg1)
        {
            queue.TryEnqueue(new SimCommand(tick, PlayerSlot, _sequence, kind, arg0, arg1));
            _sequence++;
        }

        public void WriteState(T0StateWriter writer)
        {
            writer.Write(Policy);
            writer.Write(_dwellTicks);
            writer.Write(_rng.State);
            writer.Write(_sequence);
            writer.Write(_waitUntil);
            writer.Write(_travelling ? 1 : 0);
            writer.Write(_routeStep);
            writer.Write(_target?.Id ?? "");
            Assignment?.WriteState(writer);
        }
    }
}
