using System;
using System.Collections;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Pig.Net.Tests
{
    public sealed class LoopbackPeerTests
    {
        private LoopbackPeer _host;
        private LoopbackPeer _guest;

        [UnityTest]
        public IEnumerator GuestConnectsAndReturnsControlToAiOnDisconnect()
        {
            var key = Guid.NewGuid();
            _host = LoopbackPeer.StartHost(key);
            Assert.That(_host.ControllerPeerId, Is.Zero);
            _guest = LoopbackPeer.StartClient(key, _host.Port);
            Assert.That(_guest.Manager, Is.Not.SameAs(_host.Manager));

            yield return Until(() => _guest.Manager.IsConnectedClient && _guest.ControllerPeerId != 0,
                "Guest did not receive its controller slot");
            var id = _guest.Manager.LocalClientId;
            Assert.That(_host.Manager.ConnectedClients.ContainsKey(id), Is.True);
            Assert.That(_host.ControllerPeerId, Is.EqualTo(id));
            Assert.That(_guest.ControllerPeerId, Is.EqualTo(id));
            Debug.Log($"T1 NGO/UTP 127.0.0.1:{_host.Port} connected controllerPeerId={id}");

            _guest.Manager.Shutdown();
            yield return Until(() => !_host.Manager.ConnectedClients.ContainsKey(id),
                "Host did not observe guest disconnect");
            Assert.That(_host.ControllerPeerId, Is.Zero);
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
            _guest?.Dispose();
            _host?.Dispose();
            yield return null;
        }
    }
}
