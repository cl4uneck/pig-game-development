using System;
using System.IO;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core.Herd
{
    /// <summary>
    /// Gate A's flat XZ course. Fixed ID order and controllers come from the reliable seat assignment.
    /// Independent movement datagrams carry millimetres and mm/s, never host-private snapshot sections.
    /// </summary>
    public static class HerdProbeFrame
    {
        private const int Count = HerdProbeWorld.Npcs + 2;
        private const int Size = 2 * sizeof(long) + Count * (2 * sizeof(int) + 2 * sizeof(short));

        public static byte[] Encode(ISimSnapshot snapshot)
        {
            if (snapshot.Pigs.Count != Count) throw new ArgumentException("Unexpected roster.", nameof(snapshot));
            using var stream = new MemoryStream(new byte[Size]);
            using var writer = new BinaryWriter(stream);
            writer.Write(snapshot.Tick);
            writer.Write(snapshot.GetConfirmedInputTick(HerdProbeWorld.Guest) ?? -1);
            foreach (var pig in snapshot.Pigs)
            {
                writer.Write(checked((int)MathF.Round(pig.Position.X * 1000)));
                writer.Write(checked((int)MathF.Round(pig.Position.Z * 1000)));
                writer.Write(checked((short)MathF.Round(pig.Velocity.X * 1000)));
                writer.Write(checked((short)MathF.Round(pig.Velocity.Z * 1000)));
            }
            return stream.ToArray();
        }

        public static bool TryDecode(byte[] bytes, ulong guest, out SimSnapshot? snapshot)
        {
            snapshot = null;
            if (bytes.Length != Size || guest == 0 || guest == HerdProbeWorld.HostPeer) return false;
            using var reader = new BinaryReader(new MemoryStream(bytes));
            long tick = reader.ReadInt64(), ack = reader.ReadInt64();
            if (tick < 1 || ack < -1 || ack > tick) return false;
            var pigs = new PigSnapshot[Count];
            for (int i = 0; i < Count; ++i)
            {
                var position = new Vector3(reader.ReadInt32(), 0, reader.ReadInt32()) / 1000;
                var velocity = new Vector3(reader.ReadInt16(), 0, reader.ReadInt16()) / 1000;
                pigs[i] = new PigSnapshot(i + 1, position, velocity, i == 0 ? HerdProbeWorld.HostPeer : i == 1 ? guest : 0);
            }
            var confirmed = new[] { (HerdProbeWorld.Host, tick), (HerdProbeWorld.Guest, ack) };
            snapshot = new SimSnapshot(tick, pigs, confirmedInputTicks: new ArraySegment<(int, long)>(confirmed, 0, ack < 0 ? 1 : 2));
            return true;
        }
    }
}
