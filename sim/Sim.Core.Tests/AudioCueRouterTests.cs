using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class AudioCueRouterTests
{
    [Fact]
    public void CriticalCue_IsAlwaysAudibleUnderFullBusLoad_AndNeverStealsCritical()
    {
        var limits = new AudioMixLimits(maxTotalVoices: 2, sfxLimit: 2);
        var router = new AudioCueRouter(limits);

        // Fill Sfx bus with non-critical cues.
        router.Enqueue(new AudioCueRequest("sfx.step.1", AudioBus.Sfx, priority: 10, durationTicks: 20));
        router.Enqueue(new AudioCueRequest("sfx.step.2", AudioBus.Sfx, priority: 20, durationTicks: 20));
        var tick0 = router.ProcessTick(0);
        Assert.Equal(2, tick0.PlayCommands.Count);
        Assert.Equal(0, router.StealsOfCritical);

        // Critical alarm arrives on full bus: evicts lowest non-critical, plays alarm with subtitle.
        router.Enqueue(new AudioCueRequest(
            "sfx.worker.alarm",
            AudioBus.Sfx,
            priority: 100,
            durationTicks: 15,
            isGameplayCritical: true,
            subtitleKey: "a11y.sub.sfx.worker.alarm"));

        var tick1 = router.ProcessTick(1);
        Assert.Equal(0, router.StealsOfCritical);
        Assert.Equal(1, router.StealsOfNonCritical);

        var stop = Assert.Single(tick1.StopCommands);
        Assert.Equal("sfx.step.1", stop.CueId);
        Assert.Equal(AudioStopReason.Evicted, stop.Reason);

        var play = Assert.Single(tick1.PlayCommands);
        Assert.Equal("sfx.worker.alarm", play.CueId);
        Assert.True(play.IsGameplayCritical);

        // Now fill the remaining slot with a second critical cue, then send a third critical cue.
        router.Enqueue(new AudioCueRequest(
            "sfx.worker.near",
            AudioBus.Sfx,
            priority: 90,
            durationTicks: 15,
            isGameplayCritical: true,
            subtitleKey: "a11y.sub.sfx.worker.near"));
        var tick2 = router.ProcessTick(2);
        Assert.Equal(0, router.StealsOfCritical);
        Assert.Equal(2, router.StealsOfNonCritical);
        Assert.Equal("sfx.step.2", Assert.Single(tick2.StopCommands).CueId);

        // Bus now has 2 critical cues (at limit 2). A 3rd critical cue must still play with steals_of_critical == 0.
        router.Enqueue(new AudioCueRequest(
            "sfx.vote.open",
            AudioBus.Sfx,
            priority: 95,
            durationTicks: 10,
            isGameplayCritical: true,
            subtitleKey: "a11y.sub.sfx.vote.open"));
        var tick3 = router.ProcessTick(3);
        Assert.Equal(0, router.StealsOfCritical);
        Assert.Empty(tick3.StopCommands);
        Assert.Equal("sfx.vote.open", Assert.Single(tick3.PlayCommands).CueId);
        Assert.Equal(3, router.ActiveVoiceCount);
    }

    [Fact]
    public void NonCriticalEviction_OrdersByPriority_ThenEarlierTick_ThenOrdinalCueId()
    {
        // 1) Priority order: lowest priority is evicted first.
        var router1 = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 2, sfxLimit: 2));
        router1.Enqueue(new AudioCueRequest("sfx.high", AudioBus.Sfx, priority: 50, durationTicks: 30));
        router1.Enqueue(new AudioCueRequest("sfx.low", AudioBus.Sfx, priority: 10, durationTicks: 30));
        router1.ProcessTick(0);

        router1.Enqueue(new AudioCueRequest("sfx.mid", AudioBus.Sfx, priority: 30, durationTicks: 10));
        var res1 = router1.ProcessTick(1);
        Assert.Equal("sfx.low", Assert.Single(res1.StopCommands).CueId);
        Assert.Equal("sfx.mid", Assert.Single(res1.PlayCommands).CueId);

        // 2) Equal priority: earlier StartTick is evicted first.
        var router2 = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 2, sfxLimit: 2));
        router2.Enqueue(new AudioCueRequest("sfx.older", AudioBus.Sfx, priority: 20, durationTicks: 30));
        router2.ProcessTick(0);
        router2.Enqueue(new AudioCueRequest("sfx.newer", AudioBus.Sfx, priority: 20, durationTicks: 30));
        router2.ProcessTick(1);

        router2.Enqueue(new AudioCueRequest("sfx.incoming", AudioBus.Sfx, priority: 20, durationTicks: 10));
        var res2 = router2.ProcessTick(2);
        Assert.Equal("sfx.older", Assert.Single(res2.StopCommands).CueId);

        // 3) Equal priority and equal StartTick: smallest Ordinal CueId is evicted first.
        var router3 = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 2, sfxLimit: 2));
        router3.Enqueue(new AudioCueRequest("sfx.b", AudioBus.Sfx, priority: 20, durationTicks: 30));
        router3.Enqueue(new AudioCueRequest("sfx.a", AudioBus.Sfx, priority: 20, durationTicks: 30));
        router3.ProcessTick(0);

        router3.Enqueue(new AudioCueRequest("sfx.c", AudioBus.Sfx, priority: 25, durationTicks: 10));
        var res3 = router3.ProcessTick(1);
        Assert.Equal("sfx.a", Assert.Single(res3.StopCommands).CueId);
    }

    [Fact]
    public void NonCriticalLowerPriorityCue_IsDroppedWithoutStealing()
    {
        var router = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 2, ambienceLimit: 2));
        router.Enqueue(new AudioCueRequest("amb.fan", AudioBus.Ambience, priority: 40, durationTicks: 20));
        router.Enqueue(new AudioCueRequest("amb.rain", AudioBus.Ambience, priority: 30, durationTicks: 20));
        router.ProcessTick(0);

        router.Enqueue(new AudioCueRequest("amb.drip", AudioBus.Ambience, priority: 10, durationTicks: 20));
        var res = router.ProcessTick(1);

        Assert.Empty(res.PlayCommands);
        Assert.Empty(res.StopCommands);
        Assert.Equal(1, router.DroppedNonCritical);
        Assert.Equal(0, router.StealsOfNonCritical);
    }

    [Fact]
    public void SubtitleEvents_ArePairedWithCriticalPlaybackCommands_EvenWhenMuted()
    {
        var router = new AudioCueRouter();
        router.Enqueue(new AudioCueRequest(
            "sfx.worker.alarm",
            AudioBus.Sfx,
            priority: 100,
            durationTicks: 10,
            isGameplayCritical: true,
            subtitleKey: "a11y.sub.sfx.worker.alarm",
            volumeDb: -80f));
        router.Enqueue(new AudioCueRequest(
            "ui.click",
            AudioBus.Ui,
            priority: 10,
            durationTicks: 2,
            isGameplayCritical: false,
            subtitleKey: null));

        var res = router.ProcessTick(5);

        Assert.Equal(2, res.PlayCommands.Count);
        var sub = Assert.Single(res.SubtitleEvents);
        Assert.Equal(5, sub.Tick);
        Assert.Equal("sfx.worker.alarm", sub.CueId);
        Assert.Equal("a11y.sub.sfx.worker.alarm", sub.SubtitleKey);
        Assert.True(sub.IsGameplayCritical);

        // VoiceId links the subtitle event to its corresponding AudioPlayCommand.
        AudioPlayCommand? pairedPlay = null;
        foreach (var cmd in res.PlayCommands)
        {
            if (cmd.VoiceId == sub.VoiceId)
            {
                pairedPlay = cmd;
                break;
            }
        }
        Assert.True(pairedPlay.HasValue);
        Assert.Equal("a11y.sub.sfx.worker.alarm", pairedPlay.Value.SubtitleKey);
    }

    [Fact]
    public void BusRouting_EnforcesPerBusAndGlobalMixLimits()
    {
        var limits = new AudioMixLimits(maxTotalVoices: 3, musicLimit: 1, ambienceLimit: 2, sfxLimit: 2, uiLimit: 2);
        var router = new AudioCueRouter(limits);

        router.Enqueue(new AudioCueRequest("music.menu", AudioBus.Music, priority: 50, durationTicks: 20));
        router.Enqueue(new AudioCueRequest("amb.room", AudioBus.Ambience, priority: 10, durationTicks: 20));
        router.Enqueue(new AudioCueRequest("ui.nav", AudioBus.Ui, priority: 40, durationTicks: 20));
        router.ProcessTick(0);

        Assert.Equal(1, router.GetActiveVoiceCount(AudioBus.Music));
        Assert.Equal(1, router.GetActiveVoiceCount(AudioBus.Ambience));
        Assert.Equal(1, router.GetActiveVoiceCount(AudioBus.Ui));
        Assert.Equal(3, router.ActiveVoiceCount);

        // Global mix limit (3) is reached; Sfx (priority 30) steals lowest global non-critical (Ambience priority 10).
        router.Enqueue(new AudioCueRequest("sfx.hit", AudioBus.Sfx, priority: 30, durationTicks: 10));
        var res = router.ProcessTick(1);

        var evicted = Assert.Single(res.StopCommands);
        Assert.Equal("amb.room", evicted.CueId);
        Assert.Equal(AudioBus.Ambience, evicted.Bus);
        Assert.Equal(0, router.GetActiveVoiceCount(AudioBus.Ambience));
        Assert.Equal(1, router.GetActiveVoiceCount(AudioBus.Sfx));
        Assert.Equal(3, router.ActiveVoiceCount);
    }

    [Fact]
    public void Determinism_IdenticalRunsProduceIdenticalOutputsRegardlessOfArrivalOrder()
    {
        var requestsA = new[]
        {
            new AudioCueRequest("sfx.step", AudioBus.Sfx, priority: 10, durationTicks: 5),
            new AudioCueRequest("sfx.alarm", AudioBus.Sfx, priority: 100, durationTicks: 5, isGameplayCritical: true, subtitleKey: "a11y.sub.sfx.alarm"),
            new AudioCueRequest("ui.confirm", AudioBus.Ui, priority: 20, durationTicks: 3, subtitleKey: "a11y.sub.ui.confirm")
        };

        var requestsB = new[]
        {
            requestsA[2],
            requestsA[0],
            requestsA[1]
        };

        var logA = RunSequence(requestsA);
        var logB = RunSequence(requestsB);

        Assert.Equal(logA, logB);
    }

    private static List<string> RunSequence(AudioCueRequest[] tick0Requests)
    {
        var router = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 4, sfxLimit: 2, uiLimit: 2));
        foreach (var req in tick0Requests)
        {
            router.Enqueue(req);
        }

        var trace = new List<string>();
        for (long t = 0; t <= 6; t++)
        {
            var res = router.ProcessTick(t);
            foreach (var stop in res.StopCommands)
            {
                trace.Add($"t{t}:STOP:{stop.VoiceId}:{stop.CueId}:{stop.Reason}");
            }
            foreach (var play in res.PlayCommands)
            {
                trace.Add($"t{t}:PLAY:{play.VoiceId}:{play.CueId}:{play.Bus}");
            }
            foreach (var sub in res.SubtitleEvents)
            {
                trace.Add($"t{t}:SUB:{sub.VoiceId}:{sub.SubtitleKey}");
            }
        }
        return trace;
    }
}
