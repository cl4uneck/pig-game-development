using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core.LevelGen;

namespace Sim.Core.Bots
{
    /// <summary>Graph node of a module variation in module-local millimetres (XZ plane).</summary>
    public readonly struct ModuleGraphNode
    {
        public string Id { get; }
        public int X { get; }
        public int Z { get; }

        public ModuleGraphNode(string id, int x, int z)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            X = x;
            Z = z;
        }
    }

    public readonly struct ModuleGraphEdge
    {
        public string From { get; }
        public string To { get; }
        public int ClearanceWidthMm { get; }

        public ModuleGraphEdge(string from, string to, int clearanceWidthMm)
        {
            From = from ?? throw new ArgumentNullException(nameof(from));
            To = to ?? throw new ArgumentNullException(nameof(to));
            ClearanceWidthMm = clearanceWidthMm;
        }
    }

    public readonly struct ModuleKeyPoint
    {
        public string Id { get; }
        public string NodeId { get; }
        public string Type { get; }

        public ModuleKeyPoint(string id, string nodeId, string type)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            NodeId = nodeId ?? throw new ArgumentNullException(nameof(nodeId));
            Type = type ?? throw new ArgumentNullException(nameof(type));
        }
    }

    /// <summary>
    /// Passage graph of one module variation, read from content by the host (Sim.Core has no JSON reader).
    /// Footprint is the XZ rectangle of the module in local millimetres.
    /// </summary>
    public sealed class ModuleGraph
    {
        public string ModuleId { get; }
        public string VariationId { get; }
        public int MinX { get; }
        public int MinZ { get; }
        public int MaxX { get; }
        public int MaxZ { get; }
        public IReadOnlyList<ModuleGraphNode> Nodes { get; }
        public IReadOnlyList<ModuleGraphEdge> Edges { get; }
        public IReadOnlyList<ModuleKeyPoint> KeyPoints { get; }

        public ModuleGraph(string moduleId, string variationId, int minX, int minZ, int maxX, int maxZ,
            IEnumerable<ModuleGraphNode> nodes, IEnumerable<ModuleGraphEdge> edges, IEnumerable<ModuleKeyPoint> keyPoints)
        {
            if (maxX <= minX || maxZ <= minZ) throw new ArgumentException("Empty footprint for " + moduleId);
            ModuleId = moduleId;
            VariationId = variationId;
            (MinX, MinZ, MaxX, MaxZ) = (minX, minZ, maxX, maxZ);
            Nodes = new List<ModuleGraphNode>(nodes).AsReadOnly();
            Edges = new List<ModuleGraphEdge>(edges).AsReadOnly();
            KeyPoints = new List<ModuleKeyPoint>(keyPoints).AsReadOnly();
        }
    }

    /// <summary>Key point of a placed layout: slot-qualified id, type and the centre of its grid cell.</summary>
    public sealed class T0KeyPoint
    {
        public string Id { get; }
        public string Type { get; }
        public string SlotId { get; }
        public int X { get; }
        public int Z { get; }
        internal int Cell { get; }

        internal T0KeyPoint(string id, string type, string slotId, int x, int z, int cell)
        {
            (Id, Type, SlotId, X, Z, Cell) = (id, type, slotId, x, z, cell);
        }
    }

    /// <summary>
    /// T0 walk map of a layout: module graphs are placed by slot origin and rotation (ADR-004 skeleton
    /// convention), their edges are rasterised into 1 m cells and served by <see cref="GridWorldQuery"/>.
    /// Positions are integer world millimetres, so movement and hashing need no float rounding rules.
    /// </summary>
    public sealed class T0Map
    {
        public const int CellMm = 1000;

        private readonly int[,] _capacity;
        private readonly Dictionary<int, T0KeyPoint> _keyPointByCell = new Dictionary<int, T0KeyPoint>();
        private readonly List<Vector3> _path = new List<Vector3>();

        public int MinXMm { get; }
        public int MinZMm { get; }
        public int Width { get; }
        public int Depth { get; }
        public int WalkableCells { get; }
        public GridWorldQuery Query { get; }
        public IReadOnlyList<T0KeyPoint> KeyPoints { get; }
        public T0KeyPoint Spawn { get; }
        public IReadOnlyList<T0KeyPoint> Exits { get; }
        public IReadOnlyList<T0KeyPoint> Feeders { get; }
        public IReadOnlyList<T0KeyPoint> Hideouts { get; }

        /// <summary>Stable hash of the canonical layout descriptor this map was built from.</summary>
        public ulong LayoutHash { get; }

        /// <summary>
        /// Place every slot of the layout. slotOrigins holds each skeleton slot's minimum footprint corner
        /// in stage millimetres; graphs are keyed by (moduleId, variationId).
        /// </summary>
        public static T0Map Build(LayoutDescriptor layout, IReadOnlyDictionary<string, (int X, int Z)> slotOrigins,
            IReadOnlyDictionary<(string ModuleId, string VariationId), ModuleGraph> graphs, string entrySlotId, string exitSlotId)
        {
            if (layout == null) throw new ArgumentNullException(nameof(layout));
            var placed = new List<(string SlotId, ModuleGraph Graph, Dictionary<string, (int X, int Z)> Nodes, int MinX, int MinZ, int MaxX, int MaxZ)>();
            foreach (SlotPlacement slot in layout.Slots)
            {
                if (!slotOrigins.TryGetValue(slot.SlotId, out var origin))
                    throw new ArgumentException("Layout slot is not in the skeleton: " + slot.SlotId);
                if (!graphs.TryGetValue((slot.ModuleId, slot.VariationId), out ModuleGraph? graph))
                    throw new ArgumentException($"Unknown module variation {slot.ModuleId}/{slot.VariationId}");

                int cx = (graph.MinX + graph.MaxX) / 2, cz = (graph.MinZ + graph.MaxZ) / 2;
                (int X, int Z) Rotate(int x, int z)
                {
                    int dx = x - cx, dz = z - cz;
                    // Quarter turns clockwise seen from above with north = -z: north (0,-1) becomes east (1,0).
                    for (int r = 0; r < slot.Rotation; r++) (dx, dz) = (-dz, dx);
                    return (cx + dx, cz + dz);
                }

                var a = Rotate(graph.MinX, graph.MinZ);
                var b = Rotate(graph.MaxX, graph.MaxZ);
                int rotMinX = Math.Min(a.X, b.X), rotMinZ = Math.Min(a.Z, b.Z);
                int rotMaxX = Math.Max(a.X, b.X), rotMaxZ = Math.Max(a.Z, b.Z);
                int offX = origin.X - rotMinX, offZ = origin.Z - rotMinZ;
                var nodes = new Dictionary<string, (int X, int Z)>(StringComparer.Ordinal);
                foreach (ModuleGraphNode node in graph.Nodes)
                {
                    var p = Rotate(node.X, node.Z);
                    if (nodes.ContainsKey(node.Id)) throw new ArgumentException("Duplicate node " + node.Id);
                    nodes.Add(node.Id, (p.X + offX, p.Z + offZ));
                }
                placed.Add((slot.SlotId, graph, nodes, rotMinX + offX, rotMinZ + offZ, rotMaxX + offX, rotMaxZ + offZ));
            }

            int minX = int.MaxValue, minZ = int.MaxValue, maxX = int.MinValue, maxZ = int.MinValue;
            foreach (var p in placed)
            {
                minX = Math.Min(minX, p.MinX);
                minZ = Math.Min(minZ, p.MinZ);
                maxX = Math.Max(maxX, p.MaxX);
                maxZ = Math.Max(maxZ, p.MaxZ);
            }
            int width = (maxX - minX + CellMm - 1) / CellMm, depth = (maxZ - minZ + CellMm - 1) / CellMm;
            var capacity = new int[width, depth];
            for (int x = 0; x < width; x++)
                for (int z = 0; z < depth; z++)
                    capacity[x, z] = -1;

            int CellX(int x) => Math.Min((x - minX) / CellMm, width - 1);
            int CellZ(int z) => Math.Min((z - minZ) / CellMm, depth - 1);

            foreach (var p in placed)
            {
                foreach (ModuleGraphEdge edge in p.Graph.Edges)
                {
                    if (!p.Nodes.TryGetValue(edge.From, out var from) || !p.Nodes.TryGetValue(edge.To, out var to))
                        throw new ArgumentException($"Edge {edge.From}->{edge.To} references an unknown node in {p.SlotId}");
                    int sizeClass = edge.ClearanceWidthMm >= 1200 ? 2 : edge.ClearanceWidthMm >= 800 ? 1 : 0;
                    long dx = to.X - from.X, dz = to.Z - from.Z;
                    int steps = (int)(Math.Max(Math.Abs(dx), Math.Abs(dz)) / 100) + 1;
                    int prevX = CellX(from.X), prevZ = CellZ(from.Z);
                    for (int i = 0; i <= steps; i++)
                    {
                        int x = CellX((int)(from.X + dx * i / steps)), z = CellZ((int)(from.Z + dz * i / steps));
                        // A diagonal cell step also opens the corner cell, so four-neighbour paths stay connected.
                        if (x != prevX && z != prevZ) Mark(prevX, z, sizeClass);
                        Mark(x, z, sizeClass);
                        (prevX, prevZ) = (x, z);
                    }
                }
            }

            void Mark(int x, int z, int sizeClass) => capacity[x, z] = Math.Max(capacity[x, z], sizeClass);

            var keyPoints = new List<T0KeyPoint>();
            foreach (var p in placed)
            {
                foreach (ModuleKeyPoint kp in p.Graph.KeyPoints)
                {
                    if (!p.Nodes.TryGetValue(kp.NodeId, out var at))
                        throw new ArgumentException($"Key point {kp.Id} references unknown node {kp.NodeId} in {p.SlotId}");
                    int x = CellX(at.X), z = CellZ(at.Z);
                    if (capacity[x, z] < 0) Mark(x, z, 0);
                    keyPoints.Add(new T0KeyPoint(p.SlotId + "." + kp.Id, kp.Type, p.SlotId,
                        minX + x * CellMm + CellMm / 2, minZ + z * CellMm + CellMm / 2, z * width + x));
                }
            }
            keyPoints.Sort((l, r) => string.CompareOrdinal(l.Id, r.Id));
            return new T0Map(layout, capacity, minX, minZ, keyPoints, entrySlotId, exitSlotId);
        }

        private T0Map(LayoutDescriptor layout, int[,] capacity, int minX, int minZ, List<T0KeyPoint> keyPoints,
            string entrySlotId, string exitSlotId)
        {
            _capacity = capacity;
            MinXMm = minX;
            MinZMm = minZ;
            Width = capacity.GetLength(0);
            Depth = capacity.GetLength(1);
            Query = new GridWorldQuery(capacity);
            LayoutHash = StableHash.Mix64(StableHash.Fnv1a64(layout.CanonicalBytes()));
            int walkable = 0;
            foreach (int c in capacity)
                if (c >= 0) walkable++;
            WalkableCells = walkable;

            KeyPoints = keyPoints.AsReadOnly();
            foreach (T0KeyPoint kp in keyPoints)
                if (!_keyPointByCell.ContainsKey(kp.Cell)) _keyPointByCell.Add(kp.Cell, kp);

            T0KeyPoint? spawn = null;
            var exits = new List<T0KeyPoint>();
            var feeders = new List<T0KeyPoint>();
            var hideouts = new List<T0KeyPoint>();
            foreach (T0KeyPoint kp in keyPoints)
            {
                if (kp.Type == "spawn" && kp.SlotId == entrySlotId && spawn == null) spawn = kp;
                else if (kp.Type == "exit" && kp.SlotId == exitSlotId) exits.Add(kp);
                else if (kp.Type == "objective") feeders.Add(kp);
                else if (kp.Type == "hideout") hideouts.Add(kp);
            }
            Spawn = spawn ?? throw new ArgumentException("Entry slot has no spawn key point: " + entrySlotId);
            if (exits.Count == 0) throw new ArgumentException("Exit slot has no exit key point: " + exitSlotId);
            if (feeders.Count == 0) throw new ArgumentException("Layout has no objective key point (feeder).");
            Exits = exits.AsReadOnly();
            Feeders = feeders.AsReadOnly();
            Hideouts = hideouts.AsReadOnly();
        }

        public int Capacity(int cellX, int cellZ) => _capacity[cellX, cellZ];

        /// <summary>Cell index (z * Width + x) of a world point, or -1 outside the map.</summary>
        public int CellOf(int x, int z)
        {
            if (x < MinXMm || z < MinZMm) return -1;
            int cx = (x - MinXMm) / CellMm, cz = (z - MinZMm) / CellMm;
            return cx < Width && cz < Depth ? cz * Width + cx : -1;
        }

        public T0KeyPoint? KeyPointAt(int x, int z)
        {
            int cell = CellOf(x, z);
            return cell >= 0 && _keyPointByCell.TryGetValue(cell, out T0KeyPoint? kp) ? kp : null;
        }

        public T0KeyPoint? FindKeyPoint(string id)
        {
            foreach (T0KeyPoint kp in KeyPoints)
                if (kp.Id == id) return kp;
            return null;
        }

        /// <summary>
        /// Path from a world point to the centre of the goal cell, as world millimetre waypoints after the start.
        /// Not thread-safe: one map per world.
        /// </summary>
        public bool TryFindPath(int fromX, int fromZ, int toX, int toZ, int sizeClass, List<(int X, int Z)> waypoints)
        {
            waypoints.Clear();
            int from = CellOf(fromX, fromZ), to = CellOf(toX, toZ);
            if (from < 0 || to < 0) return false;
            var start = new Vector3(from % Width + 0.5f, 0, from / Width + 0.5f);
            var goal = new Vector3(to % Width + 0.5f, 0, to / Width + 0.5f);
            if (!Query.TryFindPath(start, goal, sizeClass, _path)) return false;
            for (int i = 1; i < _path.Count; i++)
            {
                // Cell centres are k + 0.5 exactly, so the conversion back to millimetres is exact.
                waypoints.Add((MinXMm + (int)(_path[i].X * CellMm), MinZMm + (int)(_path[i].Z * CellMm)));
            }
            return true;
        }
    }
}
