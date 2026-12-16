using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class CommandPermutationTests
{
    // The winner and output order are literal expectations, independent of CommandQueue.Order.
    private static readonly SimCommand Winner = new(7, 2, 5, kind: 1, arg0: -2, arg1: -3);
    private static readonly SimCommand OtherSlot = new(7, 0, 9, kind: 8, arg0: 10, arg1: 11);

    [Theory]
    [InlineData(2, -99, -99, 3, -100, -100)] // Kind takes priority over both arguments.
    [InlineData(1, 0, -99, 1, 3, -100)]     // Arg0 takes priority over Arg1.
    [InlineData(1, -2, 0, 1, -2, 5)]        // Arg1 breaks the final tie.
    public void DrainThrough_AllArrivalPermutations_KeepMinimumPayloadAndSlotOrder(
        int kindA, int arg0A, int arg1A, int kindB, int arg0B, int arg1B)
    {
        var arrivals = new[]
        {
            new SimCommand(7, 2, 5, kindA, arg0A, arg1A),
            Winner,
            OtherSlot,
            new SimCommand(7, 2, 5, kindB, arg0B, arg1B),
        };
        int permutations = 0;
        foreach (var permutation in Permutations(arrivals))
        {
            var queue = new CommandQueue();
            EnqueueAndCheckCounts(queue, permutation);

            var output = new List<SimCommand>();
            Assert.Equal(2, queue.DrainThrough(7, output));
            Assert.Equal(new[] { OtherSlot, Winner }, output);
            Assert.Equal(0, queue.Count);
            permutations++;
        }

        Assert.Equal(24, permutations);
    }

    [Theory]
    [InlineData(2, -99, -99, 3, -100, -100)]
    [InlineData(1, 0, -99, 1, 3, -100)]
    [InlineData(1, -2, 0, 1, -2, 5)]
    public void DrainThrough_WinnerDuplicatesBeforeAndAfterDrain_AreNeverReissued(
        int kindA, int arg0A, int arg1A, int kindB, int arg0B, int arg1B)
    {
        var arrivals = new[]
        {
            new SimCommand(7, 2, 5, kindA, arg0A, arg1A),
            Winner,
            OtherSlot,
            new SimCommand(7, 2, 5, kindB, arg0B, arg1B),
            Winner,
        };
        int permutations = 0;
        foreach (var permutation in Permutations(arrivals))
        {
            var queue = new CommandQueue();
            EnqueueAndCheckCounts(queue, permutation);
            Assert.False(queue.TryEnqueue(Winner));
            Assert.Equal(2, queue.Count);

            var output = new List<SimCommand>();
            Assert.Equal(2, queue.DrainThrough(7, output));
            Assert.Equal(new[] { OtherSlot, Winner }, output);
            Assert.Equal(0, queue.Count);

            Assert.False(queue.TryEnqueue(Winner));
            Assert.Equal(0, queue.Count);
            Assert.Equal(0, queue.DrainThrough(7, output));
            Assert.Equal(0, queue.DrainThrough(8, output));
            Assert.Equal(new[] { OtherSlot, Winner }, output);
            Assert.Equal(0, queue.Count);
            permutations++;
        }

        // The two winner copies are distinct input positions, so some value orders repeat.
        Assert.Equal(120, permutations);
    }

    private static void EnqueueAndCheckCounts(CommandQueue queue, SimCommand[] arrivals)
    {
        var keys = new HashSet<(long Tick, int PlayerSlot, uint Sequence)>();
        foreach (var command in arrivals)
        {
            queue.TryEnqueue(command);
            keys.Add((command.Tick, command.PlayerSlot, command.Sequence));
            Assert.Equal(keys.Count, queue.Count);
        }
    }

    private static IEnumerable<SimCommand[]> Permutations(SimCommand[] commands, int start = 0)
    {
        if (start == commands.Length)
        {
            yield return (SimCommand[])commands.Clone();
            yield break;
        }

        for (int i = start; i < commands.Length; i++)
        {
            (commands[start], commands[i]) = (commands[i], commands[start]);
            foreach (var permutation in Permutations(commands, start + 1))
                yield return permutation;
            (commands[start], commands[i]) = (commands[i], commands[start]);
        }
    }
}
