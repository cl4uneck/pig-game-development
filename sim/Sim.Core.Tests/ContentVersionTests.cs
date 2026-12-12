using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Xunit;

namespace Sim.Core.Tests;

public class ContentVersionTests
{
    private static KeyValuePair<string, byte[]> F(string path, string text) => new(path, Encoding.UTF8.GetBytes(text));

    [Fact]
    public void Compute_MatchesGoldenValue()
    {
        // Same input hashed by an independent Python script.
        var files = new[]
        {
            F("schemas/a.schema.json", "{\"x\":1}\r\n"),
            new KeyValuePair<string, byte[]>("data/a.json", new byte[] { 0xEF, 0xBB, 0xBF }.Concat(Encoding.UTF8.GetBytes("[1,2]\n")).ToArray()),
        };
        Assert.Equal("c75f59a9cb4e6d9d452471def9348d2d4841e1c6dad9ff71ebe14a09b8022d3c", ContentVersion.Compute(files));
    }

    [Fact]
    public void Compute_IgnoresOrderLineEndingsBomAndSeparators()
    {
        string a = ContentVersion.Compute(new[] { F("data/x.json", "a\nb\n"), F("loc/s.csv", "k\n") });
        string b = ContentVersion.Compute(new[] { F("loc\\s.csv", "﻿k\r\n"), F("./data/x.json", "a\r\nb\r\n") });
        Assert.Equal(a, b);
    }

    [Fact]
    public void Compute_ChangesWithContentOrPath()
    {
        string baseline = ContentVersion.Compute(new[] { F("data/x.json", "1") });
        Assert.NotEqual(baseline, ContentVersion.Compute(new[] { F("data/x.json", "2") }));
        Assert.NotEqual(baseline, ContentVersion.Compute(new[] { F("data/y.json", "1") }));
    }

    [Fact]
    public void Compute_WorksOnRepoContent()
    {
        var files = Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories)
            .Select(p => new KeyValuePair<string, byte[]>(Path.GetRelativePath(RepoPaths.Content, p), File.ReadAllBytes(p)))
            .ToList();
        Assert.NotEmpty(files);
        Assert.Matches("^[0-9a-f]{64}$", ContentVersion.Compute(files));
    }
}
