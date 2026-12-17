#nullable enable

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Host-only snapshot section for <see cref="StageNoiseReceipt"/> and its
    /// <see cref="StageNoiseCounter"/> (R16, R18, R36, ADR-006). The canonical byte layout carries
    /// stage noise and alertness, the configured thresholds with the crossed count, every confirmed
    /// stimulus (event ID, source cell, tick, applied noise) and recorded place-mismatch diagnostics
    /// in delivery order. Restore validates the whole section before any live state is replaced and
    /// never raises <see cref="StageNoiseCounter.NoiseThresholdCrossed"/> for old sounds.
    /// </summary>
    public sealed class StageNoiseSnapshot
    {
        public const string SectionKey = "stage.noise.v1";
        public const byte FormatVersion = 1;

        private const int DecimalMinBytes = 5; // i32 text length + at least one digit
        private const int StimulusMinBytes = 4 + 1 + 4 + 4 + 4 + DecimalMinBytes;
        private const int DiagnosticMinBytes = 4;

        private readonly byte[] _bytes;

        private StageNoiseSnapshot(byte[] bytes) => _bytes = bytes;

        /// <summary>Canonical section bytes; equal states always produce equal bytes.</summary>
        public ReadOnlyMemory<byte> Bytes => _bytes;

        /// <summary>Encodes the live noise counter and receipt state in canonical order.</summary>
        public static StageNoiseSnapshot Capture(StageNoiseReceipt receipt)
        {
            if (receipt == null) throw new ArgumentNullException(nameof(receipt));

            StageNoiseCounter counter = receipt.Counter;
            IReadOnlyList<decimal> thresholdList = counter.Thresholds;
            var thresholds = new decimal[thresholdList.Count];
            for (int i = 0; i < thresholds.Length; i++) thresholds[i] = thresholdList[i];

            IReadOnlyList<NoiseStimulus> stimulusList = receipt.Stimuli;
            var stimuli = new NoiseStimulus[stimulusList.Count];
            for (int i = 0; i < stimuli.Length; i++) stimuli[i] = stimulusList[i];

            IReadOnlyList<string> diagnosticList = receipt.Diagnostics;
            var diagnostics = new string[diagnosticList.Count];
            for (int i = 0; i < diagnostics.Length; i++) diagnostics[i] = diagnosticList[i];

            var decoded = new Decoded(thresholds, counter.Noise, counter.Alertness,
                counter.CrossedThresholdCount, stimuli, diagnostics);
            using var stream = new MemoryStream();
            using (var writer = new BinaryWriter(stream, SnapshotRules.Utf8, leaveOpen: true))
            {
                Write(writer, decoded);
            }
            return new StageNoiseSnapshot(stream.ToArray());
        }

        /// <summary>Stores this snapshot as the private section <see cref="SectionKey"/> of the world.</summary>
        public void StoreIn(SimWorldState world)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            world.SetPrivateState(SectionKey, _bytes);
        }

        /// <summary>
        /// Restores a fresh counter and receipt from the snapshot's private section.
        /// Malformed, non-canonical or inconsistent sections throw <see cref="FormatException"/>.
        /// </summary>
        public static StageNoiseReceipt Restore(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));

            Decoded decoded = Decode(FindSection(snapshot));
            var counter = new StageNoiseCounter(decoded.Thresholds, decoded.Noise, decoded.Alertness,
                decoded.NextThresholdIndex);
            var receipt = new StageNoiseReceipt(counter);
            receipt.Adopt(decoded.Stimuli, decoded.Diagnostics);
            return receipt;
        }

        /// <summary>
        /// Restores into an existing live receipt and its counter. The section is fully decoded and
        /// validated first, so a corrupted section leaves <paramref name="target"/> unchanged. Old
        /// threshold crossings are restored silently.
        /// </summary>
        public static void RestoreInto(SimSnapshot snapshot, StageNoiseReceipt target)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            if (target == null) throw new ArgumentNullException(nameof(target));

            Decoded decoded = Decode(FindSection(snapshot));
            target.Counter.Adopt(decoded.Thresholds, decoded.Noise, decoded.Alertness, decoded.NextThresholdIndex);
            target.Adopt(decoded.Stimuli, decoded.Diagnostics);
        }

        private static void Write(BinaryWriter writer, Decoded decoded)
        {
            writer.Write(FormatVersion);
            writer.Write(decoded.Thresholds.Length);
            for (int i = 0; i < decoded.Thresholds.Length; i++)
                WriteDecimal(writer, decoded.Thresholds[i]);
            writer.Write(decoded.NextThresholdIndex);
            WriteDecimal(writer, decoded.Noise);
            WriteDecimal(writer, decoded.Alertness);

            writer.Write(decoded.Stimuli.Length);
            for (int i = 0; i < decoded.Stimuli.Length; i++)
            {
                NoiseStimulus stimulus = decoded.Stimuli[i];
                WriteText(writer, stimulus.EventId);
                writer.Write(stimulus.Source.X);
                writer.Write(stimulus.Source.Y);
                writer.Write(stimulus.Tick);
                WriteDecimal(writer, stimulus.AppliedNoise);
            }

            writer.Write(decoded.Diagnostics.Length);
            for (int i = 0; i < decoded.Diagnostics.Length; i++)
                WriteText(writer, decoded.Diagnostics[i]);
        }

        private static void WriteText(BinaryWriter writer, string value)
        {
            byte[] bytes = SnapshotRules.Utf8.GetBytes(value);
            writer.Write(bytes.Length);
            writer.Write(bytes);
        }

        private static void WriteDecimal(BinaryWriter writer, decimal value) =>
            WriteText(writer, value.ToString("G29", CultureInfo.InvariantCulture));

        private static Decoded Decode(ReadOnlySpan<byte> data)
        {
            try
            {
                using var stream = new MemoryStream(data.ToArray(), writable: false);
                using var reader = new BinaryReader(stream, SnapshotRules.Utf8, leaveOpen: true);

                byte version = reader.ReadByte();
                if (version != FormatVersion)
                {
                    throw new FormatException($"Unsupported stage noise snapshot version {version}.");
                }

                int thresholdCount = ReadCount(reader, stream, DecimalMinBytes);
                var thresholds = new decimal[thresholdCount];
                for (int i = 0; i < thresholdCount; i++)
                {
                    decimal threshold = ReadDecimal(reader, stream, "threshold");
                    if (threshold <= 0m)
                        throw new FormatException("Stage noise threshold must be positive.");
                    if (i > 0 && threshold <= thresholds[i - 1])
                        throw new FormatException("Stage noise thresholds must be unique and ascending.");
                    thresholds[i] = threshold;
                }

                int nextThresholdIndex = reader.ReadInt32();
                if (nextThresholdIndex < 0 || nextThresholdIndex > thresholds.Length)
                    throw new FormatException("Stage noise threshold index is out of range.");

                decimal noise = ReadDecimal(reader, stream, "noise");
                decimal alertness = ReadDecimal(reader, stream, "alertness");
                for (int i = 0; i < nextThresholdIndex; i++)
                {
                    if (thresholds[i] > noise)
                        throw new FormatException("Crossed threshold exceeds saved stage noise.");
                }
                for (int i = nextThresholdIndex; i < thresholds.Length; i++)
                {
                    if (thresholds[i] <= noise)
                        throw new FormatException("Uncrossed threshold is not above saved stage noise.");
                }

                int stimulusCount = ReadCount(reader, stream, StimulusMinBytes);
                var stimuli = new NoiseStimulus[stimulusCount];
                var seenIds = new HashSet<string>(StringComparer.Ordinal);
                for (int i = 0; i < stimulusCount; i++)
                {
                    string eventId = ReadText(reader, stream, "event ID");
                    if (eventId.Length == 0)
                        throw new FormatException("Stage noise event ID must not be empty.");
                    if (!seenIds.Add(eventId))
                        throw new FormatException($"Duplicate stage noise event ID '{eventId}'.");
                    int x = reader.ReadInt32();
                    int y = reader.ReadInt32();
                    int tick = reader.ReadInt32();
                    decimal appliedNoise = ReadDecimal(reader, stream, "applied noise");
                    stimuli[i] = new NoiseStimulus(eventId, new NoiseSourceCell(x, y), tick, appliedNoise);
                }

                int diagnosticCount = ReadCount(reader, stream, DiagnosticMinBytes);
                var diagnostics = new string[diagnosticCount];
                for (int i = 0; i < diagnosticCount; i++)
                    diagnostics[i] = ReadText(reader, stream, "diagnostic");

                if (stream.Position != stream.Length)
                    throw new FormatException("Trailing bytes after stage noise snapshot.");

                var decoded = new Decoded(thresholds, noise, alertness, nextThresholdIndex, stimuli, diagnostics);
                using var canonical = new MemoryStream();
                using (var writer = new BinaryWriter(canonical, SnapshotRules.Utf8, leaveOpen: true))
                {
                    Write(writer, decoded);
                }
                if (!data.SequenceEqual(canonical.ToArray()))
                    throw new FormatException("Stage noise snapshot is not canonical.");
                return decoded;
            }
            catch (FormatException)
            {
                throw;
            }
            catch (Exception error) when (error is ArgumentException || error is IOException)
            {
                throw new FormatException("Invalid stage noise snapshot.", error);
            }
        }

        private static ReadOnlySpan<byte> FindSection(SimSnapshot snapshot)
        {
            IReadOnlyList<SimStateSection> sections = snapshot.PrivateState;
            for (int i = 0; i < sections.Count; i++)
            {
                SimStateSection section = sections[i];
                if (string.Equals(section.Key, SectionKey, StringComparison.Ordinal))
                    return section.Data.Span;
            }
            throw new FormatException("Missing stage noise snapshot section.");
        }

        private static int ReadCount(BinaryReader reader, Stream stream, int minItemBytes)
        {
            int count = reader.ReadInt32();
            long remaining = stream.Length - stream.Position;
            if (count < 0 || remaining < 0 || count > remaining / minItemBytes)
                throw new FormatException("Invalid collection length in stage noise snapshot.");
            return count;
        }

        private static string ReadText(BinaryReader reader, Stream stream, string what)
        {
            int length = reader.ReadInt32();
            long remaining = stream.Length - stream.Position;
            if (length < 0 || remaining < 0 || length > remaining)
                throw new FormatException($"Invalid {what} length in stage noise snapshot.");
            byte[] bytes = reader.ReadBytes(length);
            if (bytes.Length != length)
                throw new FormatException($"Truncated {what} in stage noise snapshot.");
            try
            {
                return SnapshotRules.Utf8.GetString(bytes);
            }
            catch (DecoderFallbackException error)
            {
                throw new FormatException($"Invalid UTF-8 in stage noise {what}.", error);
            }
        }

        private static decimal ReadDecimal(BinaryReader reader, Stream stream, string what)
        {
            string text = ReadText(reader, stream, what);
            const NumberStyles styles = NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint
                | NumberStyles.AllowExponent;
            if (!decimal.TryParse(text, styles, CultureInfo.InvariantCulture, out decimal value))
                throw new FormatException($"Invalid {what} in stage noise snapshot.");
            if (value < 0m)
                throw new FormatException($"Negative {what} in stage noise snapshot.");
            return value;
        }

        private sealed class Decoded
        {
            public decimal[] Thresholds { get; }
            public decimal Noise { get; }
            public decimal Alertness { get; }
            public int NextThresholdIndex { get; }
            public NoiseStimulus[] Stimuli { get; }
            public string[] Diagnostics { get; }

            public Decoded(decimal[] thresholds, decimal noise, decimal alertness, int nextThresholdIndex,
                NoiseStimulus[] stimuli, string[] diagnostics)
            {
                Thresholds = thresholds;
                Noise = noise;
                Alertness = alertness;
                NextThresholdIndex = nextThresholdIndex;
                Stimuli = stimuli;
                Diagnostics = diagnostics;
            }
        }
    }
}
