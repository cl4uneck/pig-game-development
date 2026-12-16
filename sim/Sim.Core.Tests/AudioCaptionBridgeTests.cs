using System;
using System.IO;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class AudioCaptionBridgeTests
{
    private static SubtitleCueEvent Ev(long tick, string key, bool critical = true)
        => new SubtitleCueEvent(tick, 1, "cue", key, AudioBus.Sfx, critical);

    private static string FindA11yCsv()
    {
        string? dir = AppContext.BaseDirectory;
        while (dir != null)
        {
            string p = Path.Combine(dir, "content", "loc", "a11y.csv");
            if (File.Exists(p)) return p;
            dir = Path.GetDirectoryName(dir);
        }
        throw new FileNotFoundException("content/loc/a11y.csv");
    }

    [Fact]
    public void KeyMap_Matches_CriticalKeysInCsv_And_Feeding_Excluded()
    {
        var keys = File.ReadLines(FindA11yCsv()).Skip(1)
            .Select(l => l.Split(',')[0]).Where(k => k.StartsWith("a11y.sub.sfx.")).ToList();
        foreach (string k in AudioCaptionBridge.KeyMap.Keys) Assert.Contains(k, keys);
        Assert.Contains(AudioCaptionBridge.KeyFeedingSignal, keys);
        Assert.DoesNotContain(AudioCaptionBridge.KeyFeedingSignal, AudioCaptionBridge.KeyMap.Keys);
        Assert.Equal(keys.Count - 1, AudioCaptionBridge.KeyMap.Count);
    }

    [Theory]
    [InlineData(AudioCaptionBridge.KeyWorkerAlarm, CaptionClass.Alarm)]
    [InlineData(AudioCaptionBridge.KeyWorkerNear, CaptionClass.WorkerNear)]
    [InlineData(AudioCaptionBridge.KeyVoteOpen, CaptionClass.VoteOpen)]
    [InlineData(AudioCaptionBridge.KeyVoteResult, CaptionClass.VoteResult)]
    public void CriticalKeys_MapToClass(string key, CaptionClass expected)
    {
        var s = new CaptionBandScheduler();
        var d = AudioCaptionBridge.Submit(s, Ev(0, key));
        Assert.Equal(expected, d!.Value.Class);
        Assert.Equal(CaptionBandEventKind.Shown, d.Value.Kind);
    }

    [Fact]
    public void NonCritical_And_Feeding_AreNotSent()
    {
        var s = new CaptionBandScheduler();
        Assert.Null(AudioCaptionBridge.Submit(s, Ev(0, AudioCaptionBridge.KeyWorkerAlarm, critical: false)));
        Assert.Null(AudioCaptionBridge.Submit(s, Ev(0, AudioCaptionBridge.KeyFeedingSignal)));
        Assert.Empty(s.Log);
    }

    [Fact]
    public void UnknownCriticalKey_Throws_WithClearText()
    {
        var s = new CaptionBandScheduler();
        var ex = Assert.Throws<ArgumentException>(() => AudioCaptionBridge.Submit(s, Ev(0, "a11y.sub.sfx.bogus")));
        Assert.Contains("a11y.sub.sfx.bogus", ex.Message);
        Assert.Contains("KeyMap", ex.Message);
    }

    [Theory]
    [InlineData(0, 0)]
    [InlineData(1, 33)]
    [InlineData(3, 100)]
    [InlineData(30, 1000)]
    [InlineData(300000, 10000000)]
    public void TickToMs_IntegerExact(long tick, int ms) => Assert.Equal(ms, AudioCaptionBridge.TickToMs(tick));

    [Fact]
    public void TwoAlarmsWithin3000ms_SecondIsDeduplicated()
    {
        var s = new CaptionBandScheduler();
        Assert.Equal(CaptionBandEventKind.Shown, AudioCaptionBridge.Submit(s, Ev(0, AudioCaptionBridge.KeyWorkerAlarm))!.Value.Kind);
        var d = AudioCaptionBridge.Submit(s, Ev(60, AudioCaptionBridge.KeyWorkerAlarm)); // 2000 ms
        Assert.Equal(CaptionBandEventKind.Deduplicated, d!.Value.Kind);
        Assert.Equal(2000, d.Value.TimeMs);
        Assert.Equal(1, s.Log.Count(e => e.Kind == CaptionBandEventKind.Shown));
    }

    [Fact]
    public void SubmitAll_Deterministic_Digest()
    {
        ulong Run()
        {
            var s = new CaptionBandScheduler();
            foreach (var e in new[]
            {
                Ev(0, AudioCaptionBridge.KeyWorkerNear), Ev(30, AudioCaptionBridge.KeyVoteOpen),
                Ev(60, AudioCaptionBridge.KeyFeedingSignal), Ev(90, AudioCaptionBridge.KeyWorkerAlarm),
            })
                AudioCaptionBridge.Submit(s, e);
            return s.Digest();
        }
        Assert.Equal(Run(), Run());
    }
}
