using System;
using System.IO;
using System.Numerics;
using System.Text.Json;
using System.Text.Json.Nodes;
using Json.Schema;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

internal sealed class TemporarySaveSlot : IDisposable
{
    public DirectoryInfo Directory { get; } = System.IO.Directory.CreateTempSubdirectory("pig-save-");
    public string Path => System.IO.Path.Combine(Directory.FullName, "run.json");
    public void Dispose() => Directory.Delete(recursive: true);
}

public sealed class SaveFileStoreTests(ITestOutputHelper output)
{
    private const ulong Seed = 7919;
    private const string Layout = "{\"barn\":\"ферма\"}";

    private static SaveEnvelope Capture(SimWorldState world) =>
        RunSaveSnapshot.Create(world, Layout, "content-1", "0.3.0", "2026-12-14T00:00:00Z");

    [Fact]
    public void RunSaveOnDiskSatisfiesEnvelopeSchema()
    {
        using var slot = new TemporarySaveSlot();
        var envelope = Capture(new SimWorldState(tick: 37, rng: new RngStreams(Seed)));
        var saved = SaveFileStore.Write(slot.Path, envelope);
        Assert.True(saved.IsSuccess, saved.ErrorMessage);

        var schema = JsonSchema.FromText(
            File.ReadAllText(Path.Combine(RepoPaths.Content, "schemas", "save-envelope.schema.json")),
            new BuildOptions { SchemaRegistry = new SchemaRegistry() });
        using var document = JsonDocument.Parse(File.ReadAllBytes(slot.Path));
        var root = document.RootElement;
        Assert.True(schema.Evaluate(root).IsValid, "RunSave on disk failed save-envelope.schema.json.");
        Assert.Equal("RunSave", root.GetProperty("kind").GetString());
        Assert.Equal(JsonValueKind.Object, root.GetProperty("payload").ValueKind);
        Assert.Equal(envelope.Payload, root.GetProperty("payload").GetRawText());
        Assert.Equal(envelope.Checksum, root.GetProperty("checksum").GetString());
    }

    // Captured with SaveFileStore at 863fde4, seed 7919, tick 37, private state "run" = [1, 2].
    private const string LegacyRun = """
        {"format":"pig-save","kind":1,"schemaVersion":1,"contentVersion":"content-1","gameVersion":"0.3.0","createdUtc":"2026-12-14T00:00:00Z","payload":"{\"layoutDescriptor\":\"{\\\"barn\\\":\\\"ферма\\\"}\",\"snapshot\":\"UEtTTgEAJQAAAAAAAAAAAAAAAAAAAAIAAAAKAAAAcm5nLnNoYXJlZA0AAAAB7x4AAAAAAAAAAAAAAwAAAHJ1bgIAAAABAg==\"}","checksum":"3f37d9461b39c7b4"}
        """;

    [Fact]
    public void LegacyRunRestoresSameWorldBeforeAndAfterExplicitRewrite()
    {
        using var slot = new TemporarySaveSlot();
        File.WriteAllText(slot.Path, LegacyRun);
        var legacy = SaveFileStore.Read(slot.Path);
        Assert.True(legacy.IsSuccess, legacy.ErrorMessage);
        Assert.Equal(LegacyRun, File.ReadAllText(slot.Path));
        Assert.Equal("3f37d9461b39c7b4", legacy.Value.Checksum);

        Assert.True(SaveFileStore.Write(slot.Path, legacy.Value).IsSuccess);
        Assert.Equal("RunSave", JsonNode.Parse(File.ReadAllText(slot.Path))!["kind"]!.GetValue<string>());
        var current = SaveFileStore.Read(slot.Path);
        Assert.True(current.IsSuccess, current.ErrorMessage);
        Assert.Equal(legacy.Value.Payload, current.Value.Payload);
        Assert.Equal(legacy.Value.Checksum, current.Value.Checksum);
        foreach (var envelope in new[] { legacy.Value, current.Value })
        {
            var world = new SimWorldState(rng: new RngStreams(Seed));
            var restored = RunSaveSnapshot.Restore(envelope, world);
            Assert.True(restored.IsSuccess, restored.ErrorMessage);
            Assert.Equal(Layout, restored.Value);
            Assert.Equal(0xf5d49afc336e249cUL, world.Capture().ComputeWorldHash());
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void ChangedPayloadFailsChecksumWithoutRewritingFile(bool legacy)
    {
        using var slot = new TemporarySaveSlot();
        if (legacy) File.WriteAllText(slot.Path, LegacyRun);
        else Assert.True(SaveFileStore.Write(slot.Path, Capture(new SimWorldState())).IsSuccess);
        string original = File.ReadAllText(slot.Path);
        string changed = original.Replace("ферма", "другая");
        Assert.NotEqual(original, changed);
        File.WriteAllText(slot.Path, changed);
        Assert.Equal(SaveErrorCode.ChecksumMismatch, SaveFileStore.Read(slot.Path).ErrorCode);
        Assert.Equal(changed, File.ReadAllText(slot.Path));
    }

    [Theory]
    [InlineData("1", "{}")]
    [InlineData("99", "\"{}\"")]
    [InlineData("\"RunSave\"", "\"{}\"")]
    [InlineData("\"1\"", "{}")]
    [InlineData("\"Unknown\"", "{}")]
    [InlineData("\"RunSave\"", "[]")]
    [InlineData("\"RunSave\"", "null")]
    [InlineData("\"RunSave\"", "{\"bad\":[0,]}")]
    [InlineData("\"RunSave\"", "{\"bad\":true},\"payload\":{}")]
    public void RejectsUnknownKindMixedFormatsAndBrokenObjects(string kind, string payload)
    {
        using var slot = new TemporarySaveSlot();
        string json = LegacyRun.Replace("\"kind\":1", "\"kind\":" + kind);
        int start = json.IndexOf("\"payload\":", StringComparison.Ordinal) + "\"payload\":".Length;
        int end = json.IndexOf(",\"checksum\"", StringComparison.Ordinal);
        File.WriteAllText(slot.Path, json[..start] + payload + json[end..]);
        Assert.Equal(SaveErrorCode.InvalidFormat, SaveFileStore.Read(slot.Path).ErrorCode);
    }

    [Theory]
    [InlineData("[]")]
    [InlineData("null")]
    [InlineData("{}{}")]
    [InlineData("{\"bad\":01}")]
    [InlineData("{\"bad\":1e+}")]
    [InlineData("{\"bad\":\"\\z\"}")]
    [InlineData("{\"bad\":\"\\u00xx\"}")]
    [InlineData("{\"bad\":[{\"missing\":}]}")]
    [InlineData("{\"bad\":true,}")]
    [InlineData("{\"bad\":\"\\ud800\"}")]
    public void InvalidPayloadEvenWithMatchingChecksumCannotReplaceSlot(string payload)
    {
        using var slot = new TemporarySaveSlot();
        File.WriteAllText(slot.Path, LegacyRun);
        var invalid = Capture(new SimWorldState()).WithUpdatedState(1, "content-1", payload);
        Assert.Equal(SaveErrorCode.InvalidFormat, SaveFileStore.Write(slot.Path, invalid).ErrorCode);
        Assert.Equal(LegacyRun, File.ReadAllText(slot.Path));
        Assert.Single(slot.Directory.GetFiles());
    }

    [Fact]
    public void ExcessiveNestingIsRejectedWithoutRecursingThroughTheWholeFile()
    {
        using var slot = new TemporarySaveSlot();
        var source = Capture(new SimWorldState());
        Assert.True(SaveFileStore.Write(slot.Path, source).IsSuccess);
        string deep = "{\"nested\":" + new string('[', 10000) + new string(']', 10000) + "}";
        File.WriteAllText(slot.Path, File.ReadAllText(slot.Path).Replace(source.Payload, deep));
        Assert.Equal(SaveErrorCode.InvalidFormat, SaveFileStore.Read(slot.Path).ErrorCode);
        Assert.Equal(SaveErrorCode.InvalidFormat,
            SaveFileStore.Write(slot.Path, source.WithUpdatedState(1, "content-1", deep)).ErrorCode);
    }

    [Fact]
    public void CreateThenReplaceRestoresWorldHash()
    {
        using var slot = new TemporarySaveSlot();
        var source = new SimWorldState(tick: 37, rng: new RngStreams(Seed));
        source.AddPig(new PigSnapshot(1, Vector3.One, Vector3.Zero, 7));
        foreach (byte state in new byte[] { 1, 2 })
        {
            source.SetPrivateState("run", [state]);
            ulong expected = source.Capture().ComputeWorldHash();
            var saved = SaveFileStore.Write(slot.Path, Capture(source));
            Assert.True(saved.IsSuccess, saved.ErrorMessage);
            Assert.Single(slot.Directory.GetFiles());
            var loaded = SaveFileStore.Read(slot.Path);
            Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
            var target = new SimWorldState(rng: new RngStreams(Seed));
            var restored = RunSaveSnapshot.Restore(loaded.Value, target);
            Assert.True(restored.IsSuccess, restored.ErrorMessage);
            Assert.Equal(Layout, restored.Value);
            ulong actual = target.Capture().ComputeWorldHash();
            output.WriteLine($"seed={Seed} state={state} before={expected:x16} after={actual:x16}");
            Assert.Equal(expected, actual);
        }
    }

    [Fact]
    public void InterruptedCommitLeavesPreviousFileReadableAndCleansTemporaryFile()
    {
        using var slot = new TemporarySaveSlot();
        var original = Capture(new SimWorldState(tick: 1));
        var replacement = Capture(new SimWorldState(tick: 2));
        Assert.True(SaveFileStore.Write(slot.Path, original).IsSuccess);
        byte[] before = File.ReadAllBytes(slot.Path);
        bool interrupted = false;

        var result = SaveFileStore.Write(slot.Path, replacement, (temporary, destination) =>
        {
            Assert.Equal(slot.Path, destination);
            Assert.Equal(slot.Directory.FullName, Path.GetDirectoryName(temporary));
            Assert.Equal(replacement.Checksum, SaveFileStore.Read(temporary).Value.Checksum);
            Assert.Equal(before, File.ReadAllBytes(destination));
            interrupted = true;
            throw new IOException("Interrupted before replacement");
        });

        Assert.True(interrupted);
        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.FileError, result.ErrorCode);
        Assert.Single(slot.Directory.GetFiles());
        Assert.Equal(before, File.ReadAllBytes(slot.Path));
        Assert.Equal(original.Checksum, SaveFileStore.Read(slot.Path).Value.Checksum);
    }

    [Fact]
    public void InvalidReplacementDoesNotOverwriteValidSave()
    {
        using var slot = new TemporarySaveSlot();
        var original = Capture(new SimWorldState());
        Assert.True(SaveFileStore.Write(slot.Path, original).IsSuccess);
        var invalid = new SaveEnvelope(original.Format, original.Kind, original.SchemaVersion, original.ContentVersion,
            original.GameVersion, original.CreatedUtc, original.Payload + " ", original.Checksum);

        Assert.Equal(SaveErrorCode.ChecksumMismatch, SaveFileStore.Write(slot.Path, invalid).ErrorCode);
        Assert.Equal(original.Checksum, SaveFileStore.Read(slot.Path).Value.Checksum);
        Assert.Single(slot.Directory.GetFiles());
    }

    [Fact]
    public void DirectoryInsteadOfFileReportsIoErrorAndCleansUp()
    {
        using var slot = new TemporarySaveSlot();
        Directory.CreateDirectory(slot.Path);
        var saved = SaveFileStore.Write(slot.Path, Capture(new SimWorldState()));
        var loaded = SaveFileStore.Read(slot.Path);
        foreach (var result in new[] { saved, loaded })
        {
            Assert.Equal(SaveErrorCode.FileError, result.ErrorCode);
            Assert.False(string.IsNullOrWhiteSpace(result.ErrorMessage));
        }
        Assert.Empty(slot.Directory.GetFiles());
        Assert.True(Directory.Exists(slot.Path));
    }

    [Theory]
    [InlineData("checksum", SaveErrorCode.ChecksumMismatch)]
    [InlineData("kind", SaveErrorCode.InvalidFormat)]
    [InlineData("trailing", SaveErrorCode.InvalidFormat)]
    [InlineData("comma", SaveErrorCode.InvalidFormat)]
    [InlineData("leadingZero", SaveErrorCode.InvalidFormat)]
    [InlineData("missing", SaveErrorCode.InvalidFormat)]
    [InlineData("utf8", SaveErrorCode.InvalidFormat)]
    public void RejectsDamagedEnvelopeOnDisk(string fault, SaveErrorCode expected)
    {
        using var slot = new TemporarySaveSlot();
        Assert.True(SaveFileStore.Write(slot.Path, Capture(new SimWorldState())).IsSuccess);
        string json = File.ReadAllText(slot.Path);
        var fields = JsonNode.Parse(json)!.AsObject();
        Assert.Equal("pig-save", fields["format"]!.GetValue<string>());
        switch (fault)
        {
            case "utf8": File.WriteAllBytes(slot.Path, [0x7b, 0xff, 0x7d]); break;
            case "trailing": File.AppendAllText(slot.Path, "{}"); break;
            case "comma": File.WriteAllText(slot.Path, json[..^1] + ", }"); break;
            case "leadingZero":
                const string versionKey = "\"schemaVersion\":";
                int versionIndex = json.IndexOf(versionKey, StringComparison.Ordinal);
                Assert.True(versionIndex >= 0);
                File.WriteAllText(slot.Path, json.Insert(versionIndex + versionKey.Length, "0"));
                break;
            default:
                if (fault == "checksum") fields["checksum"] = "bad";
                else if (fault == "missing") fields.Remove("kind");
                else fields["kind"] = 99;
                File.WriteAllText(slot.Path, fields.ToJsonString());
                break;
        }

        var result = SaveFileStore.Read(slot.Path);
        Assert.Equal(expected, result.ErrorCode);
        Assert.False(string.IsNullOrWhiteSpace(result.ErrorMessage));
    }
}
