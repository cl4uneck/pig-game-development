using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public sealed class RunSaveSlotTests
{
    [Fact]
    public void GuestCannotCreateOrOverwriteHostSave()
    {
        var slots = new RunSaveSlots();
        SaveEnvelope guest = Snapshot(12);
        var create = slots.Create("farm", 1, guest, isHost: false);
        Assert.Equal(RunSaveSlotError.HostRequired, create.ErrorCode);
        Assert.Null(slots.Read("farm", 1));

        SaveEnvelope host = Snapshot(37);
        Assert.True(slots.Create("farm", 1, host, isHost: true).IsSuccess);
        var overwrite = slots.Overwrite("farm", 1, guest, isHost: false);
        Assert.Equal(RunSaveSlotError.HostRequired, overwrite.ErrorCode);
        Assert.Same(host, slots.Read("farm", 1));
    }

    [Fact]
    public void OverwriteRequiresAnExistingSlotForThatFarmAndRun()
    {
        var slots = new RunSaveSlots();
        SaveEnvelope first = Snapshot(1);
        SaveEnvelope next = Snapshot(2);
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);
        Assert.Equal(RunSaveSlotError.NotFound, slots.Overwrite("farm", 2, next, isHost: true).ErrorCode);
        Assert.Null(slots.Read("farm", 2));
        Assert.True(slots.Create("farm", 2, next, isHost: true).IsSuccess);
        Assert.True(slots.Create("other", 1, next, isHost: true).IsSuccess);
        Assert.True(slots.Overwrite("farm", 1, Snapshot(3), isHost: true).IsSuccess);
        Assert.Same(next, slots.Read("farm", 2));
        Assert.Same(next, slots.Read("other", 1));
    }

    [Fact]
    public void InvalidEnvelopesCannotReplaceTheLastSave()
    {
        var slots = new RunSaveSlots();
        SaveEnvelope first = Snapshot(1);
        Assert.True(slots.Create("farm", 1, first, isHost: true).IsSuccess);
        var invalidChecksum = new SaveEnvelope(first.Format, first.Kind, first.SchemaVersion,
            first.ContentVersion, first.GameVersion, first.CreatedUtc, first.Payload, "broken");
        var journal = new SaveEnvelope(first.Format, SaveKind.GuestJournal, first.SchemaVersion,
            first.ContentVersion, first.GameVersion, first.CreatedUtc, first.Payload).WithComputedChecksum();
        var future = first.WithUpdatedState(first.SchemaVersion + 1, first.ContentVersion, first.Payload);
        foreach (var invalid in new[] { invalidChecksum, journal, future, null })
        {
            Assert.Equal(RunSaveSlotError.InvalidEnvelope, slots.Overwrite("farm", 1, invalid, isHost: true).ErrorCode);
            Assert.Same(first, slots.Read("farm", 1));
        }
    }

    [Theory]
    [InlineData(" ", 1)]
    [InlineData("farm", 0)]
    public void InvalidRunDoesNotAllocateASlot(string farmId, int ordinal)
    {
        var slots = new RunSaveSlots();
        Assert.Equal(RunSaveSlotError.InvalidRun, slots.Create(farmId, ordinal, Snapshot(1), isHost: true).ErrorCode);
        Assert.Null(slots.Read(farmId, ordinal));
    }

    private static SaveEnvelope Snapshot(long tick) => RunSaveSnapshot.Create(
        new SimWorldState(tick), "{}", new string('c', 64), "0.3.0", "2026-12-14T00:00:00Z");
}
