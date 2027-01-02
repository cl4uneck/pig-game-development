using System;
using System.Collections.Generic;
using System.Linq;
using Sim.Core;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using UnityEngine;
using UnityEngine.AI;

namespace Pig.LevelValidation
{
    /// <summary>
    /// Optional physical-world overrides for L2 synthetic control pairs (m2-validator-agreement.md):
    /// allows blocking a corridor, narrowing physical clearance, or adding a raycast occluder in Unity
    /// without altering the L1 graph inputs.
    /// </summary>
    internal sealed class L2GeometryOverrides
    {
        public HashSet<string> BlockedEdges { get; } = new(StringComparer.Ordinal);
        public Dictionary<string, int> EdgeWidthOverridesMm { get; } = new(StringComparer.Ordinal);
        public List<(string SlotId, Vector3 LocalCenter, Vector3 Size)> Occluders { get; } = new();
    }

    /// <summary>
    /// Validator L2 (ADR-004, M2 2.4): assembles the layout in Unity without graphics, bakes an isolated
    /// NavMesh per size class (distinct agentRadius), maps passage tags to NavMeshAreas, verifies
    /// routes via NavMesh.CalculatePath, and checks guard visibility via 3D Physics.Raycast.
    /// </summary>
    internal sealed class LevelValidatorL2
    {
        private const string Spawn = "spawn", Entry = "entry", Exit = "exit", Objective = "objective", GuardPost = "guard_post";
        private const float CorridorSplitOffsetM = 1.35f;
        private const float SpurInsetM = 0.35f;
        private const float EyeHeightM = 0.5f;
        private const float VoxelSizeM = 0.025f;

        private readonly SkeletonDef _skeleton;
        private readonly ValidatorRules _rules;
        private readonly Dictionary<string, ModuleDef> _modules = new(StringComparer.Ordinal);
        private readonly Dictionary<string, SkeletonSlotDef> _slots = new(StringComparer.Ordinal);

        public LevelValidatorL2(SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidatorRules rules)
        {
            _skeleton = skeleton ?? throw new ArgumentNullException(nameof(skeleton));
            _rules = rules ?? throw new ArgumentNullException(nameof(rules));
            foreach (var module in modules) _modules.Add(module.Id, module);
            foreach (var slot in skeleton.Slots) _slots.Add(slot.SlotId, slot);
        }

        private sealed class PlacedSlot
        {
            public SlotPlacement Slot;
            public SkeletonSlotDef Skeleton;
            public ModuleDef Module;
            public VariationDef Variation;
            public Dictionary<string, Vector3> NodeWorld = new(StringComparer.Ordinal);
            public Dictionary<string, Vector3> EdgeMidWorld = new(StringComparer.Ordinal);
            public Dictionary<string, (Vector3 From, Vector3 To)> EdgeEndpointsWorld = new(StringComparer.Ordinal);
        }

        private sealed class BuiltWorld : IDisposable
        {
            public readonly Dictionary<string, NavMeshData> Meshes = new(StringComparer.Ordinal);
            public readonly Dictionary<string, NavMeshDataInstance> Instances = new(StringComparer.Ordinal);
            public readonly Dictionary<string, Vector3> Origins = new(StringComparer.Ordinal);
            public readonly List<NavMeshLinkInstance> Links = new();
            public GameObject ColliderRoot;

            public void Dispose()
            {
                foreach (var link in Links)
                    if (NavMesh.IsLinkValid(link)) NavMesh.RemoveLink(link);
                foreach (var inst in Instances.Values)
                    if (inst.valid) inst.Remove();
                foreach (var data in Meshes.Values)
                    if (data) UnityEngine.Object.DestroyImmediate(data);
                if (ColliderRoot) UnityEngine.Object.DestroyImmediate(ColliderRoot);
            }
        }

        public readonly List<string> Trace = new();

        public ValidationReport Validate(LayoutDescriptor layout, ValidationContext context,
            L2GeometryOverrides overrides = null)
        {
            Trace.Clear();
            var issues = new List<ValidationIssue>();
            var placed = ResolveSlots(layout, issues);
            if (issues.Count > 0) return CreateReport(layout, issues, Array.Empty<ProfileRoutes>());

            var bySlot = placed.ToDictionary(p => p.Slot.SlotId, StringComparer.Ordinal);
            foreach (var connection in _skeleton.Connections)
                CheckSocketConnection(connection, bySlot, issues);

            var entries = CollectKeyPoints(bySlot, _skeleton.EntrySlotId, t => t == Spawn || t == Entry);
            var exits = CollectKeyPoints(bySlot, _skeleton.ExitSlotId, t => t == Exit);
            if (entries.Count == 0)
                issues.Add(new ValidationIssue("stage.no_entry", null, _skeleton.EntrySlotId, "no entry or spawn key point"));
            if (exits.Count == 0)
                issues.Add(new ValidationIssue("stage.no_exit", null, _skeleton.ExitSlotId, "no exit key point"));
            if (context.Profiles.Count == 0)
                issues.Add(new ValidationIssue("context.no_profiles", null, "context", "profile matrix is empty"));
            if (issues.Count > 0) return CreateReport(layout, issues, Array.Empty<ProfileRoutes>());

            var closed = new HashSet<string>(context.ClosedEdges, StringComparer.Ordinal);
            var blocked = new HashSet<string>(context.BlockedTags, StringComparer.Ordinal);
            var conditional = new HashSet<string>(_rules.ConditionalTags, StringComparer.Ordinal);
            var verifiedMandatory = new HashSet<string>(_rules.VerifiedMandatoryTags, StringComparer.Ordinal);

            var everReachedSlots = new HashSet<string>(StringComparer.Ordinal);
            var reachedExits = new HashSet<string>(StringComparer.Ordinal);
            var results = new List<ProfileRoutes>();


            var sizeGroups = context.Profiles
                .GroupBy(p => p.SizeClass, StringComparer.Ordinal)
                .OrderBy(g => g.Key, StringComparer.Ordinal);

            foreach (var group in sizeGroups)
            {
                string sizeClass = group.Key;
                float agentRadius = group.Max(p => p.WidthMm) * 0.0005f;
                using var world = BuildWorldForSizeClass(placed, context, sizeClass, agentRadius, overrides);

                Trace.Add($"mesh {sizeClass} radius={agentRadius} height=0.6 voxel={VoxelSizeM}");
                CheckGuardsRaycast(placed, issues);

                Vector3 origin = world.Origins[sizeClass];
                var entryPositions = entries.Select(e => e.WorldPos).ToArray();
                var exitPositions = exits.Select(e => e.WorldPos).ToArray();

                foreach (var profile in group)
                {
                    int mandatoryMask = BuildAreaMask(profile, blocked, conditional, verifiedMandatory, includeUnverifiedConditional: false);
                    int optionalMask = BuildAreaMask(profile, blocked, conditional, verifiedMandatory, includeUnverifiedConditional: true);

                    var reachCache = new Dictionary<(Vector3 Pos, int Mask, bool Forward), bool>();
                    bool CanReachFromEntry(Vector3 pos, int mask)
                    {
                        var key = (pos, mask, true);
                        if (reachCache.TryGetValue(key, out bool cached)) return cached;
                        bool ok = entryPositions.Any(entry => PathComplete(origin, entry, pos, mask));
                        reachCache[key] = ok;
                        return ok;
                    }
                    bool CanReachExit(Vector3 pos, int mask)
                    {
                        var key = (pos, mask, false);
                        if (reachCache.TryGetValue(key, out bool cached)) return cached;
                        bool ok = exitPositions.Any(exit => PathComplete(origin, pos, exit, mask));
                        reachCache[key] = ok;
                        return ok;
                    }

                    bool reachesExit = entryPositions.Any(entry => exitPositions.Any(exit => PathComplete(origin, entry, exit, mandatoryMask)));
                    var mandatoryRoutes = CollectTraversableRoutes(placed, origin, mandatoryMask, CanReachFromEntry, CanReachExit);
                    var optionalRoutes = CollectTraversableRoutes(placed, origin, optionalMask, CanReachFromEntry, CanReachExit);

                    foreach (var p in placed)
                        if (p.NodeWorld.Values.Any(pos => CanReachFromEntry(pos, optionalMask)))
                            everReachedSlots.Add(p.Slot.SlotId);

                    foreach (var exitKp in exits)
                        if (CanReachFromEntry(exitKp.WorldPos, optionalMask))
                            reachedExits.Add(exitKp.KeyPointId);

                    int? firstObjective = null;
                    foreach (var p in placed)
                    foreach (var point in p.Variation.KeyPoints.Where(k => k.Type == Objective))
                    foreach (var entry in entryPositions)
                    {
                        var path = new NavMeshPath();
                        var goal = p.NodeWorld[point.NodeId];
                        if (!NavMesh.SamplePosition(entry + origin, out var start, 0.35f, mandatoryMask) ||
                            !NavMesh.SamplePosition(goal + origin, out var end, 0.35f, mandatoryMask) ||
                            !NavMesh.CalculatePath(start.position, end.position, mandatoryMask, path) ||
                            path.status != NavMeshPathStatus.PathComplete) continue;
                        var corners = path.corners;
                        float length = 0;
                        for (int i = 1; i < corners.Length; i++)
                            length += Vector3.Distance(corners[i - 1], corners[i]);
                        firstObjective = Math.Min(firstObjective ?? int.MaxValue, Mathf.RoundToInt(length * 1000));
                    }
                    Trace.Add($"path {profile.Id} masks={mandatoryMask}/{optionalMask} exit={reachesExit} firstObjectiveMm={firstObjective}");
                    results.Add(new ProfileRoutes(profile.Id, reachesExit, mandatoryRoutes, optionalRoutes, firstObjective));

                    if (!reachesExit)
                    {
                        issues.Add(new ValidationIssue("profile.no_exit", null, profile.Id, "no mandatory path from entry to exit"));
                        continue;
                    }

                    if (mandatoryRoutes.Count < _rules.MinRoutesPerProfile)
                        issues.Add(new ValidationIssue("profile.routes_below_min", null, profile.Id,
                            $"{mandatoryRoutes.Count} < {_rules.MinRoutesPerProfile}"));

                    // Trap check on mandatory and optional passes: any reachable node must still have a path to exit.
                    foreach (var p in placed)
                    {
                        foreach (var kv in p.NodeWorld)
                        {
                            bool trapMandatory = CanReachFromEntry(kv.Value, mandatoryMask) && !CanReachExit(kv.Value, mandatoryMask);
                            bool trapOptional = CanReachFromEntry(kv.Value, optionalMask) && !CanReachExit(kv.Value, optionalMask);
                            if (trapMandatory || trapOptional)
                                issues.Add(new ValidationIssue("profile.trap", p.Slot.SlotId,
                                    profile.Id + "@" + p.Slot.SlotId + "/" + kv.Key, "reachable node has no path to exit"));
                        }
                    }

                    foreach (var p in placed)
                    foreach (var kp in p.Variation.KeyPoints)
                    {
                        if (kp.Type != Objective || !p.NodeWorld.TryGetValue(kp.NodeId, out var objPos)) continue;
                        if (!CanReachFromEntry(objPos, mandatoryMask) || !CanReachExit(objPos, mandatoryMask))
                            issues.Add(new ValidationIssue("objective.unreachable", p.Slot.SlotId,
                                profile.Id + "@" + p.Slot.SlotId + "/" + kp.Id, "objective not on a mandatory entry-exit path"));
                    }
                }
            }

            foreach (var p in placed)
                if (!everReachedSlots.Contains(p.Slot.SlotId))
                    issues.Add(new ValidationIssue("slot.orphan", p.Slot.SlotId, p.Slot.SlotId, "no profile reaches this slot"));

            foreach (var exitKp in exits)
                if (!reachedExits.Contains(exitKp.KeyPointId))
                    issues.Add(new ValidationIssue("exit.unreachable", null, _skeleton.ExitSlotId + "/" + exitKp.KeyPointId,
                        "no profile reaches this exit point"));

            var allRoutes = new SortedSet<string>(
                placed.SelectMany(p => p.Variation.Edges).SelectMany(e => e.RouteIds),
                StringComparer.Ordinal);
            foreach (string route in allRoutes)
                if (!results.Any(r => r.OptionalRoutes.Contains(route)))
                    issues.Add(new ValidationIssue("route.unreachable", null, route, "no profile can use this route"));

            if (_rules.RequireSizeClassExclusiveRoute)
            {
                if (context.CountermeasureSlots.Count == 0) CheckExclusiveRoutes(context, results, issues);
                else CheckWithCountermeasures(layout, context, results, issues, overrides);
            }

            return CreateReport(layout, issues, results);
        }

        private BuiltWorld BuildWorldForSizeClass(List<PlacedSlot> placed, ValidationContext context,
            string sizeClass, float agentRadius, L2GeometryOverrides overrides)
        {
            var world = new BuiltWorld();
            try
            {
                PopulateWorld(world, placed, context, sizeClass, agentRadius, overrides);
                return world;
            }
            catch { world.Dispose(); throw; }
        }

        private void PopulateWorld(BuiltWorld world, List<PlacedSlot> placed, ValidationContext context,
            string sizeClass, float agentRadius, L2GeometryOverrides overrides)
        {
            world.ColliderRoot = new GameObject("LevelValidatorL2_Colliders") { hideFlags = HideFlags.HideAndDontSave };

            var closed = new HashSet<string>(context.ClosedEdges, StringComparer.Ordinal);
            var blocked = new HashSet<string>(context.BlockedTags, StringComparer.Ordinal);
            var conditional = new HashSet<string>(_rules.ConditionalTags, StringComparer.Ordinal);
            var verifiedMandatory = new HashSet<string>(_rules.VerifiedMandatoryTags, StringComparer.Ordinal);

            var secondarySources = new List<NavMeshBuildSource>();
            var primarySources = new List<NavMeshBuildSource>();
            var blockerSources = new List<NavMeshBuildSource>();
            var pendingLinks = new List<(Vector3 Start, Vector3 End, float Width, int Area)>();

            var minBounds = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
            var maxBounds = new Vector3(float.MinValue, float.MinValue, float.MinValue);
            void Expand(Vector3 p)
            {
                minBounds = Vector3.Min(minBounds, p);
                maxBounds = Vector3.Max(maxBounds, p);
            }

            foreach (var p in placed)
            {
                p.NodeWorld.Clear();
                p.EdgeMidWorld.Clear();
                p.EdgeEndpointsWorld.Clear();

                foreach (var node in p.Variation.Nodes)
                {
                    var w = ToWorldMeters(p, node.Position);
                    p.NodeWorld[node.Id] = w;
                    Expand(w);
                }

                bool hasDirectBypass = DetectParallelDirectEdges(p);
                Vector3 slotSecondaryShift = RotateVector(new Vector3(0f, 0f, -CorridorSplitOffsetM), p.Slot.Rotation);

                // Shift non-socket nodes that belong solely to secondary branches onto the parallel lane.
                if (hasDirectBypass)
                {
                    foreach (var node in p.Variation.Nodes)
                    {
                        if (!string.IsNullOrEmpty(node.SocketId)) continue;
                        var incident = p.Variation.Edges.Where(e => e.From == node.Id || e.To == node.Id).ToArray();
                        if (incident.Length > 0 && incident.All(IsSecondaryBranchEdge))
                        {
                            p.NodeWorld[node.Id] += slotSecondaryShift;
                            Expand(p.NodeWorld[node.Id]);
                        }
                    }
                }

                foreach (var node in p.Variation.Nodes)
                {
                    float padWidth = 0.8f;
                    var incident = p.Variation.Edges.Where(e => e.From == node.Id || e.To == node.Id).ToArray();
                    bool isSecondaryNode = hasDirectBypass && string.IsNullOrEmpty(node.SocketId) &&
                                           incident.Length > 0 && incident.All(IsSecondaryBranchEdge);
                    if (incident.Length > 0 && string.IsNullOrEmpty(node.SocketId))
                    {
                        int minW = incident.Min(e => ResolveEdgeWidthMm(p.Slot.SlotId, e, overrides));
                        padWidth = Mathf.Clamp(minW * 0.001f, 0.35f, 0.85f);
                    }
                    else if (incident.Length > 0 && !string.IsNullOrEmpty(node.SocketId))
                    {
                        int maxW = incident.Max(e => ResolveEdgeWidthMm(p.Slot.SlotId, e, overrides));
                        padWidth = Mathf.Clamp(maxW * 0.001f, 0.40f, 0.90f);
                    }

                    Vector3 np = p.NodeWorld[node.Id];
                    var padTarget = isSecondaryNode ? secondarySources : primarySources;
                    padTarget.Add(new NavMeshBuildSource
                    {
                        shape = NavMeshBuildSourceShape.Box,
                        size = new Vector3(padWidth, 0.2f, padWidth),
                        transform = Matrix4x4.Translate(np + new Vector3(0f, -0.1f, 0f)),
                        area = 0
                    });
                }

                var edgesByEndpoints = new Dictionary<(string, string), EdgeDef>();
                foreach (var e in p.Variation.Edges) edgesByEndpoints[(e.From, e.To)] = e;

                bool IsEdgeClosedOrBlocked(EdgeDef edge)
                {
                    string key = p.Slot.SlotId + "/" + edge.Id;
                    return closed.Contains(key) ||
                           (overrides != null && overrides.BlockedEdges.Contains(key)) ||
                           edge.Requirements.Any(r => blocked.Contains(r.TagId));
                }

                var emittedUndirected = new HashSet<(string, string)>();

                foreach (var e in p.Variation.Edges)
                {
                    string aId = string.CompareOrdinal(e.From, e.To) <= 0 ? e.From : e.To;
                    string bId = string.CompareOrdinal(e.From, e.To) <= 0 ? e.To : e.From;
                    bool hasReverseEdge = edgesByEndpoints.TryGetValue((e.To, e.From), out var reverseEdge);

                    Vector3 fromPos = p.NodeWorld[e.From];
                    Vector3 toPos = p.NodeWorld[e.To];
                    int widthMm = ResolveEdgeWidthMm(p.Slot.SlotId, e, overrides);
                    float widthM = widthMm * 0.001f;
                    bool isClosedOrBlocked = IsEdgeClosedOrBlocked(e);
                    bool reverseOpen = hasReverseEdge && !IsEdgeClosedOrBlocked(reverseEdge);

                    bool secondary = hasDirectBypass && IsSecondaryBranchEdge(e);
                    bool sloped = Mathf.Abs(fromPos.y - toPos.y) > 0.25f;
                    Vector3 midPos = ComputeEdgeMidpoint(fromPos, toPos, secondary, sloped, slotSecondaryShift, p.Slot.Rotation);
                    p.EdgeMidWorld[e.Id] = midPos;
                    p.EdgeEndpointsWorld[e.Id] = (fromPos, toPos);
                    Expand(midPos);

                    if (isClosedOrBlocked)
                    {
                        // Do not block the entire corridor when the reverse direction remains open;
                        // the open reverse edge will emit a directed one-way link instead.
                        if (reverseOpen)
                            continue;
                        if (hasReverseEdge && !emittedUndirected.Add((aId, bId)))
                            continue;

                        var blockBox = new GameObject($"Block_{p.Slot.SlotId}_{e.Id}")
                        {
                            hideFlags = HideFlags.HideAndDontSave
                        };
                        blockBox.transform.SetParent(world.ColliderRoot.transform, false);
                        blockBox.transform.position = midPos + Vector3.up * 0.5f;
                        var bc = blockBox.AddComponent<BoxCollider>();
                        bc.size = new Vector3(Mathf.Max(widthM + 0.3f, 1.0f), 1.5f, 0.5f);

                        blockerSources.Add(new NavMeshBuildSource
                        {
                            shape = NavMeshBuildSourceShape.Box,
                            size = new Vector3(Mathf.Max(widthM + 0.4f, 1.2f), 2.0f, 0.6f),
                            transform = Matrix4x4.Translate(midPos + Vector3.up * 0.5f),
                            area = 1
                        });
                        continue;
                    }

                    int[] areaSegments = ResolveEdgeAreas(e, conditional, verifiedMandatory);
                    var targetList = secondary ? secondarySources : primarySources;

                    // Merge opposite edges into a single undirected corridor only when both directions
                    // are open and share identical branch, width, and area requirements.
                    bool reverseSecondary = reverseOpen && hasDirectBypass && IsSecondaryBranchEdge(reverseEdge);
                    bool canMergeBidirectional = reverseOpen
                        && reverseSecondary == secondary
                        && ResolveEdgeWidthMm(p.Slot.SlotId, reverseEdge, overrides) == widthMm
                        && ResolveEdgeAreas(reverseEdge, conditional, verifiedMandatory).SequenceEqual(areaSegments);

                    if (canMergeBidirectional)
                    {
                        if (!emittedUndirected.Add((aId, bId)))
                            continue;
                        AddCorridorGeometry(targetList, p.NodeWorld[aId], p.NodeWorld[bId], secondary, sloped, slotSecondaryShift, p.Slot.Rotation, widthM, areaSegments);
                    }
                    else
                    {
                        bool toIsExit = p.Variation.KeyPoints.Any(k => k.NodeId == e.To && k.Type == Exit);
                        if (toIsExit && !hasReverseEdge)
                        {
                            AddCorridorGeometry(targetList, fromPos, toPos, secondary, sloped, slotSecondaryShift, p.Slot.Rotation, widthM, areaSegments);
                        }
                        else
                        {
                            Vector3 dir = (toPos - fromPos).normalized;
                            float edgeLen = Vector3.Distance(fromPos, toPos);
                            // Extend the approach corridor past linkStart by more than agentRadius so Recast
                            // erosion leaves valid NavMesh right under the one-way link's start point.
                            float corridorLen = Mathf.Min(1.05f, edgeLen * 0.40f);
                            float linkOffset = Mathf.Min(0.50f, edgeLen * 0.20f);
                            Vector3 corridorEnd = fromPos + dir * corridorLen;
                            Vector3 linkStart = fromPos + dir * linkOffset;
                            AddCorridorGeometry(targetList, fromPos, corridorEnd, secondary, false, slotSecondaryShift, p.Slot.Rotation, widthM, areaSegments);
                            p.EdgeMidWorld[e.Id] = linkStart;
                            pendingLinks.Add((linkStart, toPos, widthM, areaSegments[0]));
                        }
                    }
                }

                if (overrides != null)
                {
                    foreach (var occ in overrides.Occluders)
                    {
                        if (occ.SlotId != p.Slot.SlotId) continue;
                        var go = new GameObject($"Occluder_{p.Slot.SlotId}") { hideFlags = HideFlags.HideAndDontSave };
                        go.transform.SetParent(world.ColliderRoot.transform, false);
                        go.transform.position = ToWorldMeters(p, new MmPoint(
                            Mathf.RoundToInt(occ.LocalCenter.x * 1000f),
                            Mathf.RoundToInt(occ.LocalCenter.y * 1000f),
                            Mathf.RoundToInt(occ.LocalCenter.z * 1000f)));
                        var col = go.AddComponent<BoxCollider>();
                        col.size = occ.Size;
                    }
                }
            }

            Physics.SyncTransforms();

            var boundsCenter = (minBounds + maxBounds) * 0.5f;
            var boundsSize = (maxBounds - minBounds) + new Vector3(6f, 8f, 6f);
            var localBounds = new Bounds(boundsCenter, boundsSize);

            world.Origins[sizeClass] = Vector3.zero;
            var settings = NavMesh.GetSettingsByID(0);
            settings.agentRadius = agentRadius;
            settings.agentHeight = 0.6f;
            settings.agentSlope = 55f;
            settings.agentClimb = 0.5f;
            settings.minRegionArea = 0f;
            settings.overrideVoxelSize = true;
            settings.voxelSize = VoxelSizeM;

            var sources = new List<NavMeshBuildSource>(secondarySources.Count + primarySources.Count + blockerSources.Count);
            sources.AddRange(secondarySources);
            sources.AddRange(primarySources);
            sources.AddRange(blockerSources);

            var data = NavMeshBuilder.BuildNavMeshData(settings, sources, localBounds, Vector3.zero, Quaternion.identity);
            if (!data) throw new InvalidOperationException("NavMesh bake failed for " + sizeClass);
            world.Meshes[sizeClass] = data;
            var instance = NavMesh.AddNavMeshData(data, Vector3.zero, Quaternion.identity);
            if (!instance.valid)
                throw new InvalidOperationException("Failed to add NavMeshData for size class " + sizeClass);

            world.Instances[sizeClass] = instance;

            foreach (var link in pendingLinks)
            {
                var linkData = new NavMeshLinkData
                {
                    startPosition = link.Start,
                    endPosition = link.End,
                    width = link.Width,
                    costModifier = -1f,
                    bidirectional = false,
                    area = link.Area,
                    agentTypeID = settings.agentTypeID
                };
                var linkInstance = NavMesh.AddLink(linkData);
                if (!NavMesh.IsLinkValid(linkInstance)) throw new InvalidOperationException("Invalid directed link");
                world.Links.Add(linkInstance);
            }
        }

        private static bool DetectParallelDirectEdges(PlacedSlot p)
        {
            // True if the slot has both a direct socket-to-socket edge and a 2-hop collinear route between the same sockets.
            var sockets = p.Variation.Nodes.Where(n => !string.IsNullOrEmpty(n.SocketId)).Select(n => n.Id).ToHashSet(StringComparer.Ordinal);
            return p.Variation.Edges.Any(e => sockets.Contains(e.From) && sockets.Contains(e.To) &&
                                              p.Variation.Nodes.Any(n => !sockets.Contains(n.Id) &&
                                                  IsCollinear2D(p.NodeWorld[e.From], p.NodeWorld[e.To], p.NodeWorld[n.Id])));
        }

        private static bool IsCollinear2D(Vector3 a, Vector3 b, Vector3 c)
        {
            var ab = new Vector2(b.x - a.x, b.z - a.z);
            var ac = new Vector2(c.x - a.x, c.z - a.z);
            float len = ab.magnitude;
            if (len < 0.05f) return false;
            float cross = Mathf.Abs(ab.x * ac.y - ab.y * ac.x) / len;
            float dot = Vector2.Dot(ab.normalized, ac);
            return cross < 0.15f && dot > 0.1f && dot < len - 0.1f;
        }

        private static Vector3 RotateVector(Vector3 v, int quarterTurns)
        {
            float x = v.x, z = v.z;
            for (int i = 0; i < quarterTurns; i++) (x, z) = (-z, x);
            return new Vector3(x, v.y, z);
        }

        private static bool IsSecondaryBranchEdge(EdgeDef e) =>
            e.Requirements.Any(r => r.TagId == "tag.passage.narrow_gap" || r.TagId == "tag.passage.latch")
            || e.RouteIds.Any(r => r == "route.gap" || r == "route.dry" || r == "route.latch")
            || (e.RouteIds.Count == 0 && (e.From == "latch" || e.To == "latch"));

        private static (Vector3 RampStart, Vector3 RampEnd) SlopedRampEnds(Vector3 flat, Vector3 elevated, int rotation)
        {
            Vector3 side = RotateVector(new Vector3(-1.6f, 0f, 0f), rotation);
            Vector3 horizDir = new Vector3(elevated.x - flat.x, 0f, elevated.z - flat.z);
            float hLen = horizDir.magnitude;
            Vector3 fwd = hLen > 0.01f ? horizDir / hLen : RotateVector(Vector3.forward, rotation);
            // Start ramp 0.7m ahead along fwd (clear of main corridor) and climb over 1.2m (~39.8 deg slope).
            Vector3 rampStart = flat + side + fwd * 0.7f;
            Vector3 rampEnd = new Vector3(rampStart.x, elevated.y, rampStart.z) + fwd * 1.2f;
            return (rampStart, rampEnd);
        }

        private static Vector3 ComputeEdgeMidpoint(Vector3 fromPos, Vector3 toPos, bool secondary, bool sloped,
            Vector3 slotSecondaryShift, int rotation)
        {
            if (sloped)
            {
                bool fromLow = fromPos.y < toPos.y;
                var (rStart, rEnd) = SlopedRampEnds(fromLow ? fromPos : toPos, fromLow ? toPos : fromPos, rotation);
                return (rStart + rEnd) * 0.5f;
            }
            if (secondary)
            {
                Vector3 delta = toPos - fromPos;
                float shiftProj = Vector3.Dot(delta, slotSecondaryShift.normalized);
                if (Mathf.Abs(shiftProj) < 0.25f)
                {
                    Vector3 aFlat = new Vector3(fromPos.x, 0f, fromPos.z);
                    Vector3 bFlat = new Vector3(toPos.x, 0f, toPos.z);
                    return (aFlat + bFlat) * 0.5f + slotSecondaryShift;
                }

                bool fromIsSocket = shiftProj > 0f;
                Vector3 socket = fromIsSocket ? fromPos : toPos;
                Vector3 secondaryNode = fromIsSocket ? toPos : fromPos;
                Vector3 along = secondaryNode - socket - slotSecondaryShift;
                if (along.magnitude >= 0.8f)
                {
                    Vector3 elbow = socket + along.normalized * 0.75f + slotSecondaryShift;
                    return (elbow + secondaryNode) * 0.5f;
                }
            }
            return (fromPos + toPos) * 0.5f;
        }

        private static void AddCorridorGeometry(List<NavMeshBuildSource> sources, Vector3 fromPos, Vector3 toPos,
            bool secondary, bool sloped, Vector3 slotSecondaryShift, int rotation, float widthM, int[] areaSegments)
        {
            if (sloped)
            {
                bool fromLow = fromPos.y < toPos.y;
                Vector3 low = fromLow ? fromPos : toPos;
                Vector3 high = fromLow ? toPos : fromPos;
                var (rStart, rEnd) = SlopedRampEnds(low, high, rotation);
                Vector3 corner = new Vector3(rStart.x, low.y, low.z);
                EmitSubSegments(sources, low, corner, widthM, areaSegments);
                EmitSubSegments(sources, corner, rStart, widthM, areaSegments);

                // Build stepped horizontal landings (each rise <= 0.17m < agentClimb 0.5m) so Recast connects
                // the vertical transition reliably without relying on tilted-box slope quantization.
                const int steps = 6;
                Vector3 stepHoriz = new Vector3(rEnd.x - rStart.x, 0f, rEnd.z - rStart.z);
                Quaternion stepRot = Quaternion.LookRotation(stepHoriz.normalized, Vector3.up);
                float treadLen = (stepHoriz.magnitude / steps) + 0.20f;
                float rise = (rEnd.y - rStart.y) / steps;
                for (int s = 0; s <= steps; s++)
                {
                    float t = (float)s / steps;
                    Vector3 topCenter = new Vector3(
                        Mathf.Lerp(rStart.x, rEnd.x, t),
                        rStart.y + rise * s,
                        Mathf.Lerp(rStart.z, rEnd.z, t));
                    sources.Add(new NavMeshBuildSource
                    {
                        shape = NavMeshBuildSourceShape.Box,
                        size = new Vector3(widthM, 0.2f, treadLen),
                        transform = Matrix4x4.TRS(topCenter - new Vector3(0f, 0.1f, 0f), stepRot, Vector3.one),
                        area = areaSegments[Mathf.Min(s * areaSegments.Length / (steps + 1), areaSegments.Length - 1)]
                    });
                }

                EmitSubSegments(sources, rEnd, high, widthM, areaSegments);
                return;
            }

            if (!secondary)
            {
                EmitSubSegments(sources, fromPos, toPos, widthM, areaSegments);
                return;
            }

            // Secondary edge: axis-aligned L-shaped spurs so narrow_gap (0.40m) has zero diagonal voxel narrowing.
            Vector3 delta = toPos - fromPos;
            float dist = delta.magnitude;
            if (dist < 0.8f)
            {
                EmitSubSegments(sources, fromPos, toPos, widthM, areaSegments);
                return;
            }

            float shiftProj = Vector3.Dot(delta, slotSecondaryShift.normalized);
            if (Mathf.Abs(shiftProj) < 0.25f)
            {
                Vector3 unit = delta / dist;
                Vector3 base1 = fromPos + unit * 0.75f;
                Vector3 base2 = toPos - unit * 0.75f;
                Vector3 elbow1 = base1 + slotSecondaryShift;
                Vector3 elbow2 = base2 + slotSecondaryShift;
                EmitSubSegments(sources, base1, elbow1, widthM, areaSegments);
                EmitPad(sources, elbow1, widthM, areaSegments[0]);
                EmitSubSegments(sources, elbow1, elbow2, widthM, areaSegments);
                EmitPad(sources, elbow2, widthM, areaSegments[areaSegments.Length - 1]);
                EmitSubSegments(sources, elbow2, base2, widthM, areaSegments);
            }
            else
            {
                bool fromIsSocket = shiftProj > 0f;
                Vector3 socket = fromIsSocket ? fromPos : toPos;
                Vector3 secondaryNode = fromIsSocket ? toPos : fromPos;
                Vector3 along = secondaryNode - socket - slotSecondaryShift;
                float alongLen = along.magnitude;
                if (alongLen < 0.8f)
                {
                    EmitSubSegments(sources, fromPos, toPos, widthM, areaSegments);
                    return;
                }
                Vector3 basePt = socket + along.normalized * 0.75f;
                Vector3 elbow = basePt + slotSecondaryShift;
                if (fromIsSocket)
                {
                    EmitSubSegments(sources, basePt, elbow, widthM, areaSegments);
                    EmitPad(sources, elbow, widthM, areaSegments[0]);
                    EmitSubSegments(sources, elbow, secondaryNode, widthM, areaSegments);
                }
                else
                {
                    EmitSubSegments(sources, secondaryNode, elbow, widthM, areaSegments);
                    EmitPad(sources, elbow, widthM, areaSegments[areaSegments.Length - 1]);
                    EmitSubSegments(sources, elbow, basePt, widthM, areaSegments);
                }
            }
        }

        private static void EmitPad(List<NavMeshBuildSource> sources, Vector3 center, float widthM, int area)
        {
            sources.Add(new NavMeshBuildSource
            {
                shape = NavMeshBuildSourceShape.Box,
                size = new Vector3(widthM, 0.2f, widthM),
                transform = Matrix4x4.Translate(center + new Vector3(0f, -0.1f, 0f)),
                area = area
            });
        }

        private static void EmitSubSegments(List<NavMeshBuildSource> sources, Vector3 a, Vector3 b,
            float widthM, int[] areas)
        {
            int count = areas.Length;
            for (int i = 0; i < count; i++)
            {
                Vector3 start = Vector3.Lerp(a, b, (float)i / count);
                Vector3 end = Vector3.Lerp(a, b, (float)(i + 1) / count);
                Vector3 diff = end - start;
                float len = diff.magnitude;
                if (len < 0.01f) continue;

                Quaternion rot = Quaternion.LookRotation(diff / len, Vector3.up);
                Vector3 center = (start + end) * 0.5f - (rot * Vector3.up) * 0.1f;
                sources.Add(new NavMeshBuildSource
                {
                    shape = NavMeshBuildSourceShape.Box,
                    size = new Vector3(widthM, 0.2f, len + 0.04f),
                    transform = Matrix4x4.TRS(center, rot, Vector3.one),
                    area = areas[i]
                });
            }
        }

        private static int[] ResolveEdgeAreas(EdgeDef e, HashSet<string> conditional, HashSet<string> verifiedMandatory)
        {
            if (e.Requirements.Count == 0) return new[] { 0 }; // Walkable
            var areas = new int[e.Requirements.Count];
            for (int i = 0; i < e.Requirements.Count; i++)
            {
                var req = e.Requirements[i];
                bool isUnverifiedConditional = conditional.Contains(req.TagId) &&
                                               !(req.Verified && verifiedMandatory.Contains(req.TagId));
                areas[i] = AreaForTag(req.TagId, isUnverifiedConditional);
            }
            return areas;
        }

        private static int AreaForTag(string tagId, bool unverifiedConditional)
        {
            string shortName = tagId.StartsWith("tag.passage.", StringComparison.Ordinal)
                ? tagId.Substring("tag.passage.".Length)
                : tagId;

            string name = unverifiedConditional ? shortName + "_conditional" : shortName;
            int area = NavMesh.GetAreaFromName(name);
            if (area < 0) throw new InvalidOperationException("Missing NavMesh area " + name);
            return area;
        }

        private static int BuildAreaMask(TraversalProfile profile, HashSet<string> blocked,
            HashSet<string> conditional, HashSet<string> verifiedMandatory, bool includeUnverifiedConditional)
        {
            int mask = 1 << 0; // Walkable
            foreach (string tag in profile.PermissionTags)
            {
                if (blocked.Contains(tag)) continue;
                bool isConditional = conditional.Contains(tag);
                if (!isConditional || verifiedMandatory.Contains(tag))
                {
                    int area = AreaForTag(tag, unverifiedConditional: false);
                    if (area >= 0) mask |= 1 << area;
                }
                if (includeUnverifiedConditional && isConditional)
                {
                    int condArea = AreaForTag(tag, unverifiedConditional: true);
                    if (condArea >= 0) mask |= 1 << condArea;
                }
            }
            return mask;
        }

        private static bool PathComplete(Vector3 origin, Vector3 fromLocal, Vector3 toLocal, int areaMask)
        {
            if (!NavMesh.SamplePosition(origin + fromLocal, out var a, 0.35f, areaMask)) return false;
            if (!NavMesh.SamplePosition(origin + toLocal, out var b, 0.35f, areaMask)) return false;
            if (Vector3.Distance(a.position, b.position) <= 0.05f) return true;
            var path = new NavMeshPath();
            return NavMesh.CalculatePath(a.position, b.position, areaMask, path) &&
                   path.status == NavMeshPathStatus.PathComplete;
        }

        private SortedSet<string> CollectTraversableRoutes(List<PlacedSlot> placed, Vector3 origin, int areaMask,
            Func<Vector3, int, bool> canReachFromEntry, Func<Vector3, int, bool> canReachExit)
        {
            var routeStatus = new Dictionary<(string Slot, string Route), bool>();
            foreach (var p in placed)
            {
                foreach (var e in p.Variation.Edges)
                {
                    if (e.RouteIds.Count == 0) continue;
                    Vector3 from = p.NodeWorld[e.From];
                    Vector3 to = p.NodeWorld[e.To];
                    Vector3 mid = p.EdgeMidWorld[e.Id];

                    bool passable = canReachFromEntry(from, areaMask)
                                    && canReachExit(to, areaMask)
                                    && PathComplete(origin, from, mid, areaMask)
                                    && PathComplete(origin, mid, to, areaMask);

                    Trace.Add($"route {p.Slot.SlotId}/{e.Id} mask={areaMask} {from}->{mid}->{to} pass={passable}");
                    foreach (string route in e.RouteIds)
                    {
                        var key = (p.Slot.SlotId, route);
                        routeStatus[key] = passable && (!routeStatus.TryGetValue(key, out bool prev) || prev);
                    }
                }
            }

            var routes = new SortedSet<string>(StringComparer.Ordinal);
            foreach (var kv in routeStatus)
                if (kv.Value) routes.Add(kv.Key.Route);
            return routes;
        }

        private void CheckGuardsRaycast(List<PlacedSlot> placed, List<ValidationIssue> issues)
        {
            foreach (var p in placed)
            {
                var posts = p.Variation.KeyPoints
                    .Where(k => k.Type == GuardPost && p.NodeWorld.ContainsKey(k.NodeId))
                    .Select(k => p.NodeWorld[k.NodeId])
                    .ToArray();

                foreach (var kp in p.Variation.KeyPoints)
                {
                    if (!_rules.GuardedKeyPointTypes.Contains(kp.Type)) continue;
                    var targetPos = p.NodeWorld[kp.NodeId];

                    bool visible = false;
                    Vector3 targetEye = targetPos + Vector3.up * EyeHeightM;
                    foreach (var postPos in posts)
                    {
                        Vector3 postEye = postPos + Vector3.up * EyeHeightM;
                        Vector3 delta = targetEye - postEye;
                        float dist = delta.magnitude;
                        RaycastHit hit = default;
                        bool clear = dist <= 0.02f || !Physics.Raycast(postEye, delta / dist, out hit, dist - 0.01f,
                            Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
                        Trace.Add($"ray {p.Slot.SlotId}/{kp.Id} {postEye}->{targetEye} clear={clear} hit={hit.collider?.name}");
                        if (clear)
                        {
                            visible = true;
                            break;
                        }
                    }

                    if (!visible && !issues.Any(i => i.Code == "keypoint.unguarded" && i.Subject == p.Slot.SlotId + "/" + kp.Id))
                        issues.Add(new ValidationIssue("keypoint.unguarded", p.Slot.SlotId,
                            p.Slot.SlotId + "/" + kp.Id, kp.Type + " is occluded from all guard posts in raycast"));
                }
            }
        }

        private static int ResolveEdgeWidthMm(string slotId, EdgeDef e, L2GeometryOverrides overrides)
        {
            if (overrides != null && overrides.EdgeWidthOverridesMm.TryGetValue(slotId + "/" + e.Id, out int w))
                return w;
            return e.ClearanceWidthMm;
        }

        private List<PlacedSlot> ResolveSlots(LayoutDescriptor layout, List<ValidationIssue> issues)
        {
            var placed = new List<PlacedSlot>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            if (layout.StageId != _skeleton.StageId)
                issues.Add(new ValidationIssue("stage.mismatch", null, layout.StageId, "skeleton is for " + _skeleton.StageId));

            foreach (var slot in layout.Slots)
            {
                string id = slot.SlotId;
                if (!seen.Add(id)) { issues.Add(new ValidationIssue("slot.duplicate", null, id, "slot placed twice")); continue; }
                if (!_slots.TryGetValue(id, out var skeletonSlot))
                {
                    issues.Add(new ValidationIssue("slot.unknown", null, id, "slot is not in the skeleton"));
                    continue;
                }
                if (!skeletonSlot.AllowedModuleIds.Contains(slot.ModuleId))
                    issues.Add(new ValidationIssue("slot.module_not_allowed", id, slot.ModuleId, "module not allowed in slot"));
                else if (!_modules.TryGetValue(slot.ModuleId, out var module))
                    issues.Add(new ValidationIssue("slot.module_unknown", id, slot.ModuleId, "module not in catalog"));
                else
                {
                    var variation = module.Variations.FirstOrDefault(v => v.VariationId == slot.VariationId);
                    if (variation == null)
                        issues.Add(new ValidationIssue("slot.variation_unknown", id, slot.ModuleId + "/" + slot.VariationId, "variation not in catalog"));
                    else if (slot.Rotation != skeletonSlot.Rotation || !variation.AllowedRotations.Contains(slot.Rotation))
                        issues.Add(new ValidationIssue("slot.rotation", id, slot.ModuleId + "/" + slot.VariationId,
                            $"rotation {slot.Rotation}, skeleton {skeletonSlot.Rotation}"));
                    else placed.Add(new PlacedSlot { Slot = slot, Skeleton = skeletonSlot, Module = module, Variation = variation });
                }
            }

            foreach (var slot in _skeleton.Slots)
                if (!seen.Contains(slot.SlotId))
                    issues.Add(new ValidationIssue("slot.missing", null, slot.SlotId, "skeleton slot has no placement"));

            return placed;
        }

        private static void CheckSocketConnection(SkeletonConnectionDef c, Dictionary<string, PlacedSlot> bySlot,
            List<ValidationIssue> issues)
        {
            if (!bySlot.TryGetValue(c.FromSlotId, out var from) || !bySlot.TryGetValue(c.ToSlotId, out var to))
            {
                issues.Add(new ValidationIssue("socket.unknown", null, c.Id, "connection references unknown slot"));
                return;
            }
            var a = from.Module.Sockets.FirstOrDefault(s => s.Id == c.FromSocketId);
            var b = to.Module.Sockets.FirstOrDefault(s => s.Id == c.ToSocketId);
            if (a == null || b == null)
            {
                issues.Add(new ValidationIssue("socket.unknown", c.ToSlotId, c.Id, "connection references unknown socket"));
                return;
            }
            var (posA, dirA) = WorldSocket(from, a);
            var (posB, dirB) = WorldSocket(to, b);
            string problem = a.Type != b.Type || a.Type != c.Type ? $"types {a.Type}/{b.Type}, connection {c.Type}"
                : ((int)dirA + 2) % 4 != (int)dirB ? $"directions {dirA}/{dirB} are not opposite"
                : !posA.Same(posB) ? $"positions {posA}/{posB} differ"
                : null;
            if (problem != null)
                issues.Add(new ValidationIssue("socket.mismatch", c.ToSlotId, c.Id, problem));
        }

        private static Vector3 ToWorldMeters(PlacedSlot p, MmPoint local)
        {
            int r = p.Slot.Rotation;
            var v = Rotate(local, r);
            var a = Rotate(p.Module.FootprintMin, r);
            var b = Rotate(p.Module.FootprintMax, r);
            var o = p.Skeleton.Origin;
            int wx = o.X + v.X - Math.Min(a.X, b.X);
            int wy = o.Y + v.Y - Math.Min(a.Y, b.Y);
            int wz = o.Z + v.Z - Math.Min(a.Z, b.Z);
            return new Vector3(wx * 0.001f, wy * 0.001f, wz * 0.001f);
        }

        private static (MmPoint Position, SocketDirection Direction) WorldSocket(PlacedSlot p, SocketDef socket)
        {
            int r = p.Slot.Rotation;
            var v = Rotate(socket.Position, r);
            var a = Rotate(p.Module.FootprintMin, r);
            var b = Rotate(p.Module.FootprintMax, r);
            var o = p.Skeleton.Origin;
            var position = new MmPoint(o.X + v.X - Math.Min(a.X, b.X), o.Y + v.Y - Math.Min(a.Y, b.Y), o.Z + v.Z - Math.Min(a.Z, b.Z));
            return (position, (SocketDirection)(((int)socket.Direction + r) % 4));
        }

        private static MmPoint Rotate(MmPoint p, int quarterTurns)
        {
            int x = p.X, z = p.Z;
            for (int i = 0; i < quarterTurns; i++) (x, z) = (-z, x);
            return new MmPoint(x, p.Y, z);
        }

        private static List<(string KeyPointId, Vector3 WorldPos)> CollectKeyPoints(Dictionary<string, PlacedSlot> bySlot,
            string slotId, Func<string, bool> type)
        {
            var list = new List<(string, Vector3)>();
            if (!bySlot.TryGetValue(slotId, out var p)) return list;
            foreach (var kp in p.Variation.KeyPoints)
            {
                if (!type(kp.Type)) continue;
                var node = p.Variation.Nodes.FirstOrDefault(n => n.Id == kp.NodeId);
                if (node != null) list.Add((kp.Id, ToWorldMeters(p, node.Position)));
            }
            return list;
        }

        private static void CheckExclusiveRoutes(ValidationContext context, List<ProfileRoutes> results, List<ValidationIssue> issues)
        {
            var classes = context.Profiles.Select(p => p.SizeClass).Distinct().OrderBy(c => c, StringComparer.Ordinal).ToArray();
            if (classes.Length < 2) return;
            var routes = results.ToDictionary(r => r.ProfileId, r => r.MandatoryRoutes, StringComparer.Ordinal);
            foreach (string sizeClass in classes)
            {
                var own = context.Profiles.Where(p => p.SizeClass == sizeClass).SelectMany(p => routes[p.Id]);
                var others = new HashSet<string>(context.Profiles.Where(p => p.SizeClass != sizeClass).SelectMany(p => routes[p.Id]),
                    StringComparer.Ordinal);
                if (!own.Any(r => !others.Contains(r)))
                    issues.Add(new ValidationIssue("sizeclass.no_exclusive_route", null, sizeClass,
                        "every mandatory route is shared with another size class"));
            }
        }

        private void CheckWithCountermeasures(LayoutDescriptor layout, ValidationContext context, List<ProfileRoutes> results,
            List<ValidationIssue> issues, L2GeometryOverrides overrides)
        {
            var baseSlots = layout.Slots.ToArray();
            bool known = true;
            foreach (var measure in context.CountermeasureSlots)
            {
                int index = Array.FindIndex(baseSlots, p => p.SlotId == measure.SlotId);
                if (index < 0)
                {
                    issues.Add(new ValidationIssue("countermeasure.slot_unknown", null, measure.SlotId,
                        "countermeasure slot is not in the layout"));
                    known = false;
                    continue;
                }
                var p = baseSlots[index];
                baseSlots[index] = new SlotPlacement(p.SlotId, p.ModuleId, measure.BaseVariationId, p.Rotation);
            }

            var baseLayout = LayoutDescriptor.FromPlacements(layout.RunSeed, layout.StageId, layout.ContentVersion,
                layout.GenerationContextHash, baseSlots, layout.RainIntensity);
            var baseIssues = Validate(baseLayout, context.WithCountermeasures(null), overrides).Issues;
            foreach (var issue in baseIssues)
                issues.Add(new ValidationIssue(issue.Code, issue.SlotId, issue.Subject,
                    "base layout without countermeasure: " + issue.Detail));

            var substituted = new List<ValidationIssue>();
            CheckExclusiveRoutes(context, results, substituted);
            var slots = context.CountermeasureSlots.Select(m => m.SlotId).Distinct().OrderBy(id => id, StringComparer.Ordinal).ToArray();
            foreach (var issue in substituted)
            {
                bool baseKeepsRoute = known && !baseIssues.Any(b => b.Code == issue.Code && b.Subject == issue.Subject);
                issues.Add(baseKeepsRoute
                    ? new ValidationIssue("countermeasure.removes_exclusive_route", slots.Length == 1 ? slots[0] : null, issue.Subject,
                        "countermeasure on " + string.Join(",", slots) + " removes the only route exclusive to this size class")
                    : issue);
            }
        }

        public string Diagnose(LayoutDescriptor layout, ValidationContext context)
        {
            var sb = new System.Text.StringBuilder();
            foreach (var name in new[] { "Walkable", "narrow_gap", "soft_ground", "latch", "high_threshold", "crowd", "electric_fence" })
                sb.AppendLine($"area {name}={NavMesh.GetAreaFromName(name)}");
            var issues = new List<ValidationIssue>();
            var placed = ResolveSlots(layout, issues);
            var bySlot = placed.ToDictionary(p => p.Slot.SlotId, StringComparer.Ordinal);
            var entries = CollectKeyPoints(bySlot, _skeleton.EntrySlotId, t => t == Spawn || t == Entry);
            var exits = CollectKeyPoints(bySlot, _skeleton.ExitSlotId, t => t == Exit);
            var blocked = new HashSet<string>(context.BlockedTags, StringComparer.Ordinal);
            var conditional = new HashSet<string>(_rules.ConditionalTags, StringComparer.Ordinal);
            var verifiedMandatory = new HashSet<string>(_rules.VerifiedMandatoryTags, StringComparer.Ordinal);
            foreach (var group in context.Profiles.GroupBy(p => p.SizeClass, StringComparer.Ordinal).OrderBy(g => g.Key, StringComparer.Ordinal))
            {
                float r = group.Max(p => p.WidthMm) * 0.0005f;
                using var w = BuildWorldForSizeClass(placed, context, group.Key, r, null);
                var data = w.Meshes[group.Key];
                sb.AppendLine($"size={group.Key} radius={r} data={data != null} bounds={data?.sourceBounds}");
                foreach (var profile in group)
                {
                    int mask = BuildAreaMask(profile, blocked, conditional, verifiedMandatory, false);
                    var e0 = entries[0].WorldPos;
                    var x0 = exits[0].WorldPos;
                    bool se = NavMesh.SamplePosition(e0, out var ha, 0.35f, mask);
                    bool sx = NavMesh.SamplePosition(x0, out var hb, 0.35f, mask);
                    var pth = new NavMeshPath();
                    bool cp = se && sx && NavMesh.CalculatePath(ha.position, hb.position, mask, pth);
                    sb.AppendLine($"  profile={profile.Id} mask={mask} sampleE={se} sampleX={sx} calc={cp} status={pth.status}");
                    foreach (var p in placed)
                    foreach (var ed in p.Variation.Edges)
                    {
                        var f = p.NodeWorld[ed.From];
                        var t = p.NodeWorld[ed.To];
                        var m = p.EdgeMidWorld[ed.Id];
                        bool ok1 = PathComplete(Vector3.zero, f, m, mask);
                        bool ok2 = PathComplete(Vector3.zero, m, t, mask);
                        if (!ok1 || !ok2)
                        {
                            bool sf = NavMesh.SamplePosition(f, out _, 0.35f, mask);
                            bool sm = NavMesh.SamplePosition(m, out _, 0.35f, mask);
                            bool st = NavMesh.SamplePosition(t, out _, 0.35f, mask);
                            sb.AppendLine($"    FAIL edge {p.Slot.SlotId}/{ed.Id} ({ed.From}->{ed.To}) f={f} m={m} t={t} sf={sf} sm={sm} st={st} f->m={ok1} m->t={ok2}");
                        }
                    }
                }
            }
            return sb.ToString();
        }

        internal bool CanTraverse(LayoutDescriptor layout, ValidationContext context,
            string slotId, string fromNodeId, string toNodeId, string profileId,
            L2GeometryOverrides overrides = null)
        {
            return CanTraverse(layout, context, slotId, fromNodeId, toNodeId, profileId, out _, overrides);
        }

        internal bool CanTraverse(LayoutDescriptor layout, ValidationContext context,
            string slotId, string fromNodeId, string toNodeId, string profileId,
            out string detail, L2GeometryOverrides overrides = null)
        {
            detail = "";
            var issues = new List<ValidationIssue>();
            var placed = ResolveSlots(layout, issues);
            if (issues.Count > 0) { detail = "resolve_issues=" + issues.Count; return false; }
            var slot = placed.FirstOrDefault(p => p.Slot.SlotId == slotId);
            var profile = context.Profiles.FirstOrDefault(p => p.Id == profileId);
            if (slot == null || profile == null) { detail = "missing_slot_or_profile"; return false; }

            var group = context.Profiles.Where(p => p.SizeClass == profile.SizeClass).ToArray();
            float agentRadius = group.Max(p => p.WidthMm) * 0.0005f;
            using var world = BuildWorldForSizeClass(placed, context, profile.SizeClass, agentRadius, overrides);
            var blocked = new HashSet<string>(context.BlockedTags, StringComparer.Ordinal);
            var conditional = new HashSet<string>(_rules.ConditionalTags, StringComparer.Ordinal);
            var verifiedMandatory = new HashSet<string>(_rules.VerifiedMandatoryTags, StringComparer.Ordinal);
            int mask = BuildAreaMask(profile, blocked, conditional, verifiedMandatory, includeUnverifiedConditional: false);
            var origin = world.Origins[profile.SizeClass];
            var fromPos = slot.NodeWorld[fromNodeId];
            var toPos = slot.NodeWorld[toNodeId];
            bool sa = NavMesh.SamplePosition(origin + fromPos, out var ha, 0.35f, mask);
            bool sb = NavMesh.SamplePosition(origin + toPos, out var hb, 0.35f, mask);
            var path = new NavMeshPath();
            bool calc = sa && sb && NavMesh.CalculatePath(ha.position, hb.position, mask, path);
            bool ok = sa && sb && (Vector3.Distance(ha.position, hb.position) <= 0.05f || (calc && path.status == NavMeshPathStatus.PathComplete));
            detail = $"size={profile.SizeClass} r={agentRadius} links={world.Links.Count} from={fromPos}->{ha.position}({sa}) to={toPos}->{hb.position}({sb}) calc={calc} status={path.status}";
            return ok;
        }

        private static ValidationReport CreateReport(LayoutDescriptor layout, IEnumerable<ValidationIssue> issues,
            IEnumerable<ProfileRoutes> profiles) =>
            new ValidationReport(layout, issues, profiles, "validator_l2_v1");
    }
}
