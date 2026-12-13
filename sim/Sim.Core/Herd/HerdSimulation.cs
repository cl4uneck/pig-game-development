using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core.Herd
{
    /// <summary>Read-only view of one herd pig.</summary>
    public readonly struct HerdPigState
    {
        public HerdPigState(int id, int group, int rank, int sizeClass, Vector3 position, Vector3 velocity,
            bool arrived, int stuckTicks)
        {
            Id = id;
            Group = group;
            Rank = rank;
            SizeClass = sizeClass;
            Position = position;
            Velocity = velocity;
            Arrived = arrived;
            StuckTicks = stuckTicks;
        }

        public int Id { get; }
        public int Group { get; }
        /// <summary>Hierarchy rank: higher is more dominant. The top rank of a group leads it.</summary>
        public int Rank { get; }
        public int SizeClass { get; }
        public Vector3 Position { get; }
        public Vector3 Velocity { get; }
        public bool Arrived { get; }
        /// <summary>Ticks since the pig last got closer to its goal along its path (reset on arrival).</summary>
        public int StuckTicks { get; }
    }

    /// <summary>
    /// Herd in Sim.Core (ADR-003, roadmap 2.3.1): boids steering over a spatial hash, hierarchy rank as yield
    /// priority, one path query per group. The leader (top rank) follows the group path and paces the group;
    /// followers follow the same path no further than the leader's waypoint. A pig that makes no progress
    /// replans alone, then passes through other pigs until it moves again. All state is on the floor (y = 0),
    /// updated at <see cref="SimTick.Hz"/> in id order from the previous tick's positions.
    /// </summary>
    public sealed class HerdSimulation
    {
        private const float Dt = (float)SimTick.SecondsPerTick;

        private sealed class Pig
        {
            public int Group, Rank, SizeClass;
            public Vector2 Position, Velocity;
            public int Waypoint;
            public readonly List<Vector3> Personal = new List<Vector3>();
            public float[] PersonalSuffix = new float[0];
            public int PersonalWaypoint;
            public bool UsingPersonal, Arrived, Ghost, ResetBest = true;
            public float BestRemaining;
            public int StuckTicks;
        }

        private sealed class Group
        {
            public readonly List<int> Members = new List<int>();
            public int Leader = -1, MaxSizeClass;
            public readonly List<Vector3> Path = new List<Vector3>();
            public float[] Suffix = new float[0];
            public bool HasGoal, LeaderArrived;
            public float LeaderSpeedFactor = 1;
        }

        private readonly IWorldQuery _world;
        private readonly HerdTunables _t;
        private readonly HerdSpatialHash _hash;
        private readonly List<Pig> _pigs = new List<Pig>();
        private readonly SortedDictionary<int, Group> _groups = new SortedDictionary<int, Group>();
        private readonly List<int> _neighbors = new List<int>();
        private Vector2[] _prevPosition = new Vector2[0], _prevVelocity = new Vector2[0];
        private bool[] _prevArrived = new bool[0];
        private int[] _prevWaypoint = new int[0];
        private readonly SimTick _tick = new SimTick();

        public HerdSimulation(IWorldQuery world, HerdTunables tunables)
        {
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _t = tunables ?? throw new ArgumentNullException(nameof(tunables));
            _hash = new HerdSpatialHash(_t.NeighborRadius);
        }

        public long Tick => _tick.Current;
        public int PigCount => _pigs.Count;
        /// <summary>Calls to <see cref="IWorldQuery.TryFindPath"/>: one per group goal plus stuck replans.</summary>
        public int PathQueries { get; private set; }
        public int Replans { get; private set; }
        public int GhostActivations { get; private set; }
        /// <summary>Longest stuck streak of any pig so far, in ticks.</summary>
        public int MaxStuckTicks { get; private set; }

        public int AddPig(Vector3 position, int group, int rank, int sizeClass)
        {
            if (sizeClass < 0) throw new ArgumentOutOfRangeException(nameof(sizeClass));
            int id = _pigs.Count;
            _pigs.Add(new Pig
            {
                Group = group, Rank = rank, SizeClass = sizeClass, Position = Flat(position), Arrived = true,
            });
            if (!_groups.TryGetValue(group, out var g)) _groups.Add(group, g = new Group());
            g.Members.Add(id);
            g.MaxSizeClass = Math.Max(g.MaxSizeClass, sizeClass);
            if (g.Leader < 0 || rank > _pigs[g.Leader].Rank) g.Leader = id;
            return id;
        }

        public HerdPigState GetPig(int id)
        {
            var p = _pigs[id];
            return new HerdPigState(id, p.Group, p.Rank, p.SizeClass, Lift(p.Position), Lift(p.Velocity), p.Arrived, p.StuckTicks);
        }

        public int GetLeader(int group) => _groups[group].Leader;

        /// <summary>True once the leader has reached the current goal.</summary>
        public bool IsGroupArrived(int group) => _groups[group].LeaderArrived;

        /// <summary>One path query from the leader for the whole group. False (and no goal) when unreachable.</summary>
        public bool SetGroupGoal(int group, Vector3 goal)
        {
            var g = _groups[group];
            var leader = _pigs[g.Leader];
            PathQueries++;
            g.HasGoal = _world.TryFindPath(Lift(leader.Position), Flat3(goal), g.MaxSizeClass, g.Path);
            g.LeaderArrived = false;
            g.Suffix = SuffixLengths(g.Path);
            foreach (int id in g.Members)
            {
                var p = _pigs[id];
                p.Arrived = !g.HasGoal;
                p.UsingPersonal = false;
                p.ResetBest = true;
                p.Waypoint = 0;
                if (!g.HasGoal) continue;
                // Join at the nearest visible waypoint, otherwise walk alone to the start of the group path.
                float best = float.PositiveInfinity;
                for (int w = 0; w < g.Path.Count; w++)
                {
                    float d = Vector2.DistanceSquared(p.Position, Flat(g.Path[w]));
                    if (d < best && _world.HasLineOfSight(Lift(p.Position), g.Path[w]))
                    {
                        best = d;
                        p.Waypoint = w;
                    }
                }
                if (float.IsPositiveInfinity(best)) Replan(p, g);
            }
            return g.HasGoal;
        }

        public void Step()
        {
            int n = _pigs.Count;
            if (_prevPosition.Length < n)
            {
                _prevPosition = new Vector2[n];
                _prevVelocity = new Vector2[n];
                _prevArrived = new bool[n];
                _prevWaypoint = new int[n];
            }
            for (int i = 0; i < n; i++)
            {
                var p = _pigs[i];
                _prevPosition[i] = p.Position;
                _prevVelocity[i] = p.Velocity;
                _prevArrived[i] = p.Arrived;
                _prevWaypoint[i] = p.Waypoint;
            }
            _hash.Build(_prevPosition, n);

            foreach (var g in _groups.Values)
            {
                int lagging = 0, followers = 0;
                Vector2 lead = _prevPosition[g.Leader];
                foreach (int id in g.Members)
                {
                    if (id == g.Leader || _prevArrived[id]) continue;
                    followers++;
                    if (Vector2.Distance(_prevPosition[id], lead) > _t.LeaderLagDistance) lagging++;
                }
                g.LeaderSpeedFactor = lagging * 2 > followers ? _t.LeaderWaitSpeedFactor : 1f;
            }

            for (int id = 0; id < n; id++) StepPig(id);

            foreach (var g in _groups.Values)
                if (g.HasGoal && !g.LeaderArrived && _pigs[g.Leader].Arrived) g.LeaderArrived = true;
            _tick.Advance();
        }

        private void StepPig(int id)
        {
            var p = _pigs[id];
            var g = _groups[p.Group];
            bool isLeader = id == g.Leader;
            Vector2 pos = _prevPosition[id], vel = _prevVelocity[id];

            Vector2? target = null;
            if (!p.Arrived && g.HasGoal)
            {
                float remaining = AdvanceAndMeasure(p, g, isLeader, pos, out var t, out bool waiting);
                target = t;
                TrackProgress(p, remaining, waiting);
                if (isLeader && p.Waypoint == g.Path.Count - 1 && !p.UsingPersonal &&
                    Vector2.Distance(pos, t) < _t.ArriveRadius)
                    Arrive(p);
            }

            // Boids over the previous tick: separation from every pig, alignment and cohesion within the group.
            _hash.Query(pos, _neighbors);
            Vector2 separation = Vector2.Zero, alignment = Vector2.Zero, centre = Vector2.Zero;
            int mates = 0;
            bool nearArrivedMate = false;
            float sepR = _t.SeparationRadius, nbrR2 = _t.NeighborRadius * _t.NeighborRadius;
            foreach (int other in _neighbors)
            {
                if (other == id) continue;
                Vector2 offset = pos - _prevPosition[other];
                float d2 = offset.LengthSquared();
                if (d2 >= nbrR2) continue;
                if (!p.Ghost && d2 < sepR * sepR)
                {
                    float d = MathF.Sqrt(d2);
                    // Coincident pigs split along a fixed axis chosen by id order.
                    Vector2 dir = d > 1e-5f ? offset / d : new Vector2(id < other ? -1 : 1, 0);
                    int otherRank = _pigs[other].Rank;
                    float share = otherRank > p.Rank ? 1 + _t.RankYieldShare : otherRank < p.Rank ? 1 - _t.RankYieldShare : 1;
                    separation += dir * ((1 - d / sepR) * share);
                }
                if (_pigs[other].Group != p.Group) continue;
                alignment += _prevVelocity[other];
                centre += _prevPosition[other];
                mates++;
                if (_prevArrived[other]) nearArrivedMate = true;
            }

            // Once the leader is there, followers that see the goal settle next to a settled mate, so the group
            // fills the goal area instead of crowding one point.
            if (!p.Arrived && !isLeader && g.LeaderArrived && target.HasValue && !p.UsingPersonal &&
                p.Waypoint == g.Path.Count - 1 &&
                (Vector2.Distance(pos, target.Value) < _t.ArriveRadius || nearArrivedMate && SettledMateInSight(id, pos)))
            {
                Arrive(p);
                target = null;
            }

            float maxSpeed = _t.MaxSpeed * (isLeader ? g.LeaderSpeedFactor : 1f);
            Vector2 desired = Vector2.Zero;
            if (target.HasValue && !p.Arrived)
            {
                Vector2 to = target.Value - pos;
                float len = to.Length();
                if (len > 1e-5f) desired = to * (maxSpeed / len);
            }
            Vector2 accel = (desired - vel) * _t.SeekGain + separation * _t.SeparationAccel;
            if (mates > 0 && !p.Ghost)
            {
                accel += (alignment / mates - vel) * _t.AlignmentGain;
                accel += (centre / mates - pos) * _t.CohesionGain;
            }
            float a = accel.Length();
            if (a > _t.MaxAccel) accel *= _t.MaxAccel / a;
            vel += accel * Dt;
            float speed = vel.Length();
            if (speed > maxSpeed) vel *= maxSpeed / speed;

            // Walls: move along the segment if visible, otherwise slide along one axis.
            Vector2 next = pos + vel * Dt;
            if (!Clear(pos, next))
            {
                var alongX = new Vector2(next.X, pos.Y);
                var alongZ = new Vector2(pos.X, next.Y);
                if (Clear(pos, alongX)) { next = alongX; vel.Y = 0; }
                else if (Clear(pos, alongZ)) { next = alongZ; vel.X = 0; }
                else { next = pos; vel = Vector2.Zero; }
            }
            p.Position = next;
            p.Velocity = vel;
        }

        /// <summary>Advances the pig's waypoint and returns the remaining path length to the group goal.</summary>
        private float AdvanceAndMeasure(Pig p, Group g, bool isLeader, Vector2 pos, out Vector2 target, out bool waiting)
        {
            waiting = false;
            if (p.UsingPersonal)
            {
                int last = p.Personal.Count - 1;
                if (p.PersonalWaypoint < last && Vector2.Distance(pos, Flat(p.Personal[p.PersonalWaypoint])) < _t.WaypointRadius)
                    p.PersonalWaypoint++;
                else if (p.PersonalWaypoint < last && Clear(pos, Flat(p.Personal[p.PersonalWaypoint + 1])))
                    p.PersonalWaypoint++;
                target = Flat(p.Personal[p.PersonalWaypoint]);
                if (p.PersonalWaypoint < last || Vector2.Distance(pos, target) >= _t.WaypointRadius)
                    return Vector2.Distance(pos, target) + p.PersonalSuffix[p.PersonalWaypoint] + g.Suffix[p.Waypoint];
                p.UsingPersonal = false; // back on the group path at the waypoint it was heading to
            }

            // A follower never runs ahead of the leader's waypoint (previous tick), so the leader sets the pace.
            int cap = isLeader || g.LeaderArrived ? g.Path.Count - 1 : Math.Min(g.Path.Count - 1, _prevWaypoint[g.Leader]);
            if (p.Waypoint < cap && Vector2.Distance(pos, Flat(g.Path[p.Waypoint])) < _t.WaypointRadius) p.Waypoint++;
            else if (p.Waypoint < cap && Clear(pos, Flat(g.Path[p.Waypoint + 1]))) p.Waypoint++;
            target = Flat(g.Path[p.Waypoint]);
            float distance = Vector2.Distance(pos, target);
            // At the leader's waypoint (or ahead of it) a follower waits: the leader's own streak shows a stall.
            int end = g.Path.Count - 1;
            waiting = !isLeader && p.Waypoint >= cap && distance < (p.Waypoint == end ? _t.ArriveRadius : _t.WaypointRadius);
            return distance + g.Suffix[p.Waypoint];
        }

        private void TrackProgress(Pig p, float remaining, bool waiting)
        {
            if (waiting)
            {
                p.StuckTicks = 0;
                p.Ghost = false;
                p.ResetBest = true;
                return;
            }
            if (p.ResetBest)
            {
                // A new path is not progress by itself: the streak keeps running until the pig gets closer.
                p.ResetBest = false;
                p.BestRemaining = remaining;
                p.StuckTicks++;
            }
            else if (remaining < p.BestRemaining - _t.ProgressEpsilon)
            {
                p.BestRemaining = remaining;
                p.StuckTicks = 0;
                p.Ghost = false;
            }
            else p.StuckTicks++;

            MaxStuckTicks = Math.Max(MaxStuckTicks, p.StuckTicks);
            int repath = _t.Ticks(_t.RepathAfterSeconds);
            if (p.StuckTicks >= repath && p.StuckTicks % repath == 0) Replan(p, _groups[p.Group]);
            if (!p.Ghost && p.StuckTicks >= _t.Ticks(_t.GhostAfterSeconds))
            {
                p.Ghost = true;
                GhostActivations++;
            }
        }

        /// <summary>Own path from the pig to the group waypoint it is heading to; any size if its own fails.</summary>
        private void Replan(Pig p, Group g)
        {
            Replans++;
            Vector3 goal = g.Path[p.Waypoint];
            PathQueries++;
            bool found = _world.TryFindPath(Lift(p.Position), goal, p.SizeClass, p.Personal);
            if (!found && p.SizeClass > 0)
            {
                PathQueries++;
                found = _world.TryFindPath(Lift(p.Position), goal, 0, p.Personal);
            }
            if (!found) return;
            p.UsingPersonal = true;
            p.PersonalWaypoint = 0;
            p.PersonalSuffix = SuffixLengths(p.Personal);
            p.ResetBest = true;
        }

        private bool SettledMateInSight(int id, Vector2 pos)
        {
            float r2 = _t.NeighborRadius * _t.NeighborRadius;
            foreach (int other in _neighbors)
                if (other != id && _prevArrived[other] && _pigs[other].Group == _pigs[id].Group &&
                    Vector2.DistanceSquared(pos, _prevPosition[other]) < r2 && Clear(pos, _prevPosition[other]))
                    return true;
            return false;
        }

        private static void Arrive(Pig p)
        {
            p.Arrived = true;
            p.UsingPersonal = false;
            p.Ghost = false;
            p.StuckTicks = 0;
        }

        private bool Clear(Vector2 from, Vector2 to) => _world.HasLineOfSight(Lift(from), Lift(to));

        private static float[] SuffixLengths(List<Vector3> path)
        {
            var suffix = new float[path.Count];
            for (int i = path.Count - 2; i >= 0; i--) suffix[i] = suffix[i + 1] + Vector2.Distance(Flat(path[i]), Flat(path[i + 1]));
            return suffix;
        }

        private static Vector2 Flat(Vector3 v) => new Vector2(v.X, v.Z);
        private static Vector3 Flat3(Vector3 v) => new Vector3(v.X, 0, v.Z);
        private static Vector3 Lift(Vector2 v) => new Vector3(v.X, 0, v.Y);

        /// <summary>FNV-1a over tick and every pig's position, velocity and arrival, in id order.</summary>
        public ulong StateHash()
        {
            Span<byte> bytes = stackalloc byte[17];
            BinaryPrimitives.WriteInt64LittleEndian(bytes, _tick.Current);
            ulong hash = StableHash.Fnv1a64(bytes.Slice(0, 8));
            foreach (var p in _pigs)
            {
                BinaryPrimitives.WriteInt32LittleEndian(bytes, BitConverter.SingleToInt32Bits(p.Position.X));
                BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(4), BitConverter.SingleToInt32Bits(p.Position.Y));
                BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(8), BitConverter.SingleToInt32Bits(p.Velocity.X));
                BinaryPrimitives.WriteInt32LittleEndian(bytes.Slice(12), BitConverter.SingleToInt32Bits(p.Velocity.Y));
                bytes[16] = p.Arrived ? (byte)1 : (byte)0;
                hash = StableHash.Fnv1a64(bytes, hash);
            }
            return hash;
        }
    }
}
