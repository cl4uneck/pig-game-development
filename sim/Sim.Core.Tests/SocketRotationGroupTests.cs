using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class SocketRotationGroupTests
{
    private static readonly SocketDirection[] HorizontalDirections =
    {
        SocketDirection.East, SocketDirection.South,
        SocketDirection.West, SocketDirection.North
    };

    public static IEnumerable<object[]> RotationPairs()
    {
        for (int first = 0; first < 4; first++)
        for (int second = 0; second < 4; second++)
            yield return new object[] { first, second };
    }

    [Theory]
    [MemberData(nameof(RotationPairs))]
    public void RotateLocalMm_CompositionEqualsSumModuloFour(int first, int second)
    {
        var points = new[]
        {
            new IntVector3Mm(-1307, 251, -2903),
            new IntVector3Mm(719, -463, -2081),
            new IntVector3Mm(-947, 613, 3541)
        };

        foreach (var point in points)
        {
            var sequential = PassageCompatibility.RotateLocalMm(
                PassageCompatibility.RotateLocalMm(point, first), second);
            var combined = PassageCompatibility.RotateLocalMm(point, (first + second) % 4);

            Assert.Equal(combined, sequential);
            Assert.Equal(point.Y, sequential.Y);
        }
    }

    [Theory]
    [MemberData(nameof(RotationPairs))]
    public void RotateDirection_CompositionEqualsSumModuloFour(int first, int second)
    {
        foreach (var direction in HorizontalDirections)
        {
            var sequential = PassageCompatibility.RotateDirection(
                PassageCompatibility.RotateDirection(direction, first), second);
            var combined = PassageCompatibility.RotateDirection(direction, (first + second) % 4);

            Assert.Equal(combined, sequential);
        }
    }

    [Theory]
    [InlineData(0, 0)]
    [InlineData(1, 3)]
    [InlineData(2, 2)]
    [InlineData(3, 1)]
    public void InverseRotation_RestoresNegativePointWithHeightAndEveryDirection(int rotation, int inverse)
    {
        var point = new IntVector3Mm(-1307, 251, -2903);

        Assert.Equal(point, PassageCompatibility.RotateLocalMm(
            PassageCompatibility.RotateLocalMm(point, rotation), inverse));
        Assert.Equal(point, PassageCompatibility.RotateLocalMm(
            PassageCompatibility.RotateLocalMm(point, inverse), rotation));

        foreach (var direction in HorizontalDirections)
        {
            Assert.Equal(direction, PassageCompatibility.RotateDirection(
                PassageCompatibility.RotateDirection(direction, rotation), inverse));
            Assert.Equal(direction, PassageCompatibility.RotateDirection(
                PassageCompatibility.RotateDirection(direction, inverse), rotation));
        }
    }

    // Ручной эталон: вокруг +Y один шаг переводит (x, y, z) в (z, y, -x).
    // Значения перечислены явно, без вызова проверяемых функций для ожидания.
    [Theory]
    [InlineData(0, -1307, 251, -2903)]
    [InlineData(1, -2903, 251, 1307)]
    [InlineData(2, 1307, 251, 2903)]
    [InlineData(3, 2903, 251, -1307)]
    public void RotateLocalMm_MatchesManualReference(int rotation, int x, int y, int z)
    {
        var actual = PassageCompatibility.RotateLocalMm(new IntVector3Mm(-1307, 251, -2903), rotation);

        Assert.Equal(new IntVector3Mm(x, y, z), actual);
    }

    [Theory]
    [InlineData(SocketDirection.East, SocketDirection.East, SocketDirection.South, SocketDirection.West, SocketDirection.North)]
    [InlineData(SocketDirection.South, SocketDirection.South, SocketDirection.West, SocketDirection.North, SocketDirection.East)]
    [InlineData(SocketDirection.West, SocketDirection.West, SocketDirection.North, SocketDirection.East, SocketDirection.South)]
    [InlineData(SocketDirection.North, SocketDirection.North, SocketDirection.East, SocketDirection.South, SocketDirection.West)]
    public void RotateDirection_MatchesManualReference(
        SocketDirection direction, SocketDirection zero, SocketDirection one,
        SocketDirection two, SocketDirection three)
    {
        var expected = new[] { zero, one, two, three };

        for (int rotation = 0; rotation < 4; rotation++)
            Assert.Equal(expected[rotation], PassageCompatibility.RotateDirection(direction, rotation));
    }

    [Theory]
    [InlineData(SocketDirection.East, SocketDirection.East, false)]
    [InlineData(SocketDirection.East, SocketDirection.South, false)]
    [InlineData(SocketDirection.East, SocketDirection.West, true)]
    [InlineData(SocketDirection.East, SocketDirection.North, false)]
    [InlineData(SocketDirection.South, SocketDirection.East, false)]
    [InlineData(SocketDirection.South, SocketDirection.South, false)]
    [InlineData(SocketDirection.South, SocketDirection.West, false)]
    [InlineData(SocketDirection.South, SocketDirection.North, true)]
    [InlineData(SocketDirection.West, SocketDirection.East, true)]
    [InlineData(SocketDirection.West, SocketDirection.South, false)]
    [InlineData(SocketDirection.West, SocketDirection.West, false)]
    [InlineData(SocketDirection.West, SocketDirection.North, false)]
    [InlineData(SocketDirection.North, SocketDirection.East, false)]
    [InlineData(SocketDirection.North, SocketDirection.South, true)]
    [InlineData(SocketDirection.North, SocketDirection.West, false)]
    [InlineData(SocketDirection.North, SocketDirection.North, false)]
    public void AreDirectionsOpposite_CommonRotationPreservesManualRelation(
        SocketDirection first, SocketDirection second, bool expected)
    {
        for (int rotation = 0; rotation < 4; rotation++)
        {
            var rotatedFirst = PassageCompatibility.RotateDirection(first, rotation);
            var rotatedSecond = PassageCompatibility.RotateDirection(second, rotation);

            Assert.Equal(expected, PassageCompatibility.AreDirectionsOpposite(rotatedFirst, rotatedSecond));
        }
    }
}
