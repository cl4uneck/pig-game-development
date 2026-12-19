using Xunit;

namespace Sim.Core.Tests;

public class MouthItemSlotTests
{
    [Fact]
    public void EmptySlotReleasesNothing()
    {
        var slot = new MouthItemSlot();

        Assert.True(slot.IsEmpty);
        Assert.Null(slot.ItemId);
        Assert.False(slot.TryRelease(out string? released));
        Assert.Null(released);
        Assert.True(slot.IsEmpty);
        Assert.Null(slot.ItemId);
    }

    [Fact]
    public void TakeRejectsReplacementAndReleaseAllowsNextItem()
    {
        var slot = new MouthItemSlot();

        Assert.True(slot.TryTake("A"));
        Assert.False(slot.IsEmpty);
        Assert.Equal("A", slot.ItemId);
        Assert.False(slot.TryTake("B"));
        Assert.False(slot.TryTake("A"));
        Assert.Equal("A", slot.ItemId);

        Assert.True(slot.TryRelease(out string? released));
        Assert.Equal("A", released);
        Assert.True(slot.IsEmpty);
        Assert.Null(slot.ItemId);
        Assert.False(slot.TryRelease(out released));
        Assert.Null(released);

        Assert.True(slot.TryTake("B"));
        Assert.Equal("B", slot.ItemId);
        Assert.True(slot.TryRelease(out released));
        Assert.Equal("B", released);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    [InlineData("\t\r\n")]
    public void InvalidIdCannotCreateOrReplaceAnItem(string? itemId)
    {
        var slot = new MouthItemSlot();

        Assert.False(slot.TryTake(itemId));
        Assert.True(slot.IsEmpty);
        Assert.Null(slot.ItemId);
        Assert.False(slot.TryRelease(out string? released));
        Assert.Null(released);

        Assert.True(slot.TryTake("A"));
        Assert.False(slot.TryTake(itemId));
        Assert.Equal("A", slot.ItemId);
        Assert.True(slot.TryRelease(out released));
        Assert.Equal("A", released);
    }

    [Fact]
    public void SlotsAreIndependent()
    {
        var first = new MouthItemSlot();
        var second = new MouthItemSlot();

        Assert.True(first.TryTake("A"));
        Assert.True(second.IsEmpty);
        Assert.True(second.TryTake("B"));
        Assert.Equal("A", first.ItemId);
        Assert.True(first.TryRelease(out string? released));
        Assert.Equal("A", released);
        Assert.Equal("B", second.ItemId);
        Assert.False(second.IsEmpty);
        Assert.True(second.TryRelease(out released));
        Assert.Equal("B", released);
        Assert.True(first.IsEmpty);
        Assert.True(second.IsEmpty);
    }

    [Fact]
    public void ValidIdIsPreservedExactly()
    {
        const string itemId = " Item/A-Я ";
        var slot = new MouthItemSlot();

        Assert.True(slot.TryTake(itemId));
        Assert.Equal(itemId, slot.ItemId);
        Assert.True(slot.TryRelease(out string? released));
        Assert.Equal(itemId, released);
    }
}
