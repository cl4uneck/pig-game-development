using System;
using System.Collections.Generic;
using System.Globalization;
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

                return new EnvelopeReader(SnapshotRules.Utf8.GetString(bytes)).Read();
            }
            catch (Exception error) when (error is FileNotFoundException || error is DirectoryNotFoundException)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileNotFound, "Save not found.");
            }
            catch (Exception error) when (error is FormatException || error is OverflowException ||
                error is DecoderFallbackException)
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.InvalidFormat, "Invalid save JSON.");
            }
            catch (Exception error) when (IsFileError(error))
            {
                return SaveOperationResult<SaveEnvelope>.Failure(SaveErrorCode.FileError, "Cannot read save: " + error.Message);
            }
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
                EnvelopeReader.ValidatePayload(envelope.Payload);
                string destination = Path.GetFullPath(path);
                string temporary = Path.Combine(Path.GetDirectoryName(destination)!, Path.GetRandomFileName());
                using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    pending = temporary;
                    WriteDocument(file, envelope);
                    file.Flush(flushToDisk: true);
                }
                commit(temporary, destination);
                pending = null;
                return validation;
            }
            catch (Exception error) when (error is SerializationException || error is XmlException ||
                error is FormatException || error is OverflowException || error is EncoderFallbackException)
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

        private static void WriteDocument(Stream file, SaveEnvelope envelope)
        {
            var serializer = new DataContractJsonSerializer(typeof(string));
            void Raw(string text)
            {
                byte[] bytes = SnapshotRules.Utf8.GetBytes(text);
                file.Write(bytes, 0, bytes.Length);
            }

            Raw("{\"format\":");
            serializer.WriteObject(file, envelope.Format);
            Raw(",\"kind\":");
            serializer.WriteObject(file, envelope.Kind.ToString());
            Raw(",\"schemaVersion\":" + envelope.SchemaVersion.ToString(CultureInfo.InvariantCulture));
            Raw(",\"contentVersion\":");
            serializer.WriteObject(file, envelope.ContentVersion);
            Raw(",\"gameVersion\":");
            serializer.WriteObject(file, envelope.GameVersion);
            Raw(",\"createdUtc\":");
            serializer.WriteObject(file, envelope.CreatedUtc);
            Raw(",\"payload\":");
            Raw(envelope.Payload);
            Raw(",\"checksum\":");
            serializer.WriteObject(file, envelope.Checksum);
            Raw("}");
        }

        // Sim.Core targets netstandard2.1 without packages. The checksum covers the original
        // payload text, including escapes and whitespace. Never deserialize and re-emit it.
        private sealed class EnvelopeReader
        {
            private const int MaxPayloadDepth = 64;
            private readonly string _text;
            private int _index;
            private char Current => _index < _text.Length ? _text[_index] : '\0';

            public EnvelopeReader(string text) => _text = text;

            public SaveOperationResult<SaveEnvelope> Read()
            {
                var fields = new Dictionary<string, string>(StringComparer.Ordinal);
                bool numericKind = false, quotedPayload = false;
                SkipSpace();
                Expect('{');
                do
                {
                    SkipSpace();
                    string name = ReadString();
                    SkipSpace();
                    Expect(':');
                    int start = _index;
                    SkipSpace();
                    string value;
                    switch (name)
                    {
                        case "payload":
                            quotedPayload = Current == '"';
                            if (quotedPayload) value = ReadString();
                            else
                            {
                                ReadObject();
                                SkipSpace();
                                value = _text.Substring(start, _index - start);
                            }
                            break;
                        case "kind":
                            numericKind = Current != '"';
                            value = numericKind ? ReadInteger() : ReadString();
                            break;
                        case "schemaVersion":
                            value = ReadInteger();
                            break;
                        case "format": case "contentVersion": case "gameVersion":
                        case "createdUtc": case "checksum": case "$schema":
                            value = ReadString();
                            break;
                        default:
                            throw new FormatException();
                    }
                    if (!fields.TryAdd(name, value)) throw new FormatException();
                    SkipSpace();
                } while (Take(','));
                Expect('}');
                End();

                // The old DataContract writer always paired a numeric enum with a JSON string.
                if (numericKind != quotedPayload) throw new FormatException();
                string Field(string key) => fields.TryGetValue(key, out var text) ? text : throw new FormatException();
                var kind = (numericKind, Field("kind")) switch
                {
                    (false, nameof(SaveKind.HostMetaSave)) or (true, "0") => SaveKind.HostMetaSave,
                    (false, nameof(SaveKind.RunSave)) or (true, "1") => SaveKind.RunSave,
                    (false, nameof(SaveKind.GuestJournal)) or (true, "2") => SaveKind.GuestJournal,
                    _ => throw new FormatException()
                };
                var envelope = new SaveEnvelope(Field("format"), kind,
                    int.Parse(Field("schemaVersion"), CultureInfo.InvariantCulture), Field("contentVersion"),
                    Field("gameVersion"), Field("createdUtc"), Field("payload"), Field("checksum"));
                var result = envelope.Validate();
                if (result.IsSuccess && quotedPayload) ValidatePayload(envelope.Payload);
                return result;
            }

            public static void ValidatePayload(string text)
            {
                var reader = new EnvelopeReader(text);
                reader.SkipSpace();
                reader.ReadObject();
                reader.End();
            }

            private void ReadObject()
            {
                if (Current != '{') throw new FormatException();
                SkipValue(0);
            }

            private void SkipValue(int depth)
            {
                SkipSpace();
                if (Current is '{' or '[')
                {
                    if (depth >= MaxPayloadDepth) throw new FormatException();
                    bool isObject = _text[_index++] == '{';
                    char end = isObject ? '}' : ']';
                    SkipSpace();
                    if (Take(end)) return;
                    do
                    {
                        if (isObject)
                        {
                            SkipSpace();
                            ReadString(skip: true);
                            SkipSpace();
                            Expect(':');
                        }
                        SkipValue(depth + 1);
                        SkipSpace();
                    } while (Take(','));
                    Expect(end);
                }
                else if (Current == '"') ReadString(skip: true);
                else if (Current is 't' or 'f' or 'n')
                {
                    string literal = Current == 't' ? "true" : Current == 'f' ? "false" : "null";
                    foreach (char c in literal) Expect(c);
                }
                else
                {
                    SkipInteger();
                    if (Take('.')) Digits();
                    if (Take('e') || Take('E'))
                    {
                        if (!Take('+')) Take('-');
                        Digits();
                    }
                }
            }

            private string ReadInteger()
            {
                int start = _index;
                SkipInteger();
                return _text.Substring(start, _index - start);
            }

            private void SkipInteger()
            {
                Take('-');
                if (!Take('0')) Digits();
            }

            private void Digits()
            {
                int start = _index;
                while (Current is >= '0' and <= '9') _index++;
                if (_index == start) throw new FormatException();
            }

            private string ReadString(bool skip = false)
            {
                Expect('"');
                var decoded = skip ? null : new StringBuilder();
                bool needsLowSurrogate = false;
                while (!Take('"'))
                {
                    if (Current < ' ') throw new FormatException();
                    char c = _text[_index++];
                    if (c == '\\')
                    {
                        if (_index == _text.Length) throw new FormatException();
                        c = _text[_index++] switch
                        {
                            '"' => '"', '\\' => '\\', '/' => '/', 'b' => '\b', 'f' => '\f',
                            'n' => '\n', 'r' => '\r', 't' => '\t', 'u' => ReadHex(),
                            _ => throw new FormatException()
                        };
                    }
                    if (char.IsLowSurrogate(c) != needsLowSurrogate) throw new FormatException();
                    needsLowSurrogate = char.IsHighSurrogate(c);
                    decoded?.Append(c);
                }
                if (needsLowSurrogate) throw new FormatException();
                return decoded?.ToString() ?? string.Empty;
            }

            private char ReadHex()
            {
                if (_text.Length - _index < 4) throw new FormatException();
                var hex = _text.AsSpan(_index, 4);
                foreach (char c in hex)
                    if (!Uri.IsHexDigit(c)) throw new FormatException();
                _index += 4;
                return (char)ushort.Parse(hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
            }

            private bool Take(char c)
            {
                if (Current != c) return false;
                _index++;
                return true;
            }

            private void Expect(char c)
            {
                if (!Take(c)) throw new FormatException();
            }

            private void SkipSpace()
            {
                while (Current is ' ' or '\t' or '\n' or '\r') _index++;
            }

            private void End()
            {
                SkipSpace();
                if (_index != _text.Length) throw new FormatException();
            }
        }
    }
}
