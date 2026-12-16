using System;
using System.Collections.Generic;
using System.Numerics;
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
        private int InputSize => sizeof(long) + sizeof(uint) + 4 * sizeof(int) + (_owner ? 2 * sizeof(float) : 0);
        private readonly bool _owner;
        private readonly SimPigPrediction _prediction = new(ProbeMotion.Instance);
        private readonly List<SimCommand> _pending = new();
        private readonly Dictionary<long, Vector3> _ownerHistory = new();
        private readonly Queue<ISimSnapshot> _remote = new();

        public Vector3 LocalPosition { get; private set; }
        public long LocalTick { get; private set; }
        public event Action<long> SnapshotReceived;
        public event Action<long, float> Reconciled;
        public event Action<long, float> OwnerDivergence;
        // The two-pig fixture carries no private sections or events. Keep headroom for growth within one UDP datagram.
        private const int MaxSnapshotBytes = 1024;

        private readonly LoopbackPeer _peer;
        private readonly NetworkTickSystem _ticks;
        private readonly CustomMessagingManager _messages;
        private readonly FakeSimSnapshotSource _source;

        public event Action<long> SnapshotAccepted;
        public ISimSnapshot LatestSnapshot { get; private set; }

        public LoopbackReplication(LoopbackPeer peer, bool host, MovementMode mode)
        {
            _peer = peer;
            _owner = mode == MovementMode.Owner;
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

        internal FakeSimSnapshotSource Source => _source;
        private int LocalIndex => _peer.ControlledPigId - 1;

        public void ResetReplica()
        {
            LatestSnapshot = null;
            LocalPosition = default;
            LocalTick = 0;
            _pending.Clear();
            _ownerHistory.Clear();
            _remote.Clear();
        }

        // Show the NPC three ticks (100 ms) behind the newest accepted snapshot. Interpolate
        // across a lost packet rather than treating receive time as the simulation clock.
        public bool TryGetRemotePosition(out long tick, out Vector3 position)
        {
            tick = (LatestSnapshot?.Tick ?? 0) - 3;
            position = default;
            if (LocalIndex < 0 || _remote.Count < 2 || _remote.Peek().Tick > tick) return false;
            var left = _remote.Peek();
            foreach (var right in _remote)
            {
                if (right.Tick > tick)
                {
                    float fraction = (float)(tick - left.Tick) / (right.Tick - left.Tick);
                    position = Vector3.Lerp(left.Pigs[1 - LocalIndex].Position, right.Pigs[1 - LocalIndex].Position, fraction);
                    return true;
                }
                left = right;
            }
            return false;
        }

        public bool TrySendInput(SimCommand command)
        {
            var manager = _peer.Manager;
            if (_source != null || manager == null || !manager.IsConnectedClient || manager.ShutdownInProgress ||
                _peer.ControllerPeerId == 0 || _peer.ControllerPeerId != manager.LocalClientId ||
                !FakeSimSnapshotSource.IsMovement(command, _peer.ControlledPigId) || LatestSnapshot == null ||
                command.Tick <= LatestSnapshot.Tick || command.Tick - LatestSnapshot.Tick > SimTick.Hz ||
                (_owner && command.Tick < LocalTick))
                return false;

            int index = _pending.FindIndex(input => input.Tick >= command.Tick);
            if (index >= 0 && _pending[index].Tick == command.Tick)
            {
                // Retransmitting a command must not apply it twice.
                if (!_pending[index].Equals(command))
                {
                    if (_owner || command.Sequence <= _pending[index].Sequence) return false;
                    _pending[index] = command;
                }
            }
            else
            {
                _pending.Insert(index < 0 ? _pending.Count : index, command);
                LocalTick = Math.Max(LocalTick, command.Tick);
                if (_owner)
                {
                    LocalPosition += ProbeMotion.Velocity(command) * (float)SimTick.SecondsPerTick;
                    _ownerHistory[LocalTick] = LocalPosition;
                }
            }
            if (!_owner) Replay();
            using var writer = new FastBufferWriter(InputSize, Allocator.Temp);
            writer.WriteValueSafe(command.Tick);
            writer.WriteValueSafe(command.PlayerSlot);
            writer.WriteValueSafe(command.Sequence);
            writer.WriteValueSafe(command.Kind);
            writer.WriteValueSafe(command.Arg0);
            writer.WriteValueSafe(command.Arg1);
            if (_owner)
            {
                writer.WriteValueSafe(LocalPosition.X);
                writer.WriteValueSafe(LocalPosition.Z);
            }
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
            Vector3? target = null;
            if (_owner)
            {
                reader.ReadValueSafe(out float px);
                reader.ReadValueSafe(out float pz);
                if (!float.IsFinite(px) || !float.IsFinite(pz)) return;
                target = new Vector3(px, 0, pz);
            }
            _source.QueueInput(sender, new SimCommand(tick, slot, sequence, kind, x, z), target);
        }

        private void PublishSnapshot()
        {
            if (_peer.Manager.ShutdownInProgress) return;
            var snapshot = _source.Advance();
            LatestSnapshot = snapshot;
            foreach (var pig in snapshot.Pigs) _peer.PublishAssignment(pig);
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
            if (snapshot.Pigs.Count != 2 || snapshot.Pigs[0].Id != 1 || snapshot.Pigs[1].Id != LoopbackPeer.GuestPigId) return;
            int index = LocalIndex;
            if (index < 0)
            {
                for (int i = 0; i < 2 && index < 0; i++)
                    if (snapshot.Pigs[i].ControllerPeerId == _peer.Manager.LocalClientId &&
                        snapshot.Pigs[1 - i].ControllerPeerId == 0)
                    {
                        _peer.AdoptSibling(snapshot.Pigs[i].Id);
                        index = i;
                    }
                if (index < 0) return;
            }
            else if (snapshot.Pigs[index].ControllerPeerId != _peer.Manager.LocalClientId ||
                snapshot.Pigs[1 - index].ControllerPeerId != 0) return;
            SnapshotReceived?.Invoke(snapshot.Tick);
            if (LatestSnapshot != null && snapshot.Tick <= LatestSnapshot.Tick) return;
            LatestSnapshot = snapshot;
            _remote.Enqueue(snapshot);
            while (_remote.Count > 5) _remote.Dequeue();

            var authoritative = snapshot.Pigs[index].Position;
            var before = LocalPosition;
            bool hadInput = _pending.Count > 0;
            if (_owner && _ownerHistory.TryGetValue(snapshot.Tick, out var desired))
                OwnerDivergence?.Invoke(snapshot.Tick, Vector3.Distance(desired, authoritative));

            // A snapshot supersedes every command through its tick, including lost inputs.
            // Replay later inputs only on the local pig, leaving the K-snapshot unchanged.
            _pending.RemoveAll(input =>
            {
                if (input.Tick > snapshot.Tick) return false;
                _ownerHistory.Remove(input.Tick);
                return true;
            });
            LocalTick = Math.Max(LocalTick, snapshot.Tick);
            if (_owner)
            {
                if (_pending.Count == 0) LocalPosition = authoritative;
            }
            else
            {
                Replay();
            }
            // A later snapshot can retire the final command if its own snapshot was lost.
            if (hadInput) Reconciled?.Invoke(snapshot.Tick, Vector3.Distance(before, LocalPosition));
            SnapshotAccepted?.Invoke(snapshot.Tick);
        }

        private void Replay() => LocalPosition =
            _prediction.ReplayOwnedPig(LatestSnapshot, _peer.ControlledPigId, LocalTick, _pending).Position;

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
            ResetReplica();
        }
    }
}
