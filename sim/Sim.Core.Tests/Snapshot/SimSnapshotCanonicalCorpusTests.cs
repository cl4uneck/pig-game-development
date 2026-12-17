using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests.Snapshot;

public sealed class SimSnapshotCanonicalCorpusTests
{
    // Enumerate independent input orders instead of relying on Random or a runtime seed.
    public static IEnumerable<object[]> CorpusCases()
    {
        yield return ["empty", 0, 0, 0, 0];
        yield return ["singleton", 1, 0, 0, 0];
        for (int pigs = 0; pigs < 4; pigs++)
        for (int confirmed = 0; confirmed < 2; confirmed++)
        for (int sections = 0; sections < 3; sections++)
            yield return [$"pigs={pigs},confirmed={confirmed},sections={sections}", 3, pigs, confirmed, sections];
    }

    [Theory]
    [MemberData(nameof(CorpusCases))]
    public void EquivalentSnapshotsHaveCanonicalBytesAndStableReencoding(
        string caseId, int count, int pigOrder, int confirmedOrder, int sectionOrder)
    {
        var baseline = Create(count);
        var permuted = Create(count, pigOrder, confirmedOrder, sectionOrder);
        byte[] expected = SimSnapshotSerializer.Serialize(baseline);
        byte[] actual = SimSnapshotSerializer.Serialize(permuted);

        Assert.True(expected.SequenceEqual(actual), $"Wire bytes differ: {caseId}");
        foreach (byte[] bytes in new[] { expected, actual })
        {
            var decoded = SimSnapshotSerializer.Deserialize(bytes);
            Assert.True(bytes.SequenceEqual(SimSnapshotSerializer.Serialize(decoded)),
                $"Re-encode differs: {caseId}");
            AssertSnapshot(baseline, decoded, caseId);
        }
    }

    [Theory]
    [InlineData("door-then-alarm", false)]
    [InlineData("alarm-then-door", true)]
    public void EventOrderChangesWireBytesAndSurvivesDecode(string caseId, bool reverse)
    {
        var forward = Create(3);
        var reversed = new SimSnapshot(forward.Tick, forward.Pigs, forward.Events.Reverse(),
            Confirmed(3), forward.PrivateState);
        byte[] forwardBytes = SimSnapshotSerializer.Serialize(forward);
        byte[] reversedBytes = SimSnapshotSerializer.Serialize(reversed);
        Assert.False(forwardBytes.SequenceEqual(reversedBytes), $"Event order lost in wire bytes: {caseId}");

        var expected = reverse ? reversed : forward;
        byte[] bytes = reverse ? reversedBytes : forwardBytes;
        var decoded = SimSnapshotSerializer.Deserialize(bytes);
        AssertSnapshot(expected, decoded, caseId);
        Assert.True(bytes.SequenceEqual(SimSnapshotSerializer.Serialize(decoded)),
            $"Event re-encode differs: {caseId}");
    }

    private static void AssertSnapshot(SimSnapshot expected, SimSnapshot actual, string caseId)
    {
        Assert.True(expected.Tick == actual.Tick, $"Tick differs: {caseId}");
        Assert.True(expected.Pigs.SequenceEqual(actual.Pigs), $"Pigs differ: {caseId}");
        Assert.True(expected.Events.SequenceEqual(actual.Events), $"Event order/content differs: {caseId}");
        foreach (var pig in expected.Pigs)
            Assert.True(expected.GetConfirmedInputTick(pig.Id) == actual.GetConfirmedInputTick(pig.Id),
                $"Confirmed input differs for pig {pig.Id}: {caseId}");
        Assert.True(expected.PrivateState.Select(s => s.Key).SequenceEqual(actual.PrivateState.Select(s => s.Key)),
            $"Section keys/order differ: {caseId}");
        for (int i = 0; i < expected.PrivateState.Count; i++)
            Assert.True(expected.PrivateState[i].Data.Span.SequenceEqual(actual.PrivateState[i].Data.Span),
                $"Section {expected.PrivateState[i].Key} bytes differ: {caseId}");
    }

    private static SimSnapshot Create(int count, int pigOrder = 0, int confirmedOrder = 0, int sectionOrder = 0)
    {
        PigSnapshot[] pigs =
        [
            new(2, new Vector3(-0f, float.Epsilon, -5), new Vector3(1, 2, 3), 0),
            new(11, new Vector3(7, -11, 0.5f), new Vector3(-13, 17, -0f), ulong.MaxValue),
            new(42, new Vector3(float.MaxValue, -float.MaxValue, 1e-30f), Vector3.Zero, 7),
        ];
        SimStateSection[] sections =
        [
            new("Rng.herd", []),
            new("rng.humans", [0, 1, 127, 128, 255]),
            new("ёлка", [255, 0, 42]),
        ];
        SimEvent[] events = count == 0 ? [] :
        [
            new(SimEventKind.DoorChanged, 2, "door.open.ёлка"),
            new(SimEventKind.AlarmChanged, 42, "alarm.raised"),
        ];
        int[] pigIndices = pigOrder switch
        {
            1 => [2, 1, 0],
            2 => [1, 2, 0],
            3 => [0, 2, 1],
            _ => [0, 1, 2],
        };
        int[] sectionIndices = sectionOrder switch
        {
            1 => [2, 1, 0],
            2 => [1, 2, 0],
            _ => [0, 1, 2],
        };
        var confirmed = Confirmed(count);
        return new SimSnapshot(count == 0 ? 0 : 19,
            pigIndices.Where(i => i < count).Select(i => pigs[i]), events,
            confirmedOrder == 0 ? confirmed : confirmed.Reverse(),
            sectionIndices.Where(i => i < count).Select(i => sections[i]));
    }

    // Pig 11 deliberately has no confirmation: absence must stay distinct from tick zero.
    private static (int PigId, long InputTick)[] Confirmed(int count) => count switch
    {
        0 => [],
        1 => [(2, 0L)],
        _ => [(2, 0L), (42, 19L)],
    };
}
