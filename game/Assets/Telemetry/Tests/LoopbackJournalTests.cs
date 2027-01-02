#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using NUnit.Framework;
using Pig.Net;
using Sim.Core.Snapshot;
using Unity.Collections;
using Unity.Netcode;
using UnityEngine;
using UnityEngine.TestTools;
using Object = UnityEngine.Object;

namespace Pig.Game.Telemetry.Tests
{
    public sealed class LoopbackJournalTests
    {
        private readonly List<LoopbackJournalEntry> _entries = new List<LoopbackJournalEntry>();
        private string _root;
        private string _key;

        [SetUp]
        public void SetUp()
        {
            _root = Path.Combine(Application.temporaryCachePath, Guid.NewGuid().ToString("N"));
            _key = Guid.NewGuid().ToString("D");
        }

        [UnityTest]
        public IEnumerator TestSessionStartsOnlyJournalPeersOnEnter()
        {
            LoopbackJournalEntry Launch(params string[] args)
            {
                using var automatic = LoopbackTestApi.StartFromArguments(args);
                Assert.That(automatic, Is.Null);
                var entry = Create(args);
                Assert.That(entry.Peer, Is.Null);
                entry.Enter(false);
                var peer = entry.Peer;
                Assert.That(peer, Is.Not.Null);
                entry.Enter(false);
                Assert.That(entry.Peer, Is.SameAs(peer));
                return entry;
            }

            var host = Launch("--role", "host", "--lobby-key", _key, "--test-session", "qa-01");
            var guest = Launch("--test-session", "qa-01", "--role", "client", "--lobby-key", _key,
                "--connect", $"127.0.0.1:{host.Peer.Port}");
            yield return Until(() => guest.Peer.LatestSnapshot != null && guest.Peer.ControllerPeerId != 0);
            Assert.That(guest.Peer.ControllerPeerId, Is.EqualTo(host.Peer.ControllerPeerId));
        }

        [UnityTest]
        public IEnumerator PressAndFirstPlayableSnapshotAreSeparateFromHostStartup()
        {
            var host = Host();
            host.Enter(true);
            yield return Until(() => host.Peer.LatestSnapshot?.Tick >= 3);
            AssertEvents("host", "session_created");
            long soloTick = host.Peer.LatestSnapshot.Tick;
            long published = 0;
            host.Peer.Manager.NetworkTickSystem.Tick += () =>
            {
                if (published == 0 && host.Peer.ControllerPeerId != 0)
                    published = host.Peer.LatestSnapshot.Tick;
            };

            var guest = Client(host.Peer.Port);
            guest.Enter(true);
            guest.Enter(true); // A second invocation while connecting must not create another attempt.
            AssertEvents("tester-02", "connect_attempt");
            long firstVisible = 0;
            yield return Until(() =>
            {
                if (guest.Peer.LatestSnapshot == null) return false;
                firstVisible = guest.Peer.LatestSnapshot.Tick;
                Assert.That(Rows("tester-02"), Has.Length.EqualTo(3));
                return true;
            });
            yield return Until(() => guest.Peer.LatestSnapshot.Tick > firstVisible + 2);

            var h = AssertEvents("host", "session_created", "players_joined", "net_play_started");
            var g = AssertEvents("tester-02", "connect_attempt", "connect_result", "net_play_started");
            Assert.That(h[1].playerCount, Is.EqualTo(2));
            Assert.That(h[2].tick, Is.EqualTo(published).And.GreaterThan(soloTick));
            Assert.That(g[2].tick, Is.InRange(published, firstVisible));
            Assert.That(g[0].tPressUtc, Is.EqualTo(g[0].tUtc));
            Assert.That(g[0].attemptId.Length, Is.InRange(1, 31));
            Assert.That(g[1].attemptId, Is.EqualTo(g[0].attemptId));
            Assert.That(g[2].attemptId, Is.EqualTo(g[0].attemptId));
            Assert.That(h[2].attemptId, Is.Not.EqualTo(g[0].attemptId));
            Assert.That(g[1].outcome, Is.EqualTo("ok"));
            Assert.That(g[1].reason, Is.EqualTo("connected"));
            Assert.That(g[1].connectMs, Is.GreaterThanOrEqualTo(0));
            Debug.Log($"T1 journal: host first published={published}, guest first received={g[2].tick}, first visible={firstVisible}");
        }

        [UnityTest]
        public IEnumerator TwoSnapshotsBeforeUpdateRecordOnlyTheFirstAndResetOnReconnect()
        {
            var host = Host();
            host.Enter(false);
            var guest = Client(host.Peer.Port);
            string previousAttempt = null;
            for (int attempt = 0; attempt < 2; attempt++)
            {
                guest.Enter(true);
                var peer = guest.Peer;
                long first = attempt == 0 ? 4 : 8;
                long latest = 0;
                long before = 0, after = 0;
                var received = new List<long>();
                var accepted = new List<long>();
                // Run after the entry's connect callback and before NGO can deliver another message.
                peer.Manager.OnClientConnectedCallback += id =>
                {
                    if (id != peer.Manager.LocalClientId) return;
                    peer.SnapshotReceived += received.Add;
                    peer.SnapshotAccepted += accepted.Add;
                    Deliver(peer, first - 1, controller: 0); // AI still controls the guest.
                    Deliver(peer, 0);
                    before = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    Deliver(peer, first);
                    after = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    Deliver(peer, first + 1);
                    Deliver(peer, first + 1); // Duplicate.
                    Deliver(peer, first); // Late datagram.
                    peer.SnapshotReceived -= received.Add;
                    peer.SnapshotAccepted -= accepted.Add;
                    latest = peer.LatestSnapshot.Tick;
                };
                yield return Until(() => latest != 0);
                Assert.That(received, Is.EqualTo(new[] { 0L, first, first + 1, first + 1, first }));
                Assert.That(accepted, Is.EqualTo(new[] { 0L, first, first + 1 }));
                Assert.That(latest, Is.EqualTo(first + 1));
                var rows = Rows("tester-02").Select(JsonUtility.FromJson<Row>).ToArray();
                Assert.That(rows, Has.Length.EqualTo(3 * (attempt + 1)));
                var start = rows.Last();
                Assert.That(start.@event, Is.EqualTo("net_play_started"));
                Assert.That(start.attemptId, Is.EqualTo(rows[3 * attempt].attemptId).And.Not.EqualTo(previousAttempt));
                Assert.That(start.tick, Is.EqualTo(first));
                Assert.That(DateTimeOffset.Parse(start.tUtc).ToUnixTimeMilliseconds(), Is.InRange(before, after));
                previousAttempt = start.attemptId;

                peer.Manager.Shutdown();
                yield return Until(() => guest.Peer == null && host.Peer.ControllerPeerId == 0);
            }
        }

        [UnityTest]
        public IEnumerator RefusedPressCannotStartPlayAndNextPressHasFreshId()
        {
            var host = Host();
            host.Enter(true);
            var occupant = Client(host.Peer.Port);
            occupant.Enter(false);
            yield return Until(() => occupant.Peer.LatestSnapshot != null);
            var guest = Client(host.Peer.Port);
            guest.Enter(true);
            yield return Until(() => guest.Peer == null);
            AssertEvents("tester-02", "connect_attempt");

            Object.Destroy(occupant.gameObject);
            yield return Until(() => host.Peer.ControllerPeerId == 0);
            guest.Enter(true);
            yield return Until(() => Rows("tester-02").Length == 4);
            var rows = AssertEvents("tester-02", "connect_attempt", "connect_attempt",
                "connect_result", "net_play_started");
            Assert.That(rows[1].attemptId, Is.Not.EqualTo(rows[0].attemptId));
            Assert.That(rows[3].attemptId, Is.EqualTo(rows[1].attemptId));
            AssertEvents("host", "session_created", "players_joined", "net_play_started", "players_joined");
        }

        [UnityTest]
        public IEnumerator DecliningOrRevokingRecordingDoesNotPreventPlay()
        {
            var host = Host();
            host.Enter(false);
            Assert.That(Directory.Exists(_root), Is.False);
            var guest = Client(host.Peer.Port);
            guest.Enter(true);
            guest.StopRecording();
            yield return Until(() => guest.Peer.LatestSnapshot != null);
            Assert.That(guest.Recording, Is.False);
            Assert.That(File.Exists(JournalPath("host")), Is.False);
            AssertEvents("tester-02", "connect_attempt");
            using var exclusive = File.Open(JournalPath("tester-02"), FileMode.Open, FileAccess.Read, FileShare.None);
        }

        [UnityTest]
        public IEnumerator UnwritableJournalDoesNotBlockTheConnection()
        {
            var host = Host();
            host.Enter(false);
            Directory.CreateDirectory(_root);
            File.WriteAllText(Path.Combine(_root, "SessionJournals"), "");
            var guest = Client(host.Peer.Port);
            LogAssert.Expect(LogType.Warning, "T1: local session journal unavailable.");
            guest.Enter(true);
            yield return Until(() => guest.Peer.LatestSnapshot != null);
            Assert.That(guest.Recording, Is.False);
            Assert.That(File.Exists(JournalPath("tester-02")), Is.False);
        }

        [Test]
        public void UnassignedOrInvalidLaunchDoesNotCreateFiles()
        {
            Assert.That(LoopbackJournalEntry.Create(Array.Empty<string>(), _root), Is.Null);
            foreach (var args in new[]
            {
                new[] { "--test-session", "../invalid", "--role", "host", "--lobby-key", _key },
                new[] { "--test-session", "qa-01", "--role", "client", "--lobby-key", _key,
                    "--connect", "127.0.0.1:4000", "--tester-slot", "host" },
                new[] { "--test-session", "qa-01", "--role", "host", "--lobby-key", _key,
                    "--test-session", "qa-02" }
            })
            {
                LogAssert.Expect(LogType.Warning, "T1: invalid test session arguments.");
                Assert.That(LoopbackJournalEntry.Create(args, _root), Is.Null);
            }
            Assert.That(Directory.Exists(_root), Is.False);
        }

        private static void Deliver(LoopbackPeer peer, long tick, ulong? controller = null)
        {
            var snapshot = new SimSnapshot(tick, new[]
            {
                new PigSnapshot(1, default, default, 0),
                new PigSnapshot(LoopbackPeer.GuestPigId, default, default, controller ?? peer.Manager.LocalClientId)
            });
            using var reader = new FastBufferReader(SimSnapshotSerializer.Serialize(snapshot), Allocator.Temp);
            peer.Replication.ReceiveSnapshot(NetworkManager.ServerClientId, reader);
        }

        private LoopbackJournalEntry Host() =>
            Create("--test-session", "qa-01", "--role", "host", "--lobby-key", _key, "--port", "0");

        private LoopbackJournalEntry Client(ushort port) =>
            Create("--test-session", "qa-01", "--role", "client", "--lobby-key", _key,
                "--connect", $"127.0.0.1:{port}", "--tester-slot", "tester-02");

        private LoopbackJournalEntry Create(params string[] args)
        {
            var entry = LoopbackJournalEntry.Create(args, _root);
            Assert.That(entry, Is.Not.Null);
            _entries.Add(entry);
            return entry;
        }

        private string JournalPath(string slot) => Path.Combine(_root, "SessionJournals", $"qa-01-{slot}.jsonl");

        private string[] Rows(string slot)
        {
            using var stream = File.Open(JournalPath(slot), FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            using var reader = new StreamReader(stream);
            return reader.ReadToEnd().Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries);
        }

        private Row[] AssertEvents(string slot, params string[] names)
        {
            var lines = Rows(slot);
            var rows = lines.Select(JsonUtility.FromJson<Row>).ToArray();
            Assert.That(rows.Select(r => r.@event), Is.EqualTo(names));
            foreach (var row in rows)
            {
                Assert.That(row.testSessionId, Is.EqualTo("qa-01"));
                Assert.That(row.testerSlot, Is.EqualTo(slot));
                Assert.That(row.gameVersion, Is.EqualTo(Application.version));
                Assert.That(row.joinMode, Is.EqualTo("direct"));
                Assert.That(row.joinMethod, Is.EqualTo("ip"));
            }
            foreach (string line in lines)
                Assert.That(line, Does.Not.Contain(_key).And.Not.Contain("127.0.0.1").And.Not.Contain(_root));
            return rows;
        }

        [Serializable]
        private sealed class Row
        {
            public string @event = "", testSessionId = "", testerSlot = "", gameVersion = "", tUtc = "";
            public string joinMode = "", joinMethod = "", attemptId = "", tPressUtc = "", outcome = "", reason = "";
            public long tick = 0, connectMs = -1;
            public int playerCount = 0;
        }

        private static IEnumerator Until(Func<bool> done)
        {
            double deadline = Time.realtimeSinceStartupAsDouble + 10;
            while (!done())
            {
                Assert.That(Time.realtimeSinceStartupAsDouble, Is.LessThan(deadline), "T1 condition timed out");
                yield return null;
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            var peers = new List<LoopbackPeer>();
            foreach (var entry in _entries)
            {
                if (entry == null) continue;
                if (entry.Peer != null) peers.Add(entry.Peer);
                Object.Destroy(entry.gameObject);
            }
            _entries.Clear();
            yield return null;
            yield return Until(() => peers.All(p => p.Manager == null));
            if (Directory.Exists(_root)) Directory.Delete(_root, true);
        }
    }
}
#endif
