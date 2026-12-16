using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using Sim.Core;
using Sim.Core.Snapshot;
using Unity.Netcode;
using UnityEngine;
using UnityEngine.TestTools;

namespace Pig.Net.Tests
{
    public sealed class LoopbackPeerTests
    {
        private LoopbackPeer _host;
        private readonly List<LoopbackPeer> _guests = new List<LoopbackPeer>();

        [UnityTest]
        public IEnumerator AdmissionAloneDoesNotGiveTheGuestAPig()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            var guest = LoopbackPeer.StartClient(key, _host.Port);
            _guests.Add(guest);
            yield return Until(() => guest.Manager.IsConnectedClient, "Guest not admitted");
            long tick = _host.LatestSnapshot?.Tick ?? 0;
            yield return Until(() => _host.LatestSnapshot?.Tick >= tick + 5, "Host did not advance");
            Assert.That(_host.ControllerPeerId, Is.Zero, "A new guest has not chosen a sibling yet");
            Assert.That(_host.LatestSnapshot.Pigs.All(p => p.ControllerPeerId == 0), Is.True);
        }

        [UnityTest]
        public IEnumerator ChoiceRoutesInputAndResumeRestoresTheSameSibling()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            var guest = LoopbackPeer.StartClient(key, _host.Port);
            _guests.Add(guest);
            yield return Until(() => guest.ChoiceDeadline.HasValue, "No sibling offer");
            Assert.That(guest.TryChooseSibling(3), Is.False);
            Assert.That(guest.TryChooseSibling(1), Is.True);
            Assert.That(guest.TryChooseSibling(2), Is.False);
            yield return Until(() => guest.LatestSnapshot != null, "Choice not replicated");
            Assert.That(guest.ControlledPigId, Is.EqualTo(1));
            long tick = guest.LatestSnapshot.Tick + 10;
            Assert.That(guest.TrySendInput(new SimCommand(tick, 2, 1, LoopbackPeer.MoveInputKind, 1)), Is.False);
            Assert.That(guest.TrySendInput(new SimCommand(tick, 1, 1, LoopbackPeer.MoveInputKind, -1)), Is.True);
            yield return Until(() => guest.LatestSnapshot.GetConfirmedInputTick(1) == tick, "Input not applied");
            Guid ticket = guest.ReturnTicket;
            Assert.That(ticket, Is.Not.EqualTo(Guid.Empty));
            guest.Manager.Shutdown();
            yield return Until(() => _host.LatestSnapshot.Pigs[0].ControllerPeerId == 0, "AI not restored");
            Assert.That(_host.LatestSnapshot.GetConfirmedInputTick(1), Is.Null);
            Assert.That(_host.LatestSnapshot.Pigs[0].Velocity.X, Is.EqualTo(3f));
            var next = LoopbackPeer.StartClient(key, _host.Port, returnTicket: ticket);
            _guests.Add(next);
            yield return Until(() => next.LatestSnapshot != null, "Resume required another choice");
            Assert.That(next.ControlledPigId, Is.EqualTo(1));
            Assert.That(next.ReturnTicket, Is.Not.EqualTo(ticket));
        }

        [UnityTest, Timeout(40000)]
        public IEnumerator SilentGuestGetsNearestSiblingAtTwentySeconds()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            long assigned = 0;
            void Observe()
            {
                if (assigned == 0 && _host.ControllerPeerId != 0) assigned = _host.LatestSnapshot.Tick;
            }
            _host.Manager.NetworkTickSystem.Tick += Observe;
            var guest = LoopbackPeer.StartClient(key, _host.Port);
            _guests.Add(guest);
            yield return Until(() => guest.ChoiceDeadline.HasValue, "No choice deadline");
            long deadline = guest.ChoiceDeadline.Value;
            Assert.That(deadline - (_host.LatestSnapshot?.Tick ?? 0), Is.InRange(19L * SimTick.Hz, 20L * SimTick.Hz));
            yield return Until(() => guest.LatestSnapshot != null, "No automatic choice", 30);
            _host.Manager.NetworkTickSystem.Tick -= Observe;
            Assert.That(assigned, Is.EqualTo(deadline + 1));
            Assert.That(guest.ControlledPigId, Is.EqualTo(2));
        }

        [UnityTest]
        public IEnumerator GuestConnectsAndReturnsControlToAiOnDisconnect()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            Assert.That(_host.ControllerPeerId, Is.Zero);
            var guest = Join(key);
            Assert.That(guest.Manager, Is.Not.SameAs(_host.Manager));

            yield return Until(() => guest.Manager.IsConnectedClient && guest.ControllerPeerId != 0,
                "Guest did not receive its controller slot");
            var id = guest.Manager.LocalClientId;
            Assert.That(_host.Manager.ConnectedClients.ContainsKey(id), Is.True);
            Assert.That(_host.ControllerPeerId, Is.EqualTo(id));
            Assert.That(guest.ControllerPeerId, Is.EqualTo(id));
            Debug.Log($"T1 NGO/UTP 127.0.0.1:{_host.Port} connected controllerPeerId={id}");

            guest.Manager.Shutdown();
            yield return Until(() => !_host.Manager.ConnectedClients.ContainsKey(id),
                "Host did not observe guest disconnect");
            Assert.That(_host.ControllerPeerId, Is.Zero);
        }

        [UnityTest]
        public IEnumerator ConcurrentRequestsGiveSlotToOneGuestAndFreeItOnExit()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            var decide = _host.Manager.ConnectionApprovalCallback;
            var held = Hold(_host.Manager);
            var first = Join(key);
            var second = Join(key);
            yield return Until(() => held.Count == 2, "Host did not receive both connection requests");

            // Both requests are decided before NGO processes either answer.
            foreach (var (request, response) in held) decide(request, response);
            Assert.That(held.Count(h => h.Response.Approved), Is.EqualTo(1));
            foreach (var (_, response) in held) response.Pending = false;

            yield return Until(() => first.ControllerPeerId + second.ControllerPeerId != 0 &&
                    !(first.Manager.IsListening && second.Manager.IsListening),
                "One guest should hold the slot and the other should be refused");
            var winner = first.ControllerPeerId != 0 ? first : second;
            var loser = winner == first ? second : first;
            var id = winner.Manager.LocalClientId;
            Assert.That(_host.ControllerPeerId, Is.EqualTo(id));
            Assert.That(winner.ControllerPeerId, Is.EqualTo(id));
            Assert.That(loser.ControllerPeerId, Is.Zero);
            Assert.That(loser.Manager.IsListening, Is.False);
            Assert.That(_host.Manager.ConnectedClientsIds, Is.EquivalentTo(new[] { NetworkManager.ServerClientId, id }));

            winner.Manager.Shutdown();
            yield return Until(() => !_host.Manager.ConnectedClients.ContainsKey(id),
                "Host did not observe slot holder disconnect");
            Assert.That(_host.ControllerPeerId, Is.Zero);

            _host.Manager.ConnectionApprovalCallback = decide;
            var next = Join(key);
            yield return Until(() => next.ControllerPeerId != 0, "Freed slot was not given to the next guest");
            Assert.That(_host.ControllerPeerId, Is.EqualTo(next.Manager.LocalClientId));
        }

        [UnityTest]
        public IEnumerator CancelledApprovalFreesReservedSlot()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            var decide = _host.Manager.ConnectionApprovalCallback;
            var held = Hold(_host.Manager);
            var quitter = Join(key);
            yield return Until(() => held.Count == 1, "Host did not receive the connection request");

            // The slot is reserved, but the guest leaves before NGO applies the approval.
            var (request, response) = held[0];
            var quitterId = request.ClientNetworkId;
            decide(request, response);
            Assert.That(response.Approved, Is.True);
            quitter.Manager.Shutdown();
            yield return Until(() => !_host.Manager.PendingClients.ContainsKey(quitterId),
                "Host did not drop the cancelled pending client");
            Assert.That(_host.ControllerPeerId, Is.Zero);
            Assert.That(response.Approved, Is.False, "Cancelled approval must turn into a refusal");
            Assert.That(response.Pending, Is.False, "NGO must be able to process the refusal");

            // Release the test hold too, as a synchronous approval would have: NGO now applies the queued
            // answer on its next update. A stale Approved = true here would add the departed guest.
            response.Pending = false;
            for (var frame = 0; frame < 3; frame++) yield return null;
            Assert.That(_host.Manager.ConnectedClientsIds, Has.No.Member(quitterId));

            _host.Manager.ConnectionApprovalCallback = decide;
            var next = Join(key);
            yield return Until(() => next.ControllerPeerId != 0, "Cancelled reservation kept the slot");
            var nextId = next.Manager.LocalClientId;
            Assert.That(_host.ControllerPeerId, Is.EqualTo(nextId));
            Assert.That(_host.Manager.ConnectedClientsIds,
                Is.EquivalentTo(new[] { NetworkManager.ServerClientId, nextId }));
        }

        [UnityTest]
        public IEnumerator TickInputReplicatesTwoPigsWithEqualHashes()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            var guest = Join(key);
            var hostSnapshots = new Dictionary<long, ISimSnapshot>();
            var hostPeer = _host;
            hostPeer.Manager.NetworkTickSystem.Tick += () =>
            {
                var snapshot = hostPeer.LatestSnapshot;
                if (snapshot != null) hostSnapshots[snapshot.Tick] = snapshot;
            };

            yield return Until(() => guest.ControllerPeerId != 0 && guest.LatestSnapshot != null,
                "Guest did not receive a K-snapshot");
            var initial = guest.LatestSnapshot;
            var tick = hostPeer.LatestSnapshot.Tick + 15;
            var input = new SimCommand(tick, LoopbackPeer.GuestPigId, 1, LoopbackPeer.MoveInputKind, 1);
            Assert.That(guest.TrySendInput(new SimCommand(tick, 1, 1, LoopbackPeer.MoveInputKind, 1)), Is.False);
            Assert.That(guest.TrySendInput(input), Is.True);
            Assert.That(guest.TrySendInput(input), Is.True);

            yield return Until(() => guest.LatestSnapshot.GetConfirmedInputTick(LoopbackPeer.GuestPigId) == tick,
                "Guest input was not confirmed at its requested tick");
            var replica = guest.LatestSnapshot;
            Assert.That(hostSnapshots[tick - 1].GetConfirmedInputTick(LoopbackPeer.GuestPigId), Is.Null);
            var applied = hostSnapshots[tick];
            Assert.That(applied.GetConfirmedInputTick(LoopbackPeer.GuestPigId), Is.EqualTo(tick));
            var displacement = applied.Pigs[1].Position.X - hostSnapshots[tick - 1].Pigs[1].Position.X;
            Assert.That(displacement, Is.EqualTo(SimTick.SecondsPerTick).Within(0.0001));
            Assert.That(replica.Pigs.Count, Is.EqualTo(2));
            Assert.That(replica.Pigs[0].Position.X, Is.GreaterThan(initial.Pigs[0].Position.X));
            Assert.That(replica.Pigs[1].ControllerPeerId, Is.EqualTo(guest.Manager.LocalClientId));
            // The input is sent twice. The replica must show exactly one step, even if
            // the first snapshot we receive after confirmation is from a later tick.
            var guestTravel = replica.Pigs[1].Position.X - initial.Pigs[1].Position.X;
            Assert.That(guestTravel, Is.EqualTo(SimTick.SecondsPerTick).Within(0.0001));
            var host = hostSnapshots[replica.Tick];
            Assert.That(replica, Is.Not.SameAs(host));
            var hostHash = host.ComputeWorldHash();
            var clientHash = replica.ComputeWorldHash();
            Assert.That(clientHash, Is.EqualTo(hostHash));
            Debug.Log($"C5.2 tick={replica.Tick} pigs={replica.Pigs.Count} confirmedInput={tick} " +
                $"hostHash={hostHash:x16} clientHash={clientHash:x16}");
        }

        private LoopbackPeer Join(Guid key)
        {
            var guest = LoopbackPeer.StartClient(key, _host.Port, preferredSibling: LoopbackPeer.GuestPigId);
            _guests.Add(guest);
            return guest;
        }

        // Defers approvals through NGO's Pending response so the test controls when they are decided.
        private static List<(NetworkManager.ConnectionApprovalRequest Request,
            NetworkManager.ConnectionApprovalResponse Response)> Hold(NetworkManager host)
        {
            var held = new List<(NetworkManager.ConnectionApprovalRequest, NetworkManager.ConnectionApprovalResponse)>();
            host.ConnectionApprovalCallback = (request, response) =>
            {
                response.Pending = true;
                held.Add((request, response));
            };
            return held;
        }

        private static IEnumerator Until(Func<bool> done, string failure, int seconds = 10)
        {
            double deadline = Time.realtimeSinceStartupAsDouble + seconds;
            while (!done())
            {
                if (Time.realtimeSinceStartupAsDouble >= deadline) Assert.Fail(failure);
                yield return null;
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            var peers = new List<LoopbackPeer>(_guests);
            if (_host != null) peers.Add(_host);
            _guests.Clear();
            _host = null;
            foreach (var peer in peers) peer.Dispose();
            yield return Until(() => peers.All(p => p.Manager == null), "Peers were not shut down and destroyed");
        }
    }
}
