using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// One finished path witness for a named route and one body build, already computed after the module variation
    /// was substituted (R3-R5). The checker never builds a graph; it only reads these witnesses.
    /// </summary>
    public readonly struct RouteWitness
    {
        public string RouteId { get; }
        public string Body { get; }
        /// <summary>The path crosses an edge tagged <c>crowd</c>. R4: such a path gives no guarantee.</summary>
        public bool UsesCrowd { get; }
        /// <summary>The path needs a joint action of two or more players. R5: such a path gives no guarantee.</summary>
        public bool RequiresCooperativeAction { get; }

        public RouteWitness(string routeId, string body, bool usesCrowd, bool requiresCooperativeAction)
        {
            RouteId = routeId;
            Body = body;
            UsesCrowd = usesCrowd;
            RequiresCooperativeAction = requiresCooperativeAction;
        }

        /// <summary>True when this single path may count toward the R3 guarantees.</summary>
        public bool IsGuaranteeing => !UsesCrowd && !RequiresCooperativeAction;
    }

    /// <summary>Failure kinds in report order.</summary>
    public enum RouteCoverageFailureKind
    {
        InvalidLimits = 0,
        InvalidBodies = 1,
        InvalidWitness = 2,
        UnknownBody = 3,
        /// <summary>The body has fewer guaranteed routes than <c>layout.min_routes_per_breed</c>.</summary>
        BodyBelowMinimum = 4,
        /// <summary>The body has no guaranteed route that the other body lacks.</summary>
        ExclusiveRouteMissing = 5,
        /// <summary>The body had an exclusive route before the substitution and has none after it.</summary>
        ExclusiveRouteLost = 6,
        /// <summary>Distinct guaranteed named routes are outside <c>m3_routes_min</c>..<c>m3_routes_max</c>.</summary>
        RouteCountOutOfRange = 7
    }

    public readonly struct RouteCoverageFailure : IEquatable<RouteCoverageFailure>
    {
        public RouteCoverageFailureKind Kind { get; }
        /// <summary>The body the failure belongs to, or null for layout-wide failures.</summary>
        public string? Body { get; }
        /// <summary>The route the failure belongs to, or null when it is not tied to one route.</summary>
        public string? RouteId { get; }

        public RouteCoverageFailure(RouteCoverageFailureKind kind, string? body, string? routeId)
        {
            Kind = kind;
            Body = body;
            RouteId = routeId;
        }

        public bool Equals(RouteCoverageFailure other) =>
            Kind == other.Kind
            && string.Equals(Body, other.Body, StringComparison.Ordinal)
            && string.Equals(RouteId, other.RouteId, StringComparison.Ordinal);

        public override bool Equals(object? obj) => obj is RouteCoverageFailure other && Equals(other);

        public override int GetHashCode() =>
            unchecked((int)StableHash.Mix64(StableHash.Mix64(StableHash.Mix64((ulong)(int)Kind) ^ StableHash.Fnv1a64(Body ?? string.Empty)) ^ StableHash.Fnv1a64(RouteId ?? string.Empty)));

        public static int Compare(RouteCoverageFailure a, RouteCoverageFailure b)
        {
            int c = a.Kind.CompareTo(b.Kind);
            if (c != 0) return c;
            c = string.CompareOrdinal(a.Body, b.Body);
            return c != 0 ? c : string.CompareOrdinal(a.RouteId, b.RouteId);
        }
    }

    public sealed class RouteCoverageResult
    {
        /// <summary>Failures in a fixed order (kind, body, route), independent of witness order.</summary>
        public IReadOnlyList<RouteCoverageFailure> Failures { get; }
        /// <summary>Distinct named routes with at least one guaranteeing path for some body.</summary>
        public int DistinctRouteCount { get; }
        public bool Passed => Failures.Count == 0;

        internal RouteCoverageResult(IReadOnlyList<RouteCoverageFailure> failures, int distinctRouteCount)
        {
            Failures = failures;
            DistinctRouteCount = distinctRouteCount;
        }
    }

    /// <summary>
    /// Checks R3-R5 on ready witnesses: distinct named routes, per-body minimum and exclusive route, no crowd and no
    /// cooperative action. Limits come from the caller. No UnityEngine, no graph generation.
    /// </summary>
    public static class RouteCoverageWitness
    {
        public static RouteCoverageResult Evaluate(
            IReadOnlyList<RouteWitness> witnesses,
            IReadOnlyList<string> bodies,
            int minRoutesPerBody,
            int routesMin,
            int routesMax)
        {
            return Run(witnesses, null, bodies, minRoutesPerBody, routesMin, routesMax);
        }

        /// <summary>
        /// Same as <see cref="Evaluate"/> on <paramref name="substituted"/>, but a body that had an exclusive route in
        /// <paramref name="baseline"/> and lost it reports <see cref="RouteCoverageFailureKind.ExclusiveRouteLost"/>.
        /// </summary>
        public static RouteCoverageResult EvaluateSubstitution(
            IReadOnlyList<RouteWitness> baseline,
            IReadOnlyList<RouteWitness> substituted,
            IReadOnlyList<string> bodies,
            int minRoutesPerBody,
            int routesMin,
            int routesMax)
        {
            if (baseline == null) throw new ArgumentNullException(nameof(baseline));
            return Run(substituted, baseline, bodies, minRoutesPerBody, routesMin, routesMax);
        }

        private static RouteCoverageResult Run(
            IReadOnlyList<RouteWitness> witnesses,
            IReadOnlyList<RouteWitness>? baseline,
            IReadOnlyList<string> bodies,
            int minRoutesPerBody,
            int routesMin,
            int routesMax)
        {
            if (witnesses == null) throw new ArgumentNullException(nameof(witnesses));
            if (bodies == null) throw new ArgumentNullException(nameof(bodies));

            var failures = new HashSet<RouteCoverageFailure>();

            if (minRoutesPerBody < 1 || routesMin < 1 || routesMax < routesMin)
            {
                failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.InvalidLimits, null, null));
            }

            if (bodies.Count != 2
                || string.IsNullOrWhiteSpace(bodies[0])
                || string.IsNullOrWhiteSpace(bodies[1])
                || string.Equals(bodies[0], bodies[1], StringComparison.Ordinal))
            {
                failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.InvalidBodies, null, null));
            }

            if (failures.Count > 0)
            {
                return Finish(failures, 0);
            }

            string bodyA = bodies[0];
            string bodyB = bodies[1];

            var routesA = GuaranteedRoutes(witnesses, bodyA, bodyB, failures);
            var routesB = GuaranteedRoutes(witnesses, bodyB, bodyA, failures);

            var all = new HashSet<string>(routesA, StringComparer.Ordinal);
            all.UnionWith(routesB);

            CheckBody(bodyA, routesA, routesB, baseline, bodyB, minRoutesPerBody, failures);
            CheckBody(bodyB, routesB, routesA, baseline, bodyA, minRoutesPerBody, failures);

            if (all.Count < routesMin || all.Count > routesMax)
            {
                failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.RouteCountOutOfRange, null, null));
            }

            return Finish(failures, all.Count);
        }

        private static HashSet<string> GuaranteedRoutes(
            IReadOnlyList<RouteWitness> witnesses,
            string body,
            string otherBody,
            HashSet<RouteCoverageFailure> failures)
        {
            var routes = new HashSet<string>(StringComparer.Ordinal);
            foreach (var w in witnesses)
            {
                if (string.IsNullOrWhiteSpace(w.RouteId) || string.IsNullOrWhiteSpace(w.Body))
                {
                    failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.InvalidWitness, w.Body, w.RouteId));
                    continue;
                }

                if (!string.Equals(w.Body, body, StringComparison.Ordinal))
                {
                    if (!string.Equals(w.Body, otherBody, StringComparison.Ordinal))
                    {
                        failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.UnknownBody, w.Body, w.RouteId));
                    }

                    continue;
                }

                if (w.IsGuaranteeing)
                {
                    routes.Add(w.RouteId);
                }
            }

            return routes;
        }

        private static void CheckBody(
            string body,
            HashSet<string> own,
            HashSet<string> other,
            IReadOnlyList<RouteWitness>? baseline,
            string otherBody,
            int minRoutesPerBody,
            HashSet<RouteCoverageFailure> failures)
        {
            if (own.Count < minRoutesPerBody)
            {
                failures.Add(new RouteCoverageFailure(RouteCoverageFailureKind.BodyBelowMinimum, body, null));
            }

            if (HasExclusive(own, other))
            {
                return;
            }

            bool hadBefore = false;
            if (baseline != null)
            {
                var scratch = new HashSet<RouteCoverageFailure>();
                var oldOwn = GuaranteedRoutes(baseline, body, otherBody, scratch);
                var oldOther = GuaranteedRoutes(baseline, otherBody, body, scratch);
                hadBefore = HasExclusive(oldOwn, oldOther);
            }

            failures.Add(new RouteCoverageFailure(
                hadBefore ? RouteCoverageFailureKind.ExclusiveRouteLost : RouteCoverageFailureKind.ExclusiveRouteMissing,
                body,
                null));
        }

        private static bool HasExclusive(HashSet<string> own, HashSet<string> other)
        {
            foreach (var route in own)
            {
                if (!other.Contains(route)) return true;
            }

            return false;
        }

        private static RouteCoverageResult Finish(HashSet<RouteCoverageFailure> failures, int routeCount)
        {
            var list = new List<RouteCoverageFailure>(failures);
            list.Sort(RouteCoverageFailure.Compare);
            return new RouteCoverageResult(list, routeCount);
        }
    }
}
