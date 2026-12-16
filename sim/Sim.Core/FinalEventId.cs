using System;
using System.Collections.Generic;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// Q3 identity of a final event: (version=1, farmId, runId, pigId, outcomeKind). Compared byte by byte
    /// after canonical encoding (int32 LE version, then each field as int32 LE UTF-8 length plus bytes).
    /// Independent of time, network session, client, delivery order or formula version.
    /// </summary>
    public sealed class FinalEventId : IEquatable<FinalEventId>
    {
        public const int CurrentVersion = 1;

        public int Version { get; }
        public string FarmId { get; }
        public string RunId { get; }
        public string PigId { get; }
        public string OutcomeKind { get; }

        private readonly byte[] _bytes;
        private readonly string _pigKey;

        private FinalEventId(string farmId, string runId, string pigId, string outcomeKind)
        {
            Version = CurrentVersion;
            FarmId = farmId;
            RunId = runId;
            PigId = pigId;
            OutcomeKind = outcomeKind;
            _bytes = Encode(CurrentVersion, farmId, runId, pigId, outcomeKind);
            _pigKey = Convert.ToBase64String(Encode(CurrentVersion, farmId, runId, pigId));
        }

        /// <summary>Throws <see cref="ArgumentException"/> when any field is null, empty or whitespace.</summary>
        public static FinalEventId Create(string farmId, string runId, string pigId, string outcomeKind)
        {
            Require(farmId, nameof(farmId));
            Require(runId, nameof(runId));
            Require(pigId, nameof(pigId));
            Require(outcomeKind, nameof(outcomeKind));
            return new FinalEventId(farmId, runId, pigId, outcomeKind);
        }

        public static bool TryCreate(string? farmId, string? runId, string? pigId, string? outcomeKind,
            out FinalEventId? id)
        {
            id = null;
            if (IsBlank(farmId) || IsBlank(runId) || IsBlank(pigId) || IsBlank(outcomeKind)) return false;
            id = new FinalEventId(farmId!, runId!, pigId!, outcomeKind!);
            return true;
        }

        /// <summary>Canonical encoding; a copy, so callers cannot mutate the identity.</summary>
        public byte[] ToCanonicalBytes() => (byte[])_bytes.Clone();

        /// <summary>Key of the pig this event is for: (farmId, runId, pigId) without the outcome.</summary>
        public string PigKey => _pigKey;

        public bool Equals(FinalEventId? other)
        {
            if (ReferenceEquals(this, other)) return true;
            if (other is null || other._bytes.Length != _bytes.Length) return false;
            for (int i = 0; i < _bytes.Length; i++)
                if (_bytes[i] != other._bytes[i]) return false;
            return true;
        }

        public override bool Equals(object? obj) => Equals(obj as FinalEventId);

        public override int GetHashCode()
        {
            unchecked
            {
                int hash = 17;
                foreach (byte b in _bytes) hash = hash * 31 + b;
                return hash;
            }
        }

        public override string ToString() => $"v{Version}:{FarmId}/{RunId}/{PigId}/{OutcomeKind}";

        private static bool IsBlank(string? value) => string.IsNullOrWhiteSpace(value);

        private static void Require(string? value, string name)
        {
            if (IsBlank(value)) throw new ArgumentException("Field must not be empty.", name);
        }

        private static byte[] Encode(int version, params string[] fields)
        {
            var parts = new List<byte[]>();
            int total = 4;
            foreach (var field in fields)
            {
                var utf8 = Encoding.UTF8.GetBytes(field);
                parts.Add(utf8);
                total += 4 + utf8.Length;
            }
            var result = new byte[total];
            WriteInt(result, 0, version);
            int offset = 4;
            foreach (var utf8 in parts)
            {
                WriteInt(result, offset, utf8.Length);
                Buffer.BlockCopy(utf8, 0, result, offset + 4, utf8.Length);
                offset += 4 + utf8.Length;
            }
            return result;
        }

        private static void WriteInt(byte[] target, int offset, int value)
        {
            target[offset] = (byte)value;
            target[offset + 1] = (byte)(value >> 8);
            target[offset + 2] = (byte)(value >> 16);
            target[offset + 3] = (byte)(value >> 24);
        }
    }
}
