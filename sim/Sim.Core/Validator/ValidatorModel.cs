using System;
using System.Collections.Generic;
using System.Linq;

namespace Sim.Core.Validator
{
    /// <summary>Integer millimetres (ADR-004).</summary>
    public readonly struct MmPoint
    {
        public int X { get; }
        public int Y { get; }
        public int Z { get; }
        public MmPoint(int x, int y, int z) => (X, Y, Z) = (x, y, z);
        public bool Same(MmPoint other) => X == other.X && Y == other.Y && Z == other.Z;
        public override string ToString() => FormattableString.Invariant($"[{X},{Y},{Z}]");
    }

    internal static class Lists
    {
        public static IReadOnlyList<T> Copy<T>(IEnumerable<T>? items) => Array.AsReadOnly((items ?? Array.Empty<T>()).ToArray());
    }

    public sealed class SocketDef
    {
        public string Id { get; }
        public string Type { get; }
        public MmPoint Position { get; }
        public SocketDirection Direction { get; }
        public SocketDef(string id, string type, MmPoint position, SocketDirection direction) =>
            (Id, Type, Position, Direction) = (id, type, position, direction);
    }

    /// <summary>A passage tag requirement. <see cref="Verified"/> mirrors the schema's crowd_verified param.</summary>
    public sealed class RequirementDef
    {
        public const string LatchTag = "tag.passage.latch";
        public string TagId { get; }
        public bool Verified { get; }
        public bool LatchSplint { get; }

        public RequirementDef(string tagId, bool verified = false, bool latchSplint = false)
        {
            if (latchSplint && tagId != LatchTag)
                throw new ArgumentException("Only a latch can require splint preparation.", nameof(latchSplint));
            (TagId, Verified, LatchSplint) = (tagId, verified, latchSplint);
        }
    }

    public sealed class NodeDef
    {
        public string Id { get; }
        public string? SocketId { get; }
        public MmPoint Position { get; }

        public NodeDef(string id, string? socketId = null)
            : this(id, socketId, default)
        {
        }

        public NodeDef(string id, string? socketId, MmPoint position) =>
            (Id, SocketId, Position) = (id, socketId, position);
    }

    /// <summary>Directed edge. A two-way passage is two edges (ADR-004).</summary>
    public sealed class EdgeDef
    {
        public string Id { get; }
        public string From { get; }
        public string To { get; }
        public IReadOnlyList<RequirementDef> Requirements { get; }
        public int ClearanceWidthMm { get; }
        public int ClearanceHeightMm { get; }
        public IReadOnlyList<string> RouteIds { get; }

        public EdgeDef(string id, string from, string to, IEnumerable<RequirementDef>? requirements,
            int clearanceWidthMm, int clearanceHeightMm, IEnumerable<string>? routeIds)
        {
            (Id, From, To) = (id, from, to);
            Requirements = Lists.Copy(requirements);
            (ClearanceWidthMm, ClearanceHeightMm) = (clearanceWidthMm, clearanceHeightMm);
            RouteIds = Lists.Copy(routeIds);
        }
    }

    public sealed class KeyPointDef
    {
        public string Id { get; }
        public string NodeId { get; }
        public string Type { get; }
        public KeyPointDef(string id, string nodeId, string type) => (Id, NodeId, Type) = (id, nodeId, type);
    }

    public sealed class GuardVisibilityDef
    {
        public string GuardId { get; }
        public IReadOnlyList<string> VisiblePointIds { get; }
        public GuardVisibilityDef(string guardId, IEnumerable<string> visiblePointIds) =>
            (GuardId, VisiblePointIds) = (guardId, Lists.Copy(visiblePointIds));
    }

    public sealed class VariationDef
    {
        public string VariationId { get; }
        public IReadOnlyList<int> AllowedRotations { get; }
        public IReadOnlyList<NodeDef> Nodes { get; }
        public IReadOnlyList<EdgeDef> Edges { get; }
        public IReadOnlyList<KeyPointDef> KeyPoints { get; }
        public IReadOnlyList<GuardVisibilityDef> GuardVisibility { get; }

        public VariationDef(string variationId, IEnumerable<int> allowedRotations, IEnumerable<NodeDef> nodes,
            IEnumerable<EdgeDef> edges, IEnumerable<KeyPointDef> keyPoints, IEnumerable<GuardVisibilityDef> guardVisibility)
        {
            VariationId = variationId;
            AllowedRotations = Lists.Copy(allowedRotations);
            Nodes = Lists.Copy(nodes);
            Edges = Lists.Copy(edges);
            KeyPoints = Lists.Copy(keyPoints);
            GuardVisibility = Lists.Copy(guardVisibility);
        }
    }

    public sealed class ModuleDef
    {
        public string Id { get; }
        public MmPoint FootprintMin { get; }
        public MmPoint FootprintMax { get; }
        public IReadOnlyList<SocketDef> Sockets { get; }
        public IReadOnlyList<VariationDef> Variations { get; }

        public ModuleDef(string id, MmPoint footprintMin, MmPoint footprintMax, IEnumerable<SocketDef> sockets,
            IEnumerable<VariationDef> variations)
        {
            (Id, FootprintMin, FootprintMax) = (id, footprintMin, footprintMax);
            Sockets = Lists.Copy(sockets);
            Variations = Lists.Copy(variations);
        }
    }

    public sealed class SkeletonSlotDef
    {
        public string SlotId { get; }
        public IReadOnlyList<string> AllowedModuleIds { get; }
        /// <summary>Minimum corner of the placed (rotated) footprint in stage coordinates.</summary>
        public MmPoint Origin { get; }
        public int Rotation { get; }
        public SkeletonSlotDef(string slotId, IEnumerable<string> allowedModuleIds, MmPoint origin, int rotation) =>
            (SlotId, AllowedModuleIds, Origin, Rotation) = (slotId, Lists.Copy(allowedModuleIds), origin, rotation);
    }

    public sealed class SkeletonConnectionDef
    {
        public string Id { get; }
        public string FromSlotId { get; }
        public string FromSocketId { get; }
        public string ToSlotId { get; }
        public string ToSocketId { get; }
        public string Type { get; }
        public SkeletonConnectionDef(string id, string fromSlotId, string fromSocketId, string toSlotId, string toSocketId,
            string type) =>
            (Id, FromSlotId, FromSocketId, ToSlotId, ToSocketId, Type) = (id, fromSlotId, fromSocketId, toSlotId, toSocketId, type);
    }

    public sealed class SkeletonDef
    {
        public string StageId { get; }
        public string EntrySlotId { get; }
        public string ExitSlotId { get; }
        public IReadOnlyList<SkeletonSlotDef> Slots { get; }
        public IReadOnlyList<SkeletonConnectionDef> Connections { get; }

        public SkeletonDef(string stageId, string entrySlotId, string exitSlotId, IEnumerable<SkeletonSlotDef> slots,
            IEnumerable<SkeletonConnectionDef> connections)
        {
            (StageId, EntrySlotId, ExitSlotId) = (stageId, entrySlotId, exitSlotId);
            Slots = Lists.Copy(slots);
            Connections = Lists.Copy(connections);
        }
    }

    /// <summary>
    /// One body/permission profile of the profile matrix (breed, size class, trait permissions).
    /// Height 0 means the height is not checked.
    /// </summary>
    public sealed class TraversalProfile
    {
        public string Id { get; }
        public string SizeClass { get; }
        public int WidthMm { get; }
        public int HeightMm { get; }
        public IReadOnlyList<string> PermissionTags { get; }
        public TraversalProfile(string id, string sizeClass, int widthMm, int heightMm, IEnumerable<string> permissionTags) =>
            (Id, SizeClass, WidthMm, HeightMm, PermissionTags) = (id, sizeClass, widthMm, heightMm, Lists.Copy(permissionTags));
    }

    /// <summary>
    /// Validator rules. Every number and tag list comes from content data (tunables, killtest spec), not from code.
    /// </summary>
    public sealed class ValidatorRules
    {
        /// <summary>layout.min_routes_per_breed: mandatory routes each profile must have.</summary>
        public int MinRoutesPerProfile { get; }
        /// <summary>Tags whose edges are conditional (ADR-004: crowd, electric_fence). They never count toward mandatory routes...</summary>
        public IReadOnlyList<string> ConditionalTags { get; }
        /// <summary>...unless the tag is listed here and the requirement is verified (crowd_verified). Empty until ZR-08 (R4).</summary>
        public IReadOnlyList<string> VerifiedMandatoryTags { get; }
        /// <summary>Key point types that must be visible from at least one guard post of the same slot.</summary>
        public IReadOnlyList<string> GuardedKeyPointTypes { get; }
        /// <summary>Killtest R3: every size class has a mandatory route that no other size class can use.</summary>
        public bool RequireSizeClassExclusiveRoute { get; }

        public ValidatorRules(int minRoutesPerProfile, IEnumerable<string> conditionalTags,
            IEnumerable<string> verifiedMandatoryTags, IEnumerable<string> guardedKeyPointTypes, bool requireSizeClassExclusiveRoute)
        {
            if (minRoutesPerProfile < 0) throw new ArgumentOutOfRangeException(nameof(minRoutesPerProfile));
            MinRoutesPerProfile = minRoutesPerProfile;
            ConditionalTags = Lists.Copy(conditionalTags);
            VerifiedMandatoryTags = Lists.Copy(verifiedMandatoryTags);
            GuardedKeyPointTypes = Lists.Copy(guardedKeyPointTypes);
            RequireSizeClassExclusiveRoute = requireSizeClassExclusiveRoute;
        }
    }

    /// <summary>
    /// Per-layout context: profiles of the actual litter plus the supported matrix (one litter per run, RA-9 item 2, R8),
    /// edges closed by farm memory ("slotId/edgeId") and tags blocked for everyone right now (a powered electric fence, R9).
    /// </summary>
    public sealed class ValidationContext
    {
        public IReadOnlyList<TraversalProfile> Profiles { get; }
        public IReadOnlyList<string> ClosedEdges { get; }
        public IReadOnlyList<string> BlockedTags { get; }
        /// <summary>
        /// Slots whose variation was substituted by an active countermeasure (R33, ADR-004 ZR-13). Every L1 guarantee, the
        /// size-class exclusive-route rule (R7) included, applies to the substituted layout; the base layout (each slot back
        /// on its base variation) must pass L1 as well. A class that loses its only exclusive route through the measure is
        /// reported as the countermeasure's content error (countermeasure.removes_exclusive_route).
        /// </summary>
        public IReadOnlyList<CountermeasureSlot> CountermeasureSlots { get; }

        public ValidationContext(IEnumerable<TraversalProfile> profiles, IEnumerable<string>? closedEdges = null,
            IEnumerable<string>? blockedTags = null, IEnumerable<CountermeasureSlot>? countermeasureSlots = null)
        {
            CountermeasureSlots = Lists.Copy(countermeasureSlots);
            Profiles = Lists.Copy(profiles);
            ClosedEdges = Lists.Copy(closedEdges);
            BlockedTags = Lists.Copy(blockedTags);
        }

        /// <summary>The same traversal context with the given countermeasure slots instead of the current ones.</summary>
        public ValidationContext WithCountermeasures(IEnumerable<CountermeasureSlot>? countermeasureSlots) =>
            new ValidationContext(Profiles, ClosedEdges, BlockedTags, countermeasureSlots);
    }

    /// <summary>
    /// Catalog entry of a countermeasure (content/data/countermeasures, R33): an active measure replaces
    /// <see cref="BaseVariationId"/> of <see cref="ModuleId"/> with <see cref="ReplacementVariationId"/>. Replacement
    /// variations are excluded from the base pool, so a replacement in a layout means the measure was applied.
    /// </summary>
    public sealed class CountermeasureVariant
    {
        public string ModuleId { get; }
        public string BaseVariationId { get; }
        public string ReplacementVariationId { get; }
        public string? Id { get; }
        public string? StageId { get; }

        public CountermeasureVariant(string moduleId, string baseVariationId, string replacementVariationId,
            string? id = null, string? stageId = null) =>
            (ModuleId, BaseVariationId, ReplacementVariationId, Id, StageId) =
            (moduleId, baseVariationId, replacementVariationId, id, stageId);
    }

    /// <summary>A layout slot where an active countermeasure substituted <see cref="BaseVariationId"/>.</summary>
    public sealed class CountermeasureSlot
    {
        public string SlotId { get; }
        public string BaseVariationId { get; }
        public CountermeasureSlot(string slotId, string baseVariationId) => (SlotId, BaseVariationId) = (slotId, baseVariationId);
    }
}
