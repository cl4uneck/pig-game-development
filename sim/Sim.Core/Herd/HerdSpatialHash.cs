using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core.Herd
{
    /// <summary>
    /// Uniform grid on XZ for neighbour queries (ADR-003). Entries are sorted by (cell, id), so lookups and
    /// visit order are stable on every platform: no hash codes and no dictionary iteration.
    /// </summary>
    internal sealed class HerdSpatialHash
    {
        private struct Entry
        {
            public long Cell;
            public int Id;
        }

        private sealed class EntryOrder : IComparer<Entry>
        {
            public static readonly EntryOrder Instance = new EntryOrder();
            public int Compare(Entry a, Entry b) => a.Cell != b.Cell ? a.Cell.CompareTo(b.Cell) : a.Id.CompareTo(b.Id);
        }

        private readonly float _cellSize;
        private Entry[] _entries = new Entry[0];
        private int _count;

        public HerdSpatialHash(float cellSize)
        {
            if (!float.IsFinite(cellSize) || cellSize <= 0f)
                throw new ArgumentOutOfRangeException(nameof(cellSize), cellSize, "Cell size must be finite and positive.");
            _cellSize = cellSize;
        }

        private static long Key(int x, int z) => ((long)x << 32) | (uint)z;

        private int CellOf(float value)
        {
            if (!float.IsFinite(value))
                throw new ArgumentOutOfRangeException(nameof(value), value, "Spatial hash coordinate must be finite.");
            float scaled = MathF.Floor(value / _cellSize);
            if (!float.IsFinite(scaled))
                throw new ArgumentOutOfRangeException(nameof(value), value, "Scaled spatial hash coordinate must be finite.");
            // Compare in double because (float)int.MaxValue rounds up to 2^31.
            double d = scaled;
            if (d >= int.MaxValue) return int.MaxValue;
            if (d <= int.MinValue) return int.MinValue;
            return (int)d;
        }

        public void Build(Vector2[] positions, int count)
        {
            if (_entries.Length < count) _entries = new Entry[count];
            for (int id = 0; id < count; id++)
                _entries[id] = new Entry { Cell = Key(CellOf(positions[id].X), CellOf(positions[id].Y)), Id = id };
            _count = count;
            Array.Sort(_entries, 0, count, EntryOrder.Instance);
        }

        /// <summary>Ids in the 3x3 cells around the point, ordered by cell (x, then z), then id.</summary>
        public void Query(Vector2 point, List<int> result)
        {
            result.Clear();
            int cx = CellOf(point.X), cz = CellOf(point.Y);
            int minX = cx == int.MinValue ? int.MinValue : cx - 1;
            int maxX = cx == int.MaxValue ? int.MaxValue : cx + 1;
            int minZ = cz == int.MinValue ? int.MinValue : cz - 1;
            int maxZ = cz == int.MaxValue ? int.MaxValue : cz + 1;
            for (long x = minX; x <= maxX; x++)
            for (long z = minZ; z <= maxZ; z++)
            {
                long key = Key((int)x, (int)z);
                for (int i = LowerBound(key); i < _count && _entries[i].Cell == key; i++) result.Add(_entries[i].Id);
            }
        }

        private int LowerBound(long key)
        {
            int lo = 0, hi = _count;
            while (lo < hi)
            {
                int mid = (lo + hi) >> 1;
                if (_entries[mid].Cell < key) lo = mid + 1;
                else hi = mid;
            }
            return lo;
        }
    }
}
