#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using NUnit.Framework;
using Sim.Core;
using Sim.Core.Herd;
using Sim.Core.Snapshot;
using Unity.Netcode.Transports.UTP;
using UnityEngine;
using UnityEngine.TestTools;
using Clock = System.Diagnostics.Stopwatch;
using Vector3 = System.Numerics.Vector3;

namespace Pig.Net.Tests
{
    public sealed class HerdProbeGateTests
    {
        private HerdProbePeer _host, _guest;
        private readonly List<string> _errors = new();

        private void Record(string message, string stack, LogType type)
        {
            if (type is LogType.Exception or LogType.Error or LogType.Assert) _errors.Add(type.ToString());
        }

        [UnityTest]
        public IEnumerator SamplingRecoversAfterHistoryEviction()
        {
            var key = Guid.NewGuid();
            _host = new HerdProbePeer(key, LoopbackProfile.P0);
            _guest = new HerdProbePeer(key, LoopbackProfile.P0, _host.Port);
            var positions = new Vector3[HerdProbeWorld.Npcs];
            long before = 0;
            yield return Until(() => _guest.TrySampleNpcs(positions, out before));
            // Keep receiving snapshots without rendering for longer than the entire buffer.
            yield return Until(() => _guest.Latest.Tick >= before + 2 * SimTick.Hz);
            Assert.That(_guest.TrySampleNpcs(positions, out long resumed), Is.True);
            Assert.That(resumed, Is.GreaterThan(before + 3));
            Assert.That(_guest.TrySampleNpcs(positions, out long next), Is.True);
            Assert.That(next, Is.InRange(resumed + 1, resumed + 3));
        }

        private static bool CoversSession(List<long> ticks, long start, long end, int commands)
        {
            // Allow up to half a second between samples. At shutdown allow the
            // three-tick interpolation delay plus one catch-up step.
            if (ticks.Count <= commands / 2 || end - ticks[^1] > 6) return false;
            long previous = start - 3;
            foreach (long tick in ticks)
            {
                if (tick - previous > SimTick.Hz / 2) return false;
                previous = tick;
            }
            return true;
        }

        [Test]
        public void SamplingRejectsStallAfterMajority()
        {
            var ticks = Enumerable.Range(1, 101).Select(i => (long)i).ToList();
            Assert.That(CoversSession(ticks, 0, 180, 180), Is.False);
            ticks.Add(177);
            Assert.That(CoversSession(ticks, 0, 180, 180), Is.False);
        }

        [UnityTest, Timeout(1050000)]
        public IEnumerator P2HerdPredictionAndReliableVote()
        {
            int minutes = Environment.GetEnvironmentVariable("PIG_HERD_SOAK") == "1" ? 15 : 1;
            int commands = minutes * 60 * SimTick.Hz;
            _errors.Clear();
            Application.logMessageReceived += Record;
            var key = Guid.NewGuid();
            _host = new HerdProbePeer(key, LoopbackProfile.P2);
            _guest = new HerdProbePeer(key, LoopbackProfile.P2, _host.Port);
            var history = new ISimSnapshot[SimTick.Hz * 2];
            _host.Frame += frame => history[frame.Tick % history.Length] = frame;
            yield return Until(() => _guest.Latest != null && _guest.Vote.Status == VoteStatus.Active);
            Assert.That(_guest.Latest.Pigs.Count, Is.EqualTo(32));
            Assert.That(_guest.Latest.Pigs.Count(p => p.ControllerPeerId == 0), Is.EqualTo(30));
            Assert.That(_guest.Vote.EligibleCount, Is.EqualTo(2));
            var transport = _host.Manager.GetComponent<UnityTransport>();
            var start = transport.GetNetworkDriver().GetStatistics();
            var timer = Clock.StartNew();
            var inputs = new List<object>();
            var corrections = new List<(long tick, float meters)>();
            var errors = new List<float>();
            var prior = new Vector3[30];
            var samples = new List<object>();
            var votes = new List<object>();
            bool vetoed = false, unanimous = false;
            _guest.VoteReceived += vote =>
            {
                votes.Add(new { vote.Status, vote.YesCount, vote.NoCount, vote.RemainingCountdownTicks });
                if (vote.NoCount == 1 && vote.CountdownMode == VoteCountdownMode.None) vetoed = true;
                if (vote.YesCount == 2 && vote.CountdownMode == VoteCountdownMode.Unanimous) unanimous = true;
            };
            _guest.CastVote(VoteChoice.No);
            // Local NGO tick callbacks can drift against server time over a long run.
            // Keep a fixed input lead on the last *received* tick and fill gaps after packet loss.
            const int lead = 15;
            long first = _guest.Latest.Tick + lead;
            long final = first + commands - 1;
            _guest.Reconciled += (tick, meters) =>
            {
                if (tick >= first) corrections.Add((tick, meters));
            };
            void Input()
            {
                long tick = first + inputs.Count;
                var move = HerdProbeBot.Move(2, tick);
                float before = _guest.LocalPosition.X;
                bool sent = _guest.TrySendInput(move);
                float dx = _guest.LocalPosition.X - before;
                inputs.Add(new { tick, localTick = _guest.LocalTick, baseTick = _guest.Latest.Tick, dx, move.Arg0, sent });
                if (!sent || tick != _guest.LocalTick || Math.Abs(dx - move.Arg0 * SimTick.SecondsPerTick) > .00001)
                    _errors.Add($"input {tick}");
            }
            var displayedTicks = new List<long>();
            long startTick = _guest.Latest.Tick;
            long displayed = 0;
            float jump = 0, speed = 0;
            bool accepted = false;
            var positions = new Vector3[30];
            while (inputs.Count < commands || _guest.Latest.Tick < final)
            {
                Assert.That(timer.Elapsed.TotalSeconds, Is.LessThan(minutes * 60 + 30));
                while (inputs.Count < commands && first + inputs.Count <= _guest.Latest.Tick + lead)
                    Input();
                if (vetoed && !accepted)
                {
                    _guest.CastVote(VoteChoice.Yes);
                    accepted = true;
                }
                if (_guest.TrySampleNpcs(positions, out long tick) && tick > displayed)
                {
                    var host = history[tick % history.Length];
                    Assert.That(host.Tick, Is.EqualTo(tick));
                    var distances = new float[30];
                    for (int i = 0; i < 30; ++i)
                    {
                        var npc = host.Pigs[i + 2];
                        speed = Math.Max(speed, npc.Velocity.Length());
                        distances[i] = Vector3.Distance(npc.Position, positions[i]);
                        if (displayed != 0) jump = Math.Max(jump, Vector3.Distance(positions[i], prior[i]));
                        prior[i] = positions[i];
                    }
                    samples.Add(new { tick, distances });
                    errors.AddRange(distances);
                    displayedTicks.Add(tick);
                    displayed = tick;
                }
                yield return null;
            }
            long endTick = _guest.Latest.Tick;
            var end = transport.GetNetworkDriver().GetStatistics();
            double seconds = timer.Elapsed.TotalSeconds;
            var tx = end.TxTotalBytes - start.TxTotalBytes;
            var ack = _guest.Latest.GetConfirmedInputTick(2);
            var status = _guest.Vote.Status;
            var rtt = transport.GetCurrentRtt(_guest.Manager.LocalClientId);
            _guest.Dispose();
            yield return Until(() => _guest.Manager == null && _host.GuestId == 0);
            _host.Dispose();
            yield return Until(() => _host.Manager == null);
            var jerks = corrections.Where(c => c.meters > .3f).Select(c => c.tick).ToList();
            var metrics = new
            {
                minutes, seconds, commands, vetoed, unanimous, status, npc_samples = errors.Count, speed, jump, ack, rtt,
                divergence_p95_m = P95(errors), divergence_max_m = errors.Max(),
                correction_p95_m = P95(corrections.Select(c => c.meters)), jerks = jerks.Count,
                tx, bytes_out_per_sec = tx / seconds, errors = _errors
            };
            var dir = Path.GetFullPath(Path.Combine(Application.dataPath, "../../Reports/2.1.2"));
            Directory.CreateDirectory(dir);
            File.WriteAllText(Path.Combine(dir, "P2.json"), JsonConvert.SerializeObject(metrics));
            File.WriteAllText(Path.Combine(dir, "P2-ticks.json"), JsonConvert.SerializeObject(new
            {
                startTick, endTick, inputs, samples, votes, corrections = corrections.Select(c => new { c.tick, c.meters })
            }));
            Debug.Log($"2.1.2 P2 {JsonConvert.SerializeObject(metrics)}");
            Assert.That(_errors, Is.Empty);
            Assert.That(vetoed && unanimous && status == VoteStatus.Passed, Is.True);
            Assert.That(CoversSession(displayedTicks, startTick, endTick, commands), Is.True);
            Assert.That(speed, Is.InRange(2.9f, 3.0001f));
            Assert.That(metrics.divergence_p95_m, Is.LessThanOrEqualTo(.3f));
            Assert.That(metrics.divergence_max_m, Is.LessThanOrEqualTo(1f));
            Assert.That(jump, Is.LessThanOrEqualTo(.5f));
            Assert.That(ack ?? -1, Is.GreaterThan(final - 15));
            Assert.That(corrections.Count, Is.GreaterThan(commands / 2));
            Assert.That(corrections.Last().tick, Is.GreaterThanOrEqualTo(final));
            Assert.That(metrics.correction_p95_m, Is.LessThanOrEqualTo(.1f));
            for (int i = 1; i < jerks.Count; i++)
                Assert.That(jerks[i] - jerks[i - 1], Is.GreaterThanOrEqualTo(60 * SimTick.Hz));
            Assert.That(metrics.bytes_out_per_sec, Is.GreaterThan(0).And.LessThanOrEqualTo(32000));
        }

        private static float P95(IEnumerable<float> samples)
        {
            var sorted = samples.OrderBy(x => x).ToArray();
            return sorted[(sorted.Length * 95 + 99) / 100 - 1];
        }

        private static IEnumerator Until(Func<bool> done)
        {
            var timer = Clock.StartNew();
            while (!done())
            {
                Assert.That(timer.Elapsed.TotalSeconds, Is.LessThan(15));
                yield return null;
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            Application.logMessageReceived -= Record;
            _guest?.Dispose();
            _host?.Dispose();
            yield return Until(() => _guest?.Manager == null && _host?.Manager == null);
        }
    }
}
#endif
