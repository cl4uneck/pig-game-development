using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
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

        private LoopbackPeer Join(Guid key)
        {
            var guest = LoopbackPeer.StartClient(key, _host.Port);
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

        private static IEnumerator Until(Func<bool> done, string failure)
        {
            double deadline = Time.realtimeSinceStartupAsDouble + 10;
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
