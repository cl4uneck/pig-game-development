using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using Sim.Core.LevelGen;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class LayoutGeneratorTests(ITestOutputHelper output)
{
    private static readonly string Version = new('a', 64);
    private static readonly string Context = Convert.ToHexStringLower(SHA256.HashData("{}"u8));
    private static readonly SlotPlacement A = new("a", "module.lane", "first", 0);
    private static readonly SlotPlacement B = new("b", "module.yard", "first", 1);
    private static readonly SlotPlacement Alt = new("a", "module.lane", "second", 0);

    [Fact]
    public void StageOneThousandSeedsTenRuns()
    {
        string dir = Path.Combine(RepoPaths.Content, "data", "modules");
        JsonElement Read(string name) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(dir, name)));
        var skeleton = Read("stage1.skeleton.json");
        var modules = Directory.GetFiles(dir, "*.module.json").Select(Read).ToDictionary(
            m => m.GetProperty("id").GetString()!,
            m => m.GetProperty("variations").EnumerateArray().Select(v =>
                (v.GetProperty("variationId").GetString()!, v.GetProperty("allowedRotations").Deserialize<int[]>()!)).ToArray());
        var slots = skeleton.GetProperty("slots").EnumerateArray().Select(s =>
            (s.GetProperty("slotId").GetString()!, s.GetProperty("rotation").GetInt32(),
                s.GetProperty("allowedModuleIds").Deserialize<string[]>()!));
        var reserve = Read("stage1-skeleton-example.layout.json").GetProperty("slots").EnumerateArray()
            .Select(s => new SlotPlacement(s.GetProperty("slotId").GetString()!, s.GetProperty("moduleId").GetString()!,
                s.GetProperty("variationId").GetString()!, s.GetProperty("rotation").GetInt32())).ToArray();
        var version = ContentVersion.Compute(Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories)
            .Select(p => KeyValuePair.Create(Path.GetRelativePath(RepoPaths.Content, p), File.ReadAllBytes(p))));
        var generator = LayoutGenerator.FromSkeleton(skeleton.GetProperty("stageId").GetString()!, version, slots, modules, reserve,
            CountermeasureReplacements());
        var expected = slots.OrderBy(s => s.Item1, StringComparer.Ordinal).ToArray();
        LayoutRejection? Check(LayoutDescriptor layout)
        {
            if (layout.Slots.Count != expected.Length) return new LayoutRejection("Missing slot");
            for (int i = 0; i < expected.Length; i++)
            {
                var (id, rotation, allowed) = expected[i];
                var p = layout.Slots[i];
                if (p.SlotId != id || p.Rotation != rotation || !allowed.Contains(p.ModuleId) ||
                    !modules[p.ModuleId].Any(v => v.Item1 == p.VariationId && v.Item2.Contains(rotation)))
                    return new LayoutRejection("Unexpected placement", id);
            }
            return null;
        }
        var baseline = new byte[1000][];
        string? digest = null;
        for (int run = 0; run < 10; run++)
        {
            var watch = Stopwatch.StartNew();
            var hashes = new byte[1000][];
            Parallel.For(0, 1000, new ParallelOptions { MaxDegreeOfParallelism = 8 }, i =>
            {
                ulong seed = (ulong)i + 1;
                var result = generator.Generate(seed, Context, Check);
                Assert.False(result.UsedReserve);
                Assert.Equal(1, result.Attempts);
                Assert.Equal(seed, result.Layout.RunSeed);
                byte[] bytes = result.Layout.CanonicalBytes();
                if (run == 0) baseline[i] = bytes;
                else Assert.True(bytes.AsSpan().SequenceEqual(baseline[i]), $"Different descriptor for seed {seed}");
                hashes[i] = SHA256.HashData(bytes);
            });
            string actual = Convert.ToHexStringLower(SHA256.HashData(hashes.SelectMany(h => h).ToArray()));
            digest ??= actual;
            Assert.Equal(digest, actual);
            output.WriteLine($"{run + 1}: {watch.ElapsedMilliseconds} ms {actual}");
            Assert.True(watch.Elapsed <= TimeSpan.FromSeconds(60));
        }
    }

    internal static HashSet<(string, string)> CountermeasureReplacements() =>
        Directory.GetFiles(Path.Combine(RepoPaths.Content, "data", "countermeasures"), "*.json")
            .Select(f => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(f)))
            .Select(c => (c.GetProperty("target").GetProperty("moduleId").GetString()!,
                c.GetProperty("effect").GetProperty("replacementVariationId").GetString()!)).ToHashSet();

    [Fact]
    public void CountermeasureReplacementIsNotInBasePoolAndAppliesOnlyWithActiveMeasure()
    {
        string dir = Path.Combine(RepoPaths.Content, "data", "modules");
        JsonElement Read(string name) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(dir, name)));
        var skeleton = Read("stage1.skeleton.json");
        var modules = Directory.GetFiles(dir, "*.module.json").Select(Read).ToDictionary(
            m => m.GetProperty("id").GetString()!,
            m => m.GetProperty("variations").EnumerateArray().Select(v =>
                (v.GetProperty("variationId").GetString()!, v.GetProperty("allowedRotations").Deserialize<int[]>()!)).ToArray());
        var slots = skeleton.GetProperty("slots").EnumerateArray().Select(s =>
            (s.GetProperty("slotId").GetString()!, s.GetProperty("rotation").GetInt32(),
                s.GetProperty("allowedModuleIds").Deserialize<string[]>()!));
        var reserve = Read("stage1-skeleton-example.layout.json").GetProperty("slots").EnumerateArray()
            .Select(s => new SlotPlacement(s.GetProperty("slotId").GetString()!, s.GetProperty("moduleId").GetString()!,
                s.GetProperty("variationId").GetString()!, s.GetProperty("rotation").GetInt32())).ToArray();
        string stage = skeleton.GetProperty("stageId").GetString()!;
        var excluded = CountermeasureReplacements();
        Assert.Contains(("module.fence_gap", "welded_gap"), excluded);
        var control = LayoutGenerator.FromSkeleton(stage, Version, slots, modules, reserve, excluded);
        var catalog = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(
            Path.Combine(RepoPaths.Content, "data", "countermeasures", "countermeasure.welded_gap_v1.json")));
        string replacement = catalog.GetProperty("effect").GetProperty("replacementVariationId").GetString()!;
        for (ulong seed = 0; seed < 100; seed++)
        {
            var baseSlots = control.Generate(seed, Context, _ => null).Layout.Slots;
            var gap = baseSlots.Where(p => p.ModuleId == "module.fence_gap").ToArray();
            Assert.All(gap, p => Assert.Equal("greybox", p.VariationId));
            // Active measure on the same seed: only the target variation is substituted.
            var active = baseSlots.Select(p => p.ModuleId == "module.fence_gap" && p.VariationId == "greybox"
                ? new SlotPlacement(p.SlotId, p.ModuleId, replacement, p.Rotation) : p).ToArray();
            Assert.Equal(baseSlots.Count, active.Length);
            Assert.All(active.Where(p => p.ModuleId == "module.fence_gap"), p => Assert.Equal("welded_gap", p.VariationId));
            Assert.Equal(baseSlots.Where(p => p.ModuleId != "module.fence_gap"), active.Where(p => p.ModuleId != "module.fence_gap"));
        }
    }

    [Fact]
    public void CanonicalJsonMatchesGoldenAndIncludesContextAndWeather()
    {
        var generator = new LayoutGenerator("stage.test", Version, [B, A], [B, A]);
        var layout = generator.Generate(ulong.MaxValue, Context, _ => null, 2).Layout;
        string golden = $$$"""
            {"conditions":[{"id":"weather.rain","params":{"intensity":2}}],"contentVersion":"{{{Version}}}","generationContextHash":"{{{Context}}}","generatorVersion":"levelgen_v1","runSeed":"18446744073709551615","schemaVersion":1,"slots":[{"moduleId":"module.lane","rotation":0,"slotId":"a","variationId":"first"},{"moduleId":"module.yard","rotation":1,"slotId":"b","variationId":"first"}],"stageId":"stage.test"}
            """;
        Assert.Equal(golden, Encoding.UTF8.GetString(layout.CanonicalBytes()));
        var dry = generator.Generate(ulong.MaxValue, Context, _ => null).Layout;
        Assert.NotEqual(SHA256.HashData(dry.CanonicalBytes()), SHA256.HashData(layout.CanonicalBytes()));
    }

    [Fact]
    public void SeedSelectsVariantsIndependentlyOfCatalogOrderAndOtherSlots()
    {
        var full = new LayoutGenerator("stage.test", Version, [Alt, A, B], [A, B]);
        var single = new LayoutGenerator("stage.test", Version, [A, Alt], [A]);
        var seen = new HashSet<string>();
        for (ulong seed = 0; seed < 100; seed++)
        {
            var choice = full.Generate(seed, Context, _ => null).Layout.Slots[0];
            Assert.Same(choice, single.Generate(seed, Context, _ => null).Layout.Slots[0]);
            seen.Add(choice.VariationId);
        }
        Assert.Equal(2, seen.Count);
    }

    [Fact]
    public void LocalRetryPreservesOtherChoicesAndEarlierSnapshots()
    {
        var other = new SlotPlacement("b", "module.yard", "other", 1);
        var generator = new LayoutGenerator("stage.test", Version, [Alt, A, B, other], [A, B]);
        LayoutDescriptor? first = null;
        bool changed = false;
        for (ulong seed = 0; seed < 32; seed++)
        {
            first = null;
            var result = generator.Generate(seed, Context, layout =>
            {
                if (first != null) return null;
                first = layout;
                return new LayoutRejection("retry", "a");
            });
            Assert.Equal(2, result.Attempts);
            Assert.Same(first!.Slots[1], result.Layout.Slots[1]);
            changed |= first.Slots[0] != result.Layout.Slots[0];
        }
        Assert.True(changed);
    }

    [Fact]
    public void SlotRetriesAreBoundedAndReserveIsCheckedWithActualContext()
    {
        var generator = new LayoutGenerator("stage.test", Version, [B, Alt, A], [A, B]);
        int calls = 0;
        var result = generator.Generate(42, Context, layout =>
        {
            Assert.Equal(Context, layout.GenerationContextHash);
            Assert.Equal(3, layout.RainIntensity);
            return ++calls <= 16 * 8 ? new LayoutRejection("blocked", "a") : null;
        }, 3);
        Assert.True(result.UsedReserve);
        Assert.Equal(129, result.Attempts);
        Assert.Same(A, result.Layout.Slots[0]);

        calls = 0;
        var error = Assert.Throws<LayoutGenerationException>(() => generator.Generate(91, Context,
            _ => new LayoutRejection(++calls <= 16 ? "stage" : "blocked reserve")));
        Assert.Equal(17, calls);
        Assert.Equal(91UL, error.Seed);
        Assert.Contains("blocked reserve", error.Message);
    }

    [Fact]
    public void RejectsMalformedCatalogAndInvalidReferences()
    {
        Assert.Throws<ArgumentException>(() => new LayoutGenerator("stage.test", Version, [A, A], [A]));
        Assert.Throws<ArgumentException>(() => new LayoutGenerator("stage.test", Version, [A], [Alt]));
        Assert.Throws<ArgumentException>(() => new SlotPlacement("a\n", "module.lane", "first", 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SlotPlacement("a", "module.lane", "first", 4));
        var modules = new Dictionary<string, (string, int[])[]> { ["module.lane"] = [("first", [0])] };
        Assert.Throws<ArgumentException>(() => LayoutGenerator.FromSkeleton("stage.test", Version,
            [("a", 1, new[] { "module.lane" })], modules, [A]));
        var generator = new LayoutGenerator("stage.test", Version, [A], [A]);
        Assert.Throws<ArgumentException>(() => generator.Generate(0, "invalid", _ => null));
        Assert.Throws<ArgumentException>(() => generator.Generate(0, Context, _ => new LayoutRejection("bad", "missing")));
    }
}
