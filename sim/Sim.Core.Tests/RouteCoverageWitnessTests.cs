using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class RouteCoverageWitnessTests
{
    private const string Small = "body.small";
    private const string Large = "body.large";
    private static readonly string[] Bodies = { Small, Large };

    private static RouteWitness W(string route, string body, bool crowd = false, bool coop = false) =>
        new RouteWitness(route, body, crowd, coop);

    // Три маршрута: A только малому, B только крупному, C обоим.
    private static List<RouteWitness> Good() => new List<RouteWitness>
    {
        W("route.a", Small),
        W("route.b", Large),
        W("route.c", Small),
        W("route.c", Large),
    };

    private static RouteCoverageResult Run(IReadOnlyList<RouteWitness> w, int perBody = 2, int min = 3, int max = 4) =>
        RouteCoverageWitness.Evaluate(w, Bodies, perBody, min, max);

    private static string[] Kinds(RouteCoverageResult r) =>
        r.Failures.Select(f => f.Kind.ToString()).ToArray();

    [Fact]
    public void GoodLayoutPassesAndCountsDistinctNamedRoutes()
    {
        var r = Run(Good());

        Assert.True(r.Passed);
        Assert.Empty(r.Failures);
        Assert.Equal(3, r.DistinctRouteCount);
    }

    [Fact]
    public void CountsDistinctRouteIdsNotPaths()
    {
        var w = new List<RouteWitness>
        {
            W("route.a", Small), W("route.a", Small), W("route.a", Large),
            W("route.b", Small), W("route.b", Large),
        };

        var r = Run(w, perBody: 2, min: 3, max: 4);

        Assert.False(r.Passed);
        Assert.Equal(2, r.DistinctRouteCount);
        Assert.Contains(RouteCoverageFailureKind.RouteCountOutOfRange.ToString(), Kinds(r));
    }

    [Fact]
    public void TooManyRoutesFails()
    {
        var w = Good();
        w.Add(W("route.d", Small));
        w.Add(W("route.e", Large));

        var r = Run(w);

        Assert.False(r.Passed);
        Assert.Equal(5, r.DistinctRouteCount);
        Assert.Contains(RouteCoverageFailureKind.RouteCountOutOfRange.ToString(), Kinds(r));
    }

    [Fact]
    public void BodyBelowPerBodyMinimumFails()
    {
        var w = new List<RouteWitness>
        {
            W("route.a", Small), W("route.b", Large), W("route.c", Large), W("route.d", Large),
        };

        var r = Run(w);

        Assert.False(r.Passed);
        Assert.Contains(r.Failures, f => f.Kind == RouteCoverageFailureKind.BodyBelowMinimum && f.Body == Small);
        Assert.DoesNotContain(r.Failures, f => f.Kind == RouteCoverageFailureKind.BodyBelowMinimum && f.Body == Large);
    }

    [Fact]
    public void MissingExclusiveRouteFailsForThatBody()
    {
        var w = new List<RouteWitness>
        {
            W("route.a", Small), W("route.a", Large),
            W("route.b", Small), W("route.b", Large),
            W("route.c", Large),
        };

        var r = Run(w);

        Assert.False(r.Passed);
        Assert.Contains(r.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing && f.Body == Small);
        Assert.DoesNotContain(r.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing && f.Body == Large);
    }

    [Fact]
    public void CrowdOnlyPathGivesNoGuarantee()
    {
        var w = Good();
        w[0] = W("route.a", Small, crowd: true);

        var r = Run(w);

        Assert.False(r.Passed);
        Assert.Contains(r.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing && f.Body == Small);
        Assert.Contains(r.Failures, f => f.Kind == RouteCoverageFailureKind.BodyBelowMinimum && f.Body == Small);
    }

    [Fact]
    public void CooperativeOnlyPathGivesNoGuarantee()
    {
        var w = Good();
        w[1] = W("route.b", Large, coop: true);

        var r = Run(w);

        Assert.False(r.Passed);
        Assert.Contains(r.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteMissing && f.Body == Large);
    }

    [Fact]
    public void AlternativeSoloPathWithSameIdRestoresRoute()
    {
        var w = Good();
        w[0] = W("route.a", Small, crowd: true);
        w.Add(W("route.a", Small, coop: false, crowd: false));

        var r = Run(w);

        Assert.True(r.Passed);
        Assert.Equal(3, r.DistinctRouteCount);
    }

    [Fact]
    public void CrowdAlternativeDoesNotHelpWhenSoloPathIsCooperative()
    {
        var w = Good();
        w[0] = W("route.a", Small, coop: true);
        w.Add(W("route.a", Small, crowd: true));

        var r = Run(w);

        Assert.False(r.Passed);
    }

    [Fact]
    public void ExclusiveLostAfterSubstitutionIsReportedForAnyInputOrder()
    {
        var baseline = Good();
        // Подстановка вариации делает C-путь крупного недоступным малому и наоборот: A у малого больше не соло.
        var substituted = new List<RouteWitness>
        {
            W("route.a", Small, crowd: true),
            W("route.b", Large),
            W("route.c", Small),
            W("route.c", Large),
        };

        var expected = RouteCoverageWitness.EvaluateSubstitution(baseline, substituted, Bodies, 2, 3, 4);
        Assert.False(expected.Passed);
        Assert.Contains(expected.Failures, f => f.Kind == RouteCoverageFailureKind.ExclusiveRouteLost && f.Body == Small);

        foreach (var perm in Permutations(substituted))
        {
            var actual = RouteCoverageWitness.EvaluateSubstitution(baseline, perm, Bodies, 2, 3, 4);
            Assert.Equal(expected.Failures, actual.Failures);
        }

        var reversedBodies = new[] { Large, Small };
        var swapped = RouteCoverageWitness.EvaluateSubstitution(baseline, substituted, reversedBodies, 2, 3, 4);
        Assert.Equal(expected.Failures, swapped.Failures);
    }

    [Fact]
    public void ExclusiveMovingToAnotherRouteIsNotLoss()
    {
        var baseline = Good();
        var substituted = new List<RouteWitness>
        {
            W("route.a2", Small),
            W("route.b", Large),
            W("route.c", Small),
            W("route.c", Large),
        };

        var r = RouteCoverageWitness.EvaluateSubstitution(baseline, substituted, Bodies, 2, 3, 4);

        Assert.True(r.Passed);
    }

    [Fact]
    public void ResultIsIndependentOfWitnessOrder()
    {
        var w = new List<RouteWitness>
        {
            W("route.a", Small, crowd: true),
            W("route.b", Large, coop: true),
            W("route.c", Small),
        };
        var expected = Run(w);

        foreach (var perm in Permutations(w))
        {
            var actual = Run(perm);
            Assert.Equal(expected.Passed, actual.Passed);
            Assert.Equal(expected.DistinctRouteCount, actual.DistinctRouteCount);
            Assert.Equal(expected.Failures, actual.Failures);
        }
    }

    [Fact]
    public void DeterministicExampleRepeatsIdentically()
    {
        var w = new List<RouteWitness>
        {
            W("route.a", Small, crowd: true), W("route.b", Large), W("route.c", Small), W("route.c", Large),
        };

        var first = Run(w);
        var second = Run(w);

        Assert.Equal(first.Failures, second.Failures);
        Assert.Equal(
            new[]
            {
                "BodyBelowMinimum:body.small",
                "ExclusiveRouteMissing:body.small",
                "RouteCountOutOfRange:",
            },
            first.Failures.Select(f => f.Kind + ":" + f.Body).ToArray());
    }

    [Fact]
    public void InvalidInputsAreReportedNotThrown()
    {
        Assert.Contains(RouteCoverageFailureKind.InvalidLimits.ToString(), Kinds(Run(Good(), perBody: 0)));
        Assert.Contains(RouteCoverageFailureKind.InvalidLimits.ToString(), Kinds(Run(Good(), min: 5, max: 4)));
        Assert.Contains(RouteCoverageFailureKind.InvalidBodies.ToString(),
            Kinds(RouteCoverageWitness.Evaluate(Good(), new[] { Small, Small }, 2, 3, 4)));
        Assert.Contains(RouteCoverageFailureKind.InvalidBodies.ToString(),
            Kinds(RouteCoverageWitness.Evaluate(Good(), new[] { Small }, 2, 3, 4)));

        var bad = Good();
        bad.Add(W(" ", Small));
        bad.Add(W("route.x", "body.unknown"));
        var r = Run(bad);
        Assert.Contains(RouteCoverageFailureKind.InvalidWitness.ToString(), Kinds(r));
        Assert.Contains(RouteCoverageFailureKind.UnknownBody.ToString(), Kinds(r));
        Assert.False(r.Passed);
    }

    [Fact]
    public void NullWitnessListThrows()
    {
        Assert.Throws<ArgumentNullException>(() => Run(null!));
    }

    private static IEnumerable<List<T>> Permutations<T>(List<T> items)
    {
        if (items.Count <= 1)
        {
            yield return new List<T>(items);
            yield break;
        }

        for (int i = 0; i < items.Count; i++)
        {
            var rest = new List<T>(items);
            rest.RemoveAt(i);
            foreach (var tail in Permutations(rest))
            {
                tail.Insert(0, items[i]);
                yield return tail;
            }
        }
    }
}
