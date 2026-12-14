using System;
using Sim.Core;
using Unity.Collections;
using Unity.Netcode;
using Unity.Netcode.Transports.UTP;
using UnityEngine;

namespace Pig.Net
{
    /// <summary>One endpoint of the T1 host/guest probe. Use one instance per manager.</summary>
    public sealed class LoopbackPeer : IDisposable
    {
        private const string SlotMessage = "Pig.T1.ControllerPeerId";
        private const string Address = "127.0.0.1";
        private readonly UnityTransport _transport;

        public NetworkManager Manager { get; }
        public ushort Port => _transport.GetLocalEndpoint().Port;

        // Only the guest pig is switchable here. NGO server id 0 never claims it (0 = AI).
        public ulong ControllerPeerId { get; private set; }

        public static LoopbackPeer StartHost(Guid lobbyKey) => new LoopbackPeer(lobbyKey, 0, true);

        public static LoopbackPeer StartClient(Guid lobbyKey, ushort port)
        {
            if (port == 0) throw new ArgumentOutOfRangeException(nameof(port));
            return new LoopbackPeer(lobbyKey, port, false);
        }

        private LoopbackPeer(Guid lobbyKey, ushort port, bool host)
        {
            if (lobbyKey == Guid.Empty) throw new ArgumentException("Missing lobby key", nameof(lobbyKey));
            var root = new GameObject(host ? "T1 Host" : "T1 Guest");
            root.SetActive(false);
            try
            {
                _transport = root.AddComponent<UnityTransport>();
                _transport.SetConnectionData(true, Address, port, Address);
                Manager = root.AddComponent<NetworkManager>();
                Manager.NetworkConfig = new NetworkConfig
                {
                    NetworkTransport = _transport,
                    EnableSceneManagement = false,
                    TickRate = SimTick.Hz,
                    ConnectionApproval = true,
                    ConnectionData = lobbyKey.ToByteArray()
                };
                root.SetActive(true);
                Manager.OnClientDisconnectCallback += OnDisconnected;
                if (host)
                {
                    Manager.ConnectionApprovalCallback = (request, response) =>
                    {
                        response.CreatePlayerObject = false;
                        response.Approved = request.ClientNetworkId == NetworkManager.ServerClientId ||
                            (ControllerPeerId == 0 && request.Payload.Length == 16 &&
                             new Guid(request.Payload) == lobbyKey);
                    };
                    Manager.OnClientConnectedCallback += OnConnected;
                    if (!Manager.StartHost() || Port == 0)
                        throw new InvalidOperationException("UTP host did not bind a localhost port");
                }
                else
                {
                    if (!Manager.StartClient()) throw new InvalidOperationException("UTP client did not start");
                    Manager.CustomMessagingManager.RegisterNamedMessageHandler(SlotMessage, ReceiveSlot);
                }
            }
            catch
            {
                if (Manager != null && Manager.IsListening) Manager.Shutdown(true);
                UnityEngine.Object.Destroy(root);
                throw;
            }
        }

        private void OnConnected(ulong clientId)
        {
            if (clientId == NetworkManager.ServerClientId) return;
            ControllerPeerId = clientId;
            using var writer = new FastBufferWriter(sizeof(ulong), Allocator.Temp);
            writer.WriteValueSafe(clientId);
            Manager.CustomMessagingManager.SendNamedMessage(SlotMessage, clientId, writer);
        }

        private void ReceiveSlot(ulong sender, FastBufferReader reader)
        {
            if (sender != NetworkManager.ServerClientId || !reader.TryBeginRead(sizeof(ulong))) return;
            reader.ReadValue(out ulong peerId);
            ControllerPeerId = peerId;
        }

        private void OnDisconnected(ulong clientId)
        {
            if (clientId == ControllerPeerId || !Manager.IsServer) ControllerPeerId = 0;
        }

        public void Dispose()
        {
            if (Manager == null) return;
            Manager.OnClientConnectedCallback -= OnConnected;
            Manager.OnClientDisconnectCallback -= OnDisconnected;
            if (Manager.IsListening) Manager.Shutdown(true);
            ControllerPeerId = 0;
            UnityEngine.Object.Destroy(Manager.gameObject);
        }
    }
}
