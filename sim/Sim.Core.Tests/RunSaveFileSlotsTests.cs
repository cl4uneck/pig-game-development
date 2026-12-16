using System.IO;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class RunSaveFileSlotsTests(ITestOutputHelper output)
{
    [Fact]
    public void SecondCreateAfterReopeningLeavesOnlyTheOriginalFile()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var first = Capture(new SimWorldState(tick: 12));
        var created = slots.Create("farm", 1, first, isHost: true);
        Assert.True(created.IsSuccess, created.ErrorMessage);
        string path = Assert.Single(temp.Directory.GetFiles()).FullName;
        byte[] before = File.ReadAllBytes(path);

        var reopened = new RunSaveFileSlots(temp.Directory.FullName);
        var second = reopened.Create("farm", 1, Capture(new SimWorldState(tick: 37)), isHost: true);

        output.WriteLine($"D1: {second.ErrorCode} — {second.ErrorMessage}");
        Assert.False(second.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, second.ErrorCode);
        Assert.False(string.IsNullOrWhiteSpace(second.ErrorMessage));
        Assert.Equal(path, Assert.Single(temp.Directory.GetFiles()).FullName);
        Assert.Equal(before, File.ReadAllBytes(path));
        var loaded = SaveFileStore.Read(path);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(first.Checksum, loaded.Value.Checksum);
    }

    [Fact]
    public void GuestCannotCreateOrReplaceTheHostFile()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var guest = Capture(new SimWorldState(tick: 37));
        Assert.False(slots.Create("farm", 1, guest, isHost: false).IsSuccess);
        Assert.Empty(temp.Directory.GetFiles());

        var first = Capture(new SimWorldState(tick: 12));
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);
        Assert.False(slots.Overwrite("farm", 1, guest, isHost: false).IsSuccess);
        var loaded = SaveFileStore.Read(Assert.Single(temp.Directory.GetFiles()).FullName);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(first.Checksum, loaded.Value.Checksum);
    }

    [Fact]
    public void InvalidReplacementLeavesTheLastRunSaveIntact()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var first = Capture(new SimWorldState(tick: 12));
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);
        var journal = new SaveEnvelope(first.Format, SaveKind.GuestJournal, first.SchemaVersion,
            first.ContentVersion, first.GameVersion, first.CreatedUtc, first.Payload).WithComputedChecksum();
        var future = first.WithUpdatedState(first.SchemaVersion + 1, first.ContentVersion, first.Payload);
        foreach (var invalid in new[] { journal, future, null })
        {
            Assert.False(slots.Overwrite("farm", 1, invalid, isHost: true).IsSuccess);
            Assert.Equal(first.Checksum, slots.Read("farm", 1).Value.Checksum);
        }
    }

    [Fact]
    public void HostOverwriteRestoresLatestHashFromTheSameFile()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var first = new SimWorldState(tick: 12);
        var last = new SimWorldState(tick: 37);
        ulong expected = last.Capture().ComputeWorldHash();
        Assert.NotEqual(first.Capture().ComputeWorldHash(), expected);
        Assert.True(slots.Create("farm", 1, Capture(first), isHost: true).IsSuccess);
        string path = Assert.Single(temp.Directory.GetFiles()).FullName;

        var reopened = new RunSaveFileSlots(temp.Directory.FullName);
        var saved = reopened.Overwrite("farm", 1, Capture(last), isHost: true);
        Assert.True(saved.IsSuccess, saved.ErrorMessage);
        Assert.Equal(path, Assert.Single(temp.Directory.GetFiles()).FullName);
        var loaded = SaveFileStore.Read(path);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        var target = new SimWorldState();
        var restored = RunSaveSnapshot.Restore(loaded.Value, target);
        Assert.True(restored.IsSuccess, restored.ErrorMessage);
        ulong actual = target.Capture().ComputeWorldHash();
        output.WriteLine($"tick=37 before={expected:x16} after={actual:x16}");
        Assert.Equal(expected, actual);
    }

    [Fact]
    public void FarmAndRunIdentifyIndependentFiles()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var first = Capture(new SimWorldState(tick: 12));
        var next = Capture(new SimWorldState(tick: 37));
        Assert.True(slots.Create("../farm", 1, first, isHost: true).IsSuccess);
        Assert.Equal(SaveErrorCode.FileNotFound, slots.Overwrite("../farm", 2, next, isHost: true).ErrorCode);
        Assert.True(slots.Create("../farm", 2, next, isHost: true).IsSuccess);
        Assert.True(slots.Create("../Farm", 1, next, isHost: true).IsSuccess);
        Assert.Equal(3, temp.Directory.GetFiles().Length);
        Assert.Equal(first.Checksum, slots.Read("../farm", 1).Value.Checksum);
        Assert.Equal(next.Checksum, slots.Read("../farm", 2).Value.Checksum);
        Assert.Equal(next.Checksum, slots.Read("../Farm", 1).Value.Checksum);
    }

    private static SaveEnvelope Capture(SimWorldState world) =>
        RunSaveSnapshot.Create(world, "{}", "content-1", "0.3.0", "2026-12-14T00:00:00Z");
}
