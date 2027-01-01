using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public class TestApiLayoutTests
{
    [Fact]
    public void B9DescriptorsAndControlRunRoundTripThroughApiValidateLoadAndReload()
    {
        using var dir = new TempDir();
        string summaryPath = Path.Combine(dir.Path, "b9.json");
        JsonNode report = RunB9(RepoPaths.Content, summaryPath, "1");

        JsonNode first = report["descriptors"]![0]!;
        JsonNode welded = report["descriptors"]![1]!;
        JsonNode control = report["controlRun"]!;

        Assert.Empty(first["conditions"]!.AsArray());
        Assert.Empty(control["conditions"]!.AsArray());
        var weldedCondition = Assert.Single(welded["conditions"]!.AsArray())!;
        Assert.Equal("countermeasure.welded_gap_v1", weldedCondition["id"]!.GetValue<string>());
        Assert.Equal("fence_gap", weldedCondition["params"]!["slotId"]!.GetValue<string>());

        foreach (JsonNode expected in new[] { first, welded, control })
        {
            var replies = Api(["--seeds", "99"],
                new JsonObject { ["cmd"] = "validate", ["layout"] = expected.DeepClone() },
                new JsonObject { ["cmd"] = "load", ["layout"] = expected.DeepClone() });

            Assert.True(replies[0]["ok"]!.GetValue<bool>(), replies[0].ToString());
            Assert.Equal(ValidationReport.ValidatorVersion, replies[0]["validator"]!.GetValue<string>());
            Assert.True(replies[0]["valid"]!.GetValue<bool>(), replies[0].ToString());
            Assert.Null(replies[0]["reason"]);
            Assert.Null(replies[0]["slot"]);

            Assert.True(replies[1]["ok"]!.GetValue<bool>(), replies[1].ToString());
            Assert.Equal(1UL, replies[1]["seed"]!.GetValue<ulong>());
            JsonNode loaded = replies[1]["layout"]!;
            string hash = replies[1]["layout_hash"]!.GetValue<string>();
            AssertLayoutEquals(expected, loaded, hash);

            var reloadReplies = Api(["--seeds", "777"],
                new JsonObject { ["cmd"] = "load", ["layout"] = loaded.DeepClone() });
            Assert.True(reloadReplies[0]["ok"]!.GetValue<bool>(), reloadReplies[0].ToString());
            Assert.Equal(hash, reloadReplies[0]["layout_hash"]!.GetValue<string>());
            AssertLayoutEquals(expected, reloadReplies[0]["layout"]!, hash);
        }
    }

    [Fact]
    public void SupportsZeroAndMaxUint64SeedsAndWeatherPlusCountermeasureCanonicalOrder()
    {
        using var dir = new TempDir();
        string summaryPath = Path.Combine(dir.Path, "b9.json");
        JsonNode welded = RunB9(RepoPaths.Content, summaryPath, "1")["descriptors"]![1]!;

        // Direct descriptor reconstruction without running LayoutGenerator.
        var slots = welded["slots"]!.AsArray()
            .Select(s => new SlotPlacement(
                s!["slotId"]!.GetValue<string>(),
                s["moduleId"]!.GetValue<string>(),
                s["variationId"]!.GetValue<string>(),
                s["rotation"]!.GetValue<int>()))
            .OrderBy(s => s.SlotId, StringComparer.Ordinal)
            .ToArray();
        var direct = LayoutDescriptor.FromPlacements(
            ulong.MaxValue,
            welded["stageId"]!.GetValue<string>(),
            welded["contentVersion"]!.GetValue<string>(),
            welded["generationContextHash"]!.GetValue<string>(),
            slots,
            3,
            [
                LayoutCondition.WeatherRain(3),
                LayoutCondition.Countermeasure("countermeasure.welded_gap_v1", "fence_gap"),
            ]);
        Assert.Equal(3, direct.RainIntensity);
        Assert.Equal(["countermeasure.welded_gap_v1", "weather.rain"], direct.Conditions.Select(c => c.Id).ToArray());
        string expectedHash = CanonicalLayoutHash(direct.CanonicalBytes());

        // Pass weather before countermeasure in JSON; API canonicalizes condition order and preserves both on reload.
        JsonNode input = welded.DeepClone();
        input["runSeed"] = "18446744073709551615";
        input["conditions"] = new JsonArray(
            new JsonObject { ["id"] = "weather.rain", ["params"] = new JsonObject { ["intensity"] = 3 } },
            new JsonObject { ["id"] = "countermeasure.welded_gap_v1", ["params"] = new JsonObject { ["slotId"] = "fence_gap" } });

        var maxReplies = Api([],
            new JsonObject { ["cmd"] = "validate", ["layout"] = input.DeepClone() },
            new JsonObject { ["cmd"] = "load", ["layout"] = input.DeepClone() });
        Assert.True(maxReplies[0]["valid"]!.GetValue<bool>(), maxReplies[0].ToString());
        Assert.True(maxReplies[1]["ok"]!.GetValue<bool>(), maxReplies[1].ToString());
        Assert.Equal(ulong.MaxValue, maxReplies[1]["seed"]!.GetValue<ulong>());
        Assert.Equal(expectedHash, maxReplies[1]["layout_hash"]!.GetValue<string>());
        Assert.Equal(
            Encoding.UTF8.GetString(direct.CanonicalBytes()),
            JsonNode.Parse(maxReplies[1]["layout"]!.ToJsonString())!.ToJsonString());

        var maxReload = Api([], new JsonObject { ["cmd"] = "load", ["layout"] = maxReplies[1]["layout"]!.DeepClone() });
        Assert.True(maxReload[0]["ok"]!.GetValue<bool>(), maxReload[0].ToString());
        Assert.Equal(expectedHash, maxReload[0]["layout_hash"]!.GetValue<string>());
        AssertLayoutEquals(maxReplies[1]["layout"]!, maxReload[0]["layout"]!, expectedHash);

        // Zero seed in canonical string.
        JsonNode zeroInput = welded.DeepClone();
        zeroInput["runSeed"] = "0";
        var zeroReplies = Api(["--seeds", "5"],
            new JsonObject { ["cmd"] = "validate", ["layout"] = zeroInput.DeepClone() },
            new JsonObject { ["cmd"] = "load", ["layout"] = zeroInput.DeepClone() });
        Assert.True(zeroReplies[0]["valid"]!.GetValue<bool>(), zeroReplies[0].ToString());
        Assert.True(zeroReplies[1]["ok"]!.GetValue<bool>(), zeroReplies[1].ToString());
        Assert.Equal(0UL, zeroReplies[1]["seed"]!.GetValue<ulong>());
        Assert.Equal("0", zeroReplies[1]["layout"]!["runSeed"]!.GetValue<string>());
        var zeroReload = Api(["--seeds", "5"],
            new JsonObject { ["cmd"] = "load", ["layout"] = zeroReplies[1]["layout"]!.DeepClone() });
        Assert.True(zeroReload[0]["ok"]!.GetValue<bool>(), zeroReload[0].ToString());
        AssertLayoutEquals(zeroReplies[1]["layout"]!, zeroReload[0]["layout"]!, zeroReplies[1]["layout_hash"]!.GetValue<string>());
    }

    [Fact]
    public void ReserveFallbackDoesNotCarryCountermeasureConditionAndKeepsRain()
    {
        var gap = new SlotPlacement("fence_gap", "module.fence_gap", "greybox", 0);
        var welded = new SlotPlacement("fence_gap", "module.fence_gap", "welded_gap", 0);
        var yard = new SlotPlacement("yard", "module.yard", "greybox", 0);
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, ["tag.passage.narrow_gap"], [],
            [new CountermeasureRule("countermeasure.welded_gap_v1", "tag.passage.narrow_gap")]));
        var binder = new CountermeasureSlotBinder("stage.farm_1", new string('a', 64), [gap, welded, yard], [gap, yard],
            ledger.GetActiveCountermeasuresForRun(2),
            [("countermeasure.welded_gap_v1", "module.fence_gap", "greybox", "welded_gap")]);

        var accepted = binder.Generate(7, new string('b', 64), _ => null, rainIntensity: 2);
        Assert.False(accepted.UsedReserve);
        Assert.Equal(["countermeasure.welded_gap_v1", "weather.rain"], accepted.Layout.Conditions.Select(c => c.Id).ToArray());

        var reserve = binder.Generate(7, new string('b', 64),
            layout => layout.Slots.Any(s => s.VariationId == "welded_gap") ? new LayoutRejection("rejected") : null,
            rainIntensity: 2);
        Assert.True(reserve.UsedReserve);
        var onlyCondition = Assert.Single(reserve.Layout.Conditions);
        Assert.Equal(LayoutCondition.WeatherRainId, onlyCondition.Id);
        Assert.Equal(2, onlyCondition.Intensity);
    }

    [Fact]
    public void RejectsFormatViolationsUnknownConditionsAndInconsistentMeasuresWithoutChangingSession()
    {
        using var dir = new TempDir();
        string summaryPath = Path.Combine(dir.Path, "b9.json");
        JsonNode report = RunB9(RepoPaths.Content, summaryPath, "1");
        JsonNode baseline = report["descriptors"]![0]!;
        JsonNode welded = report["descriptors"]![1]!;

        JsonNode CloneEdit(JsonNode source, Action<JsonNode> edit)
        {
            var copy = source.DeepClone();
            edit(copy);
            return copy;
        }

        var parseFailures = new (string Label, JsonNode Payload)[]
        {
            ("leading zero seed", CloneEdit(baseline, n => n["runSeed"] = "01")),
            ("double zero seed", CloneEdit(baseline, n => n["runSeed"] = "00")),
            ("plus seed", CloneEdit(baseline, n => n["runSeed"] = "+1")),
            ("overflow seed", CloneEdit(baseline, n => n["runSeed"] = "18446744073709551616")),
            ("numeric seed", CloneEdit(baseline, n => n["runSeed"] = 1)),
            ("missing conditions", CloneEdit(baseline, n => n.AsObject().Remove("conditions"))),
            ("extra root field", CloneEdit(baseline, n => n["extra"] = 1)),
            ("extra slot field", CloneEdit(baseline, n => n["slots"]![0]!["extra"] = 1)),
            ("extra condition field", CloneEdit(welded, n => n["conditions"]![0]!["extra"] = 1)),
            ("extra params field", CloneEdit(welded, n => n["conditions"]![0]!["params"]!["extra"] = 1)),
            ("duplicate weather.rain", CloneEdit(baseline, n => n["conditions"] = new JsonArray(
                new JsonObject { ["id"] = "weather.rain", ["params"] = new JsonObject { ["intensity"] = 3 } },
                new JsonObject { ["id"] = "weather.rain", ["params"] = new JsonObject { ["intensity"] = 3 } }))),
            ("float intensity", CloneEdit(baseline, n => n["conditions"] = new JsonArray(
                new JsonObject { ["id"] = "weather.rain", ["params"] = new JsonObject { ["intensity"] = 3.5 } }))),
            ("string intensity", CloneEdit(baseline, n => n["conditions"] = new JsonArray(
                new JsonObject { ["id"] = "weather.rain", ["params"] = new JsonObject { ["intensity"] = "3" } }))),
            ("float schemaVersion", CloneEdit(baseline, n => n["schemaVersion"] = 1.5)),
            ("string schemaVersion", CloneEdit(baseline, n => n["schemaVersion"] = "1")),
            ("wrong schemaVersion", CloneEdit(baseline, n => n["schemaVersion"] = 2)),
            ("wrong generatorVersion", CloneEdit(baseline, n => n["generatorVersion"] = "levelgen_v2")),
            ("out of range rotation", CloneEdit(baseline, n => n["slots"]![0]!["rotation"] = 4)),
            ("empty slots", CloneEdit(baseline, n => n["slots"] = new JsonArray())),
            ("unknown weather condition", CloneEdit(baseline, n => n["conditions"] = new JsonArray(
                new JsonObject { ["id"] = "weather.fog", ["params"] = new JsonObject { ["intensity"] = 1 } }))),
            ("unknown countermeasure condition", CloneEdit(welded, n => n["conditions"]![0]!["id"] = "countermeasure.unknown_v1")),
        };

        var inconsistentMeasures = new (string Label, JsonNode Payload)[]
        {
            ("welded slot without condition", CloneEdit(welded, n => n["conditions"] = new JsonArray())),
            ("condition with missing slotId", CloneEdit(welded, n => n["conditions"]![0]!["params"]!["slotId"] = "no_such_slot")),
            ("condition with wrong module slot", CloneEdit(welded, n => n["conditions"]![0]!["params"]!["slotId"] = "yard")),
            ("condition with un-welded variation", CloneEdit(baseline, n => n["conditions"] = new JsonArray(
                new JsonObject
                {
                    ["id"] = "countermeasure.welded_gap_v1",
                    ["params"] = new JsonObject { ["slotId"] = "fence_gap" },
                }))),
        };

        var requests = new System.Collections.Generic.List<object>
        {
            new JsonObject { ["cmd"] = "load", ["layout"] = baseline.DeepClone() },
            new JsonObject { ["cmd"] = "step", ["n"] = 5 },
            new JsonObject { ["cmd"] = "state" },
            new JsonObject { ["cmd"] = "metrics" },
        };
        foreach (var (_, payload) in parseFailures)
        {
            requests.Add(new JsonObject { ["cmd"] = "validate", ["layout"] = payload.DeepClone() });
            requests.Add(new JsonObject { ["cmd"] = "load", ["layout"] = payload.DeepClone() });
        }
        foreach (var (_, payload) in inconsistentMeasures)
        {
            requests.Add(new JsonObject { ["cmd"] = "validate", ["layout"] = payload.DeepClone() });
            requests.Add(new JsonObject { ["cmd"] = "load", ["layout"] = payload.DeepClone() });
        }
        requests.Add(new JsonObject { ["cmd"] = "state" });
        requests.Add(new JsonObject { ["cmd"] = "metrics" });

        var replies = Api([], requests.ToArray());
        Assert.True(replies[0]["ok"]!.GetValue<bool>());
        Assert.True(replies[1]["ok"]!.GetValue<bool>());
        JsonNode expectedState = replies[2];
        JsonNode expectedMetrics = replies[3];
        Assert.Equal(5, expectedState["tick"]!.GetValue<int>());

        int cursor = 4;
        foreach (var (label, _) in parseFailures)
        {
            JsonNode valReply = replies[cursor++];
            JsonNode loadReply = replies[cursor++];
            Assert.False(valReply["ok"]!.GetValue<bool>(), $"validate should fail for {label}: {valReply}");
            Assert.False(loadReply["ok"]!.GetValue<bool>(), $"load should fail for {label}: {loadReply}");
        }
        foreach (var (label, _) in inconsistentMeasures)
        {
            JsonNode valReply = replies[cursor++];
            JsonNode loadReply = replies[cursor++];
            Assert.True(valReply["ok"]!.GetValue<bool>(), $"validate response should be ok=true for {label}: {valReply}");
            Assert.False(valReply["valid"]!.GetValue<bool>(), $"validate should return valid=false for {label}: {valReply}");
            Assert.False(string.IsNullOrWhiteSpace(valReply["reason"]?.GetValue<string>()), label);
            Assert.False(loadReply["ok"]!.GetValue<bool>(), $"load should fail for {label}: {loadReply}");
        }

        Assert.True(JsonNode.DeepEquals(expectedState, replies[cursor++]), "session state changed after failed loads");
        Assert.True(JsonNode.DeepEquals(expectedMetrics, replies[cursor]), "session metrics changed after failed loads");
    }

    [Fact]
    public void CountermeasureValidationUsesLoadedCatalogTargetAndReplacement()
    {
        using var dir = new TempDir();
        string content = Path.Combine(dir.Path, "content");
        CopyDirectory(RepoPaths.Content, content);

        // Retarget countermeasure.welded_gap_v1 in the copied catalog to module.pen_gate / alt instead of module.fence_gap / welded_gap.
        string measurePath = Path.Combine(content, "data", "countermeasures", "countermeasure.welded_gap_v1.json");
        JsonNode measure = JsonNode.Parse(File.ReadAllBytes(measurePath))!;
        measure["target"]!["moduleId"] = "module.pen_gate";
        measure["target"]!["variationId"] = "greybox";
        measure["target"]!["passageEdgeIds"] = new JsonArray("latch_to_east", "east_to_latch");
        measure["effect"]!["replacementVariationId"] = "alt";
        File.WriteAllText(measurePath, measure.ToJsonString());

        var initial = Api(["--content", content, "--seeds", "1"], new JsonObject { ["cmd"] = "load" });
        Assert.True(initial[0]["ok"]!.GetValue<bool>(), initial[0].ToString());
        JsonNode layout = initial[0]["layout"]!;

        // Matching the modified catalog (pen_gate -> alt with countermeasure.welded_gap_v1) is accepted.
        JsonNode catalogMatching = layout.DeepClone();
        var penGate = catalogMatching["slots"]!.AsArray().Single(s => s!["slotId"]!.GetValue<string>() == "pen_gate")!;
        penGate["variationId"] = "alt";
        catalogMatching["conditions"] = new JsonArray(new JsonObject
        {
            ["id"] = "countermeasure.welded_gap_v1",
            ["params"] = new JsonObject { ["slotId"] = "pen_gate" },
        });

        // Old fence_gap / welded_gap is rejected under the modified catalog because welded_gap is no longer the catalog target.
        JsonNode staleFenceGap = layout.DeepClone();
        var fenceGap = staleFenceGap["slots"]!.AsArray().Single(s => s!["slotId"]!.GetValue<string>() == "fence_gap")!;
        fenceGap["variationId"] = "welded_gap";
        staleFenceGap["conditions"] = new JsonArray(new JsonObject
        {
            ["id"] = "countermeasure.welded_gap_v1",
            ["params"] = new JsonObject { ["slotId"] = "fence_gap" },
        });

        var replies = Api(["--content", content, "--seeds", "1"],
            new JsonObject { ["cmd"] = "validate", ["layout"] = catalogMatching.DeepClone() },
            new JsonObject { ["cmd"] = "load", ["layout"] = catalogMatching.DeepClone() },
            new JsonObject { ["cmd"] = "validate", ["layout"] = staleFenceGap.DeepClone() },
            new JsonObject { ["cmd"] = "load", ["layout"] = staleFenceGap.DeepClone() });

        Assert.True(replies[0]["valid"]!.GetValue<bool>(), replies[0].ToString());
        Assert.True(replies[1]["ok"]!.GetValue<bool>(), replies[1].ToString());
        Assert.False(replies[2]["valid"]!.GetValue<bool>(), replies[2].ToString());
        Assert.False(replies[3]["ok"]!.GetValue<bool>(), replies[3].ToString());
    }

    [Fact]
    public void LargeApiExchangeExceedingPipeBufferDoesNotDeadlock()
    {
        using var dir = new TempDir();
        string summaryPath = Path.Combine(dir.Path, "b9.json");
        JsonNode layout = RunB9(RepoPaths.Content, summaryPath, "1")["descriptors"]![0]!;
        string expectedHash = CanonicalLayoutHash(Encoding.UTF8.GetBytes(JsonNode.Parse(layout.ToJsonString())!.ToJsonString()));

        const int minPipePayloadBytes = 128 * 1024;
        var singleRequest = new JsonObject { ["cmd"] = "load", ["layout"] = layout.DeepClone() };
        int requestBytes = Encoding.UTF8.GetByteCount(JsonSerializer.Serialize(singleRequest) + "\n");
        int count = Math.Max(80, (minPipePayloadBytes / requestBytes) + 16);
        object[] requests = Enumerable.Range(0, count)
            .Select(_ => (object)new JsonObject { ["cmd"] = "load", ["layout"] = layout.DeepClone() })
            .ToArray();

        long totalStdinBytes = requests.Sum(r => (long)Encoding.UTF8.GetByteCount(JsonSerializer.Serialize(r) + "\n"));
        Assert.True(totalStdinBytes > minPipePayloadBytes, $"Expected stdin > {minPipePayloadBytes} bytes, got {totalStdinBytes}");

        JsonNode[] replies = Api(["--seeds", "1"], requests);
        Assert.Equal(count, replies.Length);
        long totalStdoutBytes = replies.Sum(r => (long)Encoding.UTF8.GetByteCount(r.ToJsonString() + "\n"));
        Assert.True(totalStdoutBytes > minPipePayloadBytes, $"Expected stdout > {minPipePayloadBytes} bytes, got {totalStdoutBytes}");
        Assert.All(replies, reply =>
        {
            Assert.True(reply["ok"]!.GetValue<bool>(), reply.ToString());
            Assert.Equal(expectedHash, reply["layout_hash"]!.GetValue<string>());
        });
    }

    private static void AssertLayoutEquals(JsonNode expected, JsonNode actual, string actualLayoutHash)
    {
        Assert.True(JsonNode.DeepEquals(expected, actual), $"expected:\n{expected}\nactual:\n{actual}");
        string canonical = JsonNode.Parse(actual.ToJsonString())!.ToJsonString();
        Assert.Equal(CanonicalLayoutHash(Encoding.UTF8.GetBytes(canonical)), actualLayoutHash);
    }

    private static string CanonicalLayoutHash(byte[] canonicalBytes) =>
        StableHash.Mix64(StableHash.Fnv1a64(canonicalBytes)).ToString("x16", CultureInfo.InvariantCulture);

    private static readonly TimeSpan ProcessTimeout = TimeSpan.FromSeconds(30);

    private static JsonNode RunB9(string content, string summaryPath, string seed)
    {
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost()) { RedirectStandardError = true };
        foreach (string arg in new[] { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", "levelgen", "--b9",
                     "--content", content, "--seeds", seed, "--summary", summaryPath })
            start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        Task<string> stderrTask = process.StandardError.ReadToEndAsync();
        if (!stderrTask.Wait(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner levelgen --b9 timed out after {ProcessTimeout.TotalSeconds:0}s while reading stderr.");
        }
        if (!process.WaitForExit(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner levelgen --b9 did not exit within {ProcessTimeout.TotalSeconds:0}s.");
        }
        string stderr = stderrTask.Result;
        Assert.True(process.ExitCode == 0, stderr);
        return JsonNode.Parse(File.ReadAllBytes(summaryPath))!;
    }

    private static JsonNode[] Api(string[] args, params object[] requests)
    {
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost())
            { RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (string arg in new[] { RunnerLobbyKeyTests.RunnerDll.Value, "--mode", "api" }.Concat(args))
            start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        // Drain both redirected streams concurrently before writing stdin so full pipe buffers cannot deadlock.
        Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
        Task<string> stderrTask = process.StandardError.ReadToEndAsync();
        foreach (object request in requests)
            process.StandardInput.WriteLine(JsonSerializer.Serialize(request));
        process.StandardInput.Close();
        if (!Task.WhenAll(stdoutTask, stderrTask).Wait(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner api timed out after {ProcessTimeout.TotalSeconds:0}s while draining pipes.");
        }
        if (!process.WaitForExit(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner api did not exit within {ProcessTimeout.TotalSeconds:0}s.");
        }
        string stdout = stdoutTask.Result;
        string stderr = stderrTask.Result;
        Assert.True(process.ExitCode == 0, stderr);
        string[] lines = stdout.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        Assert.Equal(requests.Length, lines.Length);
        return lines.Select(line => JsonNode.Parse(line)!).ToArray();
    }

    private static void CopyDirectory(string source, string destination)
    {
        foreach (string file in Directory.EnumerateFiles(source, "*", SearchOption.AllDirectories))
        {
            string copy = Path.Combine(destination, Path.GetRelativePath(source, file));
            Directory.CreateDirectory(Path.GetDirectoryName(copy)!);
            File.Copy(file, copy);
        }
    }

    private sealed class TempDir : IDisposable
    {
        public string Path { get; } = Directory.CreateTempSubdirectory("test-api-layout-").FullName;
        public void Dispose() => Directory.Delete(Path, recursive: true);
    }
}
