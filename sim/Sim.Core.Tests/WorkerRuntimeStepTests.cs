using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class WorkerRuntimeStepTests
{
    private static readonly Vector3 WorkerAt = new Vector3(.5f, 0, .5f);
    private static readonly Vector3 Eye = new Vector3(.5f, 1, .5f);
    private static readonly Vector3 FarPig = new Vector3(2.5f, .5f, .5f);
    private static readonly Vector3 NearPig = new Vector3(1.5f, .5f, .5f);
    private static readonly NoiseSourceCell MiddleCell = new NoiseSourceCell(1, 0);
    private static readonly Vector3 MiddleCellCentre = new Vector3(1.5f, 0, .5f);
    private static readonly WorkerPose Pose = new WorkerPose(WorkerAt, Eye, Vector3.UnitX);

    private static readonly IReadOnlyList<WorkerPigSample> NoPigs = Array.Empty<WorkerPigSample>();
    private static readonly IReadOnlyList<NoiseStimulus> Quiet = Array.Empty<NoiseStimulus>();

    private static DayPhaseClock Clock() => new DayPhaseClock(100, 100, 100, 100);

    private static IWorldQuery Open() => new GridWorldQuery(new[,] { { 0 }, { 0 }, { 0 } });
    private static IWorldQuery Walled() => new GridWorldQuery(new[,] { { 0 }, { -1 }, { 0 } });

    private static WorkerRuntimeSettings Settings(float catchRadius = 1.5f, decimal minAudible = 10m) =>
        new WorkerRuntimeSettings(suspicionTicks: 3, alertTicks: 5, sightDistance: 4, sightHalfAngleDegrees: 45,
            hearingRadius: 3, minAudibleNoise: minAudible, catchRadius: catchRadius);

    private static WorkerRuntimeStep Create(WorkerRuntimeSettings? settings = null) =>
        new WorkerRuntimeStep(settings ?? Settings(), Clock(), "feed", "inspect", "patrol", "clean", "idle");

    private static WorkerRuntimeTick At(long tick, long dayTicks) =>
        new WorkerRuntimeTick(tick, dayTicks, Clock().GetState(dayTicks).Phase);

    private static WorkerPigSample[] Pig(Vector3 position, int id = 1) => new[] { new WorkerPigSample(id, position) };

    private static (StageNoiseCounter Counter, StageNoiseReceipt Receipt, ActionNoiseBridge Bridge) Noise()
    {
        var counter = new StageNoiseCounter(50m);
        var receipt = new StageNoiseReceipt(counter);
        return (counter, receipt, new ActionNoiseBridge(receipt, 20m, 1.25m));
    }

    [Fact]
    public void NoStimulusFollowsScheduleOfEachDayPhase()
    {
        var step = Create();
        var expected = new[] { "feed", "inspect", "patrol", "clean", "idle" };
        for (int phase = 0; phase < expected.Length; phase++)
        {
            var r = step.Step(default, At(1000 + phase, phase * 100 + 7), Walled(), Pose, Pig(FarPig), Quiet);
            Assert.Equal(expected[phase], r.ScheduleGoalId);
            Assert.Equal((DayPhase)phase, r.Time.DayPhase);
            Assert.Equal(WorkerAlertPhase.Patrol, r.Phase);
            Assert.True(r.FollowsSchedule);
            Assert.Null(r.ReactionTarget);
            Assert.False(r.SeesPig);
            Assert.Null(r.HeardEventId);
            Assert.Equal(WorkerStimulusCause.None, r.Cause);
            Assert.False(r.IsCaught);
            Assert.Equal(default(WorkerRuntimeState), r.State);
        }
    }

    [Fact]
    public void NoiseWithoutDirectSightRaisesSuspicionAtSourceCell()
    {
        var (counter, receipt, bridge) = Noise();
        Assert.Equal(NoiseReceiptOutcome.Applied, bridge.Deliver("snout-1", MiddleCell, 7, hasBroadSnout: true));

        var r = Create().Step(default, At(7, 7), Walled(), Pose, Pig(FarPig), receipt.Stimuli);

        Assert.False(r.SeesPig);
        Assert.Null(r.SeenPigId);
        Assert.Equal("snout-1", r.HeardEventId);
        Assert.Equal(MiddleCellCentre, r.HeardPosition);
        Assert.Equal(WorkerStimulusCause.Noise, r.Cause);
        Assert.Equal(WorkerAlertPhase.Suspicion, r.Phase);
        Assert.Equal(MiddleCellCentre, r.ReactionTarget);
        Assert.False(r.FollowsSchedule);
        Assert.Equal("feed", r.ScheduleGoalId);
        Assert.Equal(3, r.State.RemainingTicks);
        Assert.False(r.IsCaught);
        Assert.Equal(25m, counter.Noise);
    }

    [Fact]
    public void DirectSightRaisesAlertAtPigAndWinsOverNoise()
    {
        var (_, receipt, bridge) = Noise();
        bridge.Deliver("snout-1", MiddleCell, 7, hasBroadSnout: false);

        var r = Create().Step(default, At(7, 7), Open(), Pose, Pig(FarPig, id: 4), receipt.Stimuli);

        Assert.True(r.SeesPig);
        Assert.Equal(4, r.SeenPigId);
        Assert.Equal(WorkerStimulusCause.Both, r.Cause);
        Assert.Equal(WorkerAlertPhase.Alert, r.Phase);
        Assert.Equal(FarPig, r.ReactionTarget);
        Assert.Equal(5, r.State.RemainingTicks);
        Assert.Equal(1, r.State.ContactEpisodes);
        Assert.True(r.State.InContact);
        Assert.False(r.IsCaught);

        var sightOnly = Create().Step(default, At(8, 8), Open(), Pose, Pig(FarPig, id: 4), receipt.Stimuli);
        Assert.Equal(WorkerStimulusCause.Sight, sightOnly.Cause);
        Assert.Null(sightOnly.HeardEventId);
    }

    [Fact]
    public void NoiseSustainsAlertWithoutMovingLastSeenTarget()
    {
        var (_, receipt, bridge) = Noise();
        var step = Create();
        var seen = step.Step(default, At(1, 1), Open(), Pose, Pig(FarPig), Quiet);
        var quiet = step.Step(seen.State, At(2, 2), Walled(), Pose, Pig(FarPig), Quiet);
        Assert.Equal(4, quiet.State.RemainingTicks);

        bridge.Deliver("snout-2", MiddleCell, 3, hasBroadSnout: false);
        var heard = step.Step(quiet.State, At(3, 3), Walled(), Pose, Pig(FarPig), receipt.Stimuli);

        Assert.Equal(WorkerAlertPhase.Alert, heard.Phase);
        Assert.Equal(FarPig, heard.ReactionTarget);
        Assert.Equal(5, heard.State.RemainingTicks);
        Assert.Equal(WorkerStimulusCause.Noise, heard.Cause);
    }

    [Fact]
    public void WithoutStimuliWorkerReturnsToScheduleThroughReset()
    {
        var step = Create();
        var r = step.Step(default, At(10, 10), Open(), Pose, Pig(FarPig), Quiet);
        Assert.Equal(WorkerAlertPhase.Alert, r.Phase);

        for (long t = 11; t <= 15; t++)
        {
            r = step.Step(r.State, At(t, t), Open(), Pose, NoPigs, Quiet);
            Assert.Equal("feed", r.ScheduleGoalId);
        }
        Assert.Equal(WorkerAlertPhase.Reset, r.Phase);
        Assert.True(r.FollowsSchedule);
        Assert.False(r.State.InContact);

        r = step.Step(r.State, At(16, 16), Open(), Pose, NoPigs, Quiet);
        Assert.Equal(WorkerAlertPhase.Reset, r.Phase);

        r = step.Step(r.State, At(17, 17), Open(), Pose, NoPigs, Quiet, reachedPatrolRoute: true);
        Assert.Equal(WorkerAlertPhase.Patrol, r.Phase);
        Assert.True(r.FollowsSchedule);
        Assert.Equal(1, r.State.ContactEpisodes);
    }

    [Fact]
    public void InaudibleReceiptsAreIgnored()
    {
        var (_, receipt, _) = Noise();
        receipt.Confirm("other-tick", MiddleCell, 6, 20m);
        receipt.Confirm("too-quiet", MiddleCell, 7, 5m);
        receipt.Confirm("too-far", new NoiseSourceCell(9, 9), 7, 40m);

        var r = Create().Step(default, At(7, 7), Walled(), Pose, NoPigs, receipt.Stimuli);

        Assert.Null(r.HeardEventId);
        Assert.Equal(WorkerAlertPhase.Patrol, r.Phase);
        Assert.Equal(WorkerStimulusCause.None, r.Cause);
    }

    [Fact]
    public void HearingIncludesMinimumNoiseAtHorizontalRadiusRegardlessOfHeight()
    {
        var elevated = new WorkerPose(WorkerAt + Vector3.UnitY, Eye + Vector3.UnitY, Vector3.UnitX);
        var (_, receipt, _) = Noise();
        receipt.Confirm("just-below", MiddleCell, 7, 9.99m);
        receipt.Confirm("outside", new NoiseSourceCell(1, 3), 7, 20m);
        var step = Create();
        var time = At(7, 7);
        Assert.Null(step.Step(default, time, Open(), elevated, NoPigs, receipt.Stimuli).HeardEventId);

        receipt.Confirm("at-limit", new NoiseSourceCell(0, 3), 7, 10m);
        var heard = step.Step(default, time, Open(), elevated, NoPigs, receipt.Stimuli);

        Assert.Equal("at-limit", heard.HeardEventId);
        Assert.Equal(WorkerAlertPhase.Suspicion, heard.Phase);
        Assert.Equal(new Vector3(.5f, 0, 3.5f), heard.ReactionTarget);
    }

    [Fact]
    public void LoudestThenNearestThenOrdinalReceiptIsHeard()
    {
        var (_, receipt, _) = Noise();
        receipt.Confirm("b-near", MiddleCell, 7, 20m);
        receipt.Confirm("a-far", new NoiseSourceCell(2, 0), 7, 20m);
        receipt.Confirm("c-loud-far", new NoiseSourceCell(2, 0), 8, 30m);
        receipt.Confirm("b-same", new NoiseSourceCell(2, 0), 8, 30m);
        var step = Create();

        Assert.Equal("b-near", step.Step(default, At(7, 7), Walled(), Pose, NoPigs, receipt.Stimuli).HeardEventId);
        Assert.Equal("b-same", step.Step(default, At(8, 8), Walled(), Pose, NoPigs, receipt.Stimuli).HeardEventId);
    }

    [Fact]
    public void NearestVisiblePigIsTheContact()
    {
        var pigs = new[] { new WorkerPigSample(1, FarPig), new WorkerPigSample(3, NearPig) };
        var r = Create(Settings(catchRadius: 0)).Step(default, At(1, 1), Open(), Pose, pigs, Quiet);
        Assert.Equal(3, r.SeenPigId);
        Assert.Equal(NearPig, r.ReactionTarget);
    }

    [Fact]
    public void EquidistantVisiblePigsUseLowerIdRegardlessOfInputOrder()
    {
        var lower = new WorkerPigSample(3, new Vector3(1.5f, .5f, .25f));
        var higher = new WorkerPigSample(9, new Vector3(1.5f, .5f, .75f));
        var step = Create();

        var a = step.Step(default, At(1, 1), Open(), Pose, new[] { higher, lower }, Quiet);
        var b = step.Step(default, At(1, 1), Open(), Pose, new[] { lower, higher }, Quiet);

        Assert.Equal(lower.PigId, a.SeenPigId);
        Assert.Equal(lower.PigId, a.CaughtPigId);
        Assert.Equal(lower.Position, a.ReactionTarget);
        Assert.Equal(a.SeenPigId, b.SeenPigId);
        Assert.Equal(a.CaughtPigId, b.CaughtPigId);
        Assert.Equal(a.State, b.State);
        Assert.Equal(a.Hash, b.Hash);
    }

    [Fact]
    public void BodyPointsDecideVisibility()
    {
        var hidden = new WorkerPigSample(1, FarPig, new[] { new Vector3(2.5f, .5f, .5f) });
        Assert.False(Create().Step(default, At(1, 1), Walled(), Pose, new[] { hidden }, Quiet).SeesPig);

        var peeking = new WorkerPigSample(1, FarPig, new List<Vector3> { new Vector3(2.5f, .5f, .5f), new Vector3(.9f, .5f, .5f) });
        Assert.True(Create().Step(default, At(1, 1), Walled(), Pose, new[] { peeking }, Quiet).SeesPig);
    }

    [Fact]
    public void AlertedWorkerCatchesSeenPigOnlyWithinCatchRadius()
    {
        var step = Create();
        var near = step.Step(default, At(1, 1), Open(), Pose, Pig(NearPig, id: 2), Quiet);
        Assert.True(near.IsCaught);
        Assert.Equal(2, near.CaughtPigId);

        Assert.False(step.Step(default, At(1, 1), Open(), Pose, Pig(FarPig, id: 2), Quiet).IsCaught);

        var (_, receipt, _) = Noise();
        receipt.Confirm("close-sound", new NoiseSourceCell(0, 0), 1, 20m);
        var heardOnly = step.Step(near.State, At(1, 1), Walled(), Pose, Pig(FarPig, id: 2), receipt.Stimuli);
        Assert.Equal(WorkerAlertPhase.Alert, heardOnly.Phase);
        Assert.False(heardOnly.IsCaught);
    }

    [Fact]
    public void ContactEpisodesCountOnlyNewContacts()
    {
        var step = Create();
        var r = step.Step(default, At(1, 1), Open(), Pose, Pig(FarPig), Quiet);
        r = step.Step(r.State, At(2, 2), Open(), Pose, Pig(FarPig), Quiet);
        r = step.Step(r.State, At(3, 3), Open(), Pose, Pig(FarPig), Quiet);
        Assert.Equal(1, r.State.ContactEpisodes);
        r = step.Step(r.State, At(4, 4), Walled(), Pose, Pig(FarPig), Quiet);
        r = step.Step(r.State, At(5, 5), Open(), Pose, Pig(FarPig), Quiet);
        Assert.Equal(2, r.State.ContactEpisodes);
    }

    [Fact]
    public void MatchesWorkerControllerOverMixedSequence()
    {
        var (_, receipt, bridge) = Noise();
        var controller = new WorkerController(
            new WorkerDutySchedule(Clock(), "feed", "inspect", "patrol", "clean", "idle"),
            new WorkerAlertState(3, 5), 4, 45);
        var step = Create();
        var state = default(WorkerRuntimeState);

        // (world open, pig present, noise this tick, reached route)
        var script = new (bool Open, bool Pig, bool Noise, bool Reached)[]
        {
            (false, true, true, false), (false, false, false, false), (true, true, false, false),
            (false, true, true, false), (false, false, false, false), (false, false, false, false),
            (false, false, false, false), (false, false, false, false), (false, false, false, false),
            (false, false, false, true), (false, false, true, false), (false, false, false, false),
            (false, false, false, false), (false, false, false, false), (false, false, false, true),
        };
        for (int i = 0; i < script.Length; i++)
        {
            long tick = 95 + i;
            var s = script[i];
            if (s.Noise) bridge.Deliver("n" + i, MiddleCell, (int)tick, hasBroadSnout: false);
            IWorldQuery world = s.Open ? Open() : Walled();

            var expected = controller.Step(tick, world, Eye, Vector3.UnitX,
                s.Pig ? new[] { FarPig } : Array.Empty<Vector3>(), FarPig,
                s.Noise ? MiddleCellCentre : (Vector3?)null, s.Reached);
            var actual = step.Step(state, At(tick, tick), world, Pose, s.Pig ? Pig(FarPig) : NoPigs,
                receipt.Stimuli, s.Reached);
            state = actual.State;

            Assert.Equal(expected.Phase, actual.Phase);
            Assert.Equal(expected.ReactionTarget, actual.ReactionTarget);
            Assert.Equal(expected.ScheduleGoalId, actual.ScheduleGoalId);
            Assert.Equal(expected.SeesPig, actual.SeesPig);
            Assert.Equal(controller.ContactEpisodes, actual.State.ContactEpisodes);
        }
        Assert.Equal(WorkerAlertPhase.Patrol, state.Phase);
    }

    [Fact]
    public void SameInputGivesSameResultAndHash()
    {
        var (_, receipt, bridge) = Noise();
        bridge.Deliver("snout-1", MiddleCell, 7, hasBroadSnout: true);
        var prior = new WorkerRuntimeState(WorkerAlertPhase.Suspicion, MiddleCellCentre, 2, false, 1);

        var a = Create().Step(prior, At(7, 107), Walled(), Pose, Pig(FarPig), receipt.Stimuli);
        var b = Create().Step(prior, At(7, 107), Walled(), Pose, Pig(FarPig), receipt.Stimuli);
        var step = Create();
        var c1 = step.Step(prior, At(7, 107), Walled(), Pose, Pig(FarPig), receipt.Stimuli);
        var c2 = step.Step(prior, At(7, 107), Walled(), Pose, Pig(FarPig), receipt.Stimuli);

        foreach (var other in new[] { b, c1, c2 })
        {
            Assert.Equal(a.Hash, other.Hash);
            Assert.Equal(a.State, other.State);
            Assert.Equal(a.ScheduleGoalId, other.ScheduleGoalId);
            Assert.Equal(a.HeardEventId, other.HeardEventId);
            Assert.Equal(a.Cause, other.Cause);
        }
        Assert.Equal("inspect", a.ScheduleGoalId);

        Assert.NotEqual(a.Hash, Create().Step(prior, At(8, 108), Walled(), Pose, Pig(FarPig), receipt.Stimuli).Hash);
        Assert.NotEqual(a.Hash, Create().Step(prior, At(7, 107), Open(), Pose, Pig(FarPig), receipt.Stimuli).Hash);
        Assert.NotEqual(a.Hash, Create().Step(default, At(7, 107), Walled(), Pose, Pig(FarPig), receipt.Stimuli).Hash);
        Assert.NotEqual(a.Hash, Create().Step(prior, At(7, 207), Walled(), Pose, Pig(FarPig), receipt.Stimuli).Hash);
    }

    [Fact]
    public void ReplayedSequenceGivesSameHashChain()
    {
        static List<ulong> Run()
        {
            var (_, receipt, bridge) = Noise();
            var step = Create();
            var state = default(WorkerRuntimeState);
            var hashes = new List<ulong>();
            for (long t = 0; t < 40; t++)
            {
                if (t % 7 == 3) bridge.Deliver("n" + t, MiddleCell, (int)t, hasBroadSnout: t % 2 == 0);
                IWorldQuery world = t % 11 < 2 ? Open() : Walled();
                var r = step.Step(state, At(t, t * 5), world, Pose, Pig(FarPig), receipt.Stimuli, t % 13 == 12);
                state = r.State;
                hashes.Add(r.Hash);
            }
            return hashes;
        }

        Assert.Equal(Run(), Run());
    }

    [Fact]
    public void StepDoesNotChangeDayVoteOrNoiseState()
    {
        var simTick = new SimTick(start: 50);
        var vote = new CoopVoteSession(simTick.Current);
        var hostClock = new HostDayClock(Clock(), simTick, voteSession: vote, initialElapsedDayTicks: 0);
        var (counter, receipt, bridge) = Noise();
        bridge.Deliver("snout-1", MiddleCell, 50, hasBroadSnout: true);
        counter.AddAlertness(2m);

        ulong clockHash = hostClock.ComputeHash();
        ulong noiseHash = counter.StateHash();
        int receipts = receipt.Stimuli.Count;
        var voteBefore = vote.GetSnapshot();

        var step = Create();
        var state = default(WorkerRuntimeState);
        for (int i = 0; i < 20; i++)
        {
            var time = new WorkerRuntimeTick(hostClock.TotalTicks, hostClock.ElapsedDayTicks, hostClock.Phase);
            state = step.Step(state, time, i % 2 == 0 ? Open() : Walled(), Pose, Pig(FarPig), receipt.Stimuli).State;
        }

        Assert.Equal(clockHash, hostClock.ComputeHash());
        Assert.Equal(50, hostClock.TotalTicks);
        Assert.Equal(0, hostClock.ElapsedDayTicks);
        Assert.Equal(voteBefore.RemainingCountdownTicks, vote.GetSnapshot().RemainingCountdownTicks);
        Assert.Equal(voteBefore.Status, vote.GetSnapshot().Status);
        Assert.Equal(noiseHash, counter.StateHash());
        Assert.Equal(2m, counter.Alertness);
        Assert.Equal(receipts, receipt.Stimuli.Count);
    }

    [Fact]
    public void RejectsMismatchedPhaseDuplicatePigsAndDefaultSettings()
    {
        var step = Create();
        Assert.Throws<ArgumentException>(() =>
            step.Step(default, new WorkerRuntimeTick(1, 150, DayPhase.Feeding), Open(), Pose, NoPigs, Quiet));
        Assert.Throws<ArgumentException>(() =>
            step.Step(default, At(1, 1), Open(), Pose,
                new[] { new WorkerPigSample(1, FarPig), new WorkerPigSample(1, NearPig) }, Quiet));
        Assert.Throws<ArgumentException>(() =>
            new WorkerRuntimeStep(default, Clock(), "feed", "inspect", "patrol", "clean", "idle"));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new WorkerRuntimeSettings(3, 5, 4, 45, 3, 0m, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => new WorkerRuntimeTick(-1, 0, DayPhase.Feeding));
    }

    [Fact]
    public void NegativeZeroTargetIsEqualHashesEquallyAndKeepsStepHash()
    {
        var pos = new WorkerRuntimeState(WorkerAlertPhase.Alert, new Vector3(1f, 0.5f, 0f), 5, true, 1);
        var neg = new WorkerRuntimeState(WorkerAlertPhase.Alert, new Vector3(1f, 0.5f, -0f), 5, true, 1);
        Assert.True(pos.Equals(neg));
        Assert.Equal(pos.GetHashCode(), neg.GetHashCode());
        Assert.Single(new HashSet<WorkerRuntimeState> { pos, neg });

        var step = Create();
        var a = step.Step(pos, At(9, 9), Walled(), Pose, NoPigs, Quiet);
        var b = step.Step(neg, At(9, 9), Walled(), Pose, NoPigs, Quiet);
        Assert.Equal(a.Hash, b.Hash);
    }
}
