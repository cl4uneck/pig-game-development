using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

// Synthetic planning fixtures for design/m4-paint-mark-visibility-cases.md. These
// tests neither render a mark nor establish visibility or a game requirement.
public class PaintMarkVisibilityCasesTests
{
    public static IEnumerable<object[]> RequiredConditions()
    {
        yield return new object[] { "P1", new[] { "light wood", "dark wood", "grain" } };
        yield return new object[] { "P2", new[] { "matte metal", "glare", "view angle" } };
        yield return new object[] { "P3", new[] { "smooth concrete", "mottled concrete" } };
        yield return new object[] { "P4", new[] { "uniform dirt", "uneven dirt" } };
        yield return new object[] { "P5", new[] { "dense hay", "stalks", "view angle", "unmarked area" } };
        yield return new object[] { "P6", new[] { "light background", "dark background", "same texture" } };
        yield return new object[] { "L1", new[] { "daylight", "light background", "dark background" } };
        yield return new object[] { "L2", new[] { "twilight", "light background", "dark background" } };
        yield return new object[] { "L3", new[] { "night without flashlight", "light background", "dark background" } };
        yield return new object[] { "L4", new[] { "shadow edge", "flashlight angles", "light background", "dark background" } };
        yield return new object[] { "C1", new[] { "1 player", "2 players", "3 players", "4 players", "frames", "appearance time" } };
        yield return new object[] { "C2", new[] { "1 player", "2 players", "3 players", "4 players", "distance", "view angle" } };
        yield return new object[] { "C3", new[] { "1 player", "2 players", "3 players", "4 players", "adjacent marks", "partial overlap" } };
        yield return new object[] { "C4", new[] { "light background", "dark background", "normal image", "color vision simulation", "shape" } };
        yield return new object[] { "C5", new[] { "light background", "dark background", "uneven background", "contrast", "visual search" } };
    }

    [Fact]
    public void MatrixContainsEveryDocumentedCaseExactlyOnce()
    {
        var ids = RequiredConditions().Select(row => (string)row[0]).OrderBy(id => id);
        var expected = Enumerable.Range(1, 6).Select(n => $"P{n}")
            .Concat(Enumerable.Range(1, 4).Select(n => $"L{n}"))
            .Concat(Enumerable.Range(1, 5).Select(n => $"C{n}"));
        Assert.Equal(expected.OrderBy(id => id), ids);
    }

    [Theory]
    [MemberData(nameof(RequiredConditions))]
    public void ScenarioHasDistinctConditionsAndSharedComparisons(string id, string[] conditions)
    {
        Assert.All(conditions, condition => Assert.False(string.IsNullOrWhiteSpace(condition)));
        Assert.Equal(conditions.Length, conditions.Distinct().Count());
        Assert.True(conditions.Length >= 2);
        if (id.StartsWith("L", StringComparison.Ordinal))
        {
            Assert.Contains("light background", conditions);
            Assert.Contains("dark background", conditions);
        }
        if (id == "C1" || id == "C2" || id == "C3")
            foreach (var count in new[] { "1 player", "2 players", "3 players", "4 players" })
                Assert.Contains(count, conditions);
    }

    private static double Linear(byte channel)
    {
        double s = channel / 255.0;
        return s <= 0.04045 ? s / 12.92 : Math.Pow((s + 0.055) / 1.055, 2.4);
    }

    private static double Luminance(int rgb) =>
        0.2126 * Linear((byte)(rgb >> 16)) + 0.7152 * Linear((byte)(rgb >> 8)) + 0.0722 * Linear((byte)rgb);

    private static double Contrast(int first, int second)
    {
        double a = Luminance(first), b = Luminance(second);
        return (Math.Max(a, b) + 0.05) / (Math.Min(a, b) + 0.05);
    }

    // WCAG relative luminance, calculated on solid sRGB samples only; 3:1 is
    // an example reference, not an approved threshold for paint marks.
    [Theory]
    [InlineData(0x000000, 0xffffff, 21.0, true)]
    [InlineData(0xff0000, 0xffffff, 3.9985, true)]
    [InlineData(0x777777, 0xffffff, 4.4781, true)]
    [InlineData(0x777777, 0x888888, 1.2633, false)]
    [InlineData(0x123456, 0x123456, 1.0, false)]
    public void SolidSrgbSamplesUseWcagContrast(int foreground, int background, double expected, bool meetsReference)
    {
        double actual = Contrast(foreground, background);
        Assert.InRange(actual, expected - 0.001, expected + 0.001);
        Assert.Equal(meetsReference, actual >= 3.0);
        Assert.Equal(actual, Contrast(background, foreground), 10);
    }
}
