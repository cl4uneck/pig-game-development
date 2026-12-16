using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Numerics;
using System.Text;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// Binary format v1 of <see cref="SimSnapshot"/>, little-endian on every platform.
    /// Lossless: floats keep their exact bits (including -0f), so a round trip yields an equal
    /// snapshot with the same world hash.
    /// </summary>
    /// <remarks>
    /// Layout: magic "PKSN", u16 version, i64 tick;
    /// i32 pig count, per pig: i32 id, 6 × f32 (position xyz, velocity xyz), u64 controller peer,
    /// u8 has-confirmed, [i64 confirmed input tick];
    /// i32 event count, per event: i32 kind, i32 subject, string detail;
    /// i32 section count, per section: string key, i32 length, bytes.
    /// Strings are i32 byte length plus UTF-8. Malformed input throws <see cref="FormatException"/>.
    /// </remarks>
    public static class SimSnapshotSerializer
    {
        public const ushort FormatVersion = 1;

        private static readonly byte[] Magic = { (byte)'P', (byte)'K', (byte)'S', (byte)'N' };

        public static byte[] Serialize(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            using var stream = new MemoryStream();
            var w = new Writer(stream);
            stream.Write(Magic, 0, Magic.Length);
            w.UInt16(FormatVersion);
            w.Int64(snapshot.Tick);

            var pigs = snapshot.Pigs;
            w.Int32(pigs.Count);
            foreach (var pig in pigs)
            {
                w.Int32(pig.Id);
                w.Vector(pig.Position);
                w.Vector(pig.Velocity);
                w.UInt64(pig.ControllerPeerId);
                long? confirmed = snapshot.GetConfirmedInputTick(pig.Id);
                w.Byte(confirmed.HasValue ? (byte)1 : (byte)0);
                if (confirmed.HasValue) w.Int64(confirmed.Value);
            }

            var events = snapshot.Events;
            w.Int32(events.Count);
            foreach (var simEvent in events)
            {
                w.Int32((int)simEvent.Kind);
                w.Int32(simEvent.SubjectId);
                w.String(simEvent.DetailId);
            }

            var sections = snapshot.PrivateState;
            w.Int32(sections.Count);
            foreach (var section in sections)
            {
                w.String(section.Key);
                w.Bytes(section.Span);
            }

            return stream.ToArray();
        }

        public static SimSnapshot Deserialize(ReadOnlySpan<byte> data)
        {
            var r = new Reader(data);
            if (!r.Take(Magic.Length).SequenceEqual(Magic)) throw new FormatException("Not a K-snapshot: bad magic.");
            ushort version = r.UInt16();
            if (version != FormatVersion)
                throw new FormatException($"Unsupported K-snapshot format version {version}; expected {FormatVersion}.");
            long tick = r.Int64();

            // Minimal encoded sizes bound every count, so a corrupt count cannot force a huge allocation.
            int pigCount = r.Count(minItemSize: 4 + 24 + 8 + 1);
            var pigs = new PigSnapshot[pigCount];
            var confirmed = new List<(int PigId, long InputTick)>();
            for (int i = 0; i < pigCount; i++)
            {
                int id = r.Int32();
                var position = r.Vector();
                var velocity = r.Vector();
                ulong peer = r.UInt64();
                pigs[i] = new PigSnapshot(id, position, velocity, peer);
                byte hasConfirmed = r.Byte();
                if (hasConfirmed > 1) throw new FormatException($"Bad confirmed-input flag {hasConfirmed}.");
                if (hasConfirmed == 1) confirmed.Add((id, r.Int64()));
            }

            int eventCount = r.Count(minItemSize: 4 + 4 + 4);
            var events = new SimEvent[eventCount];
            for (int i = 0; i < eventCount; i++)
            {
                var kind = (SimEventKind)r.Int32();
                int subject = r.Int32();
                events[i] = new SimEvent(kind, subject, r.String());
            }

            int sectionCount = r.Count(minItemSize: 4 + 4);
            var sections = new SimStateSection[sectionCount];
            for (int i = 0; i < sectionCount; i++)
            {
                string key = r.String();
                int length = r.Count(minItemSize: 1);
                try
                {
                    sections[i] = new SimStateSection(key, r.Take(length));
                }
                catch (ArgumentException e)
                {
                    throw new FormatException("Invalid private state section.", e);
                }
            }

            if (r.Remaining != 0) throw new FormatException($"{r.Remaining} trailing bytes after K-snapshot.");

            try
            {
                return new SimSnapshot(tick, pigs, events, confirmed, sections);
            }
            catch (ArgumentException e)
            {
                throw new FormatException("K-snapshot payload breaks snapshot rules: " + e.Message, e);
            }
        }

        private readonly struct Writer
        {
            private readonly Stream _stream;

            public Writer(Stream stream) => _stream = stream;

            public void Byte(byte value) => _stream.WriteByte(value);

            public void UInt16(ushort value)
            {
                Span<byte> b = stackalloc byte[2];
                BinaryPrimitives.WriteUInt16LittleEndian(b, value);
                _stream.Write(b);
            }

            public void Int32(int value)
            {
                Span<byte> b = stackalloc byte[4];
                BinaryPrimitives.WriteInt32LittleEndian(b, value);
                _stream.Write(b);
            }

            public void Int64(long value)
            {
                Span<byte> b = stackalloc byte[8];
                BinaryPrimitives.WriteInt64LittleEndian(b, value);
                _stream.Write(b);
            }

            public void UInt64(ulong value)
            {
                Span<byte> b = stackalloc byte[8];
                BinaryPrimitives.WriteUInt64LittleEndian(b, value);
                _stream.Write(b);
            }

            public void Vector(Vector3 value)
            {
                Int32(BitConverter.SingleToInt32Bits(value.X));
                Int32(BitConverter.SingleToInt32Bits(value.Y));
                Int32(BitConverter.SingleToInt32Bits(value.Z));
            }

            public void String(string value) => Bytes(SnapshotRules.Utf8.GetBytes(value));

            public void Bytes(ReadOnlySpan<byte> value)
            {
                Int32(value.Length);
                _stream.Write(value);
            }
        }

        private ref struct Reader
        {
            private ReadOnlySpan<byte> _rest;

            public Reader(ReadOnlySpan<byte> data) => _rest = data;

            public int Remaining => _rest.Length;

            public ReadOnlySpan<byte> Take(int length)
            {
                if (length < 0 || length > _rest.Length)
                    throw new FormatException("K-snapshot is truncated.");
                var head = _rest.Slice(0, length);
                _rest = _rest.Slice(length);
                return head;
            }

            public byte Byte() => Take(1)[0];

            public ushort UInt16() => BinaryPrimitives.ReadUInt16LittleEndian(Take(2));

            public int Int32() => BinaryPrimitives.ReadInt32LittleEndian(Take(4));

            public long Int64() => BinaryPrimitives.ReadInt64LittleEndian(Take(8));

            public ulong UInt64() => BinaryPrimitives.ReadUInt64LittleEndian(Take(8));

            public Vector3 Vector() => new Vector3(Float(), Float(), Float());

            /// <summary>A non-negative count whose items fit in the remaining bytes.</summary>
            public int Count(int minItemSize)
            {
                int count = Int32();
                if (count < 0 || (long)count * minItemSize > _rest.Length)
                    throw new FormatException($"Bad count {count} in K-snapshot.");
                return count;
            }

            public string String()
            {
                var bytes = Take(Count(minItemSize: 1));
                try
                {
                    return SnapshotRules.Utf8.GetString(bytes);
                }
                catch (DecoderFallbackException e)
                {
                    throw new FormatException("Invalid UTF-8 in K-snapshot.", e);
                }
            }

            private float Float() => BitConverter.Int32BitsToSingle(Int32());
        }
    }
}
