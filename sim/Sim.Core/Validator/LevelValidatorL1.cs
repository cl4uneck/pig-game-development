using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Sim.Core.LevelGen;

namespace Sim.Core.Validator
{
    /// <summary>
    /// Validator L1 (ADR-004): pure graph checks of a generated layout. Joins sockets after rotation, then for every
    /// profile searches entry-to-exit paths over the edges that profile may pass. Conditional edges (crowd,
    /// electric_fence) count only as optional unless the rules accept a verified requirement; mandatory guarantees
    /// therefore hold solo and in any coop size (R4, R5, RA-9). Numbers and tag lists come from
    /// <see cref="ValidatorRules"/> and <see cref="ValidationContext"/>, which callers load from content data.
    /// </summary>
    public sealed class LevelValidatorL1
    {
        // Key point types are schema enum values (module.schema.json), not tunables.
        // Independent conditional states are enumerated as subsets (2^k); k beyond this is truncated to keep L1 cheap.
        private const int MaxIndependentConditionalTags = 8;
        private const string Spawn = "spawn", Entry = "entry", Exit = "exit", Objective = "objective", GuardPost = "guard_post";

        private readonly SkeletonDef _skeleton;
        private readonly ValidatorRules _rules;
        private readonly (CountermeasureVariant Measure, string EdgeId)[] _preservedEdges;
        private readonly Dictionary<string, ModuleDef> _modules = new Dictionary<string, ModuleDef>(StringComparer.Ordinal);
        private readonly Dictionary<string, SkeletonSlotDef> _slots = new Dictionary<string, SkeletonSlotDef>(StringComparer.Ordinal);

        public LevelValidatorL1(SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidatorRules rules)
            : this(skeleton, modules, rules, Array.Empty<(CountermeasureVariant, string)>())
        {
        }

        public LevelValidatorL1(SkeletonDef skeleton, IEnumerable<ModuleDef> modules, ValidatorRules rules,
            IEnumerable<(CountermeasureVariant Measure, string EdgeId)> preservedEdges)
        {
            _skeleton = skeleton;
            _rules = rules;
            _preservedEdges = preservedEdges.ToArray();
            foreach (var module in modules)
                if (!_modules.ContainsKey(module.Id)) _modules.Add(module.Id, module);
                else throw new ArgumentException("Duplicate module " + module.Id);
            foreach (var slot in skeleton.Slots)
                if (!_slots.ContainsKey(slot.SlotId)) _slots.Add(slot.SlotId, slot);
                else throw new ArgumentException("Duplicate skeleton slot " + slot.SlotId);
        }

        private sealed class Placed
        {
            public SlotPlacement Slot = null!;
            public SkeletonSlotDef Skeleton = null!;
            public ModuleDef Module = null!;
            public VariationDef Variation = null!;
            public readonly Dictionary<string, int> Nodes = new Dictionary<string, int>(StringComparer.Ordinal);
        }

        private readonly struct GraphEdge
        {
            public readonly int From, To;
            public readonly EdgeDef? Def; // null: socket joint, always open
            public readonly string Key;   // "slotId/edgeId"
            public readonly string Slot;  // owning slot; "" for socket joints
            public GraphEdge(int from, int to, EdgeDef? def, string key, string slot = "") =>
                (From, To, Def, Key, Slot) = (from, to, def, key, slot);
        }

        public ValidationReport Validate(LayoutDescriptor layout, ValidationContext context) =>
            Validate(layout, context, measureObjective: false);

        // Only the geometry-aware probe supplies node positions. Keep the ordinary generation path unchanged.
        public ValidationReport Validate(LayoutDescriptor layout, ValidationContext context, bool measureObjective)
        {
            var issues = new List<ValidationIssue>();
            var placed = ResolveSlots(layout, issues);
            if (issues.Count > 0) return new ValidationReport(layout, issues, Array.Empty<ProfileRoutes>());

            // Nodes in slot order, then declaration order; both are stable.
            var nodeNames = new List<string>();
            var nodeSlots = new List<string>();
            var edges = new List<GraphEdge>();
            foreach (var p in placed)
            {
                foreach (var node in p.Variation.Nodes)
                {
                    if (p.Nodes.ContainsKey(node.Id))
                    {
                        issues.Add(new ValidationIssue("slot.graph", p.Slot.SlotId, p.Slot.SlotId + "/" + node.Id, "duplicate node"));
                        continue;
                    }
                    p.Nodes.Add(node.Id, nodeNames.Count);
                    nodeNames.Add(p.Slot.SlotId + "/" + node.Id);
                    nodeSlots.Add(p.Slot.SlotId);
                }
                foreach (var edge in p.Variation.Edges)
                {
                    if (!p.Nodes.TryGetValue(edge.From, out int from) || !p.Nodes.TryGetValue(edge.To, out int to))
                        issues.Add(new ValidationIssue("slot.graph", p.Slot.SlotId, p.Slot.SlotId + "/" + edge.Id, "edge references unknown node"));
                    else edges.Add(new GraphEdge(from, to, edge, p.Slot.SlotId + "/" + edge.Id, p.Slot.SlotId));
                }
            }

            var bySlot = placed.ToDictionary(p => p.Slot.SlotId, StringComparer.Ordinal);
            foreach (var connection in _skeleton.Connections)
                JoinSockets(connection, bySlot, edges, issues);

            var entries = KeyPointNodes(bySlot, _skeleton.EntrySlotId, t => t == Spawn || t == Entry);
            var exits = KeyPointNodes(bySlot, _skeleton.ExitSlotId, t => t == Exit);
            var exitPoints = new List<(string Id, int Node)>();
            if (bySlot.TryGetValue(_skeleton.ExitSlotId, out var exitSlot))
                foreach (var point in exitSlot.Variation.KeyPoints)
                    if (point.Type == Exit && exitSlot.Nodes.TryGetValue(point.NodeId, out int exitNode)) exitPoints.Add((point.Id, exitNode));
            if (entries.Count == 0) issues.Add(new ValidationIssue("stage.no_entry", null, _skeleton.EntrySlotId, "no entry or spawn key point"));
            if (exits.Count == 0) issues.Add(new ValidationIssue("stage.no_exit", null, _skeleton.ExitSlotId, "no exit key point"));
            if (context.Profiles.Count == 0) issues.Add(new ValidationIssue("context.no_profiles", null, "context", "profile matrix is empty"));
            CheckGuards(placed, issues);
            if (issues.Count > 0) return new ValidationReport(layout, issues, Array.Empty<ProfileRoutes>());

            int n = nodeNames.Count;
            var outgoing = Adjacency(n, edges, forward: true);
            var incoming = Adjacency(n, edges, forward: false);
            var closed = new HashSet<string>(context.ClosedEdges, StringComparer.Ordinal);
            var blocked = new HashSet<string>(context.BlockedTags, StringComparer.Ordinal);
            var conditional = new HashSet<string>(_rules.ConditionalTags, StringComparer.Ordinal);
            var verifiedMandatory = new HashSet<string>(_rules.VerifiedMandatoryTags, StringComparer.Ordinal);
            var everReached = new bool[n];
            var results = new List<ProfileRoutes>();

            var positions = measureObjective ? placed.SelectMany(p => p.Variation.Nodes).Select(n => n.Position).ToArray() : null;
            var targets = measureObjective ? placed.SelectMany(p => p.Variation.KeyPoints
                .Where(k => k.Type == Objective).Select(k => p.Nodes[k.NodeId])).ToArray() : null;
            foreach (var profile in context.Profiles)
            {
                var tags = new HashSet<string>(profile.PermissionTags, StringComparer.Ordinal);
                // openConditional: whether a conditional requirement is satisfied; others only need the tag.
                bool Passable(GraphEdge e, Func<RequirementDef, bool> openConditional)
                {
                    if (e.Def == null) return true;
                    if (closed.Contains(e.Key) || e.Def.ClearanceWidthMm < profile.WidthMm) return false;
                    if (profile.HeightMm > 0 && e.Def.ClearanceHeightMm < profile.HeightMm) return false;
                    foreach (var req in e.Def.Requirements)
                    {
                        if (blocked.Contains(req.TagId) || !tags.Contains(req.TagId)) return false;
                        if (conditional.Contains(req.TagId) && !openConditional(req)) return false;
                    }
                    return true;
                }

                var mandatoryRun = Explore(edges, outgoing, incoming, entries, exits,
                    e => Passable(e, r => r.Verified && verifiedMandatory.Contains(r.TagId)));
                var optionalRun = Explore(edges, outgoing, incoming, entries, exits, e => Passable(e, r => true));
                for (int i = 0; i < n; i++) everReached[i] |= optionalRun.Forward[i];
                bool reachesExit = exits.Any(x => mandatoryRun.Forward[x]);
                var mandatoryRoutes = mandatoryRun.Routes;
                int? distance = positions == null ? null : FirstObjectiveDistance(positions, edges, outgoing, entries, targets!,
                    e => Passable(e, r => r.Verified && verifiedMandatory.Contains(r.TagId)));
                results.Add(new ProfileRoutes(profile.Id, reachesExit, mandatoryRoutes, optionalRun.Routes, distance));

                if (!reachesExit)
                {
                    issues.Add(new ValidationIssue("profile.no_exit", null, profile.Id, "no mandatory path from entry to exit"));
                    continue;
                }
                if (mandatoryRoutes.Count < _rules.MinRoutesPerProfile)
                    issues.Add(new ValidationIssue("profile.routes_below_min", null, profile.Id,
                        FormattableString.Invariant($"{mandatoryRoutes.Count} < {_rules.MinRoutesPerProfile}")));

                // Every reachable node must keep a path to an exit (no one-way traps) in every state of the conditional
                // passes: each subset of the conditional tags this profile holds may be open independently (R4, R9).
                var traps = new SortedSet<int>();
                var states = new List<Run> { mandatoryRun, optionalRun };
                var stateTags = new List<string>(conditional.Where(t => tags.Contains(t) && !blocked.Contains(t)).OrderBy(t => t, StringComparer.Ordinal));
                if (stateTags.Count > MaxIndependentConditionalTags) stateTags.RemoveRange(MaxIndependentConditionalTags, stateTags.Count - MaxIndependentConditionalTags);
                for (int mask = 0; mask < 1 << stateTags.Count; mask++)
                {
                    var open = new HashSet<string>(stateTags.Where((_, bit) => (mask & 1 << bit) != 0), StringComparer.Ordinal);
                    states.Add(Explore(edges, outgoing, incoming, entries, exits, e => Passable(e, r => open.Contains(r.TagId) || (r.Verified && verifiedMandatory.Contains(r.TagId)))));
                }
                foreach (var run in states)
                    for (int i = 0; i < n; i++)
                        if (run.Forward[i] && !run.Backward[i]) traps.Add(i);
                foreach (int node in traps)
                    issues.Add(new ValidationIssue("profile.trap", nodeSlots[node], profile.Id + "@" + nodeNames[node], "reachable node has no path to exit"));

                foreach (var p in placed)
                foreach (var point in p.Variation.KeyPoints)
                {
                    if (point.Type != Objective || !p.Nodes.TryGetValue(point.NodeId, out int node)) continue;
                    if (!mandatoryRun.Forward[node] || !mandatoryRun.Backward[node])
                        issues.Add(new ValidationIssue("objective.unreachable", p.Slot.SlotId,
                            profile.Id + "@" + p.Slot.SlotId + "/" + point.Id, "objective not on a mandatory entry-exit path"));
                }
            }

            foreach (var p in placed)
                if (!p.Nodes.Values.Any(i => everReached[i]))
                    issues.Add(new ValidationIssue("slot.orphan", p.Slot.SlotId, p.Slot.SlotId, "no profile reaches this slot"));

            foreach (var (id, node) in exitPoints)
                if (!everReached[node])
                    issues.Add(new ValidationIssue("exit.unreachable", null, _skeleton.ExitSlotId + "/" + id, "no profile reaches this exit point"));

            var routesInLayout = new SortedSet<string>(edges.Where(e => e.Def != null).SelectMany(e => e.Def!.RouteIds), StringComparer.Ordinal);
            foreach (string route in routesInLayout)
                if (!results.Any(r => r.OptionalRoutes.Contains(route)))
                    issues.Add(new ValidationIssue("route.unreachable", null, route, "no profile can use this route"));

            if (_preservedEdges.Length > 0)
                foreach (var placement in placed) CheckPreservedEdges(placement, issues);

            if (_rules.RequireSizeClassExclusiveRoute)
            {
                if (context.CountermeasureSlots.Count == 0) CheckExclusiveRoutes(context, results, issues);
                else CheckWithCountermeasures(layout, context, results, issues);
            }

            return new ValidationReport(layout, issues, results);
        }

        private void CheckPreservedEdges(Placed placement, List<ValidationIssue> issues)
        {
            var slot = placement.Slot;
            foreach (var (measure, edgeId) in _preservedEdges)
            {
                if (slot.ModuleId != measure.ModuleId || slot.VariationId != measure.ReplacementVariationId) continue;
                var original = placement.Module.Variations.FirstOrDefault(variation => variation.VariationId == measure.BaseVariationId)
                    ?.Edges.FirstOrDefault(edge => edge.Id == edgeId);
                var replacement = placement.Variation.Edges.FirstOrDefault(edge => edge.Id == edgeId);
                string subject = slot.SlotId + "/" + edgeId;
                if (original == null || replacement == null || original.From != replacement.From || original.To != replacement.To)
                    issues.Add(new ValidationIssue("countermeasure.edge_missing", slot.SlotId, subject,
                        "base and replacement must contain the same directed passage"));
                else if (replacement.ClearanceWidthMm > original.ClearanceWidthMm ||
                         replacement.ClearanceHeightMm > original.ClearanceHeightMm ||
                         original.Requirements.Any(required => !replacement.Requirements.Any(candidate =>
                             candidate.TagId == required.TagId && !RelaxesCondition(required, candidate))))
                    issues.Add(new ValidationIssue("countermeasure.requirement_weaker", slot.SlotId, subject,
                        "replacement must not widen the passage or relax its requirements"));
            }
        }

        private bool RelaxesCondition(RequirementDef original, RequirementDef replacement) =>
            !original.Verified && replacement.Verified && _rules.ConditionalTags.Contains(original.TagId) &&
            _rules.VerifiedMandatoryTags.Contains(original.TagId);

        /// <summary>
        /// ADR-004 (ZR-13): L1 checks the layout after the substitution with every guarantee, the exclusive-route rule (R7)
        /// included. The countermeasure context only attributes the cause and adds the base check:
        /// <list type="bullet">
        /// <item>the base layout (every countermeasure slot back on its base variation) must pass L1 in full, so a measure
        /// cannot hide base content that already broke a guarantee;</item>
        /// <item>a size class that keeps an exclusive route in the base layout but loses it after the substitution is a
        /// content error of the countermeasure (<c>countermeasure.removes_exclusive_route</c>): a measure may close a found
        /// route (R33) only where the class keeps another exclusive one. The generator then rerolls or falls back to the
        /// reserve layout without the measure (ADR-004 ZR-13).</item>
        /// </list>
        /// </summary>
        private void CheckWithCountermeasures(LayoutDescriptor layout, ValidationContext context, List<ProfileRoutes> results,
            List<ValidationIssue> issues)
        {
            var baseIssues = CheckBaseLayout(layout, context, issues);
            var substituted = new List<ValidationIssue>();
            CheckExclusiveRoutes(context, results, substituted);
            var slots = context.CountermeasureSlots.Select(m => m.SlotId).Distinct().OrderBy(id => id, StringComparer.Ordinal).ToArray();
            foreach (var issue in substituted)
            {
                bool baseKeepsRoute = baseIssues != null &&
                    !baseIssues.Any(b => b.Code == issue.Code && b.Subject == issue.Subject);
                issues.Add(baseKeepsRoute
                    ? new ValidationIssue("countermeasure.removes_exclusive_route", slots.Length == 1 ? slots[0] : null, issue.Subject,
                        "countermeasure on " + string.Join(",", slots) + " removes the only route exclusive to this size class")
                    : issue);
            }
        }

        /// <summary>
        /// Validates the base layout: every countermeasure slot goes back to its base variation. Its issues are reported
        /// with a prefix; returns them, or null when a countermeasure slot is not in the layout (nothing to compare).
        /// </summary>
        private IReadOnlyList<ValidationIssue>? CheckBaseLayout(LayoutDescriptor layout, ValidationContext context,
            List<ValidationIssue> issues)
        {
            var baseSlots = layout.Slots.ToArray();
            bool known = true;
            foreach (var measure in context.CountermeasureSlots)
            {
                int index = Array.FindIndex(baseSlots, p => p.SlotId == measure.SlotId);
                if (index < 0)
                {
                    issues.Add(new ValidationIssue("countermeasure.slot_unknown", null, measure.SlotId, "countermeasure slot is not in the layout"));
                    known = false;
                    continue;
                }
                var p = baseSlots[index];
                baseSlots[index] = new SlotPlacement(p.SlotId, p.ModuleId, measure.BaseVariationId, p.Rotation);
            }
            var baseLayout = new LayoutDescriptor(layout.RunSeed, layout.StageId, layout.ContentVersion,
                layout.GenerationContextHash, baseSlots, layout.RainIntensity);
            var baseIssues = Validate(baseLayout, context.WithCountermeasures(null)).Issues;
            foreach (var issue in baseIssues)
                issues.Add(new ValidationIssue(issue.Code, issue.SlotId, issue.Subject, "base layout without countermeasure: " + issue.Detail));
            return known ? baseIssues : null;
        }

        private List<Placed> ResolveSlots(LayoutDescriptor layout, List<ValidationIssue> issues)
        {
            var placed = new List<Placed>();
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
                            FormattableString.Invariant($"rotation {slot.Rotation}, skeleton {skeletonSlot.Rotation}")));
                    else placed.Add(new Placed { Slot = slot, Skeleton = skeletonSlot, Module = module, Variation = variation });
                }
            }
            foreach (var slot in _skeleton.Slots)
                if (!seen.Contains(slot.SlotId))
                    issues.Add(new ValidationIssue("slot.missing", null, slot.SlotId, "skeleton slot has no placement"));
            return placed;
        }

        private static void JoinSockets(SkeletonConnectionDef c, Dictionary<string, Placed> bySlot, List<GraphEdge> edges,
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
            var (posA, dirA) = World(from, a);
            var (posB, dirB) = World(to, b);
            string? problem = a.Type != b.Type || a.Type != c.Type ? $"types {a.Type}/{b.Type}, connection {c.Type}"
                : ((int)dirA + 2) % 4 != (int)dirB ? $"directions {dirA}/{dirB} are not opposite"
                : !posA.Same(posB) ? $"positions {posA}/{posB} differ"
                : null;
            if (problem != null)
            {
                issues.Add(new ValidationIssue("socket.mismatch", c.ToSlotId, c.Id, problem));
                return;
            }
            int nodeA = BoundNode(from, a.Id), nodeB = BoundNode(to, b.Id);
            if (nodeA < 0 || nodeB < 0)
            {
                issues.Add(new ValidationIssue("socket.unbound", nodeA < 0 ? c.FromSlotId : c.ToSlotId, c.Id, "socket has no graph node"));
                return;
            }
            edges.Add(new GraphEdge(nodeA, nodeB, null, c.Id + ">"));
            edges.Add(new GraphEdge(nodeB, nodeA, null, c.Id + "<"));
        }

        private static int BoundNode(Placed p, string socketId)
        {
            var node = p.Variation.Nodes.FirstOrDefault(x => x.SocketId == socketId);
            return node != null && p.Nodes.TryGetValue(node.Id, out int index) ? index : -1;
        }

        /// <summary>
        /// Rotate clockwise in top view (x,z) -> (-z,x) per quarter turn; the rotated footprint's minimum corner lands on
        /// the slot origin (stage1.skeleton.json $comment).
        /// </summary>
        private static (MmPoint Position, SocketDirection Direction) World(Placed p, SocketDef socket)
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

        private static List<int> KeyPointNodes(Dictionary<string, Placed> bySlot, string slotId, Func<string, bool> type)
        {
            var nodes = new List<int>();
            if (!bySlot.TryGetValue(slotId, out var p)) return nodes;
            foreach (var point in p.Variation.KeyPoints)
                if (type(point.Type) && p.Nodes.TryGetValue(point.NodeId, out int node)) nodes.Add(node);
            return nodes;
        }

        private void CheckGuards(List<Placed> placed, List<ValidationIssue> issues)
        {
            foreach (var p in placed)
            {
                var posts = new HashSet<string>(p.Variation.KeyPoints.Where(k => k.Type == GuardPost).Select(k => k.Id), StringComparer.Ordinal);
                var visible = new HashSet<string>(p.Variation.GuardVisibility.Where(g => posts.Contains(g.GuardId))
                    .SelectMany(g => g.VisiblePointIds), StringComparer.Ordinal);
                foreach (var point in p.Variation.KeyPoints)
                    if (_rules.GuardedKeyPointTypes.Contains(point.Type) && !visible.Contains(point.Id))
                        issues.Add(new ValidationIssue("keypoint.unguarded", p.Slot.SlotId, p.Slot.SlotId + "/" + point.Id,
                            point.Type + " is not visible from any guard post"));
            }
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
                    issues.Add(new ValidationIssue("sizeclass.no_exclusive_route", null, sizeClass, "every mandatory route is shared with another size class"));
            }
        }

        // Multi-source Dijkstra. Socket joints coincide. Rotation preserves local edge lengths.
        private static int? FirstObjectiveDistance(MmPoint[] positions, List<GraphEdge> edges,
            List<int>[] outgoing, IEnumerable<int> entries, int[] targets, Func<GraphEdge, bool> passable)
        {
            var distances = Enumerable.Repeat(double.PositiveInfinity, positions.Length).ToArray();
            var queue = new SortedSet<(double Distance, int Node)>();
            foreach (int entry in entries) { distances[entry] = 0; queue.Add((0, entry)); }
            while (queue.Count > 0)
            {
                var current = queue.Min;
                queue.Remove(current);
                if (current.Distance > distances[current.Node]) continue;
                if (targets.Contains(current.Node)) return checked((int)Math.Round(current.Distance));
                foreach (int index in outgoing[current.Node])
                {
                    var edge = edges[index];
                    if (!passable(edge)) continue;
                    var a = positions[edge.From];
                    var b = positions[edge.To];
                    double x = (double)a.X - b.X, y = (double)a.Y - b.Y, z = (double)a.Z - b.Z;
                    double next = current.Distance + (edge.Def == null ? 0 : Math.Sqrt(x*x + y*y + z*z));
                    if (next >= distances[edge.To]) continue;
                    distances[edge.To] = next;
                    queue.Add((next, edge.To));
                }
            }
            return null;
        }

        private static List<int>[] Adjacency(int n, List<GraphEdge> edges, bool forward)
        {
            var lists = new List<int>[n];
            for (int i = 0; i < n; i++) lists[i] = new List<int>();
            for (int e = 0; e < edges.Count; e++) lists[forward ? edges[e].From : edges[e].To].Add(e);
            return lists;
        }

        private sealed class Run
        {
            public bool[] Forward = null!, Backward = null!;
            public SortedSet<string> Routes = null!;
        }

        /// <summary>
        /// Forward reach from the entries and backward reach to the exits. A named route is available in a slot when
        /// every edge of that slot carrying its id lies on an entry-to-exit path (open, tail reachable from the entry,
        /// head able to reach an exit); the id defines the route, so a shared edge cannot vouch for a closed branch.
        /// </summary>
        private static Run Explore(List<GraphEdge> edges, List<int>[] outgoing, List<int>[] incoming, List<int> entries,
            List<int> exits, Func<GraphEdge, bool> passable)
        {
            var open = new bool[edges.Count];
            for (int e = 0; e < edges.Count; e++) open[e] = passable(edges[e]);
            var run = new Run
            {
                Forward = Reach(outgoing.Length, entries, outgoing, open, e => edges[e].To),
                Backward = Reach(outgoing.Length, exits, incoming, open, e => edges[e].From),
                Routes = new SortedSet<string>(StringComparer.Ordinal),
            };
            var complete = new Dictionary<(string Slot, string Route), bool>();
            for (int e = 0; e < edges.Count; e++)
            {
                var edge = edges[e];
                if (edge.Def == null) continue;
                bool onPath = open[e] && run.Forward[edge.From] && run.Backward[edge.To];
                foreach (string route in edge.Def.RouteIds)
                    complete[(edge.Slot, route)] = onPath && (!complete.TryGetValue((edge.Slot, route), out bool seen) || seen);
            }
            foreach (var pair in complete)
                if (pair.Value) run.Routes.Add(pair.Key.Route);
            return run;
        }

        private static bool[] Reach(int n, List<int> starts, List<int>[] adjacency, bool[] open, Func<int, int> next)
        {
            var seen = new bool[n];
            var queue = new Queue<int>();
            foreach (int s in starts)
                if (!seen[s]) { seen[s] = true; queue.Enqueue(s); }
            while (queue.Count > 0)
                foreach (int e in adjacency[queue.Dequeue()])
                {
                    if (!open[e]) continue;
                    int target = next(e);
                    if (seen[target]) continue;
                    seen[target] = true;
                    queue.Enqueue(target);
                }
            return seen;
        }
    }
}
