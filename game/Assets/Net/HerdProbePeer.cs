#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections.Generic;
using Sim.Core;
using Sim.Core.Herd;
using Sim.Core.Snapshot;
using Unity.Collections;
using Unity.Netcode;
using Unity.Netcode.Transports.UTP;
using UnityEngine;
using Vector3 = System.Numerics.Vector3;

namespace Pig.Net
{
    /// <summary>Gate A Test API. One host and one guest on the C5 UTP driver, with no C5 fixture traffic.</summary>
    public sealed class HerdProbePeer : IDisposable
    {
        private const string Input = "Pig.Herd.Input", Movement = "Pig.Herd.Frame";
        private const string Ballot = "Pig.Herd.Ballot", State = "Pig.Herd.State";
        private readonly UnityTransport _transport;
        private readonly SimPigPrediction _prediction = new(HerdProbeWorld.Motion);
        private readonly List<SimCommand> _pending = new();
        private readonly Queue<ISimSnapshot> _history = new();
        private HerdProbeWorld _world;
        private bool _disposed;
        private long _displayed;
        private ulong _reserved;

        public NetworkManager Manager { get; }
        public ushort Port => _transport.GetLocalEndpoint().Port;
        public ulong GuestId { get; private set; }
        public ISimSnapshot Latest { get; private set; }
        public VoteSnapshot Vote { get; private set; }
        public Vector3 LocalPosition { get; private set; }
        public long LocalTick { get; private set; }
        public event Action<long, float> Reconciled;
        public event Action<ISimSnapshot> Frame;
        public event Action<VoteSnapshot> VoteReceived;

        public HerdProbePeer(Guid key, LoopbackProfile profile, ushort hostPort = 0)
        {
            if (key == Guid.Empty) throw new ArgumentException("Missing lobby key", nameof(key));
            bool host = hostPort == 0;
            var root = new GameObject(host ? "Herd host" : "Herd guest");
            root.SetActive(false);
            _transport = root.AddComponent<UnityTransport>();
            _transport.SetConnectionData(true, LoopbackPeer.Address, hostPort, LoopbackPeer.Address);
            Manager = root.AddComponent<NetworkManager>();
            Manager.NetworkConfig = new NetworkConfig
            {
                NetworkTransport = _transport, ProtocolVersion = 212, EnableSceneManagement = false,
                TickRate = SimTick.Hz, ConnectionApproval = true, ConnectionData = key.ToByteArray()
            };
            root.SetActive(true);
            try
            {
                if (host)
                {
                    Manager.ConnectionApprovalCallback = (request, response) =>
                    {
                        response.CreatePlayerObject = false;
                        ulong id = request.ClientNetworkId;
                        response.Approved = id == 0 || (_reserved == 0 && request.Payload is { Length: 16 } &&
                            new Guid(request.Payload) == key);
                        if (response.Approved && id != 0) _reserved = id;
                    };
                    Manager.OnClientConnectedCallback += Connected;
                }
                Manager.OnClientDisconnectCallback += Disconnected;
                if (!LoopbackDriver.Start(Manager, host, profile))
                    throw new InvalidOperationException("Failed to start herd probe.");
                var messages = Manager.CustomMessagingManager;
                if (host)
                {
                    messages.RegisterNamedMessageHandler(Input, ReceiveInput);
                    messages.RegisterNamedMessageHandler(Ballot, ReceiveVote);
                    Manager.NetworkTickSystem.Tick += Publish;
                }
                else
                {
                    messages.RegisterNamedMessageHandler(Movement, ReceiveFrame);
                    messages.RegisterNamedMessageHandler(State, ReceiveState);
                }
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        private void Connected(ulong id)
        {
            if (id == 0 || id != _reserved) return;
            GuestId = id;
            _world = new HerdProbeWorld(id);
            PublishState(_world.Vote);
        }

        private void Disconnected(ulong id)
        {
            if (Manager.IsServer && id != _reserved) return;
            _reserved = GuestId = 0;
            _world = null;
            Latest = null;
            Vote = default;
            _pending.Clear();
            _history.Clear();
            LocalTick = _displayed = 0;
            LocalPosition = default;
        }

        private void Publish()
        {
            if (_world == null || Manager.ShutdownInProgress) return;
            Latest = _world.Step();
            Frame?.Invoke(Latest);
            var vote = _world.Vote;
            if (!vote.Equals(Vote)) PublishState(vote);
            var bytes = HerdProbeFrame.Encode(Latest);
            using var writer = new FastBufferWriter(bytes.Length, Allocator.Temp);
            writer.WriteBytesSafe(bytes);
            Manager.CustomMessagingManager.SendNamedMessage(Movement, GuestId, writer, NetworkDelivery.Unreliable);
        }

        // Reliable assignment and vote updates. Proposal and host ID are fixed by the probe protocol.
        private void PublishState(VoteSnapshot vote)
        {
            Vote = vote;
            using var writer = new FastBufferWriter(64, Allocator.Temp);
            writer.WriteValueSafe(GuestId);
            writer.WriteValueSafe((int)vote.Status);
            writer.WriteValueSafe((int)vote.CountdownMode);
            writer.WriteValueSafe(vote.RemainingCountdownTicks);
            writer.WriteValueSafe(vote.EligibleCount);
            writer.WriteValueSafe(vote.YesCount);
            writer.WriteValueSafe(vote.NoCount);
            writer.WriteValueSafe(vote.AbstainedCount);
            Manager.CustomMessagingManager.SendNamedMessage(State, GuestId, writer, NetworkDelivery.ReliableSequenced);
        }

        private void ReceiveState(ulong sender, FastBufferReader reader)
        {
            if (sender != 0 || reader.Length - reader.Position != sizeof(ulong) + 7 * sizeof(int)) return;
            reader.ReadValueSafe(out ulong id);
            if (id == 0 || id != Manager.LocalClientId) return;
            GuestId = id;
            reader.ReadValueSafe(out int status);
            reader.ReadValueSafe(out int mode);
            reader.ReadValueSafe(out int remaining);
            reader.ReadValueSafe(out int eligible);
            reader.ReadValueSafe(out int yes);
            reader.ReadValueSafe(out int no);
            reader.ReadValueSafe(out int abstained);
            Vote = new VoteSnapshot((VoteStatus)status, HerdProbeWorld.Proposal, (VoteCountdownMode)mode,
                remaining, eligible, eligible - abstained, yes, no, eligible - abstained - yes - no, abstained, 0);
            VoteReceived?.Invoke(Vote);
        }

        public void CastVote(VoteChoice choice)
        {
            if (Manager.IsServer || GuestId == 0) return;
            using var writer = new FastBufferWriter(sizeof(int), Allocator.Temp);
            writer.WriteValueSafe((int)choice);
            Manager.CustomMessagingManager.SendNamedMessage(Ballot, 0, writer, NetworkDelivery.ReliableSequenced);
        }

        private void ReceiveVote(ulong sender, FastBufferReader reader)
        {
            if (reader.Length - reader.Position != sizeof(int)) return;
            reader.ReadValueSafe(out int choice);
            if (_world != null && _world.TryVote(sender, (VoteChoice)choice)) PublishState(_world.Vote);
        }

        public bool TrySendInput(SimCommand command)
        {
            if (Manager.IsServer || GuestId == 0 || Latest == null || !HerdProbeWorld.IsGuestMove(command) ||
                command.Tick <= LocalTick || command.Tick - Latest.Tick > SimTick.Hz) return false;
            _pending.Add(command);
            LocalTick = command.Tick;
            Replay();
            using var writer = new FastBufferWriter(24, Allocator.Temp);
            writer.WriteValueSafe(command.Tick);
            writer.WriteValueSafe(command.Sequence);
            writer.WriteValueSafe(command.Arg0);
            writer.WriteValueSafe(command.Arg1);
            Manager.CustomMessagingManager.SendNamedMessage(Input, 0, writer, NetworkDelivery.Unreliable);
            return true;
        }

        private void ReceiveInput(ulong sender, FastBufferReader reader)
        {
            if (reader.Length - reader.Position != sizeof(long) + 3 * sizeof(int)) return;
            reader.ReadValueSafe(out long tick);
            reader.ReadValueSafe(out uint sequence);
            reader.ReadValueSafe(out int x);
            reader.ReadValueSafe(out int z);
            _world?.TryMove(sender, new SimCommand(tick, HerdProbeWorld.Guest, sequence, 1, x, z));
        }

        private void ReceiveFrame(ulong sender, FastBufferReader reader)
        {
            int length = reader.Length - reader.Position;
            if (sender != 0 || GuestId == 0 || length <= 0 || length > 1024) return;
            var bytes = new byte[length];
            reader.ReadBytesSafe(ref bytes, length);
            if (!HerdProbeFrame.TryDecode(bytes, GuestId, out var frame) || frame.Tick <= (Latest?.Tick ?? 0)) return;
            Latest = frame;
            _history.Enqueue(frame);
            while (_history.Count > SimTick.Hz) _history.Dequeue();
            var before = LocalPosition;
            bool pending = _pending.Count > 0;
            _pending.RemoveAll(command => command.Tick <= frame.Tick);
            LocalTick = Math.Max(LocalTick, frame.Tick);
            Replay();
            if (pending) Reconciled?.Invoke(frame.Tick, Vector3.Distance(before, LocalPosition));
        }

        private void Replay() => LocalPosition =
            _prediction.ReplayOwnedPig(Latest, HerdProbeWorld.Guest, LocalTick, _pending).Position;

        /// <summary>Sample all NPCs three ticks behind the latest frame. After eviction, resume at the oldest available frame.</summary>
        public bool TrySampleNpcs(Vector3[] positions, out long tick)
        {
            tick = (Latest?.Tick ?? 0) - 3;
            if (_history.Count < 2 || _history.Peek().Tick > tick) return false;
            var left = _history.Peek();
            // Limit normal catch-up to 100 ms per render, but never target an evicted tick.
            if (_displayed > 0) tick = Math.Max(left.Tick, Math.Min(tick, _displayed + 3));
            foreach (var right in _history)
            {
                if (right.Tick > tick)
                {
                    float t = (float)(tick - left.Tick) / (right.Tick - left.Tick);
                    for (int i = 0; i < HerdProbeWorld.Npcs; ++i)
                        positions[i] = Vector3.Lerp(left.Pigs[i + 2].Position, right.Pigs[i + 2].Position, t);
                    _displayed = tick;
                    return true;
                }
                left = right;
            }
            return false;
        }

        public void Dispose()
        {
            if (_disposed || Manager == null) return;
            _disposed = true;
            Manager.OnClientConnectedCallback -= Connected;
            Manager.OnClientDisconnectCallback -= Disconnected;
            if (Manager.IsServer && Manager.NetworkTickSystem != null) Manager.NetworkTickSystem.Tick -= Publish;
            var root = Manager.gameObject;
            if (!Manager.IsListening)
            {
                UnityEngine.Object.Destroy(root);
                return;
            }
            if (Manager.IsServer) Manager.OnServerStopped += _ => UnityEngine.Object.Destroy(root);
            else Manager.OnClientStopped += _ => UnityEngine.Object.Destroy(root);
            Manager.Shutdown(true);
        }
    }
}
#endif
