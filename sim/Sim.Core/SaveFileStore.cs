using System;
using System.IO;
using System.Runtime.CompilerServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security;
using System.Text;
using System.Xml;
using Sim.Core.Snapshot;

[assembly: InternalsVisibleTo("Sim.Core.Tests")]

namespace Sim.Core
{
    public static class SaveFileStore
    {
        public static SaveOperationResult<SaveEnvelope> Read(string path)
        {
            try
            {
                byte[] bytes = File.ReadAllBytes(path);
                if (bytes.Length == 0)
                    return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.EmptyOrNullPayload, "Save file is empty.");

                if (!HasSingleEnvelope(bytes))
                    return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvalidFormat,
                        "Expected a single save envelope.");

                using var stream = new MemoryStream(bytes, writable: false);
                var document = (Document)new DataContractJsonSerializer(typeof(Document)).ReadObject(stream);
                return new SaveEnvelope(document.Format, document.Kind, document.SchemaVersion, document.ContentVersion,
                    document.GameVersion, document.CreatedUtc, document.Payload, document.Checksum).Validate();
            }
            catch (Exception error) when (error is FileNotFoundException || error is DirectoryNotFoundException)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileNotFound, "Save not found.");
            }
            catch (Exception error) when (error is SerializationException || error is XmlException ||
                error is FormatException || error is OverflowException || error is DecoderFallbackException)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvalidFormat, "Invalid save JSON.");
            }
            catch (Exception error) when (IsFileError(error))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Cannot read save: " + error.Message);
            }
        }

        private static bool HasSingleEnvelope(byte[] bytes)
        {
            SnapshotRules.Utf8.GetCharCount(bytes);
            char previous = '\0';
            bool inString = false;
            for (int index = 0; index < bytes.Length; index++)
            {
                char token = (char)bytes[index];
                if (inString)
                {
                    if (token == '\\') index++;
                    else if (token == '"') inString = false;
                    else if (token < ' ') return false;
                    continue;
                }
                if (token is ' ' or '\t' or '\n' or '\r') continue;
                if (previous == '}' || (token == '}' && previous == ',')) return false;
                if (previous == '\0' ? token != '{' : token is '{' or '[' or ']') return false;
                if ((previous == ':' || previous == '-') && token == '0' &&
                    index + 1 < bytes.Length && bytes[index + 1] >= '0' && bytes[index + 1] <= '9')
                    return false;
                inString = token == '"';
                previous = token;
            }
            return previous == '}';
        }

        public static SaveOperationResult<SaveEnvelope> Write(string path, SaveEnvelope envelope) =>
            Write(path, envelope, Commit);

        private static void Commit(string temporary, string destination)
        {
            if (File.Exists(destination))
                File.Replace(temporary, destination, null);
            else
                File.Move(temporary, destination);
        }

        internal static SaveOperationResult<SaveEnvelope> Write(string path, SaveEnvelope envelope,
            Action<string, string> commit)
        {
            if (envelope == null)
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.EmptyOrNullPayload, "Save is missing.");
            var validation = envelope.Validate();
            if (!validation.IsSuccess) return validation;

            string? pending = null;
            try
            {
                string destination = Path.GetFullPath(path);
                string temporary = Path.Combine(Path.GetDirectoryName(destination)!, Path.GetRandomFileName());
                using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    pending = temporary;
                    new DataContractJsonSerializer(typeof(Document)).WriteObject(file, new Document(envelope));
                    file.Flush(flushToDisk: true);
                }
                commit(temporary, destination);
                pending = null;
                return validation;
            }
            catch (Exception error) when (error is SerializationException || error is XmlException ||
                error is EncoderFallbackException)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvalidFormat, "Cannot encode save JSON.");
            }
            catch (Exception error) when (IsFileError(error))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Cannot write save: " + error.Message);
            }
            finally
            {
                if (pending != null)
                {
                    try { File.Delete(pending); }
                    catch (Exception error) when (IsFileError(error)) { }
                }
            }
        }

        private static bool IsFileError(Exception error) => error is IOException || error is UnauthorizedAccessException ||
            error is SecurityException || error is ArgumentException || error is NotSupportedException;

        [DataContract]
        private sealed class Document
        {
            [DataMember(Name = "format", Order = 0, IsRequired = true)] public string Format;
            [DataMember(Name = "kind", Order = 1, IsRequired = true)] public SaveKind Kind;
            [DataMember(Name = "schemaVersion", Order = 2, IsRequired = true)] public int SchemaVersion;
            [DataMember(Name = "contentVersion", Order = 3, IsRequired = true)] public string ContentVersion;
            [DataMember(Name = "gameVersion", Order = 4, IsRequired = true)] public string GameVersion;
            [DataMember(Name = "createdUtc", Order = 5, IsRequired = true)] public string CreatedUtc;
            [DataMember(Name = "payload", Order = 6, IsRequired = true)] public string Payload;
            [DataMember(Name = "checksum", Order = 7, IsRequired = true)] public string Checksum;

            public Document(SaveEnvelope envelope)
            {
                Format = envelope.Format;
                Kind = envelope.Kind;
                SchemaVersion = envelope.SchemaVersion;
                ContentVersion = envelope.ContentVersion;
                GameVersion = envelope.GameVersion;
                CreatedUtc = envelope.CreatedUtc;
                Payload = envelope.Payload;
                Checksum = envelope.Checksum;
            }
        }
    }
}
