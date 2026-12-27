#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json;
using NUnit.Framework;
using Sim.Core;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Unity.Collections;
using Unity.Netcode;
using Unity.Netcode.Transports.UTP;
using UnityEngine;
using UnityEngine.TestTools;
using Clock = System.Diagnostics.Stopwatch;
using Vector3 = System.Numerics.Vector3;

namespace Pig.Net.Tests
{
    public sealed class LoopbackGateTests
    {
        private LoopbackPeer _host;
        private LoopbackPeer _guest;
        private readonly List<string> _errors = new();

        [TestCase("--connect", "127.0.0.1")]
        [TestCase("--connect", "127.0.0.1:0")]
        [TestCase("--connect", "127.0.0.1:65536")]
        [TestCase("--connect", "127.0.0.1:abc")]
        [TestCase("--connect", "192.0.2.1:7901")]
        [TestCase("--port", "-1")]
        [TestCase("--port", "65536")]
        [TestCase("--port", "")]
        [TestCase("--lobby-key", " ")]
        [TestCase("--netprofile", "4")]
        [TestCase("--netprofile", "P4")]
        public void RejectInvalidArguments(string flag, string value)
        {
            var args = flag == "--lobby-key" ? new[] { flag, value } : new[] { "--lobby-key", "test", flag, value };
            Assert.Throws<ArgumentException>(() => new LoopbackTestApi(args));
        }

        [UnityTest]
        public IEnumerator HostPlacementsReachGuest()
        {
            yield return Connect("P0");
            var reserve = Enumerable.Range(0, 20)
                .Select(i => new SlotPlacement($"lane_{i:D2}", "module.lane", "greybox", i % 4)).ToArray();
            var candidates = reserve.Concat(reserve.Select(s =>
                new SlotPlacement(s.SlotId, s.ModuleId, "alternate", s.Rotation)));
            var generator = new LayoutGenerator("stage.test", new string('a', 64), candidates, reserve);
            var received = new Queue<LayoutDescriptor>();
            using var channel = new LayoutChannel(_guest.Manager, received.Enqueue);
            using var sha = SHA256.Create();
            var placements = new HashSet<string>();
            var transfers = new List<object>();
            string reports = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "..", "Reports"));
            Directory.CreateDirectory(reports);
            string path = Path.Combine(reports, "m2-transfers.json");
            File.WriteAllText(path, "[]");
            for (ulong seed = 1; seed <= 20; seed++)
            {
                var layout = generator.Generate(seed, new string('b', 64), _ => null,
                    seed % 2 == 0 ? 1 : (int?)null).Layout;
                // Synthetic transport fixture covers empty, rain, countermeasure and combined conditions.
                if (seed % 3 == 0)
                    layout = LayoutDescriptor.FromPlacements(seed, layout.StageId, layout.ContentVersion,
                        layout.GenerationContextHash, layout.Slots.ToArray(), layout.RainIntensity,
                        new[] { LayoutCondition.Countermeasure("countermeasure.welded_gap_v1", "lane_00") });
                placements.Add(string.Join(",", layout.Slots.Select(s => s.VariationId)));
                LayoutChannel.Send(_host.Manager, _guest.ControllerPeerId, layout);
                yield return Until(() => received.Count != 0);
                var guest = received.Dequeue();
                var hostBytes = layout.CanonicalBytes();
                var guestBytes = guest.CanonicalBytes();
                string expected = BitConverter.ToString(sha.ComputeHash(hostBytes)).Replace("-", "").ToLowerInvariant();
                string actual = BitConverter.ToString(sha.ComputeHash(guestBytes)).Replace("-", "").ToLowerInvariant();
                transfers.Add(new
                {
                    transferId = $"P0-{seed:D2}", deliveryStatus = "completed",
                    hostLayoutHash = expected, guestLayoutHash = actual,
                    host = Encoding.UTF8.GetString(hostBytes), guest = Encoding.UTF8.GetString(guestBytes)
                });
                File.WriteAllText(path, JsonConvert.SerializeObject(transfers));
                CollectionAssert.AreEqual(hostBytes, guestBytes);
                TestContext.WriteLine($"seed={seed} host={expected} guest={actual}");
                Assert.AreEqual(expected, actual, $"seed={seed}");
            }
            Assert.Greater(placements.Count, 1);
        }

        [UnityTest]
        public IEnumerator GuestRejectsUnsupportedConditionsAndAcceptsNextLayout()
        {
            yield return Connect("P0");
            var accepted = new List<ulong>();
            using var channel = new LayoutChannel(_guest.Manager, layout => accepted.Add(layout.RunSeed));
            LayoutDescriptor WithMeasure(ulong seed, string id, int? rain = null) =>
                LayoutDescriptor.FromPlacements(seed, "stage.test", new string('a', 64), new string('b', 64),
                    new[] { new SlotPlacement("lane_00", "module.lane", "greybox", 0) }, rain,
                    new[] { LayoutCondition.Countermeasure(id, "lane_00") });

            var peer = _guest.ControllerPeerId;
            LayoutChannel.Send(_host.Manager, peer, WithMeasure(1, "countermeasure.test"));
            LayoutChannel.Send(_host.Manager, peer, WithMeasure(2, "countermeasure.latch_splint_v1", 1));
            // The valid message on the same ordered channel bounds both rejections without a timeout guess.
            LayoutChannel.Send(_host.Manager, peer, WithMeasure(3, "countermeasure.welded_gap_v1", 1));
            yield return Until(() => accepted.Contains(3));
            CollectionAssert.AreEqual(new ulong[] { 3 }, accepted);
        }

        [UnityTest]
        public IEnumerator ClientStartsFromConnectWithoutPort()
        {
            var args = new[] { "--role", "client", "--connect", "127.0.0.1:7901", "--lobby-key", "fixture" };
            Assert.That(new LoopbackTestApi(args).Port, Is.EqualTo(7901));
            _host = LoopbackTestApi.StartFromArguments("--role", "host", "--port", "0", "--lobby-key", "fixture");
            args[3] = $"127.0.0.1:{_host.Port}";
            _guest = LoopbackTestApi.StartFromArguments(args);
            yield return Until(() => _guest.ControllerPeerId != 0 && _guest.LatestSnapshot != null);
            Assert.That(_guest.ControllerPeerId, Is.EqualTo(_host.ControllerPeerId));
        }

        [UnityTest]
        public IEnumerator WrongKeyCannotClaimExplicitPort()
        {
            var api = new LoopbackTestApi("--port", "0", "--lobby-key", "fixture");
            _host = api.StartHost();
            ushort port = _host.Port;
            _host.Dispose();
            yield return Until(() => _host.Manager == null);
            var retry = new LoopbackTestApi("--port", port.ToString(), "--lobby-key", "fixture");
            _host = retry.StartHost();
            Assert.That(_host.Port, Is.EqualTo(port));
            _guest = new LoopbackTestApi("--lobby-key", "other").StartClient(port);
            yield return Until(() => !_guest.Manager.IsListening);
            Assert.That(_host.ControllerPeerId, Is.Zero);
        }

        [UnityTest] public IEnumerator P1Connects() => Connect("P1");
        [UnityTest] public IEnumerator P3Connects() => Connect("P3");

        private IEnumerator Connect(string profile)
        {
            var api = new LoopbackTestApi("--netprofile", profile, "--lobby-key", Guid.NewGuid().ToString());
            var previous = UnityTransport.s_DriverConstructor;
            _host = api.StartHost();
            _guest = api.StartClient(_host.Port);
            Assert.That(UnityTransport.s_DriverConstructor, Is.SameAs(previous));
            yield return Until(() => _guest.ControllerPeerId != 0 && _guest.LatestSnapshot != null);
            Assert.That(_guest.LatestSnapshot.Pigs.Count, Is.EqualTo(2));
        }

        [UnityTest] public IEnumerator OwnerLosesFinalSnapshot() => LoseFinalSnapshot(MovementMode.Owner);
        [UnityTest] public IEnumerator PredictionLosesFinalSnapshot() => LoseFinalSnapshot(MovementMode.Prediction);

        private IEnumerator LoseFinalSnapshot(MovementMode mode)
        {
            var api = new LoopbackTestApi("--lobby-key", "fixture");
            _host = api.StartHost(mode);
            _guest = api.StartClient(_host.Port, mode);
            yield return Until(() => _guest.ControllerPeerId != 0 && _guest.LatestSnapshot != null);

            // Send a controlled pair ahead of the regular host ticks through the real NGO handler.
            long first = _guest.LatestSnapshot.Tick + 20;
            bool Move(long tick) => _guest.TrySendInput(new SimCommand(tick, LoopbackPeer.GuestPigId,
                (uint)tick, LoopbackPeer.MoveInputKind, 1));
            Assert.That(Move(first), Is.True);
            var target = _guest.LocalPosition;
            Assert.That(Move(first + 1), Is.True);
            var before = _guest.LocalPosition;
            var samples = new List<(long Tick, float Meters, Vector3 Position)>();
            var gaps = new List<float>();
            _guest.OwnerDivergence += (_, meters) => gaps.Add(meters);
            _guest.Reconciled += (tick, meters) =>
            {
                if (tick >= first) samples.Add((tick, meters, _guest.LocalPosition));
            };

            void Send(long tick, Vector3 position)
            {
                var pig = new PigSnapshot(LoopbackPeer.GuestPigId, position, Vector3.Zero, _guest.ControllerPeerId);
                var snapshot = new SimSnapshot(tick, new[] { _guest.LatestSnapshot.Pigs[0], pig });
                var payload = SimSnapshotSerializer.Serialize(snapshot);
                using var writer = new FastBufferWriter(payload.Length, Allocator.Temp);
                writer.WriteBytesSafe(payload);
                _host.Manager.CustomMessagingManager.SendNamedMessage("Pig.T1.KSnapshot", _guest.ControllerPeerId, writer);
            }

            Send(first, mode == MovementMode.Owner ? target - Vector3.UnitX : target);
            // Skip first + 1. Only the following snapshot can close the last command.
            Send(first + 2, before + Vector3.UnitX);
            Send(first + 3, before + Vector3.UnitX);
            yield return Until(() => _guest.LatestSnapshot.Tick >= first + 3);
            Assert.That(gaps, Is.EqualTo(mode == MovementMode.Owner ? new[] { 1f } : Array.Empty<float>()).Within(0.00001));
            Assert.That(samples.Select(s => s.Tick), Is.EqualTo(new[] { first, first + 2 }));
            Assert.That(samples[0].Position, Is.EqualTo(before));
            Assert.That(samples[0].Meters, Is.Zero);
            Assert.That(samples[1].Meters, Is.EqualTo(Vector3.Distance(before, samples[1].Position)).Within(0.00001));
            Assert.That(samples[1].Meters, Is.EqualTo(1f).Within(0.00001));
            Assert.That(samples.Count(s => s.Meters > 0.3f), Is.EqualTo(1));
        }

        [UnityTest, Timeout(120000)] public IEnumerator PredictionP2() => Measure(MovementMode.Prediction);
        [UnityTest, Timeout(120000)] public IEnumerator OwnerP2() => Measure(MovementMode.Owner);

        // Short reference traces for the GPU replay. Only the two full P2 minutes decide A/B.
        [UnityTest] public IEnumerator ReferenceP0() => Measure(MovementMode.Owner, LoopbackProfile.P0);
        [UnityTest] public IEnumerator ReferenceP1() => Measure(MovementMode.Owner, LoopbackProfile.P1);
        [UnityTest] public IEnumerator ReferenceP3() => Measure(MovementMode.Owner, LoopbackProfile.P3);

        private IEnumerator Measure(MovementMode mode, LoopbackProfile profile = LoopbackProfile.P2)
        {
            bool gate = profile == LoopbackProfile.P2;
            int commands = (gate ? 60 : 8) * SimTick.Hz;
            int lead = profile == LoopbackProfile.P3 ? 24 : 15;
            _errors.Clear();
            Application.logMessageReceived += RecordError;
            var key = Guid.NewGuid().ToString();
            var api = new LoopbackTestApi("--port", "0", "--lobby-key", key, "--netprofile", profile.ToString());
            var clock = Clock.StartNew();
            _host = api.StartHost(mode);
            ushort bound = _host.Port;
            _guest = api.StartClient(bound, mode);
            var hostPositions = new Dictionary<long, PigSnapshot>();
            void Capture() => hostPositions[_host.LatestSnapshot.Tick] = _host.LatestSnapshot.Pigs[0];
            _host.Manager.NetworkTickSystem.Tick += Capture;
            yield return Until(() => _guest.ControllerPeerId != 0 && _guest.TryGetRemotePosition(out _, out _));
            double connect = clock.Elapsed.TotalMilliseconds;
            Assert.That(_guest.LatestSnapshot.Pigs.Count, Is.EqualTo(2));

            var transport = _host.Manager.GetComponent<UnityTransport>();
            var start = transport.GetNetworkDriver().GetStatistics();
            var intervals = new List<long>();
            var errors = new List<float>();
            var corrections = new List<float>();
            var inputLog = new List<object>();
            var npcLog = new List<object>();
            var frames = new List<object>();
            var correctionLog = new List<object>();
            var ownerDivergenceLog = new List<object>();
            long first = 0, last = 0;
            var received = new HashSet<long>();
            _guest.SnapshotReceived += tick =>
            {
                if (first > 0 && tick >= first && tick < first + commands) received.Add(tick);
            };
            _guest.OwnerDivergence += (tick, meters) => ownerDivergenceLog.Add(new { tick, meters });
            _guest.Reconciled += (tick, meters) =>
            {
                // Reconciled stops once the pending queue drains, even if this is past the input window.
                if (first == 0 || tick < first) return;
                last = tick;
                corrections.Add(meters);
                correctionLog.Add(new { tick, meters });
            };

            // Run from the client's own network clock. The lead covers the round trip from
            // the latest received snapshot, without reading a future tick from the host.
            long previous = Clock.GetTimestamp();
            long started = previous;
            void Input()
            {
                if (intervals.Count >= commands) return;
                if (first == 0) first = _guest.LatestSnapshot.Tick + lead;
                long tick = first + intervals.Count;
                int direction = intervals.Count / SimTick.Hz % 2 == 0 ? 1 : -1;
                float before = _guest.LocalPosition.X;
                bool sent = _guest.TrySendInput(new SimCommand(tick, LoopbackPeer.GuestPigId, (uint)tick,
                    LoopbackPeer.MoveInputKind, direction));
                float dx = _guest.LocalPosition.X - before;
                if (!sent || _guest.LocalTick != tick || Math.Abs(dx - direction * SimTick.SecondsPerTick) > 0.00001)
                    _errors.Add($"input tick {tick}");
                inputLog.Add(new { tick, localTick = _guest.LocalTick, dx, x = _guest.LocalPosition.X });
                long now = Clock.GetTimestamp();
                intervals.Add(now - previous);
                previous = now;
            }
            _guest.Manager.NetworkTickSystem.Tick += Input;
            long displayed = 0;
            Vector3 prior = default;
            float jump = 0;
            float lastX = float.NaN;
            long lastDisplayed = 0;
            while (intervals.Count < commands || _guest.LatestSnapshot.Tick < first + commands)
            {
                Assert.That(clock.Elapsed.TotalSeconds, Is.LessThan(100));
                if (_guest.TryGetRemotePosition(out long tick, out var position) && tick > displayed)
                {
                    var host = hostPositions[tick].Position;
                    errors.Add(Vector3.Distance(position, host));
                    // Pig 1 moves only on X. Guard this invariant before exporting the scalar trace.
                    if (host.Y != 0 || host.Z != 0 || position.Y != 0 || position.Z != 0)
                        _errors.Add($"NPC left the X axis at {tick}");
                    float speed = hostPositions[tick].Velocity.Length();
                    if (speed != 3f) _errors.Add($"unexpected NPC speed at {tick}");
                    npcLog.Add(new { tick, speed, host = (double)host.X, guest = (double)position.X });
                    if (displayed != 0) jump = Math.Max(jump, Vector3.Distance(position, prior));
                    prior = position;
                    displayed = tick;
                }
                // Keep the last state until the next change, including corrections between input ticks.
                if (lastX != _guest.LocalPosition.X || displayed != lastDisplayed)
                {
                    lastX = _guest.LocalPosition.X;
                    lastDisplayed = displayed;
                    frames.Add(new { time = Clock.GetTimestamp() - started, x = lastX, npc = prior.X });
                }
                yield return null;
            }
            _guest.Manager.NetworkTickSystem.Tick -= Input;
            _host.Manager.NetworkTickSystem.Tick -= Capture;
            long elapsed = Clock.GetTimestamp() - started;
            var end = transport.GetNetworkDriver().GetStatistics();
            double seconds = (double)elapsed / Clock.Frequency;
            double outgoing = (end.TxTotalBytes - start.TxTotalBytes) / seconds;
            double incoming = (end.RxTotalBytes - start.RxTotalBytes) / seconds;
            ulong rtt = transport.GetCurrentRtt(_host.ControllerPeerId);
            var confirmed = _guest.LatestSnapshot.GetConfirmedInputTick(LoopbackPeer.GuestPigId);
            long disconnectStart = clock.ElapsedMilliseconds;
            _guest.Manager.Shutdown();
            yield return Until(() => _host.ControllerPeerId == 0 && !_guest.Manager.IsListening);
            long disconnect = clock.ElapsedMilliseconds - disconnectStart;
            Assert.That(errors.Count, Is.GreaterThan(commands / 2));
            Assert.That(displayed, Is.GreaterThanOrEqualTo(first + commands - 9));
            Assert.That(corrections.Count, Is.GreaterThan(commands / 2));
            Assert.That(last, Is.GreaterThanOrEqualTo(first + commands - 1));
            Assert.That(ownerDivergenceLog.Count > 0, Is.EqualTo(mode == MovementMode.Owner));
            float divergence = Percentile(errors, 95);
            float correction = Percentile(corrections, 95);
            int jerks = corrections.Count(value => value > 0.3f);
            // One unreliable snapshot per tick. Count late arrivals as delivered, even if
            // the replica has already discarded them for display.
            double loss = 1.0 - (double)received.Count / commands;
            var metrics = new
            {
                rtt_ms = rtt, packet_loss_ratio = loss, bytes_in_per_sec = incoming, bytes_out_per_sec = outgoing,
                divergence_p95_m = divergence, divergence_max_m = errors.Max(), relay = false, join_method = "ip",
                connect_attempts = 1, connect_outcome = "ok", connect_ms = connect, disconnect_ms = disconnect
            };
            var dir = Path.GetFullPath(Path.Combine(Application.dataPath, "../../Reports/C5.3"));
            Directory.CreateDirectory(dir);
            var path = Path.Combine(dir, $"{profile}-{mode}");
            var report = Report(api, bound, mode, metrics, intervals, previous - started);
            Assert.That(report, Does.Not.Contain(key));
            File.WriteAllText(path + ".json", report);
            File.WriteAllText(path + "-ticks.json", JsonConvert.SerializeObject(new
            {
                first, last, jump, correction, jerks, inputLog, correctionLog, ownerDivergenceLog,
                npcLog, frames, elapsed, txStart = start.TxTotalBytes, txEnd = end.TxTotalBytes
            }));
            Debug.Log($"C5.3 {profile} {mode} {JsonConvert.SerializeObject(metrics)} jump={jump} correction95={correction} jerks={jerks}");
            Assert.That(_errors, Is.Empty);
            if (!gate) yield break;
            Assert.That(confirmed ?? -1, Is.GreaterThan(first + commands - lead));
            Assert.That(rtt, Is.Positive);
            Assert.That(loss, Is.InRange(0.01, 0.10));
            Assert.That(divergence, Is.LessThanOrEqualTo(0.3f));
            Assert.That(errors.Max(), Is.LessThanOrEqualTo(1f));
            Assert.That(jump, Is.LessThanOrEqualTo(0.5f));
            Assert.That(correction, Is.LessThanOrEqualTo(0.1f));
            Assert.That(jerks, Is.LessThanOrEqualTo(1));
            Assert.That(incoming, Is.Positive);
            Assert.That(outgoing, Is.GreaterThan(0).And.LessThanOrEqualTo(32000));
        }

        private static T Percentile<T>(List<T> values, int percent) =>
            values.OrderBy(x => x).ElementAt((values.Count * percent + 99) / 100 - 1);

        private string Report(LoopbackTestApi api, ushort bound, MovementMode mode, object metrics,
            List<long> intervals, long elapsed)
        {
            double rate = intervals.Count * (double)Clock.Frequency / elapsed;
            var performance = new
            {
                p50_ms = 1000.0 * Percentile(intervals, 50) / Clock.Frequency,
                p95_ms = 1000.0 * Percentile(intervals, 95) / Clock.Frequency,
                ticks_per_sec = rate, realtime_factor = rate / SimTick.Hz
            };
            using var sha = SHA256.Create();
            var fixture = sha.ComputeHash(Encoding.UTF8.GetBytes("C5.3:2 pigs:3m/s:alternating x every 30 ticks:v1"));
            var run = new
            {
                seed = 61, repeat_index = 1, ticks = intervals.Count, outcome = _errors.Count == 0 ? "completed" : "error",
                route = new[] { api.Profile.ToString(), mode.ToString() }, state_hashes = Array.Empty<object>(), errors = _errors,
                tick_clock_ticks = intervals, elapsed_clock_ticks = elapsed, performance
            };
            return JsonConvert.SerializeObject(new
            {
                schema_version = 1,
                run = new
                {
                    mode = "game", contentVersion = BitConverter.ToString(fixture).Replace("-", "").ToLowerInvariant(),
                    gameVersion = Application.version, seeds = new[] { 61 }, jobs = 1, repeat = 1,
                    tick_hz = SimTick.Hz, pig_count = 2, clock_frequency_hz = Clock.Frequency,
                    runs = new[] { run }, performance
                },
                network = new { port = api.Port, bound_port = bound, lobby_key = api.LobbyHash, metrics }
            });
        }

        private void RecordError(string message, string stack, LogType type)
        {
            if (type is LogType.Exception or LogType.Error or LogType.Assert) _errors.Add(type.ToString());
        }

        private static IEnumerator Until(Func<bool> done)
        {
            double deadline = Time.realtimeSinceStartupAsDouble + 15;
            while (!done())
            {
                Assert.That(Time.realtimeSinceStartupAsDouble, Is.LessThan(deadline), "Loopback timeout");
                yield return null;
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            Application.logMessageReceived -= RecordError;
            _guest?.Dispose();
            _host?.Dispose();
            yield return Until(() => _guest?.Manager == null && _host?.Manager == null);
            _guest = _host = null;
        }
    }
}
#endif
