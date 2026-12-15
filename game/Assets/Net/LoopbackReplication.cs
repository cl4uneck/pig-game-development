using System;
using Sim.Core;
using Sim.Core.Snapshot;
using Unity.Collections;
using Unity.Netcode;

namespace Pig.Net
{
    /// <summary>NGO main-thread input and snapshot exchange for the C5 loopback probe.</summary>
    internal sealed class LoopbackReplication : IDisposable
    {
        private const string InputMessage = "Pig.T1.TickInput";
        private const string SnapshotMessage = "Pig.T1.KSnapshot";
        private const int InputSize = sizeof(long) + sizeof(uint) + 4 * sizeof(int);
        // The two-pig fixture carries no private sections or events. Keep headroom for growth within one UDP datagram.
        private const int MaxSnapshotBytes = 1024;

        private readonly LoopbackPeer _peer;
        private readonly NetworkTickSystem _ticks;
        private readonly CustomMessagingManager _messages;
        private readonly FakeSimSnapshotSource _source;

        public event Action<long> SnapshotAccepted;
        public ISimSnapshot LatestSnapshot { get; private set; }

        public LoopbackReplication(LoopbackPeer peer, bool host)
        {
            _peer = peer;
            _ticks = peer.Manager.NetworkTickSystem;
            _messages = peer.Manager.CustomMessagingManager;
            if (host)
            {
                _source = new FakeSimSnapshotSource();
                _messages.RegisterNamedMessageHandler(InputMessage, ReceiveInput);
                _ticks.Tick += PublishSnapshot;
            }
            else
            {
                _messages.RegisterNamedMessageHandler(SnapshotMessage, ReceiveSnapshot);
            }
        }

        public void SetGuestController(ulong peerId) => _source?.SetGuestController(peerId);

        public void ResetReplica() => LatestSnapshot = null;

        public bool TrySendInput(SimCommand command)
        {
            var manager = _peer.Manager;
            if (_source != null || manager == null || !manager.IsConnectedClient || manager.ShutdownInProgress ||
                _peer.ControllerPeerId == 0 || _peer.ControllerPeerId != manager.LocalClientId ||
                !FakeSimSnapshotSource.IsMovement(command))
                return false;

            using var writer = new FastBufferWriter(InputSize, Allocator.Temp);
            writer.WriteValueSafe(command.Tick);
            writer.WriteValueSafe(command.PlayerSlot);
            writer.WriteValueSafe(command.Sequence);
            writer.WriteValueSafe(command.Kind);
            writer.WriteValueSafe(command.Arg0);
            writer.WriteValueSafe(command.Arg1);
            _messages.SendNamedMessage(InputMessage, NetworkManager.ServerClientId, writer, NetworkDelivery.Unreliable);
            return true;
        }

        private void ReceiveInput(ulong sender, FastBufferReader reader)
        {
            if (reader.Length - reader.Position != InputSize) return;
            reader.ReadValueSafe(out long tick);
            reader.ReadValueSafe(out int slot);
            reader.ReadValueSafe(out uint sequence);
            reader.ReadValueSafe(out int kind);
            reader.ReadValueSafe(out int x);
            reader.ReadValueSafe(out int z);
            _source.QueueInput(sender, new SimCommand(tick, slot, sequence, kind, x, z));
        }

        private void PublishSnapshot()
        {
            if (_peer.Manager.ShutdownInProgress) return;
            var snapshot = _source.Advance();
            LatestSnapshot = snapshot;
            ulong guest = _peer.ControllerPeerId;
            if (guest == 0 || !_peer.Manager.ConnectedClients.ContainsKey(guest)) return;

            byte[] payload = SimSnapshotSerializer.Serialize(snapshot);
            using var writer = new FastBufferWriter(payload.Length, Allocator.Temp);
            writer.WriteBytesSafe(payload);
            _messages.SendNamedMessage(SnapshotMessage, guest, writer, NetworkDelivery.Unreliable);
        }

        internal void ReceiveSnapshot(ulong sender, FastBufferReader reader)
        {
            int size = reader.Length - reader.Position;
            if (sender != NetworkManager.ServerClientId || size <= 0) return;
            if (size > MaxSnapshotBytes)
            {
                UnityEngine.Debug.LogWarning($"C5.2 dropped oversized K-snapshot ({size} bytes > {MaxSnapshotBytes})");
                return;
            }

            var payload = new byte[size];
            reader.ReadBytesSafe(ref payload, size);
            SimSnapshot snapshot;
            try
            {
                snapshot = SimSnapshotSerializer.Deserialize(payload);
            }
            catch (FormatException ex)
            {
                UnityEngine.Debug.LogWarning($"C5.2 dropped malformed K-snapshot: {ex.Message}");
                return;
            }
            // Full snapshots are independent, so a late datagram can simply be dropped.
            if (LatestSnapshot != null && snapshot.Tick <= LatestSnapshot.Tick) return;
            LatestSnapshot = snapshot;
            SnapshotAccepted?.Invoke(snapshot.Tick);
        }

        public void Dispose()
        {
            if (_source != null)
            {
                _ticks.Tick -= PublishSnapshot;
                _messages.UnregisterNamedMessageHandler(InputMessage);
            }
            else
            {
                _messages.UnregisterNamedMessageHandler(SnapshotMessage);
            }
            LatestSnapshot = null;
        }
    }
}
