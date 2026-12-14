using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>
    /// Unit cells on XZ, indexed [x,z], floor at y=0. A negative capacity means an opaque wall,
    /// otherwise it is the largest admitted size class (zero-based). Paths use four neighbours.
    /// </summary>
    public sealed class GridWorldQuery : IWorldQuery
    {
        private readonly int[,] _capacity;
        private int Width => _capacity.GetLength(0);
        private int Depth => _capacity.GetLength(1);

        public GridWorldQuery(int[,] capacity) => _capacity = (int[,])capacity.Clone();

        private bool Inside(Vector3 p) => p.X >= 0 && p.X < Width && p.Z >= 0 && p.Z < Depth;
        private static Vector3 Center(int x, int z) => new Vector3(x + 0.5f, 0, z + 0.5f);

        public bool TryFindPath(Vector3 start, Vector3 goal, int sizeClass, List<Vector3> path)
        {
            path.Clear();
            if (sizeClass < 0 || !Inside(start) || !Inside(goal) ||
                _capacity[(int)start.X, (int)start.Z] < sizeClass ||
                _capacity[(int)goal.X, (int)goal.Z] < sizeClass) return false;

            int first = (int)start.Z * Width + (int)start.X;
            int last = (int)goal.Z * Width + (int)goal.X;
            var parent = new int[_capacity.Length];
            Array.Fill(parent, -1);
            parent[first] = first;
            var queue = new Queue<int>();
            queue.Enqueue(first);
            while (queue.Count > 0 && parent[last] < 0)
            {
                int current = queue.Dequeue();
                int x = current % Width, z = current / Width;
                Visit(x - 1, z);
                Visit(x + 1, z);
                Visit(x, z - 1);
                Visit(x, z + 1);

                void Visit(int nx, int nz)
                {
                    if (nx < 0 || nx >= Width || nz < 0 || nz >= Depth || _capacity[nx, nz] < sizeClass) return;
                    int next = nz * Width + nx;
                    if (parent[next] != -1) return;
                    parent[next] = current;
                    queue.Enqueue(next);
                }
            }
            if (parent[last] < 0) return false;
            if (goal != start) path.Add(goal);
            for (int i = parent[last]; i != first; i = parent[i]) path.Add(Center(i % Width, i / Width));
            path.Add(start);
            path.Reverse();
            return true;
        }

        // Traverse cell boundaries along the actual segment. At a corner test both adjacent cells.
        public bool HasLineOfSight(Vector3 from, Vector3 to) => HasLineOfSight(from, to, 0);

        public bool HasLineOfSight(Vector3 from, Vector3 to, int sizeClass)
        {
            if (sizeClass < 0 || !Inside(from) || !Inside(to)) return false;
            int x = (int)from.X, z = (int)from.Z;
            int endX = (int)to.X, endZ = (int)to.Z;
            int sx = Math.Sign(endX - x), sz = Math.Sign(endZ - z);
            double dx = Math.Abs((double)to.X - from.X), dz = Math.Abs((double)to.Z - from.Z);
            while (_capacity[x, z] >= sizeClass)
            {
                if (x == endX && z == endZ) return true;
                double tx = x == endX ? double.PositiveInfinity : Math.Abs(x + (sx > 0 ? 1 : 0) - (double)from.X) * dz;
                double tz = z == endZ ? double.PositiveInfinity : Math.Abs(z + (sz > 0 ? 1 : 0) - (double)from.Z) * dx;
                if (tx == tz && (_capacity[x + sx, z] < sizeClass || _capacity[x, z + sz] < sizeClass)) return false;
                if (tx <= tz) x += sx;
                if (tz <= tx) z += sz;
            }
            return false;
        }

        /// <summary>Nearest point on a walkable cell at floor height. Ties use row then column.</summary>
        public bool TryGetNearestWalkable(Vector3 point, float maxDistance, int sizeClass, out Vector3 walkable)
        {
            walkable = default;
            if (sizeClass < 0 || !(maxDistance >= 0)) return false;
            double best = (double)maxDistance * maxDistance;
            bool found = false;
            for (int z = 0; z < Depth; z++)
            for (int x = 0; x < Width; x++)
            {
                if (_capacity[x, z] < sizeClass) continue;
                // The upper boundary belongs to the next cell. Stay one representable float inside.
                float Clamp(float value, int cell) => Math.Clamp(value, cell,
                    BitConverter.Int32BitsToSingle(BitConverter.SingleToInt32Bits(cell + 1f) - 1));
                var candidate = new Vector3(Clamp(point.X, x), 0, Clamp(point.Z, z));
                double distance = Vector3.DistanceSquared(candidate, point);
                if (!(distance <= best) || (found && distance == best)) continue;
                best = distance;
                found = true;
                walkable = candidate;
            }
            return found;
        }
    }
}
