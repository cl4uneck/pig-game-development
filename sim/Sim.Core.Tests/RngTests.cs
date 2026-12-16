using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class RngTests
{
    // Golden values were computed by an independent Python implementation of the same algorithms.
    // If one of these changes, every recorded seed and replay changes: treat it as a breaking change.

    [Theory]
    [InlineData("", 0xcbf29ce484222325UL)]
    [InlineData("a", 0xaf63dc4c8601ec8cUL)]
    [InlineData("foobar", 0x85944171f73967e8UL)]
    public void Fnv1a64_MatchesReferenceVectors(string input, ulong expected)
    {
        Assert.Equal(expected, StableHash.Fnv1a64(input));
    }

    [Fact]
    public void Pcg32_MatchesReferenceImplementation()
    {
        // pcg32-demo from pcg-random.org: seed 42, sequence 54.
        var rng = new Pcg32(42, 54);
        uint[] expected = { 0xa15c02b7, 0x7b47f409, 0xba1d3330, 0x83d2f293, 0xbfa4784b, 0xcbed606e };
        Assert.Equal(expected, Enumerable.Range(0, 6).Select(_ => rng.NextUInt()).ToArray());
    }

    [Theory]
    [InlineData(0UL, "herd", 0x8c6712999f0abe6bUL, new uint[] { 1858952485, 382769344, 654301495, 3022918172, 1074594276 })]
    [InlineData(42UL, "herd", 0xbffcdde98b62f251UL, new uint[] { 1959413808, 3783769640, 2409320162, 180929437, 1361688190 })]
    [InlineData(42UL, "ai.humans", 0xe742274a3b2814feUL, new uint[] { 2269159139, 399274733, 2771865041, 4165209357, 4230007885 })]
    [InlineData(0xDEADBEEFCAFEBABEUL, "levelgen", 0x6b5edb1b437a0a4cUL, new uint[] { 1033308246, 4210506110, 2856218914, 4052173259, 3585062738 })]
    public void Streams_ProduceGoldenValues(ulong runSeed, string stream, ulong expectedSeed, uint[] expected)
    {
        Assert.Equal(expectedSeed, StableHash.StreamSeed(runSeed, stream));
        var rng = new RngStreams(runSeed).Get(stream);
        Assert.Equal(expected, Enumerable.Range(0, expected.Length).Select(_ => rng.NextUInt()).ToArray());
    }

    [Fact]
    public void Streams_AreIndependentOfCreationOrderAndOtherStreams()
    {
        var a = new RngStreams(7);
        var herdFirst = Take(a.Get("herd"), 32);

        var b = new RngStreams(7);
        Take(b.Get("ai.humans"), 1000);
        Take(b.Get("noise"), 3);
        Assert.Equal(herdFirst, Take(b.Get("herd"), 32));
    }

    [Fact]
    public void DifferentStreamsAndSeeds_Diverge()
    {
        var herd = Take(RngStreams.Create(7, "herd"), 64);
        var humans = Take(RngStreams.Create(7, "ai.humans"), 64);
        var otherSeed = Take(RngStreams.Create(8, "herd"), 64);
        Assert.NotEqual(herd, humans);
        Assert.NotEqual(herd, otherSeed);
        // Overlapping sequences would share many values; random 32-bit draws almost never repeat.
        Assert.True(herd.Intersect(humans).Count() < 2);
    }

    [Fact]
    public void NextInt_StaysInRangeAndCoversIt()
    {
        var rng = RngStreams.Create(1, "test");
        var seen = new HashSet<int>();
        for (int i = 0; i < 10_000; i++)
        {
            int v = rng.NextInt(7);
            Assert.InRange(v, 0, 6);
            seen.Add(v);
        }
        Assert.Equal(7, seen.Count);
    }

    [Fact]
    public void NextFloat01_IsHalfOpenUnitInterval()
    {
        var rng = RngStreams.Create(1, "floats");
        for (int i = 0; i < 10_000; i++)
        {
            float f = rng.NextFloat01();
            Assert.True(f >= 0f && f < 1f, f.ToString());
        }
    }

    [Fact]
    public void ExportState_IsCanonicalAndRestoresInPlace()
    {
        var a = new RngStreams(7);
        var b = new RngStreams(7);
        b.Get("unused");
        Assert.Equal(a.ExportState(), b.ExportState());

        a.Get("ai.humans").NextUInt();
        a.Get("herd").NextUInt();
        b.Get("herd").NextUInt();
        b.Get("ai.humans").NextUInt();
        byte[] state = a.ExportState();
        Assert.Equal(state, b.ExportState());

        var herd = a.Get("herd");
        var expected = Take(herd, 8);
        a.Get("levelgen").NextUInt();
        a.RestoreState(state);
        Assert.Equal(expected, Take(herd, 8));
        Assert.Equal(Take(RngStreams.Create(7, "levelgen"), 4), Take(a.Get("levelgen"), 4));
    }

    [Fact]
    public void RestoreState_RejectsForeignOrMalformedData()
    {
        var other = new RngStreams(8);
        other.Get("herd").NextUInt();
        byte[] foreign = other.ExportState();
        var rng = new RngStreams(7);
        Assert.Throws<FormatException>(() => rng.RestoreState(foreign));
        Assert.Throws<FormatException>(() => rng.RestoreState(foreign.AsSpan(0, foreign.Length - 1)));
        Assert.Throws<FormatException>(() => rng.RestoreState(ReadOnlySpan<byte>.Empty));
    }

    [Fact]
    public void Get_RejectsUnpairedSurrogateNames()
    {
        var rng = new RngStreams(7);
        Assert.Throws<ArgumentException>(() => rng.Get(new string((char)0xD800, 1)));
        Assert.Throws<ArgumentException>(() => rng.Get(new string((char)0xDC00, 1) + "x"));
        Assert.NotSame(rng.Get("\uFFFD"), rng.Get("ok"));
    }

    [Fact]
    public void RestoreState_RejectsInvalidUtf8NameAndKeepsStreams()
    {
        var source = new RngStreams(7);
        source.Get("a").NextUInt();
        byte[] state = source.ExportState();
        // Layout: version(1) seed(8) count(4) length(4) name(1) state(8); the name byte becomes 0xFF.
        state[17] = 0xFF;
        var rng = new RngStreams(7);
        var herd = rng.Get("herd");
        herd.NextUInt();
        var before = rng.ExportState();

        Assert.Throws<FormatException>(() => rng.RestoreState(state));
        Assert.Equal(before, rng.ExportState());
    }

    private static List<uint> Take(Pcg32 rng, int n) => Enumerable.Range(0, n).Select(_ => rng.NextUInt()).ToList();
}
