using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;

namespace Sim.Core
{
    /// <summary>
    /// M3 route-count and per-breed coverage limits loaded by the caller from <c>content/tunables/layout</c>
    /// (<c>layout.min_routes_per_breed</c>, <c>layout.m3_routes_min</c>, <c>layout.m3_routes_max</c>).
    /// </summary>
    public readonly struct KilltestRouteLimits : IEquatable<KilltestRouteLimits>
    {
        public int MinRoutesPerBreed { get; }
        public int RoutesMin { get; }
        public int RoutesMax { get; }

        public KilltestRouteLimits(int minRoutesPerBreed, int routesMin, int routesMax)
        {
            if (minRoutesPerBreed < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(minRoutesPerBreed), minRoutesPerBreed, "Must be at least 1.");
            }
            if (routesMin < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(routesMin), routesMin, "Must be at least 1.");
            }
            if (routesMax < routesMin)
            {
                throw new ArgumentOutOfRangeException(nameof(routesMax), routesMax, "Must be >= RoutesMin.");
            }

            MinRoutesPerBreed = minRoutesPerBreed;
            RoutesMin = routesMin;
            RoutesMax = routesMax;
        }

        public bool Equals(KilltestRouteLimits other) =>
            MinRoutesPerBreed == other.MinRoutesPerBreed
            && RoutesMin == other.RoutesMin
            && RoutesMax == other.RoutesMax;

        public override bool Equals(object? obj) => obj is KilltestRouteLimits other && Equals(other);

        public override int GetHashCode() =>
            unchecked((((MinRoutesPerBreed * 397) ^ RoutesMin) * 397) ^ RoutesMax);
    }

    /// <summary>
    /// Combined M3 layout issuance verdict from <see cref="LevelValidatorL1"/> and <see cref="RouteCoverageWitness"/>.
    /// </summary>
    public sealed class KilltestRouteLimitsReport
    {
        public KilltestRouteLimits Limits { get; }
        public ValidationReport L1Report { get; }
        public ValidationReport? BaselineL1Report { get; }
        public RouteCoverageResult Coverage { get; }
        public IReadOnlyList<RouteWitness> Witnesses { get; }
        public bool Passed => L1Report.Passed && Coverage.Passed;

        internal KilltestRouteLimitsReport(
            KilltestRouteLimits limits,
            ValidationReport l1Report,
            ValidationReport? baselineL1Report,
            RouteCoverageResult coverage,
            IReadOnlyList<RouteWitness> witnesses)
        {
            Limits = limits;
            L1Report = l1Report;
            BaselineL1Report = baselineL1Report;
            Coverage = coverage;
            Witnesses = witnesses;
        }

        /// <summary>
        /// Converts the verdict into a <see cref="LayoutRejection"/> for <see cref="LayoutGenerator.Generate"/>.
        /// Preserves slot-scoped L1 rejections first so single-slot redraws continue to work.
        /// </summary>
        public LayoutRejection? ToRejection()
        {
            if (Passed)
            {
                return null;
            }

            LayoutRejection? l1Rejection = L1Report.ToRejection();
            if (l1Rejection != null)
            {
                return l1Rejection;
            }

            RouteCoverageFailure first = Coverage.Failures[0];
            string reason = FormatCoverageFailure(first);
            return new LayoutRejection(reason);
        }

        private string FormatCoverageFailure(RouteCoverageFailure failure)
        {
            switch (failure.Kind)
            {
                case RouteCoverageFailureKind.RouteCountOutOfRange:
                    return string.Format(
                        CultureInfo.InvariantCulture,
                        "m3.route_count_out_of_range: {0} distinct mandatory routes outside [{1}, {2}]",
                        Coverage.DistinctRouteCount,
                        Limits.RoutesMin,
                        Limits.RoutesMax);
                case RouteCoverageFailureKind.BodyBelowMinimum:
                    return string.Format(
                        CultureInfo.InvariantCulture,
                        "m3.body_below_minimum: {0} (< {1})",
                        failure.Body,
                        Limits.MinRoutesPerBreed);
                case RouteCoverageFailureKind.ExclusiveRouteMissing:
                    return "m3.exclusive_route_missing: " + failure.Body;
                case RouteCoverageFailureKind.ExclusiveRouteLost:
                    return "m3.exclusive_route_lost: " + failure.Body;
                case RouteCoverageFailureKind.InvalidBodies:
                    return string.Format(
                        CultureInfo.InvariantCulture,
                        "m3.invalid_bodies: expected 2 profiles, got {0}",
                        L1Report.Profiles.Count);
                default:
                    return "m3." + failure.Kind + ": " + (failure.Body ?? failure.RouteId ?? "layout");
            }
        }
    }

    /// <summary>
    /// M3 layout issuance check combining <see cref="LevelValidatorL1"/> and <see cref="RouteCoverageWitness"/>.
    /// Exposes <see cref="Validate"/> for <see cref="LayoutGenerator.Generate"/> and <see cref="ILayoutValidator"/>
    /// without altering the global M2 catalog validator.
    /// </summary>
    public sealed class KilltestRouteLimitsValidator : ILayoutValidator
    {
        private readonly LevelValidatorL1 _validator;
        private readonly ValidationContext _context;
        private readonly Dictionary<(string ModuleId, string VariationId), string> _baseByReplacement =
            new Dictionary<(string, string), string>();

        public KilltestRouteLimits Limits { get; }

        public string Name => ValidationReport.ValidatorVersion + "+m3_route_limits";

        public KilltestRouteLimitsValidator(
            LevelValidatorL1 validator,
            ValidationContext context,
            KilltestRouteLimits limits,
            IEnumerable<CountermeasureVariant>? countermeasures = null)
        {
            _validator = validator ?? throw new ArgumentNullException(nameof(validator));
            _context = context ?? throw new ArgumentNullException(nameof(context));
            Limits = limits;

            foreach (CountermeasureVariant measure in countermeasures ?? Array.Empty<CountermeasureVariant>())
            {
                var key = (measure.ModuleId, measure.ReplacementVariationId);
                if (_baseByReplacement.TryGetValue(key, out string? known) && known != measure.BaseVariationId)
                {
                    throw new ArgumentException(
                        "Replacement " + measure.ModuleId + "/" + measure.ReplacementVariationId + " has two base variations");
                }
                _baseByReplacement[key] = measure.BaseVariationId;
            }
        }

        /// <summary>Standard <see cref="LayoutGenerator.Generate"/> validation delegate.</summary>
        public LayoutRejection? Validate(LayoutDescriptor layout) => Evaluate(layout).ToRejection();

        /// <summary>
        /// Evaluates <paramref name="layout"/> through <see cref="LevelValidatorL1"/> and
        /// <see cref="RouteCoverageWitness"/>. When <paramref name="baseline"/> is supplied or countermeasure
        /// substitutions are active, checks exclusive-route preservation against the pre-substitution baseline.
        /// </summary>
        public KilltestRouteLimitsReport Evaluate(LayoutDescriptor layout, LayoutDescriptor? baseline = null)
        {
            if (layout == null) throw new ArgumentNullException(nameof(layout));

            ValidationContext effectiveContext = ContextFor(layout);
            ValidationReport report = _validator.Validate(layout, effectiveContext);

            ValidationReport? baselineReport = null;
            if (baseline != null)
            {
                baselineReport = _validator.Validate(baseline, ContextFor(baseline).WithCountermeasures(null));
            }
            else if (effectiveContext.CountermeasureSlots.Count > 0 &&
                TryBuildBaseLayout(layout, effectiveContext.CountermeasureSlots, out LayoutDescriptor? baseLayout))
            {
                baselineReport = _validator.Validate(baseLayout!, effectiveContext.WithCountermeasures(null));
            }

            return EvaluateReport(report, baselineReport);
        }

        /// <summary>
        /// Evaluates already computed L1 reports with <see cref="RouteCoverageWitness"/>.
        /// Uses <see cref="ProfileRoutes.MandatoryRoutes"/>, which already exclude <c>crowd</c> and
        /// cooperative-only paths under R4/R5 rules and counts shared <c>routeId</c> values once across breeds.
        /// </summary>
        public KilltestRouteLimitsReport EvaluateReport(ValidationReport report, ValidationReport? baselineReport = null)
        {
            if (report == null) throw new ArgumentNullException(nameof(report));

            RouteWitness[] witnesses = CollectWitnesses(report);
            string[] bodies = CollectBodies(report);

            RouteCoverageResult coverage;
            if (baselineReport != null)
            {
                RouteWitness[] baselineWitnesses = CollectWitnesses(baselineReport);
                coverage = RouteCoverageWitness.EvaluateSubstitution(
                    baselineWitnesses,
                    witnesses,
                    bodies,
                    Limits.MinRoutesPerBreed,
                    Limits.RoutesMin,
                    Limits.RoutesMax);
            }
            else
            {
                coverage = RouteCoverageWitness.Evaluate(
                    witnesses,
                    bodies,
                    Limits.MinRoutesPerBreed,
                    Limits.RoutesMin,
                    Limits.RoutesMax);
            }

            return new KilltestRouteLimitsReport(Limits, report, baselineReport, coverage, Array.AsReadOnly(witnesses));
        }

        /// <summary>The bound context plus countermeasure slots active in <paramref name="layout"/>.</summary>
        public ValidationContext ContextFor(LayoutDescriptor layout)
        {
            if (layout == null) throw new ArgumentNullException(nameof(layout));
            if (_baseByReplacement.Count == 0)
            {
                return _context;
            }

            var applied = new List<CountermeasureSlot>(_context.CountermeasureSlots);
            foreach (SlotPlacement placement in layout.Slots)
            {
                if (_baseByReplacement.TryGetValue((placement.ModuleId, placement.VariationId), out string? baseVariation) &&
                    !applied.Exists(s => s.SlotId == placement.SlotId))
                {
                    applied.Add(new CountermeasureSlot(placement.SlotId, baseVariation));
                }
            }

            return applied.Count == _context.CountermeasureSlots.Count ? _context : _context.WithCountermeasures(applied);
        }

        /// <summary>Builds guaranteeing <see cref="RouteWitness"/> items from <see cref="ProfileRoutes.MandatoryRoutes"/>.</summary>
        public static RouteWitness[] CollectWitnesses(ValidationReport report)
        {
            if (report == null) throw new ArgumentNullException(nameof(report));

            var witnesses = new List<RouteWitness>();
            foreach (ProfileRoutes profile in report.Profiles)
            {
                foreach (string routeId in profile.MandatoryRoutes)
                {
                    witnesses.Add(new RouteWitness(routeId, profile.ProfileId, usesCrowd: false, requiresCooperativeAction: false));
                }
            }

            return witnesses.ToArray();
        }

        private static string[] CollectBodies(ValidationReport report)
        {
            var bodies = new string[report.Profiles.Count];
            for (int i = 0; i < report.Profiles.Count; i++)
            {
                bodies[i] = report.Profiles[i].ProfileId;
            }
            return bodies;
        }

        private static bool TryBuildBaseLayout(
            LayoutDescriptor layout,
            IReadOnlyList<CountermeasureSlot> countermeasures,
            out LayoutDescriptor? baseLayout)
        {
            SlotPlacement[] slots = layout.Slots.ToArray();
            foreach (CountermeasureSlot measure in countermeasures)
            {
                int index = Array.FindIndex(slots, p => p.SlotId == measure.SlotId);
                if (index < 0)
                {
                    baseLayout = null;
                    return false;
                }

                SlotPlacement current = slots[index];
                slots[index] = new SlotPlacement(current.SlotId, current.ModuleId, measure.BaseVariationId, current.Rotation);
            }

            baseLayout = new LayoutDescriptor(
                layout.RunSeed,
                layout.StageId,
                layout.ContentVersion,
                layout.GenerationContextHash,
                slots,
                layout.RainIntensity);
            return true;
        }
    }
}
