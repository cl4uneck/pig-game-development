#if UNITY_EDITOR
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json;
using NUnit.Framework;
using Pig.Net;
using Sim.Core;
using Sim.Core.Snapshot;
using UnityEngine;
using UnityEngine.TestTools;
using Clock = System.Diagnostics.Stopwatch;

namespace Pig.Skeleton
{
    public sealed class SkeletonTests
    {
        private LoopbackPeer _host;
        private LoopbackPeer _client;
        private Unity.Netcode.NetworkTickSystem _captureTicks;
        private Action _capture;

        private void AttachCapture(Unity.Netcode.NetworkTickSystem ticks, Action capture)
        {
            _captureTicks = ticks;
            _capture = capture;
            _captureTicks.Tick += _capture;
        }

        private void DetachCapture()
        {
            if (_captureTicks != null && _capture != null)
                _captureTicks.Tick -= _capture;
            _capture = null;
            _captureTicks = null;
        }

        private void Capture(Dictionary<long, ISimSnapshot> states, Dictionary<long, long> published)
        {
            var state = _host?.LatestSnapshot;
            if (state == null) return;
            published[state.Tick] = Clock.GetTimestamp();
            states[state.Tick] = state;
        }

        [UnityTest]
        public IEnumerator CaptureIsDetachedBeforeShutdown()
        {
            var ticks = new Unity.Netcode.NetworkTickSystem(SimTick.Hz, 0, 0);
            var states = new Dictionary<long, ISimSnapshot>();
            var published = new Dictionary<long, long>();
            int calls = 0;
            AttachCapture(ticks, () =>
            {
                calls++;
                Capture(states, published);
            });

            double first = 1.5 * SimTick.SecondsPerTick;
            ticks.UpdateTick(first, first);
            Assert.That(calls, Is.EqualTo(1));
            Assert.That(states, Is.Empty);
            Assert.That(published, Is.Empty);

            yield return TearDown();
            double next = first + SimTick.SecondsPerTick;
            ticks.UpdateTick(next, next);
            Assert.That(calls, Is.EqualTo(1));
            Assert.DoesNotThrow(DetachCapture);
        }

        [UnityTest]
        public IEnumerator TwoPigs()
        {
            var api = new LoopbackTestApi("--lobby-key", Guid.NewGuid().ToString(), "--port", "0");
            _host = api.StartHost();
            var states = new Dictionary<long, ISimSnapshot>();
            var published = new Dictionary<long, long>();
            var received = new Dictionary<long, long>();
            AttachCapture(_host.Manager.NetworkTickSystem, () => Capture(states, published));
            _client = api.StartClient(_host.Port);
            _client.SnapshotReceived += tick => received[tick] = Clock.GetTimestamp();
            yield return Until(() => _client.ControllerPeerId != 0 && _client.LatestSnapshot != null);

            var initial = _client.LatestSnapshot;
            long input = initial.Tick + 15;
            Assert.That(_client.TrySendInput(new SimCommand(input, LoopbackPeer.GuestPigId,
                (uint)input, LoopbackPeer.MoveInputKind, 1)), Is.True);
            yield return Until(() => _client.LatestSnapshot.Tick >= input);
            var replica = _client.LatestSnapshot;
            var authority = states[replica.Tick];
            Assert.That(replica, Is.Not.SameAs(authority));
            Assert.That(replica.Pigs.Count, Is.EqualTo(2));
            Assert.That(replica.GetConfirmedInputTick(LoopbackPeer.GuestPigId), Is.EqualTo(input));
            Assert.That(replica.Pigs[0].Position.X, Is.GreaterThan(initial.Pigs[0].Position.X));
            Assert.That(replica.Pigs[1].Position.X - initial.Pigs[1].Position.X,
                Is.EqualTo(SimTick.SecondsPerTick).Within(0.0001));

            var dir = Path.GetFullPath(Path.Combine(Application.dataPath, "../../Reports/C6"));
            Directory.CreateDirectory(dir);
            var hostHash = WriteState("host", authority, published);
            var clientHash = WriteState("client", replica, received);
            Assert.That(clientHash, Is.EqualTo(hostHash));

            string WriteState(string role, ISimSnapshot state, Dictionary<long, long> timestamps)
            {
                // Checkpoints are relative to the measured window. Preserve the absolute world
                // tick in route so equal offsets in different windows cannot pass the pair check.
                int ticks = checked((int)(state.Tick - initial.Tick));
                var samples = new long[ticks];
                for (int i = 0; i < ticks; i++)
                {
                    long t = initial.Tick + i;
                    Assert.That(timestamps.ContainsKey(t), Is.True, $"{role} missing P0 tick {t}");
                    Assert.That(timestamps.ContainsKey(t + 1), Is.True, $"{role} missing P0 tick {t + 1}");
                    samples[i] = timestamps[t + 1] - timestamps[t];
                }
                long elapsed = samples.Sum();
                var sorted = samples.OrderBy(x => x).ToArray();
                double Ms(int p) => sorted[(ticks * p + 99) / 100 - 1] * 1000.0 / Clock.Frequency;
                double rate = ticks * (double)Clock.Frequency / elapsed;
                var performance = new { p50_ms = Ms(50), p95_ms = Ms(95),
                    ticks_per_sec = rate, realtime_factor = rate / SimTick.Hz };
                var hash = state.ComputeWorldHash().ToString("x16", CultureInfo.InvariantCulture);
                var run = new
                {
                    seed = 63, repeat_index = 1, ticks, outcome = "completed", errors = Array.Empty<string>(),
                    route = new[] { "C6", role, state.Tick.ToString(CultureInfo.InvariantCulture) },
                    state_hashes = new[] { new { tick = ticks, hash } },
                    tick_clock_ticks = samples, elapsed_clock_ticks = elapsed, performance
                };
                using var sha = SHA256.Create();
                var fixture = sha.ComputeHash(Encoding.UTF8.GetBytes("C6:P0:2 pigs:guest +X at offset 15:v1"));
                var report = new
                {
                    schema_version = 1,
                    run = new
                    {
                        mode = "game", contentVersion = BitConverter.ToString(fixture).Replace("-", "").ToLowerInvariant(),
                        gameVersion = Application.version, seeds = new[] { 63 }, jobs = 1, repeat = 1,
                        tick_hz = SimTick.Hz, pig_count = state.Pigs.Count, clock_frequency_hz = Clock.Frequency,
                        runs = new[] { run }, performance
                    },
                    network = new { port = api.Port, bound_port = _host.Port, lobby_key = api.LobbyHash, metrics = (object)null }
                };
                File.WriteAllText(Path.Combine(dir, role + ".json"), JsonConvert.SerializeObject(report, Formatting.Indented));
                return hash;
            }
        }

        private static IEnumerator Until(Func<bool> done)
        {
            var clock = Clock.StartNew();
            while (!done())
            {
                Assert.That(clock.Elapsed.TotalSeconds, Is.LessThan(15), "C6 loopback timeout");
                yield return null;
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            // NGO can still tick after Dispose clears the replica's latest snapshot.
            DetachCapture();
            _client?.Dispose();
            _host?.Dispose();
            yield return Until(() => _client?.Manager == null && _host?.Manager == null);
            _client = null;
            _host = null;
        }
    }
}
#endif
