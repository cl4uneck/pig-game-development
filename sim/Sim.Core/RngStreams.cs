using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// One independent generator per subsystem ("herd", "ai.humans", "levelgen", ...).
    /// Seed of a stream = StableHash.StreamSeed(runSeed, name), so adding a stream never shifts others.
    /// </summary>
    public sealed class RngStreams
    {
        private const byte StateFormatVersion = 1;

        private readonly Dictionary<string, Pcg32> _streams = new Dictionary<string, Pcg32>(System.StringComparer.Ordinal);

        public ulong RunSeed { get; }

        public RngStreams(ulong runSeed) => RunSeed = runSeed;

        private static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);

        public Pcg32 Get(string streamName)
        {
            if (!_streams.TryGetValue(streamName, out Pcg32? rng))
            {
                RequireWellFormedName(streamName);
                rng = Create(RunSeed, streamName);
                _streams.Add(streamName, rng);
            }
            return rng;
        }

        /// <summary>Stream names must be well-formed UTF-16 so that their UTF-8 state encoding is lossless.</summary>
        private static void RequireWellFormedName(string streamName)
        {
            try { StrictUtf8.GetByteCount(streamName); }
            catch (EncoderFallbackException)
            {
                throw new ArgumentException("Stream name contains an unpaired surrogate.", nameof(streamName));
            }
        }

        public static Pcg32 Create(ulong runSeed, string streamName)
        {
            ulong seed = StableHash.StreamSeed(runSeed, streamName);
            // The second word picks the PCG stream (increment); derived, so it is just as stable.
            return new Pcg32(seed, StableHash.Mix64(seed ^ 0x9E3779B97F4A7C15UL));
        }

        /// <summary>
        /// Canonical encoding of every stream state: format version, run seed, then the streams that
        /// have advanced past their initial state in ascending ordinal name order (UTF-8 name, state).
        /// Untouched streams are implicit, so creating a stream without drawing from it changes nothing.
        /// </summary>
        public byte[] ExportState()
        {
            var names = new List<string>();
            foreach (var entry in _streams)
            {
                if (entry.Value.State != Create(RunSeed, entry.Key).State) names.Add(entry.Key);
            }
            names.Sort(string.CompareOrdinal);

            var buffer = new List<byte>(13 + names.Count * 24) { StateFormatVersion };
            Span<byte> word = stackalloc byte[8];
            BinaryPrimitives.WriteUInt64LittleEndian(word, RunSeed);
            AddRange(buffer, word);
            BinaryPrimitives.WriteInt32LittleEndian(word, names.Count);
            AddRange(buffer, word.Slice(0, 4));
            foreach (var name in names)
            {
                byte[] utf8 = StrictUtf8.GetBytes(name);
                BinaryPrimitives.WriteInt32LittleEndian(word, utf8.Length);
                AddRange(buffer, word.Slice(0, 4));
                AddRange(buffer, utf8);
                BinaryPrimitives.WriteUInt64LittleEndian(word, _streams[name].State);
                AddRange(buffer, word);
            }
            return buffer.ToArray();
        }

        /// <summary>
        /// Restores the states written by <see cref="ExportState"/> in place: generators already
        /// handed out keep working, streams absent from the data return to their initial state.
        /// </summary>
        /// <exception cref="FormatException">Malformed data, another run seed or a duplicate stream.</exception>
        public void RestoreState(ReadOnlySpan<byte> data)
        {
            var states = new Dictionary<string, ulong>(StringComparer.Ordinal);
            int offset = 0;
            if (ReadByte(data, ref offset) != StateFormatVersion) throw new FormatException("Unknown RNG state format.");
            ulong runSeed = BinaryPrimitives.ReadUInt64LittleEndian(Read(data, ref offset, 8));
            if (runSeed != RunSeed)
                throw new FormatException($"RNG state belongs to run seed {runSeed}, not {RunSeed}.");
            int count = BinaryPrimitives.ReadInt32LittleEndian(Read(data, ref offset, 4));
            if (count < 0) throw new FormatException("Negative RNG stream count.");
            string? previous = null;
            for (int i = 0; i < count; i++)
            {
                int length = BinaryPrimitives.ReadInt32LittleEndian(Read(data, ref offset, 4));
                if (length < 0) throw new FormatException("Negative RNG stream name length.");
                string name;
                try { name = StrictUtf8.GetString(Read(data, ref offset, length)); }
                catch (DecoderFallbackException) { throw new FormatException("RNG stream name is not valid UTF-8."); }
                if (previous != null && string.CompareOrdinal(previous, name) >= 0)
                    throw new FormatException("RNG streams must be unique and in ordinal name order.");
                previous = name;
                states.Add(name, BinaryPrimitives.ReadUInt64LittleEndian(Read(data, ref offset, 8)));
            }
            if (offset != data.Length) throw new FormatException("Trailing bytes after RNG state.");

            foreach (var entry in _streams)
            {
                if (!states.ContainsKey(entry.Key)) entry.Value.Restore(Create(RunSeed, entry.Key).State);
            }
            foreach (var entry in states) Get(entry.Key).Restore(entry.Value);
        }

        private static void AddRange(List<byte> buffer, ReadOnlySpan<byte> bytes)
        {
            foreach (byte b in bytes) buffer.Add(b);
        }

        private static byte ReadByte(ReadOnlySpan<byte> data, ref int offset) => Read(data, ref offset, 1)[0];

        private static ReadOnlySpan<byte> Read(ReadOnlySpan<byte> data, ref int offset, int length)
        {
            if (length > data.Length - offset) throw new FormatException("Truncated RNG state.");
            var slice = data.Slice(offset, length);
            offset += length;
            return slice;
        }
    }
}
