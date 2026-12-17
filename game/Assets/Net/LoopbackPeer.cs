using System;
using Vector3 = System.Numerics.Vector3;
using Sim.Core;
using Sim.Core.Snapshot;
using Unity.Collections;
using Unity.Netcode;
using Unity.Netcode.Transports.UTP;
using UnityEngine;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("Pig.Telemetry.PlayMode.Tests")]

namespace Pig.Net
{
    /// <summary>One endpoint of the T1 host/guest probe. Use one instance per manager.</summary>
    public sealed class LoopbackPeer : IDisposable
    {
        private const string SlotMessage = "Pig.T1.SiblingSlot";
        private const string ChoiceMessage = "Pig.T1.ChooseSibling";
        internal const string Address = "127.0.0.1";
        private readonly UnityTransport _transport;

        public NetworkManager Manager { get; }
        public ushort Port => _transport.GetLocalEndpoint().Port;

        private readonly int? _preferred;
        private readonly Guid[] _tickets = new Guid[3];
        private int _returnPig;
        public Guid ReturnTicket { get; private set; }
        public long? ChoiceDeadline { get; private set; }
        public int ControlledPigId { get; private set; }

        // Zero until the host applies the assignment at a tick boundary.
        public ulong ControllerPeerId { get; private set; }

        public const int GuestPigId = 2;
        public const int MoveInputKind = 1;
        public ISimSnapshot LatestSnapshot => _replication.LatestSnapshot;
        public Vector3 LocalPosition => _replication.LocalPosition;
        public long LocalTick => _replication.LocalTick;
        public event Action<long> SnapshotReceived
        {
            add => _replication.SnapshotReceived += value;
            remove => _replication.SnapshotReceived -= value;
        }
        /// <summary>Distance the local pig actually moved while applying a snapshot with outstanding input.</summary>
        public event Action<long, float> Reconciled
        {
            add => _replication.Reconciled += value;
            remove => _replication.Reconciled -= value;
        }
        /// <summary>Difference between the owner's historical target and the host position at the same tick.</summary>
        public event Action<long, float> OwnerDivergence
        {
            add => _replication.OwnerDivergence += value;
            remove => _replication.OwnerDivergence -= value;
        }
        public bool TryGetRemotePosition(out long tick, out Vector3 position) =>
            _replication.TryGetRemotePosition(out tick, out position);

        /// <summary>Sends a guest movement command. Application is confirmed in a later snapshot.</summary>
        public bool TrySendInput(SimCommand command) => _replication.TrySendInput(command);

        /// <summary>Raised on the guest after accepting a newer snapshot, before the next message.</summary>
        public event Action<long> SnapshotAccepted
        {
            add => _replication.SnapshotAccepted += value;
            remove => _replication.SnapshotAccepted -= value;
        }

        internal LoopbackReplication Replication => _replication;
        private readonly LoopbackReplication _replication;

        // Host only: guest that holds the slot from approval on. NGO calls the approval callback and
        // processes its answer in a later frame, so a second request must already see the slot taken.
        private ulong _slotHolder;

        // NGO's answer for the slot holder until NGO applies it. NGO queues the answer (ClientsToApprove) and
        // still applies Approved = true after the guest has left, adding it to ConnectedClients.
        private NetworkManager.ConnectionApprovalResponse _slotResponse;

        public static LoopbackPeer StartHost(Guid lobbyKey, ushort port = 0,
            LoopbackProfile profile = LoopbackProfile.P0, MovementMode mode = MovementMode.Prediction) =>
            new LoopbackPeer(lobbyKey, port, true, profile, mode, null, default);

        public static LoopbackPeer StartClient(Guid lobbyKey, ushort port,
            LoopbackProfile profile = LoopbackProfile.P0, MovementMode mode = MovementMode.Prediction,
            int? preferredSibling = null, Guid returnTicket = default)
        {
            if (port == 0) throw new ArgumentOutOfRangeException(nameof(port));
            if (preferredSibling.HasValue && preferredSibling.Value is not (1 or 2))
                throw new ArgumentOutOfRangeException(nameof(preferredSibling));
            return new LoopbackPeer(lobbyKey, port, false, profile, mode, preferredSibling, returnTicket);
        }

        private LoopbackPeer(Guid lobbyKey, ushort port, bool host, LoopbackProfile profile, MovementMode mode,
            int? preferred, Guid ticket)
        {
            if (lobbyKey == Guid.Empty) throw new ArgumentException("Missing lobby key", nameof(lobbyKey));
            _preferred = preferred;
            byte[] admission = lobbyKey.ToByteArray();
            if (ticket != Guid.Empty)
            {
                Array.Resize(ref admission, 32);
                ticket.ToByteArray().CopyTo(admission, 16);
            }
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
                    ProtocolVersion = (ushort)(2 + (int)mode),
                    EnableSceneManagement = false,
                    TickRate = SimTick.Hz,
                    ConnectionApproval = true,
                    ConnectionData = admission
                };
                root.SetActive(true);
                Manager.OnClientDisconnectCallback += OnDisconnected;
                if (host)
                {
                    Manager.ConnectionApprovalCallback = (request, response) =>
                    {
                        response.CreatePlayerObject = false;
                        if (request.ClientNetworkId == NetworkManager.ServerClientId)
                        {
                            response.Approved = true;
                            return;
                        }
                        response.Approved = _slotHolder == 0 && request.Payload is { Length: 16 or 32 } &&
                            new Guid(request.Payload.AsSpan(0, 16)) == lobbyKey;
                        if (!response.Approved) return;
                        _returnPig = 0;
                        if (request.Payload.Length == 32)
                        {
                            var resume = new Guid(request.Payload.AsSpan(16));
                            for (int id = 1; id <= 2; id++)
                                if (resume != Guid.Empty && resume == _tickets[id]) _returnPig = id;
                        }
                        _slotHolder = request.ClientNetworkId;
                        _slotResponse = response;
                    };
                    Manager.OnClientConnectedCallback += OnConnected;
                    if (!LoopbackDriver.Start(Manager, true, profile) || Port == 0)
                        throw new InvalidOperationException("UTP host did not bind a localhost port");
                    Manager.CustomMessagingManager.RegisterNamedMessageHandler(ChoiceMessage, ReceiveChoice);
                }
                else
                {
                    if (!LoopbackDriver.Start(Manager, false, profile)) throw new InvalidOperationException("UTP client did not start");
                    Manager.CustomMessagingManager.RegisterNamedMessageHandler(SlotMessage, ReceiveSlot);
                }
                _replication = new LoopbackReplication(this, host, mode);
            }
            catch
            {
                Release(Manager, root);
                throw;
            }
        }

        private void OnConnected(ulong clientId)
        {
            if (_slotHolder == 0 || clientId != _slotHolder) return;
            _slotResponse = null;
            _replication.Source.Join(clientId);
            if (_returnPig != 0)
            {
                _replication.Source.Choose(clientId, _returnPig);
                return;
            }
            ChoiceDeadline = (LatestSnapshot?.Tick ?? 0) + LitterRelayState.DefaultChoiceTimeoutTicks;
            using var writer = new FastBufferWriter(sizeof(long), Allocator.Temp);
            writer.WriteValueSafe(ChoiceDeadline.Value);
            Manager.CustomMessagingManager.SendNamedMessage(SlotMessage, clientId, writer);
        }

        public bool TryChooseSibling(int pig)
        {
            if (pig is not (1 or 2) || !ChoiceDeadline.HasValue || Manager == null ||
                Manager.IsServer || !Manager.IsConnectedClient || Manager.ShutdownInProgress) return false;
            using var writer = new FastBufferWriter(sizeof(int), Allocator.Temp);
            writer.WriteValueSafe(pig);
            Manager.CustomMessagingManager.SendNamedMessage(ChoiceMessage, NetworkManager.ServerClientId, writer);
            ChoiceDeadline = null;
            return true;
        }

        private void ReceiveChoice(ulong sender, FastBufferReader reader)
        {
            if (sender != _slotHolder || !ChoiceDeadline.HasValue || LatestSnapshot?.Tick >= ChoiceDeadline.Value ||
                reader.Length - reader.Position != sizeof(int)) return;
            reader.ReadValueSafe(out int pig);
            _replication.Source.Choose(sender, pig);
        }

        internal void AdoptSibling(int pigId)
        {
            if (ControlledPigId == 0 && pigId is 1 or 2) ControlledPigId = pigId;
        }

        internal void PublishAssignment(PigSnapshot pig)
        {
            if (ControllerPeerId != 0 || _slotHolder == 0 || pig.ControllerPeerId != _slotHolder) return;
            ControllerPeerId = _slotHolder;
            ControlledPigId = pig.Id;
            ChoiceDeadline = null;
            _tickets[pig.Id] = Guid.NewGuid();
            using var writer = new FastBufferWriter(sizeof(int) + 16, Allocator.Temp);
            writer.WriteValueSafe(pig.Id);
            writer.WriteBytesSafe(_tickets[pig.Id].ToByteArray());
            Manager.CustomMessagingManager.SendNamedMessage(SlotMessage, _slotHolder, writer);
        }

        private void ReceiveSlot(ulong sender, FastBufferReader reader)
        {
            if (sender != NetworkManager.ServerClientId || ControllerPeerId != 0) return;
            int size = reader.Length - reader.Position;
            if (size == sizeof(long))
            {
                reader.ReadValueSafe(out long deadline);
                ChoiceDeadline = deadline;
                if (_preferred.HasValue) TryChooseSibling(_preferred.Value);
                return;
            }
            if (size != sizeof(int) + 16) return;
            reader.ReadValueSafe(out int pig);
            if (pig is not (1 or 2)) return;
            var bytes = new byte[16];
            reader.ReadBytesSafe(ref bytes, 16);
            ReturnTicket = new Guid(bytes);
            ChoiceDeadline = null;
            ControlledPigId = pig;
            ControllerPeerId = Manager.LocalClientId;
        }

        private void OnDisconnected(ulong clientId)
        {
            if (!Manager.IsServer)
            {
                ControllerPeerId = 0;
                ControlledPigId = 0;
                ChoiceDeadline = null;
                _replication?.ResetReplica();
                return;
            }
            // Fires for pending clients too, so a cancelled or timed-out approval frees its reservation.
            if (_slotHolder == 0 || clientId != _slotHolder) return;
            if (_slotResponse != null)
            {
                // The guest left before NGO applied the approval. A completed refusal makes NGO drop the queued
                // answer. Reason stays empty: with a reason NGO would message a client that is already gone.
                _slotResponse.Approved = false;
                _slotResponse.Reason = null;
                _slotResponse.Pending = false;
                _slotResponse = null;
            }
            _slotHolder = 0;
            ControllerPeerId = 0;
            ControlledPigId = 0;
            ChoiceDeadline = null;
            _replication?.Source.Leave(clientId);
        }

        public void Dispose()
        {
            if (Manager == null) return;
            Manager.OnClientConnectedCallback -= OnConnected;
            Manager.OnClientDisconnectCallback -= OnDisconnected;
            ControlledPigId = 0;
            ChoiceDeadline = null;
            _replication.Dispose();
            _slotHolder = 0;
            _slotResponse = null;
            ControllerPeerId = 0;
            Release(Manager, Manager.gameObject);
        }

        // NGO finishes Shutdown on its next network update. Destroying the object earlier lets UnityTransport
        // free its driver before NetworkManager.OnDestroy disconnects through it, which throws.
        private static void Release(NetworkManager manager, GameObject root)
        {
            if (manager == null || !manager.IsListening)
            {
                UnityEngine.Object.Destroy(root);
                return;
            }
            if (manager.IsServer) manager.OnServerStopped += _ => UnityEngine.Object.Destroy(root);
            else manager.OnClientStopped += _ => UnityEngine.Object.Destroy(root);
            manager.Shutdown(true);
        }
    }
}
