using System;
using System.IO;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Xml;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Stores the authoritative snapshot and serialized layout descriptor in a RunSave envelope.
    /// The caller supplies envelope metadata and a compatible target world for restore.
    /// </summary>
    public static class RunSaveSnapshot
    {
        public const int SchemaVersion = 1;

        /// <param name="world">The world to capture at the save tick.</param>
        /// <param name="layoutDescriptor">Serialized layout to preserve verbatim for level reconstruction.</param>
        /// <param name="contentVersion">The content version used by the run.</param>
        /// <param name="gameVersion">The game version writing the save.</param>
        /// <param name="createdUtc">The save timestamp supplied by the host.</param>
        public static SaveEnvelope Create(SimWorldState world, string layoutDescriptor,
            string contentVersion, string gameVersion, string createdUtc)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (string.IsNullOrWhiteSpace(layoutDescriptor))
                throw new ArgumentException("RunSave layout descriptor is required.", nameof(layoutDescriptor));
            if (string.IsNullOrEmpty(contentVersion) || string.IsNullOrEmpty(gameVersion) || string.IsNullOrEmpty(createdUtc))
                throw new ArgumentException("ContentVersion, GameVersion, and CreatedUtc must be non-empty.");

            var payload = new Payload
            {
                LayoutDescriptor = layoutDescriptor,
                Snapshot = Convert.ToBase64String(SimSnapshotSerializer.Serialize(world.Capture()))
            };
            using var stream = new MemoryStream();
            new DataContractJsonSerializer(typeof(Payload)).WriteObject(stream, payload);
            return new SaveEnvelope(SaveConstants.FormatId, SaveKind.RunSave, SchemaVersion,
                contentVersion, gameVersion, createdUtc, SnapshotRules.Utf8.GetString(stream.ToArray()))
                .WithComputedChecksum();
        }

        /// <summary>Restores the world and returns the saved layout descriptor. Rejected saves leave the world intact.</summary>
        public static SaveOperationResult<string> Restore(SaveEnvelope envelope, SimWorldState world)
        {
            if (envelope == null) throw new ArgumentNullException(nameof(envelope));
            if (world == null) throw new ArgumentNullException(nameof(world));

            var validation = envelope.Validate();
            if (!validation.IsSuccess)
                return SaveOperationResult<string>.Failure(validation.ErrorCode, validation.ErrorMessage);
            if (envelope.Kind != SaveKind.RunSave)
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    $"Expected a RunSave envelope, got {envelope.Kind}.");
            if (envelope.SchemaVersion != SchemaVersion)
            {
                var code = envelope.SchemaVersion > SchemaVersion
                    ? SaveErrorCode.UnsupportedFutureSchemaVersion : SaveErrorCode.InvalidVersion;
                return SaveOperationResult<string>.Failure(code,
                    $"Unsupported RunSave schema version {envelope.SchemaVersion}; expected {SchemaVersion}.");
            }

            if (!HasSingleJsonObject(envelope.Payload))
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    "RunSave payload must contain exactly one JSON object.");

            Payload? payload;
            try
            {
                using var stream = new MemoryStream(SnapshotRules.Utf8.GetBytes(envelope.Payload));
                payload = (Payload?)new DataContractJsonSerializer(typeof(Payload)).ReadObject(stream);
            }
            catch (Exception e) when (e is SerializationException || e is XmlException || e is EncoderFallbackException)
            {
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    "Invalid RunSave payload: " + e.Message);
            }

            if (payload == null || string.IsNullOrWhiteSpace(payload.LayoutDescriptor))
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    "RunSave payload requires a non-empty layoutDescriptor.");
            if (string.IsNullOrWhiteSpace(payload.Snapshot))
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    "RunSave payload requires a non-empty snapshot.");

            SimSnapshot snapshot;
            try
            {
                snapshot = SimSnapshotSerializer.Deserialize(Convert.FromBase64String(payload.Snapshot));
            }
            catch (FormatException e)
            {
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvalidFormat,
                    "Invalid RunSave snapshot: " + e.Message);
            }

            // Apply checks the snapshot's shared RNG against the target before replacing any state.
            try
            {
                world.Apply(snapshot);
            }
            catch (Exception e) when (e is ArgumentException || e is FormatException)
            {
                return SaveOperationResult<string>.Failure(SaveErrorCode.InvariantViolation,
                    "Cannot restore RunSave snapshot: " + e.Message);
            }

            return SaveOperationResult<string>.Success(payload.LayoutDescriptor);
        }

        // DataContractJsonSerializer can stop after the first object and ignore trailing data.
        private static bool HasSingleJsonObject(string payload)
        {
            ReadOnlySpan<char> json = payload.AsSpan().Trim(" \t\r\n".AsSpan());
            if (json.IsEmpty || json[0] != '{') return false;

            int depth = 1;
            bool inString = false;
            for (int i = 1; i < json.Length; i++)
            {
                char token = json[i];
                if (inString && token == '\\')
                    i++;
                else if (token == '"')
                    inString = !inString;
                else if (!inString && token == '{')
                    depth++;
                else if (!inString && token == '}' && --depth == 0)
                    return i == json.Length - 1;
            }

            return false;
        }

        [DataContract]
        private sealed class Payload
        {
            [DataMember(Name = "layoutDescriptor", Order = 0)]
            public string? LayoutDescriptor { get; set; }

            [DataMember(Name = "snapshot", Order = 1)]
            public string? Snapshot { get; set; }
        }
    }
}
