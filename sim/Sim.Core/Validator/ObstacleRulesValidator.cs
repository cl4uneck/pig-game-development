using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using Sim.Core.LevelGen;

namespace Sim.Core.Validator
{
    /// <summary>Axis-aligned bounding box in integer millimetres (ADR-004).</summary>
    public readonly struct BoundsMm : IEquatable<BoundsMm>
    {
        public MmPoint Min { get; }
        public MmPoint Max { get; }

        public BoundsMm(MmPoint min, MmPoint max)
        {
            if (min.X > max.X || min.Y > max.Y || min.Z > max.Z)
                throw new ArgumentException("Bounds min must not exceed max on any axis.");
            Min = min;
            Max = max;
        }

        public static BoundsMm FromPoints(MmPoint a, MmPoint b) => new BoundsMm(
            new MmPoint(Math.Min(a.X, b.X), Math.Min(a.Y, b.Y), Math.Min(a.Z, b.Z)),
            new MmPoint(Math.Max(a.X, b.X), Math.Max(a.Y, b.Y), Math.Max(a.Z, b.Z)));

        public bool Contains(BoundsMm inner) =>
            Min.X <= inner.Min.X && inner.Max.X <= Max.X &&
            Min.Y <= inner.Min.Y && inner.Max.Y <= Max.Y &&
            Min.Z <= inner.Min.Z && inner.Max.Z <= Max.Z;

        public bool ContainsPoint(MmPoint point) =>
            Min.X <= point.X && point.X <= Max.X &&
            Min.Y <= point.Y && point.Y <= Max.Y &&
            Min.Z <= point.Z && point.Z <= Max.Z;

        public bool OverlapsInterior(BoundsMm other) =>
            Min.X < other.Max.X && Max.X > other.Min.X &&
            Min.Y < other.Max.Y && Max.Y > other.Min.Y &&
            Min.Z < other.Max.Z && Max.Z > other.Min.Z;

        public bool OverlapsOrTouches(BoundsMm other) =>
            Min.X <= other.Max.X && Max.X >= other.Min.X &&
            Min.Y <= other.Max.Y && Max.Y >= other.Min.Y &&
            Min.Z <= other.Max.Z && Max.Z >= other.Min.Z;

        public bool Same(BoundsMm other) => Min.Same(other.Min) && Max.Same(other.Max);
        public bool Equals(BoundsMm other) => Same(other);
        public override bool Equals(object? obj) => obj is BoundsMm other && Equals(other);

        public override int GetHashCode() =>
            unchecked((((((Min.X * 397) ^ Min.Y) * 397 ^ Min.Z) * 397 ^ Max.X) * 397 ^ Max.Y) * 397 ^ Max.Z);

        public override string ToString() => FormattableString.Invariant($"{Min}..{Max}");
    }

    /// <summary>Canonical trigger volume kinds used by M4 obstacle and trigger isolation rules.</summary>
    public static class ObstacleTriggerKinds
    {
        public const string ElectricFence = "electric_fence";
        public const string Cover = "cover";
        public const string Hideout = "hideout";
        public const string Spawn = "spawn";
        public const string CrowdWindow = "crowd_window";
        public const string Latch = "latch";
        public const string SoftGround = "soft_ground";
        public const string ElectricFenceDisable = "electric_fence_disable";
        public const string PassageTagPrefix = "tag.passage.";

        public static bool IsElectricFence(string kind) =>
            string.Equals(kind, ElectricFence, StringComparison.Ordinal) ||
            string.Equals(kind, PassageTags.ElectricFence, StringComparison.Ordinal);

        public static bool IsSafeZoneConflictForElectricFence(string kind) =>
            string.Equals(kind, Cover, StringComparison.Ordinal) ||
            string.Equals(kind, Hideout, StringComparison.Ordinal) ||
            string.Equals(kind, Spawn, StringComparison.Ordinal) ||
            string.Equals(kind, CrowdWindow, StringComparison.Ordinal);

        public static bool IsPassageMemoryTrigger(string kind) =>
            kind != null && kind.StartsWith(PassageTagPrefix, StringComparison.Ordinal);

        public static bool IsInteractiveTrigger(string kind) =>
            string.Equals(kind, Latch, StringComparison.Ordinal) ||
            string.Equals(kind, PassageTags.Latch, StringComparison.Ordinal) ||
            string.Equals(kind, SoftGround, StringComparison.Ordinal) ||
            string.Equals(kind, PassageTags.SoftGround, StringComparison.Ordinal) ||
            string.Equals(kind, ElectricFenceDisable, StringComparison.Ordinal);
    }

    public sealed class TriggerVolumeDef
    {
        public string Id { get; }
        public string Kind { get; }
        public BoundsMm Bounds { get; }
        public string? EdgeId { get; }
        public BoundsMm? PassageApertureBounds { get; }
        public bool? HasPhysicalBarrierToSafeRoute { get; }
        public int? SafeRouteBufferMm { get; }
        public int? LeakGapMm { get; }

        public TriggerVolumeDef(
            string id,
            string kind,
            BoundsMm bounds,
            string? edgeId = null,
            BoundsMm? passageApertureBounds = null,
            bool? hasPhysicalBarrierToSafeRoute = null,
            int? safeRouteBufferMm = null,
            int? leakGapMm = null)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            Kind = kind ?? throw new ArgumentNullException(nameof(kind));
            Bounds = bounds;
            EdgeId = edgeId;
            PassageApertureBounds = passageApertureBounds;
            HasPhysicalBarrierToSafeRoute = hasPhysicalBarrierToSafeRoute;
            SafeRouteBufferMm = safeRouteBufferMm;
            LeakGapMm = leakGapMm;
        }
    }

    public sealed class ExteriorGapDef
    {
        public string Id { get; }
        public string SlotId { get; }
        public string? NeighborSlotId { get; }
        public int GapWidthMm { get; }
        public bool OutsideSocketOpening { get; }

        public ExteriorGapDef(string id, string slotId, string? neighborSlotId, int gapWidthMm, bool outsideSocketOpening = true)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            SlotId = slotId ?? throw new ArgumentNullException(nameof(slotId));
            NeighborSlotId = neighborSlotId;
            GapWidthMm = gapWidthMm;
            OutsideSocketOpening = outsideSocketOpening;
        }
    }

    public sealed class JointOpeningDef
    {
        public string ConnectionId { get; }
        public int ActualClearanceWidthMm { get; }
        public int ActualClearanceHeightMm { get; }

        public JointOpeningDef(string connectionId, int actualClearanceWidthMm, int actualClearanceHeightMm)
        {
            ConnectionId = connectionId ?? throw new ArgumentNullException(nameof(connectionId));
            ActualClearanceWidthMm = actualClearanceWidthMm;
            ActualClearanceHeightMm = actualClearanceHeightMm;
        }
    }

    public sealed class VariationObstacleSpec
    {
        public string ModuleId { get; }
        public string VariationId { get; }
        public IReadOnlyList<TriggerVolumeDef> Triggers { get; }
        public IReadOnlyList<BoundsMm> SafePassageVolumes { get; }
        public IReadOnlyList<string> GuaranteedCrowdEdgeIds { get; }
        public IReadOnlyDictionary<string, int> EdgeStepHeightsMm { get; }
        public IReadOnlyDictionary<string, int> EdgePhysicalClearanceWidthMm { get; }

        public VariationObstacleSpec(
            string moduleId,
            string variationId,
            IEnumerable<TriggerVolumeDef>? triggers = null,
            IEnumerable<BoundsMm>? safePassageVolumes = null,
            IEnumerable<string>? guaranteedCrowdEdgeIds = null,
            IReadOnlyDictionary<string, int>? edgeStepHeightsMm = null,
            IReadOnlyDictionary<string, int>? edgePhysicalClearanceWidthMm = null)
        {
            ModuleId = moduleId ?? throw new ArgumentNullException(nameof(moduleId));
            VariationId = variationId ?? throw new ArgumentNullException(nameof(variationId));
            Triggers = Lists.Copy(triggers);
            SafePassageVolumes = Lists.Copy(safePassageVolumes);
            GuaranteedCrowdEdgeIds = Lists.Copy(guaranteedCrowdEdgeIds);
            EdgeStepHeightsMm = edgeStepHeightsMm ?? new Dictionary<string, int>(StringComparer.Ordinal);
            EdgePhysicalClearanceWidthMm = edgePhysicalClearanceWidthMm ?? new Dictionary<string, int>(StringComparer.Ordinal);
        }
    }

    public sealed class CountermeasurePairSpec
    {
        public string Id { get; }
        public string TriggerEscapeTag { get; }
        public string ModuleId { get; }
        public string BaseVariationId { get; }
        public string ReplacementVariationId { get; }
        public IReadOnlyList<string> PassageEdgeIds { get; }
        public bool IsBlocking { get; }
        public bool? ReplacementBlocksSmallCapsule { get; }

        public CountermeasurePairSpec(
            string id,
            string triggerEscapeTag,
            string moduleId,
            string baseVariationId,
            string replacementVariationId,
            IEnumerable<string>? passageEdgeIds,
            bool isBlocking = true,
            bool? replacementBlocksSmallCapsule = null)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            TriggerEscapeTag = triggerEscapeTag ?? throw new ArgumentNullException(nameof(triggerEscapeTag));
            ModuleId = moduleId ?? throw new ArgumentNullException(nameof(moduleId));
            BaseVariationId = baseVariationId ?? throw new ArgumentNullException(nameof(baseVariationId));
            ReplacementVariationId = replacementVariationId ?? throw new ArgumentNullException(nameof(replacementVariationId));
            PassageEdgeIds = Lists.Copy(passageEdgeIds);
            IsBlocking = isBlocking;
            ReplacementBlocksSmallCapsule = replacementBlocksSmallCapsule;
        }
    }

    public sealed class ObstacleValidationRules
    {
        public static ObstacleValidationRules DefaultM4 { get; } = new ObstacleValidationRules();

        public int NarrowGapMaxWidthMm { get; }
        public int SmallCapsuleWidthMm { get; }
        public int LargeCapsuleWidthMm { get; }
        public int LargeCapsuleRadiusMm { get; }
        public int ExteriorBypassGapThresholdMm { get; }
        public int MinMandatoryRoutesPerBreed { get; }
        public int DefaultMinGeneralJointWidthMm { get; }
        public int DefaultMinNarrowGapJointWidthMm { get; }
        public int MaxBaseStepHeightMm { get; }
        public int LargeCapsuleHeightMm { get; }
        public IReadOnlyList<string> GuardedKeyPointTypes { get; }
        public IReadOnlyList<string> ConditionalTags { get; }

        public ObstacleValidationRules(
            int narrowGapMaxWidthMm = 400,
            int smallCapsuleWidthMm = 300,
            int largeCapsuleWidthMm = 600,
            int largeCapsuleRadiusMm = 300,
            int exteriorBypassGapThresholdMm = 300,
            int minMandatoryRoutesPerBreed = 2,
            int defaultMinGeneralJointWidthMm = 600,
            int defaultMinNarrowGapJointWidthMm = 400,
            int maxBaseStepHeightMm = 0,
            int largeCapsuleHeightMm = 0,
            IEnumerable<string>? guardedKeyPointTypes = null,
            IEnumerable<string>? conditionalTags = null)
        {
            if (minMandatoryRoutesPerBreed < 0) throw new ArgumentOutOfRangeException(nameof(minMandatoryRoutesPerBreed));
            NarrowGapMaxWidthMm = narrowGapMaxWidthMm;
            SmallCapsuleWidthMm = smallCapsuleWidthMm;
            LargeCapsuleWidthMm = largeCapsuleWidthMm;
            LargeCapsuleRadiusMm = largeCapsuleRadiusMm;
            ExteriorBypassGapThresholdMm = exteriorBypassGapThresholdMm;
            MinMandatoryRoutesPerBreed = minMandatoryRoutesPerBreed;
            DefaultMinGeneralJointWidthMm = defaultMinGeneralJointWidthMm;
            DefaultMinNarrowGapJointWidthMm = defaultMinNarrowGapJointWidthMm;
            MaxBaseStepHeightMm = maxBaseStepHeightMm;
            LargeCapsuleHeightMm = largeCapsuleHeightMm;
            GuardedKeyPointTypes = Lists.Copy(guardedKeyPointTypes ?? new[] { "spawn", "exit" });
            ConditionalTags = Lists.Copy(conditionalTags ?? new[] { PassageTags.Crowd, PassageTags.ElectricFence });
        }
    }

    public sealed class SoloBreedProfile
    {
        public string Id { get; }
        public string SizeClass { get; }
        public int WidthMm { get; }
        public int HeightMm { get; }
        public IReadOnlyList<string> BasePermissionTags { get; }
        public IReadOnlyList<string> MetaProgressionTags { get; }

        public SoloBreedProfile(
            string id,
            string sizeClass,
            int widthMm,
            int heightMm,
            IEnumerable<string>? basePermissionTags = null,
            IEnumerable<string>? metaProgressionTags = null)
        {
            Id = id ?? throw new ArgumentNullException(nameof(id));
            SizeClass = sizeClass ?? throw new ArgumentNullException(nameof(sizeClass));
            WidthMm = widthMm;
            HeightMm = heightMm;
            BasePermissionTags = Lists.Copy(basePermissionTags);
            MetaProgressionTags = Lists.Copy(metaProgressionTags);
        }

        public TraversalProfile ToSoloOffProfile() =>
            new TraversalProfile(Id, SizeClass, WidthMm, HeightMm, BasePermissionTags);

        public static SoloBreedProfile FromTraversalProfile(TraversalProfile profile) =>
            new SoloBreedProfile(profile.Id, profile.SizeClass, profile.WidthMm, profile.HeightMm, profile.PermissionTags);
    }

    public sealed class ObstacleValidationReport
    {
        public const string ValidatorVersion = "obstacle_rules_l1_v1";
        public string StageId { get; }
        public IReadOnlyList<ValidationIssue> Issues { get; }
        public IReadOnlyList<ProfileRoutes> SoloRoutes { get; }
        public bool Passed => Issues.Count == 0;

        internal ObstacleValidationReport(string stageId, List<ValidationIssue> issues, IEnumerable<ProfileRoutes> soloRoutes)
        {
            StageId = stageId;
            var sorted = issues.ToArray();
            Array.Sort(sorted, ValidationIssue.Compare);
            Issues = Array.AsReadOnly(sorted);
            SoloRoutes = Array.AsReadOnly(soloRoutes.OrderBy(p => p.ProfileId, StringComparer.Ordinal).ToArray());
        }

        public byte[] CanonicalBytes()
        {
            var json = new StringBuilder("{\"issues\":[");
            for (int i = 0; i < Issues.Count; i++)
            {
                var issue = Issues[i];
                if (i > 0) json.Append(',');
                json.Append("{\"code\":");
                Str(json, issue.Code).Append(",\"detail\":");
                Str(json, issue.Detail).Append(",\"slotId\":");
                if (issue.SlotId == null) json.Append("null"); else Str(json, issue.SlotId);
                json.Append(",\"subject\":");
                Str(json, issue.Subject).Append('}');
            }
            json.Append("],\"passed\":").Append(Passed ? "true" : "false").Append(",\"soloRoutes\":[");
            for (int i = 0; i < SoloRoutes.Count; i++)
            {
                var profile = SoloRoutes[i];
                if (i > 0) json.Append(',');
                json.Append("{\"id\":");
                Str(json, profile.ProfileId).Append(",\"mandatoryRoutes\":");
                Arr(json, profile.MandatoryRoutes).Append(",\"optionalRoutes\":");
                Arr(json, profile.OptionalRoutes).Append(",\"reachesExit\":").Append(profile.ReachesExit ? "true" : "false").Append('}');
            }
            json.Append("],\"stageId\":");
            Str(json, StageId).Append(",\"validatorVersion\":");
            Str(json, ValidatorVersion).Append('}');
            return Encoding.UTF8.GetBytes(json.ToString());
        }

        private static StringBuilder Arr(StringBuilder json, IReadOnlyList<string> values)
        {
            json.Append('[');
            for (int i = 0; i < values.Count; i++)
            {
                if (i > 0) json.Append(',');
                Str(json, values[i]);
            }
            return json.Append(']');
        }

        private static StringBuilder Str(StringBuilder json, string value)
        {
            json.Append('"');
            foreach (char c in value)
            {
                if (c == '"' || c == '\\') json.Append('\\').Append(c);
                else if (c < 0x20) json.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                else json.Append(c);
            }
            return json.Append('"');
        }
    }

    /// <summary>
    /// Static L1 obstacle, joint, trigger, and countermeasure validator (architecture/m4-obstacle-navmesh-validation.md, sections 2-7).
    /// </summary>
    public static class ObstacleRulesValidator
    {
        private const int MaxIndependentConditionalTags = 8;
        private const string Spawn = "spawn", Entry = "entry", Exit = "exit", Objective = "objective", GuardPost = "guard_post";

        private sealed class PlacedSlot
        {
            public string SlotId = null!;
            public int Rotation;
            public SkeletonSlotDef Skeleton = null!;
            public ModuleDef Module = null!;
            public VariationDef Variation = null!;
            public BoundsMm WorldFootprint;
            public readonly Dictionary<string, int> Nodes = new Dictionary<string, int>(StringComparer.Ordinal);
        }

        private readonly struct GraphEdge
        {
            public readonly int From, To;
            public readonly EdgeDef? Def;
            public readonly string Key;
            public readonly string Slot;
            public GraphEdge(int from, int to, EdgeDef? def, string key, string slot = "") =>
                (From, To, Def, Key, Slot) = (from, to, def, key, slot);
        }

        private sealed class ExploreRun
        {
            public bool[] Forward = null!, Backward = null!;
            public SortedSet<string> Routes = null!;
        }

        public static IReadOnlyList<ValidationIssue> ValidateVariationClearances(
            ModuleDef module,
            VariationDef variation,
            IReadOnlyList<TraversalProfile>? profiles = null,
            VariationObstacleSpec? spec = null,
            ObstacleValidationRules? rules = null,
            string? slotId = null)
        {
            if (module == null) throw new ArgumentNullException(nameof(module));
            if (variation == null) throw new ArgumentNullException(nameof(variation));
            rules ??= ObstacleValidationRules.DefaultM4;

            var issues = new List<ValidationIssue>();
            string prefix = (slotId ?? module.Id + "/" + variation.VariationId) + "/";
            var largeProfiles = profiles == null
                ? Array.Empty<TraversalProfile>()
                : profiles.Where(p => string.Equals(p.SizeClass, "large", StringComparison.Ordinal) || p.WidthMm >= rules.LargeCapsuleWidthMm).ToArray();

            foreach (var edge in variation.Edges)
            {
                string subject = prefix + edge.Id;
                bool hasNarrowGap = HasTag(edge, PassageTags.NarrowGap);
                int effectiveWidth = edge.ClearanceWidthMm;
                if (spec != null && spec.EdgePhysicalClearanceWidthMm.TryGetValue(edge.Id, out int physicalWidth))
                    effectiveWidth = physicalWidth;

                if (edge.ClearanceWidthMm <= rules.NarrowGapMaxWidthMm && !hasNarrowGap)
                {
                    issues.Add(new ValidationIssue("obstacle.narrow_gap_missing_tag", slotId, subject,
                        FormattableString.Invariant($"clearanceMm.width {edge.ClearanceWidthMm} <= {rules.NarrowGapMaxWidthMm} requires {PassageTags.NarrowGap}")));
                }

                if (hasNarrowGap)
                {
                    if (edge.ClearanceWidthMm < rules.DefaultMinNarrowGapJointWidthMm || effectiveWidth < rules.DefaultMinNarrowGapJointWidthMm)
                    {
                        issues.Add(new ValidationIssue("obstacle.narrow_gap_too_narrow", slotId, subject,
                            FormattableString.Invariant($"narrow_gap clearance {Math.Min(edge.ClearanceWidthMm, effectiveWidth)} mm < {rules.DefaultMinNarrowGapJointWidthMm} mm")));
                    }
                    if (edge.ClearanceWidthMm >= rules.LargeCapsuleWidthMm || effectiveWidth >= rules.LargeCapsuleWidthMm)
                    {
                        issues.Add(new ValidationIssue("obstacle.narrow_gap_too_wide", slotId, subject,
                            FormattableString.Invariant($"narrow_gap clearance {Math.Max(edge.ClearanceWidthMm, effectiveWidth)} mm >= {rules.LargeCapsuleWidthMm} mm allows large")));
                    }
                }

                if (edge.ClearanceWidthMm <= rules.NarrowGapMaxWidthMm || hasNarrowGap)
                {
                    foreach (var large in largeProfiles)
                    {
                        if (large.WidthMm <= edge.ClearanceWidthMm && (!hasNarrowGap || large.PermissionTags.Contains(PassageTags.NarrowGap)))
                        {
                            issues.Add(new ValidationIssue("obstacle.narrow_gap_allows_large", slotId, subject,
                                FormattableString.Invariant($"large profile '{large.Id}' (width {large.WidthMm} mm) is not blocked by clearance {edge.ClearanceWidthMm} mm")));
                        }
                    }
                }

                if (!HasTag(edge, PassageTags.HighThreshold))
                {
                    bool lowHeight = rules.LargeCapsuleHeightMm > 0 && edge.ClearanceHeightMm < rules.LargeCapsuleHeightMm;
                    bool highStep = rules.MaxBaseStepHeightMm > 0 && spec != null &&
                        spec.EdgeStepHeightsMm.TryGetValue(edge.Id, out int stepHeight) &&
                        stepHeight > rules.MaxBaseStepHeightMm;
                    if (lowHeight || highStep)
                    {
                        issues.Add(new ValidationIssue("obstacle.high_threshold_missing_tag", slotId, subject,
                            FormattableString.Invariant($"height {edge.ClearanceHeightMm} mm or step exceeds base threshold without {PassageTags.HighThreshold}")));
                    }
                }
            }

            return SortIssues(issues);
        }

        public static IReadOnlyList<ValidationIssue> ValidateVariationTriggers(
            ModuleDef module,
            VariationDef variation,
            VariationObstacleSpec spec,
            ObstacleValidationRules? rules = null,
            string? slotId = null)
        {
            if (module == null) throw new ArgumentNullException(nameof(module));
            if (variation == null) throw new ArgumentNullException(nameof(variation));
            if (spec == null) throw new ArgumentNullException(nameof(spec));
            rules ??= ObstacleValidationRules.DefaultM4;

            var issues = new List<ValidationIssue>();
            var footprint = BoundsMm.FromPoints(module.FootprintMin, module.FootprintMax);
            string prefix = (slotId ?? module.Id + "/" + variation.VariationId) + "/";

            foreach (var trigger in spec.Triggers)
            {
                string subject = prefix + trigger.Id;
                if (!footprint.Contains(trigger.Bounds))
                {
                    issues.Add(new ValidationIssue("obstacle.trigger_outside_footprint", slotId, subject,
                        FormattableString.Invariant($"trigger {trigger.Bounds} exceeds module footprint {footprint}")));
                }

                if (ObstacleTriggerKinds.IsPassageMemoryTrigger(trigger.Kind) && trigger.PassageApertureBounds.HasValue)
                {
                    if (!trigger.PassageApertureBounds.Value.Contains(trigger.Bounds))
                    {
                        issues.Add(new ValidationIssue("obstacle.passage_trigger_outside_aperture", slotId, subject,
                            FormattableString.Invariant($"passage trigger {trigger.Bounds} lies outside aperture {trigger.PassageApertureBounds.Value}")));
                    }
                }

                if (ObstacleTriggerKinds.IsElectricFence(trigger.Kind))
                {
                    if (trigger.LeakGapMm.HasValue && trigger.LeakGapMm.Value >= rules.SmallCapsuleWidthMm)
                    {
                        issues.Add(new ValidationIssue("obstacle.electric_fence_leak", slotId, subject,
                            FormattableString.Invariant($"electric_fence bypass/under-wire leak gap {trigger.LeakGapMm.Value} mm >= {rules.SmallCapsuleWidthMm} mm")));
                    }

                    if (trigger.HasPhysicalBarrierToSafeRoute != true &&
                        trigger.SafeRouteBufferMm.HasValue &&
                        trigger.SafeRouteBufferMm.Value < rules.LargeCapsuleRadiusMm)
                    {
                        issues.Add(new ValidationIssue("obstacle.electric_fence_insufficient_buffer", slotId, subject,
                            FormattableString.Invariant($"electric_fence safe-route buffer {trigger.SafeRouteBufferMm.Value} mm < {rules.LargeCapsuleRadiusMm} mm without barrier")));
                    }

                    foreach (var safePassage in spec.SafePassageVolumes)
                    {
                        if (safePassage.OverlapsOrTouches(trigger.Bounds))
                        {
                            issues.Add(new ValidationIssue("obstacle.electric_fence_overlap", slotId, subject,
                                "electric_fence trigger overlaps or touches a safe passage volume"));
                            break;
                        }
                    }

                    foreach (var socket in module.Sockets)
                    {
                        if (trigger.Bounds.ContainsPoint(socket.Position))
                        {
                            issues.Add(new ValidationIssue("obstacle.electric_fence_overlap", slotId, subject,
                                "electric_fence trigger overlaps socket entrance " + socket.Id));
                            break;
                        }
                    }
                }
            }

            var triggers = spec.Triggers;
            for (int i = 0; i < triggers.Count; i++)
            {
                var a = triggers[i];
                for (int j = i + 1; j < triggers.Count; j++)
                {
                    var b = triggers[j];
                    string pairSubject = prefix + a.Id + "+" + b.Id;

                    bool aFence = ObstacleTriggerKinds.IsElectricFence(a.Kind);
                    bool bFence = ObstacleTriggerKinds.IsElectricFence(b.Kind);
                    if ((aFence && ObstacleTriggerKinds.IsSafeZoneConflictForElectricFence(b.Kind)) ||
                        (bFence && ObstacleTriggerKinds.IsSafeZoneConflictForElectricFence(a.Kind)))
                    {
                        if (a.Bounds.OverlapsOrTouches(b.Bounds))
                        {
                            issues.Add(new ValidationIssue("obstacle.electric_fence_overlap", slotId, pairSubject,
                                FormattableString.Invariant($"electric_fence intersects/touches '{a.Kind}'/'{b.Kind}'")));
                        }
                    }

                    if (ObstacleTriggerKinds.IsPassageMemoryTrigger(a.Kind) &&
                        ObstacleTriggerKinds.IsPassageMemoryTrigger(b.Kind) &&
                        (a.EdgeId == null || b.EdgeId == null || !string.Equals(a.EdgeId, b.EdgeId, StringComparison.Ordinal)) &&
                        VolumesIntersect(a.Bounds, b.Bounds))
                    {
                        issues.Add(new ValidationIssue("obstacle.passage_triggers_overlap", slotId, pairSubject,
                            FormattableString.Invariant($"two passage memory triggers '{a.Kind}' and '{b.Kind}' intersect")));
                    }

                    if (ObstacleTriggerKinds.IsInteractiveTrigger(a.Kind) &&
                        ObstacleTriggerKinds.IsInteractiveTrigger(b.Kind) &&
                        VolumesIntersect(a.Bounds, b.Bounds))
                    {
                        issues.Add(new ValidationIssue("obstacle.interactive_triggers_overlap", slotId, pairSubject,
                            FormattableString.Invariant($"interactive triggers '{a.Kind}' and '{b.Kind}' intersect")));
                    }
                }
            }

            return SortIssues(issues);
        }

        public static IReadOnlyList<ValidationIssue> ValidateSkeletonJointsAndGaps(
            SkeletonDef skeleton,
            IEnumerable<ModuleDef> modules,
            LayoutDescriptor? layout = null,
            IEnumerable<ExteriorGapDef>? exteriorGaps = null,
            IEnumerable<JointOpeningDef>? jointOpenings = null,
            IReadOnlyDictionary<(string ModuleId, string VariationId), VariationObstacleSpec>? obstacleSpecs = null,
            ObstacleValidationRules? rules = null) =>
            ValidateSkeletonJointsAndGapsCore(
                skeleton, modules, layout, exteriorGaps, jointOpenings, obstacleSpecs, rules, checkTriggerContainment: true);

        private static IReadOnlyList<ValidationIssue> ValidateSkeletonJointsAndGapsCore(
            SkeletonDef skeleton,
            IEnumerable<ModuleDef> modules,
            LayoutDescriptor? layout,
            IEnumerable<ExteriorGapDef>? exteriorGaps,
            IEnumerable<JointOpeningDef>? jointOpenings,
            IReadOnlyDictionary<(string ModuleId, string VariationId), VariationObstacleSpec>? obstacleSpecs,
            ObstacleValidationRules? rules,
            bool checkTriggerContainment)
        {
            if (skeleton == null) throw new ArgumentNullException(nameof(skeleton));
            if (modules == null) throw new ArgumentNullException(nameof(modules));
            rules ??= ObstacleValidationRules.DefaultM4;

            var issues = new List<ValidationIssue>();
            var moduleMap = IndexModules(modules);
            var placedBySlot = ResolveSlotPlacementsForGeometry(skeleton, moduleMap, layout);
            var openingsMap = (jointOpenings ?? Array.Empty<JointOpeningDef>())
                .ToDictionary(o => o.ConnectionId, StringComparer.Ordinal);

            foreach (var connection in skeleton.Connections)
            {
                ValidateConnectionJoint(connection, placedBySlot, openingsMap, rules, issues);
            }

            if (exteriorGaps != null)
            {
                foreach (var gap in exteriorGaps)
                {
                    if (gap.GapWidthMm >= rules.ExteriorBypassGapThresholdMm)
                    {
                        issues.Add(new ValidationIssue("obstacle.exterior_gap_too_wide", gap.SlotId,
                            gap.SlotId + "/" + gap.Id,
                            FormattableString.Invariant($"exterior gap {gap.GapWidthMm} mm >= {rules.ExteriorBypassGapThresholdMm} mm allows bypass")));
                    }
                }
            }

            var placedList = placedBySlot.Values.OrderBy(p => p.SlotId, StringComparer.Ordinal).ToArray();
            for (int i = 0; i < placedList.Length; i++)
            {
                for (int j = i + 1; j < placedList.Length; j++)
                {
                    if (placedList[i].WorldFootprint.OverlapsInterior(placedList[j].WorldFootprint))
                    {
                        issues.Add(new ValidationIssue("obstacle.footprint_overlap", placedList[j].SlotId,
                            placedList[i].SlotId + "+" + placedList[j].SlotId,
                            "placed slot footprints overlap in interior"));
                    }
                }
            }

            if (obstacleSpecs != null)
            {
                ValidateCrossSlotWorldTriggers(placedList, obstacleSpecs, issues, checkTriggerContainment);
            }

            return SortIssues(issues);
        }

        public static IReadOnlyList<ValidationIssue> ValidateCountermeasurePair(
            CountermeasurePairSpec pair,
            ModuleDef baseModule,
            ModuleDef? replacementModule = null,
            ObstacleValidationRules? rules = null)
        {
            if (pair == null) throw new ArgumentNullException(nameof(pair));
            if (baseModule == null) throw new ArgumentNullException(nameof(baseModule));
            replacementModule ??= baseModule;

            var issues = new List<ValidationIssue>();
            if (!string.Equals(baseModule.Id, pair.ModuleId, StringComparison.Ordinal) ||
                !string.Equals(replacementModule.Id, pair.ModuleId, StringComparison.Ordinal))
            {
                issues.Add(new ValidationIssue("countermeasure.module_mismatch", null, pair.Id,
                    FormattableString.Invariant($"pair expects module '{pair.ModuleId}', got '{baseModule.Id}' / '{replacementModule.Id}'")));
                return SortIssues(issues);
            }

            var baseVar = baseModule.Variations.FirstOrDefault(v => v.VariationId == pair.BaseVariationId);
            var repVar = replacementModule.Variations.FirstOrDefault(v => v.VariationId == pair.ReplacementVariationId);
            if (baseVar == null || repVar == null)
            {
                issues.Add(new ValidationIssue("countermeasure.variation_missing", null, pair.Id,
                    FormattableString.Invariant($"missing variation '{pair.BaseVariationId}' or '{pair.ReplacementVariationId}' in '{pair.ModuleId}'")));
                return SortIssues(issues);
            }

            if (!baseModule.FootprintMin.Same(replacementModule.FootprintMin) ||
                !baseModule.FootprintMax.Same(replacementModule.FootprintMax))
            {
                issues.Add(new ValidationIssue("countermeasure.footprint_mismatch", null, pair.Id,
                    FormattableString.Invariant($"footprint mismatch between base {baseModule.FootprintMin}..{baseModule.FootprintMax} and replacement {replacementModule.FootprintMin}..{replacementModule.FootprintMax}")));
            }

            if (!SocketsMatch(baseModule.Sockets, replacementModule.Sockets) ||
                !BoundSocketIdsMatch(baseVar.Nodes, repVar.Nodes))
            {
                issues.Add(new ValidationIssue("countermeasure.sockets_mismatch", null, pair.Id,
                    "base and replacement variations must expose identical external sockets and socket node bindings"));
            }

            if (pair.IsBlocking && pair.PassageEdgeIds.Count == 0)
            {
                issues.Add(new ValidationIssue("countermeasure.base_edge_missing", null, pair.Id,
                    "blocking countermeasure must list passageEdgeIds"));
            }

            foreach (string edgeId in pair.PassageEdgeIds)
            {
                var baseEdge = baseVar.Edges.FirstOrDefault(e => e.Id == edgeId);
                string edgeSubject = pair.ModuleId + "/" + edgeId;
                if (baseEdge == null)
                {
                    issues.Add(new ValidationIssue("countermeasure.base_edge_missing", null, edgeSubject,
                        FormattableString.Invariant($"base variation '{pair.BaseVariationId}' is missing passage edge '{edgeId}'")));
                    continue;
                }

                if (!string.IsNullOrEmpty(pair.TriggerEscapeTag) && !HasTag(baseEdge, pair.TriggerEscapeTag))
                {
                    issues.Add(new ValidationIssue("countermeasure.base_edge_missing_tag", null, edgeSubject,
                        FormattableString.Invariant($"base edge '{edgeId}' lacks trigger tag '{pair.TriggerEscapeTag}'")));
                }

                if (pair.IsBlocking && repVar.Edges.Any(e => e.Id == edgeId))
                {
                    issues.Add(new ValidationIssue("countermeasure.passage_edge_not_removed", null, edgeSubject,
                        FormattableString.Invariant($"blocking replacement '{pair.ReplacementVariationId}' still contains passage edge '{edgeId}'")));
                }
            }

            if (pair.IsBlocking && pair.ReplacementBlocksSmallCapsule == false)
            {
                issues.Add(new ValidationIssue("countermeasure.passage_not_physically_blocked", null, pair.Id,
                    "replacement geometry does not block small (300 mm) capsule"));
            }

            return SortIssues(issues);
        }

        public static ObstacleValidationReport ValidateLayout(
            SkeletonDef skeleton,
            IEnumerable<ModuleDef> modules,
            LayoutDescriptor layout,
            IReadOnlyList<SoloBreedProfile> breeds,
            IEnumerable<string>? closedEdges = null,
            IEnumerable<string>? blockedTags = null,
            IEnumerable<CountermeasurePairSpec>? activeCountermeasures = null,
            IReadOnlyDictionary<(string ModuleId, string VariationId), VariationObstacleSpec>? obstacleSpecs = null,
            IEnumerable<ExteriorGapDef>? exteriorGaps = null,
            IEnumerable<JointOpeningDef>? jointOpenings = null,
            ObstacleValidationRules? rules = null)
        {
            if (skeleton == null) throw new ArgumentNullException(nameof(skeleton));
            if (modules == null) throw new ArgumentNullException(nameof(modules));
            if (layout == null) throw new ArgumentNullException(nameof(layout));
            if (breeds == null) throw new ArgumentNullException(nameof(breeds));
            rules ??= ObstacleValidationRules.DefaultM4;

            var issues = new List<ValidationIssue>();
            var moduleMap = IndexModules(modules);
            var slotMap = IndexSlots(skeleton);
            var activePairs = (activeCountermeasures ?? Array.Empty<CountermeasurePairSpec>()).ToArray();

            foreach (var pair in activePairs)
            {
                if (!moduleMap.TryGetValue(pair.ModuleId, out var cmModule))
                {
                    issues.Add(new ValidationIssue("countermeasure.module_unknown", null, pair.ModuleId,
                        "countermeasure references unknown module"));
                    continue;
                }
                issues.AddRange(ValidateCountermeasurePair(pair, cmModule, cmModule, rules));
            }

            var substituted = ApplyCountermeasures(layout, activePairs, out var cmSlotIds);
            var placed = ResolveSlots(skeleton, substituted, slotMap, moduleMap, issues);
            if (issues.Count > 0)
            {
                return new ObstacleValidationReport(layout.StageId, issues, Array.Empty<ProfileRoutes>());
            }

            var traversalProfiles = breeds.Select(b => b.ToSoloOffProfile()).ToArray();
            var specsMap = obstacleSpecs ?? new Dictionary<(string ModuleId, string VariationId), VariationObstacleSpec>();

            foreach (var p in placed)
            {
                specsMap.TryGetValue((p.Module.Id, p.Variation.VariationId), out var spec);
                issues.AddRange(ValidateVariationClearances(p.Module, p.Variation, traversalProfiles, spec, rules, p.SlotId));
                if (spec != null)
                {
                    issues.AddRange(ValidateVariationTriggers(p.Module, p.Variation, spec, rules, p.SlotId));
                }
            }

            issues.AddRange(ValidateSkeletonJointsAndGapsCore(
                skeleton, moduleMap.Values, substituted, exteriorGaps, jointOpenings, specsMap, rules, checkTriggerContainment: false));

            var nodeNames = new List<string>();
            var nodeSlots = new List<string>();
            var edges = new List<GraphEdge>();
            var guaranteedCrowdKeys = new HashSet<string>(StringComparer.Ordinal);

            foreach (var p in placed)
            {
                if (specsMap.TryGetValue((p.Module.Id, p.Variation.VariationId), out var spec))
                {
                    foreach (string edgeId in spec.GuaranteedCrowdEdgeIds)
                        guaranteedCrowdKeys.Add(p.SlotId + "/" + edgeId);
                }

                foreach (var node in p.Variation.Nodes)
                {
                    if (p.Nodes.ContainsKey(node.Id))
                    {
                        issues.Add(new ValidationIssue("slot.graph", p.SlotId, p.SlotId + "/" + node.Id, "duplicate node"));
                        continue;
                    }
                    p.Nodes.Add(node.Id, nodeNames.Count);
                    nodeNames.Add(p.SlotId + "/" + node.Id);
                    nodeSlots.Add(p.SlotId);
                }

                foreach (var edge in p.Variation.Edges)
                {
                    if (!p.Nodes.TryGetValue(edge.From, out int from) || !p.Nodes.TryGetValue(edge.To, out int to))
                    {
                        issues.Add(new ValidationIssue("slot.graph", p.SlotId, p.SlotId + "/" + edge.Id, "edge references unknown node"));
                    }
                    else
                    {
                        edges.Add(new GraphEdge(from, to, edge, p.SlotId + "/" + edge.Id, p.SlotId));
                    }
                }
            }

            var bySlot = placed.ToDictionary(p => p.SlotId, StringComparer.Ordinal);
            foreach (var connection in skeleton.Connections)
                JoinSockets(connection, bySlot, edges, issues);

            var entries = KeyPointNodes(bySlot, skeleton.EntrySlotId, t => t == Spawn || t == Entry);
            var exits = KeyPointNodes(bySlot, skeleton.ExitSlotId, t => t == Exit);
            var exitPoints = new List<(string Id, int Node)>();
            if (bySlot.TryGetValue(skeleton.ExitSlotId, out var exitSlot))
                foreach (var point in exitSlot.Variation.KeyPoints)
                    if (point.Type == Exit && exitSlot.Nodes.TryGetValue(point.NodeId, out int exitNode))
                        exitPoints.Add((point.Id, exitNode));

            if (entries.Count == 0) issues.Add(new ValidationIssue("stage.no_entry", null, skeleton.EntrySlotId, "no entry or spawn key point"));
            if (exits.Count == 0) issues.Add(new ValidationIssue("stage.no_exit", null, skeleton.ExitSlotId, "no exit key point"));
            if (breeds.Count == 0) issues.Add(new ValidationIssue("context.no_profiles", null, "context", "breed matrix is empty"));
            CheckGuards(placed, rules, issues);

            if (issues.Any(i => i.Code == "slot.graph" || i.Code == "stage.no_entry" || i.Code == "stage.no_exit" || i.Code == "context.no_profiles"))
            {
                return new ObstacleValidationReport(layout.StageId, issues, Array.Empty<ProfileRoutes>());
            }

            int n = nodeNames.Count;
            var outgoing = Adjacency(n, edges, forward: true);
            var incoming = Adjacency(n, edges, forward: false);
            var closed = new HashSet<string>(closedEdges ?? Array.Empty<string>(), StringComparer.Ordinal);
            var blocked = new HashSet<string>(blockedTags ?? Array.Empty<string>(), StringComparer.Ordinal);
            var conditional = new HashSet<string>(rules.ConditionalTags, StringComparer.Ordinal);
            var everReached = new bool[n];
            var results = new List<ProfileRoutes>();

            foreach (var breed in breeds)
            {
                var profile = breed.ToSoloOffProfile();
                var tags = new HashSet<string>(profile.PermissionTags, StringComparer.Ordinal);

                bool Passable(GraphEdge e, Func<GraphEdge, RequirementDef, bool> openConditional)
                {
                    if (e.Def == null) return true;
                    if (closed.Contains(e.Key) || e.Def.ClearanceWidthMm < profile.WidthMm) return false;
                    if (profile.HeightMm > 0 && e.Def.ClearanceHeightMm < profile.HeightMm) return false;
                    foreach (var req in e.Def.Requirements)
                    {
                        if (blocked.Contains(req.TagId) || !tags.Contains(req.TagId)) return false;
                        if (conditional.Contains(req.TagId) && !openConditional(e, req)) return false;
                    }
                    return true;
                }

                // Mandatory routes in solo mode with metaProgression=off:
                // - electric_fence is conditional and never counts toward mandatory guarantees.
                // - crowd without crowd_guarantee never counts toward mandatory guarantees.
                var mandatoryRun = Explore(edges, outgoing, incoming, entries, exits,
                    e => Passable(e, (edge, req) =>
                        string.Equals(req.TagId, PassageTags.Crowd, StringComparison.Ordinal) &&
                        guaranteedCrowdKeys.Contains(edge.Key)));
                var optionalRun = Explore(edges, outgoing, incoming, entries, exits, e => Passable(e, (_, _) => true));

                for (int i = 0; i < n; i++) everReached[i] |= optionalRun.Forward[i];
                bool reachesExit = exits.Any(x => mandatoryRun.Forward[x]);
                results.Add(new ProfileRoutes(profile.Id, reachesExit, mandatoryRun.Routes, optionalRun.Routes));

                if (!reachesExit)
                {
                    issues.Add(new ValidationIssue("profile.no_exit", null, profile.Id,
                        "no solo meta-off mandatory path from entry to exit"));
                    continue;
                }

                if (mandatoryRun.Routes.Count < rules.MinMandatoryRoutesPerBreed)
                {
                    string code = cmSlotIds.Count > 0 ? "countermeasure.routes_below_min" : "profile.routes_below_min";
                    string? cmSlot = cmSlotIds.Count == 1 ? cmSlotIds[0] : null;
                    issues.Add(new ValidationIssue(code, cmSlot, profile.Id,
                        FormattableString.Invariant($"{mandatoryRun.Routes.Count} < {rules.MinMandatoryRoutesPerBreed} solo meta-off routes")));
                }

                var traps = new SortedSet<int>();
                var states = new List<ExploreRun> { mandatoryRun, optionalRun };
                var stateTags = new List<string>(conditional.Where(t => tags.Contains(t) && !blocked.Contains(t)).OrderBy(t => t, StringComparer.Ordinal));
                if (stateTags.Count > MaxIndependentConditionalTags)
                    stateTags.RemoveRange(MaxIndependentConditionalTags, stateTags.Count - MaxIndependentConditionalTags);

                for (int mask = 0; mask < (1 << stateTags.Count); mask++)
                {
                    var open = new HashSet<string>(stateTags.Where((_, bit) => (mask & (1 << bit)) != 0), StringComparer.Ordinal);
                    states.Add(Explore(edges, outgoing, incoming, entries, exits,
                        e => Passable(e, (edge, req) =>
                            open.Contains(req.TagId) ||
                            (string.Equals(req.TagId, PassageTags.Crowd, StringComparison.Ordinal) && guaranteedCrowdKeys.Contains(edge.Key)))));
                }

                foreach (var run in states)
                    for (int i = 0; i < n; i++)
                        if (run.Forward[i] && !run.Backward[i])
                            traps.Add(i);

                foreach (int node in traps)
                    issues.Add(new ValidationIssue("profile.trap", nodeSlots[node], profile.Id + "@" + nodeNames[node],
                        "reachable node has no path to exit"));

                foreach (var p in placed)
                foreach (var point in p.Variation.KeyPoints)
                {
                    if (point.Type != Objective || !p.Nodes.TryGetValue(point.NodeId, out int node)) continue;
                    if (!mandatoryRun.Forward[node] || !mandatoryRun.Backward[node])
                        issues.Add(new ValidationIssue("objective.unreachable", p.SlotId,
                            profile.Id + "@" + p.SlotId + "/" + point.Id,
                            "objective not on a mandatory entry-exit path"));
                }
            }

            foreach (var p in placed)
                if (!p.Nodes.Values.Any(i => everReached[i]))
                    issues.Add(new ValidationIssue("slot.orphan", p.SlotId, p.SlotId, "no profile reaches this slot"));

            foreach (var (id, node) in exitPoints)
                if (!everReached[node])
                    issues.Add(new ValidationIssue("exit.unreachable", null, skeleton.ExitSlotId + "/" + id, "no profile reaches this exit point"));

            var routesInLayout = new SortedSet<string>(edges.Where(e => e.Def != null).SelectMany(e => e.Def!.RouteIds), StringComparer.Ordinal);
            foreach (string route in routesInLayout)
                if (!results.Any(r => r.OptionalRoutes.Contains(route)))
                    issues.Add(new ValidationIssue("route.unreachable", null, route, "no profile can use this route"));

            return new ObstacleValidationReport(layout.StageId, issues, results);
        }

        private static bool HasTag(EdgeDef edge, string tagId)
        {
            foreach (var req in edge.Requirements)
                if (string.Equals(req.TagId, tagId, StringComparison.Ordinal))
                    return true;
            return false;
        }

        private static bool VolumesIntersect(BoundsMm a, BoundsMm b)
        {
            bool x = (a.Min.X < a.Max.X && b.Min.X < b.Max.X) ? (a.Min.X < b.Max.X && a.Max.X > b.Min.X) : (a.Min.X <= b.Max.X && a.Max.X >= b.Min.X);
            bool y = (a.Min.Y < a.Max.Y && b.Min.Y < b.Max.Y) ? (a.Min.Y < b.Max.Y && a.Max.Y > b.Min.Y) : (a.Min.Y <= b.Max.Y && a.Max.Y >= b.Min.Y);
            bool z = (a.Min.Z < a.Max.Z && b.Min.Z < b.Max.Z) ? (a.Min.Z < b.Max.Z && a.Max.Z > b.Min.Z) : (a.Min.Z <= b.Max.Z && a.Max.Z >= b.Min.Z);
            return x && y && z;
        }

        private static Dictionary<string, ModuleDef> IndexModules(IEnumerable<ModuleDef> modules)
        {
            var map = new Dictionary<string, ModuleDef>(StringComparer.Ordinal);
            foreach (var m in modules)
                if (!map.ContainsKey(m.Id)) map.Add(m.Id, m);
                else throw new ArgumentException("Duplicate module " + m.Id);
            return map;
        }

        private static Dictionary<string, SkeletonSlotDef> IndexSlots(SkeletonDef skeleton)
        {
            var map = new Dictionary<string, SkeletonSlotDef>(StringComparer.Ordinal);
            foreach (var s in skeleton.Slots)
                if (!map.ContainsKey(s.SlotId)) map.Add(s.SlotId, s);
                else throw new ArgumentException("Duplicate skeleton slot " + s.SlotId);
            return map;
        }

        private static Dictionary<string, PlacedSlot> ResolveSlotPlacementsForGeometry(
            SkeletonDef skeleton,
            Dictionary<string, ModuleDef> moduleMap,
            LayoutDescriptor? layout)
        {
            var result = new Dictionary<string, PlacedSlot>(StringComparer.Ordinal);
            var layoutBySlot = layout?.Slots.GroupBy(s => s.SlotId, StringComparer.Ordinal)
                .ToDictionary(g => g.Key, g => g.First(), StringComparer.Ordinal);

            foreach (var skSlot in skeleton.Slots)
            {
                SlotPlacement? placement = null;
                if (layoutBySlot != null && layoutBySlot.TryGetValue(skSlot.SlotId, out var found))
                    placement = found;

                string? moduleId = placement?.ModuleId ?? skSlot.AllowedModuleIds.FirstOrDefault();
                if (moduleId == null || !moduleMap.TryGetValue(moduleId, out var module)) continue;

                var variation = placement != null
                    ? module.Variations.FirstOrDefault(v => v.VariationId == placement.VariationId)
                    : module.Variations.FirstOrDefault();
                if (variation == null) continue;

                int rotation = placement?.Rotation ?? skSlot.Rotation;
                var worldMin = WorldPoint(skSlot.Origin, rotation, module, module.FootprintMin);
                var worldMax = WorldPoint(skSlot.Origin, rotation, module, module.FootprintMax);
                result[skSlot.SlotId] = new PlacedSlot
                {
                    SlotId = skSlot.SlotId,
                    Rotation = rotation,
                    Skeleton = skSlot,
                    Module = module,
                    Variation = variation,
                    WorldFootprint = BoundsMm.FromPoints(worldMin, worldMax),
                };
            }
            return result;
        }

        private static void ValidateConnectionJoint(
            SkeletonConnectionDef connection,
            Dictionary<string, PlacedSlot> placedBySlot,
            Dictionary<string, JointOpeningDef> openingsMap,
            ObstacleValidationRules rules,
            List<ValidationIssue> issues)
        {
            if (!placedBySlot.TryGetValue(connection.FromSlotId, out var from) ||
                !placedBySlot.TryGetValue(connection.ToSlotId, out var to))
            {
                issues.Add(new ValidationIssue("obstacle.socket_unknown", null, connection.Id,
                    "connection references unknown or unresolved slot"));
                return;
            }

            var socketA = from.Module.Sockets.FirstOrDefault(s => s.Id == connection.FromSocketId);
            var socketB = to.Module.Sockets.FirstOrDefault(s => s.Id == connection.ToSocketId);
            if (socketA == null || socketB == null)
            {
                issues.Add(new ValidationIssue("obstacle.socket_unknown", connection.ToSlotId, connection.Id,
                    "connection references unknown socket"));
                return;
            }

            var (posA, dirA) = WorldSocket(from.Skeleton.Origin, from.Rotation, from.Module, socketA);
            var (posB, dirB) = WorldSocket(to.Skeleton.Origin, to.Rotation, to.Module, socketB);
            string? mismatch = socketA.Type != socketB.Type || socketA.Type != connection.Type
                ? FormattableString.Invariant($"types {socketA.Type}/{socketB.Type}, connection {connection.Type}")
                : ((int)dirA + 2) % 4 != (int)dirB
                    ? FormattableString.Invariant($"directions {dirA}/{dirB} are not opposite")
                    : !posA.Same(posB)
                        ? FormattableString.Invariant($"positions {posA}/{posB} differ (0 mm tolerance)")
                        : null;

            if (mismatch != null)
            {
                issues.Add(new ValidationIssue("obstacle.socket_mismatch", connection.ToSlotId, connection.Id, mismatch));
                return;
            }

            var nodeA = from.Variation.Nodes.FirstOrDefault(n => n.SocketId == socketA.Id);
            var nodeB = to.Variation.Nodes.FirstOrDefault(n => n.SocketId == socketB.Id);
            if (nodeA == null || nodeB == null)
            {
                issues.Add(new ValidationIssue("obstacle.socket_unbound", nodeA == null ? connection.FromSlotId : connection.ToSlotId,
                    connection.Id, "connected socket has no bound graph node"));
                return;
            }

            if (openingsMap.TryGetValue(connection.Id, out var opening))
            {
                var adjacentEdges = from.Variation.Edges.Where(e => e.From == nodeA.Id || e.To == nodeA.Id)
                    .Concat(to.Variation.Edges.Where(e => e.From == nodeB.Id || e.To == nodeB.Id))
                    .ToArray();
                bool onlyNarrowGapEdges = adjacentEdges.Length > 0 &&
                    adjacentEdges.All(e => HasTag(e, PassageTags.NarrowGap) || e.ClearanceWidthMm <= rules.NarrowGapMaxWidthMm);
                int minWidth = onlyNarrowGapEdges ? rules.DefaultMinNarrowGapJointWidthMm : rules.DefaultMinGeneralJointWidthMm;

                if (opening.ActualClearanceWidthMm < minWidth)
                {
                    issues.Add(new ValidationIssue("obstacle.joint_clearance_mismatch", connection.ToSlotId, connection.Id,
                        FormattableString.Invariant($"joint opening width {opening.ActualClearanceWidthMm} mm < required {minWidth} mm")));
                }
            }
        }

        private static void ValidateCrossSlotWorldTriggers(
            PlacedSlot[] placedList,
            IReadOnlyDictionary<(string ModuleId, string VariationId), VariationObstacleSpec> obstacleSpecs,
            List<ValidationIssue> issues,
            bool checkContainment)
        {
            var worldTriggers = new List<(PlacedSlot Slot, TriggerVolumeDef Def, BoundsMm World)>();
            foreach (var p in placedList)
            {
                if (!obstacleSpecs.TryGetValue((p.Module.Id, p.Variation.VariationId), out var spec)) continue;
                foreach (var trigger in spec.Triggers)
                {
                    var wMin = WorldPoint(p.Skeleton.Origin, p.Rotation, p.Module, trigger.Bounds.Min);
                    var wMax = WorldPoint(p.Skeleton.Origin, p.Rotation, p.Module, trigger.Bounds.Max);
                    var world = BoundsMm.FromPoints(wMin, wMax);
                    if (checkContainment && !p.WorldFootprint.Contains(world))
                    {
                        issues.Add(new ValidationIssue("obstacle.trigger_outside_footprint", p.SlotId,
                            p.SlotId + "/" + trigger.Id, "rotated trigger exceeds slot world footprint"));
                    }
                    worldTriggers.Add((p, trigger, world));
                }
            }

            for (int i = 0; i < worldTriggers.Count; i++)
            {
                var a = worldTriggers[i];
                for (int j = i + 1; j < worldTriggers.Count; j++)
                {
                    var b = worldTriggers[j];
                    if (string.Equals(a.Slot.SlotId, b.Slot.SlotId, StringComparison.Ordinal)) continue;
                    if (VolumesIntersect(a.World, b.World))
                    {
                        issues.Add(new ValidationIssue("obstacle.trigger_cross_slot_overlap", b.Slot.SlotId,
                            a.Slot.SlotId + "/" + a.Def.Id + "+" + b.Slot.SlotId + "/" + b.Def.Id,
                            "rotated triggers overlap across slot boundary"));
                    }
                }

                foreach (var other in placedList)
                {
                    if (string.Equals(other.SlotId, a.Slot.SlotId, StringComparison.Ordinal)) continue;
                    foreach (var socket in other.Module.Sockets)
                    {
                        var (sPos, _) = WorldSocket(other.Skeleton.Origin, other.Rotation, other.Module, socket);
                        if (a.World.ContainsPoint(sPos))
                        {
                            issues.Add(new ValidationIssue("obstacle.trigger_cross_slot_overlap", a.Slot.SlotId,
                                a.Slot.SlotId + "/" + a.Def.Id + "+" + other.SlotId + "/" + socket.Id,
                                "rotated trigger overlaps adjacent slot socket opening"));
                        }
                    }
                }
            }
        }

        private static bool SocketsMatch(IReadOnlyList<SocketDef> a, IReadOnlyList<SocketDef> b)
        {
            if (a.Count != b.Count) return false;
            var mapB = b.ToDictionary(s => s.Id, StringComparer.Ordinal);
            foreach (var sA in a)
            {
                if (!mapB.TryGetValue(sA.Id, out var sB)) return false;
                if (!string.Equals(sA.Type, sB.Type, StringComparison.Ordinal) ||
                    sA.Direction != sB.Direction ||
                    !sA.Position.Same(sB.Position))
                {
                    return false;
                }
            }
            return true;
        }

        private static bool BoundSocketIdsMatch(IReadOnlyList<NodeDef> a, IReadOnlyList<NodeDef> b)
        {
            var idsA = a.Where(n => n.SocketId != null).Select(n => n.SocketId!).Distinct(StringComparer.Ordinal).OrderBy(x => x, StringComparer.Ordinal);
            var idsB = b.Where(n => n.SocketId != null).Select(n => n.SocketId!).Distinct(StringComparer.Ordinal).OrderBy(x => x, StringComparer.Ordinal);
            return idsA.SequenceEqual(idsB, StringComparer.Ordinal);
        }

        private static LayoutDescriptor ApplyCountermeasures(
            LayoutDescriptor layout,
            CountermeasurePairSpec[] pairs,
            out List<string> appliedSlotIds)
        {
            appliedSlotIds = new List<string>();
            if (pairs.Length == 0) return layout;

            var updated = new SlotPlacement[layout.Slots.Count];
            for (int i = 0; i < layout.Slots.Count; i++)
            {
                var slot = layout.Slots[i];
                var match = pairs.FirstOrDefault(p =>
                    string.Equals(p.ModuleId, slot.ModuleId, StringComparison.Ordinal) &&
                    (string.Equals(p.BaseVariationId, slot.VariationId, StringComparison.Ordinal) ||
                     string.Equals(p.ReplacementVariationId, slot.VariationId, StringComparison.Ordinal)));
                if (match != null)
                {
                    appliedSlotIds.Add(slot.SlotId);
                    updated[i] = string.Equals(slot.VariationId, match.ReplacementVariationId, StringComparison.Ordinal)
                        ? slot
                        : new SlotPlacement(slot.SlotId, slot.ModuleId, match.ReplacementVariationId, slot.Rotation);
                }
                else
                {
                    updated[i] = slot;
                }
            }
            return new LayoutDescriptor(layout.RunSeed, layout.StageId, layout.ContentVersion,
                layout.GenerationContextHash, updated, layout.RainIntensity);
        }

        private static List<PlacedSlot> ResolveSlots(
            SkeletonDef skeleton,
            LayoutDescriptor layout,
            Dictionary<string, SkeletonSlotDef> slotMap,
            Dictionary<string, ModuleDef> moduleMap,
            List<ValidationIssue> issues)
        {
            var placed = new List<PlacedSlot>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            if (layout.StageId != skeleton.StageId)
                issues.Add(new ValidationIssue("stage.mismatch", null, layout.StageId, "skeleton is for " + skeleton.StageId));

            foreach (var slot in layout.Slots)
            {
                string id = slot.SlotId;
                if (!seen.Add(id)) { issues.Add(new ValidationIssue("slot.duplicate", null, id, "slot placed twice")); continue; }
                if (!slotMap.TryGetValue(id, out var skeletonSlot))
                {
                    issues.Add(new ValidationIssue("slot.unknown", null, id, "slot is not in the skeleton"));
                    continue;
                }
                if (!skeletonSlot.AllowedModuleIds.Contains(slot.ModuleId))
                    issues.Add(new ValidationIssue("slot.module_not_allowed", id, slot.ModuleId, "module not allowed in slot"));
                else if (!moduleMap.TryGetValue(slot.ModuleId, out var module))
                    issues.Add(new ValidationIssue("slot.module_unknown", id, slot.ModuleId, "module not in catalog"));
                else
                {
                    var variation = module.Variations.FirstOrDefault(v => v.VariationId == slot.VariationId);
                    if (variation == null)
                        issues.Add(new ValidationIssue("slot.variation_unknown", id, slot.ModuleId + "/" + slot.VariationId, "variation not in catalog"));
                    else if (slot.Rotation != skeletonSlot.Rotation || !variation.AllowedRotations.Contains(slot.Rotation))
                        issues.Add(new ValidationIssue("slot.rotation", id, slot.ModuleId + "/" + slot.VariationId,
                            FormattableString.Invariant($"rotation {slot.Rotation}, skeleton {skeletonSlot.Rotation}")));
                    else
                    {
                        var wMin = WorldPoint(skeletonSlot.Origin, slot.Rotation, module, module.FootprintMin);
                        var wMax = WorldPoint(skeletonSlot.Origin, slot.Rotation, module, module.FootprintMax);
                        placed.Add(new PlacedSlot
                        {
                            SlotId = id,
                            Rotation = slot.Rotation,
                            Skeleton = skeletonSlot,
                            Module = module,
                            Variation = variation,
                            WorldFootprint = BoundsMm.FromPoints(wMin, wMax),
                        });
                    }
                }
            }

            foreach (var slot in skeleton.Slots)
                if (!seen.Contains(slot.SlotId))
                    issues.Add(new ValidationIssue("slot.missing", null, slot.SlotId, "skeleton slot has no placement"));

            return placed;
        }

        private static void JoinSockets(SkeletonConnectionDef c, Dictionary<string, PlacedSlot> bySlot, List<GraphEdge> edges,
            List<ValidationIssue> issues)
        {
            if (!bySlot.TryGetValue(c.FromSlotId, out var from) || !bySlot.TryGetValue(c.ToSlotId, out var to)) return;
            var a = from.Module.Sockets.FirstOrDefault(s => s.Id == c.FromSocketId);
            var b = to.Module.Sockets.FirstOrDefault(s => s.Id == c.ToSocketId);
            if (a == null || b == null) return;
            var (posA, dirA) = WorldSocket(from.Skeleton.Origin, from.Rotation, from.Module, a);
            var (posB, dirB) = WorldSocket(to.Skeleton.Origin, to.Rotation, to.Module, b);
            if (a.Type != b.Type || a.Type != c.Type || ((int)dirA + 2) % 4 != (int)dirB || !posA.Same(posB)) return;
            int nodeA = BoundNode(from, a.Id), nodeB = BoundNode(to, b.Id);
            if (nodeA < 0 || nodeB < 0) return;
            edges.Add(new GraphEdge(nodeA, nodeB, null, c.Id + ">"));
            edges.Add(new GraphEdge(nodeB, nodeA, null, c.Id + "<"));
        }

        private static int BoundNode(PlacedSlot p, string socketId)
        {
            var node = p.Variation.Nodes.FirstOrDefault(x => x.SocketId == socketId);
            return node != null && p.Nodes.TryGetValue(node.Id, out int index) ? index : -1;
        }

        private static MmPoint WorldPoint(MmPoint slotOrigin, int rotation, ModuleDef module, MmPoint localPoint)
        {
            var v = Rotate(localPoint, rotation);
            var a = Rotate(module.FootprintMin, rotation);
            var b = Rotate(module.FootprintMax, rotation);
            return new MmPoint(
                slotOrigin.X + v.X - Math.Min(a.X, b.X),
                slotOrigin.Y + v.Y - Math.Min(a.Y, b.Y),
                slotOrigin.Z + v.Z - Math.Min(a.Z, b.Z));
        }

        private static (MmPoint Position, SocketDirection Direction) WorldSocket(
            MmPoint slotOrigin, int rotation, ModuleDef module, SocketDef socket) =>
            (WorldPoint(slotOrigin, rotation, module, socket.Position), (SocketDirection)(((int)socket.Direction + rotation) % 4));

        private static MmPoint Rotate(MmPoint p, int quarterTurns)
        {
            int x = p.X, z = p.Z;
            for (int i = 0; i < quarterTurns; i++) (x, z) = (-z, x);
            return new MmPoint(x, p.Y, z);
        }

        private static List<int> KeyPointNodes(Dictionary<string, PlacedSlot> bySlot, string slotId, Func<string, bool> type)
        {
            var nodes = new List<int>();
            if (!bySlot.TryGetValue(slotId, out var p)) return nodes;
            foreach (var point in p.Variation.KeyPoints)
                if (type(point.Type) && p.Nodes.TryGetValue(point.NodeId, out int node)) nodes.Add(node);
            return nodes;
        }

        private static void CheckGuards(List<PlacedSlot> placed, ObstacleValidationRules rules, List<ValidationIssue> issues)
        {
            foreach (var p in placed)
            {
                var posts = new HashSet<string>(p.Variation.KeyPoints.Where(k => k.Type == GuardPost).Select(k => k.Id), StringComparer.Ordinal);
                var visible = new HashSet<string>(p.Variation.GuardVisibility.Where(g => posts.Contains(g.GuardId))
                    .SelectMany(g => g.VisiblePointIds), StringComparer.Ordinal);
                foreach (var point in p.Variation.KeyPoints)
                    if (rules.GuardedKeyPointTypes.Contains(point.Type) && !visible.Contains(point.Id))
                        issues.Add(new ValidationIssue("keypoint.unguarded", p.SlotId, p.SlotId + "/" + point.Id,
                            point.Type + " is not visible from any guard post"));
            }
        }

        private static List<int>[] Adjacency(int n, List<GraphEdge> edges, bool forward)
        {
            var lists = new List<int>[n];
            for (int i = 0; i < n; i++) lists[i] = new List<int>();
            for (int e = 0; e < edges.Count; e++) lists[forward ? edges[e].From : edges[e].To].Add(e);
            return lists;
        }

        private static ExploreRun Explore(List<GraphEdge> edges, List<int>[] outgoing, List<int>[] incoming, List<int> entries,
            List<int> exits, Func<GraphEdge, bool> passable)
        {
            var open = new bool[edges.Count];
            for (int e = 0; e < edges.Count; e++) open[e] = passable(edges[e]);
            var run = new ExploreRun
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

        private static IReadOnlyList<ValidationIssue> SortIssues(List<ValidationIssue> issues)
        {
            var sorted = issues.ToArray();
            Array.Sort(sorted, ValidationIssue.Compare);
            return Array.AsReadOnly(sorted);
        }
    }
}
