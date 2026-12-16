using System;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using Sim.Core.Snapshot;
using SaveResult = Sim.Core.SaveOperationResult<Sim.Core.SaveEnvelope>;

namespace Sim.Core
{
    public sealed class RunSaveFileSlots
    {
        private readonly string _directory;

        public RunSaveFileSlots(string directory) => _directory = Path.GetFullPath(directory);

        public SaveResult Read(string farmId, int runOrdinal)
        {
            string? path = SlotPath(farmId, runOrdinal);
            return path == null ? InvalidRun() : SaveFileStore.Read(path);
        }

        public SaveResult Create(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost) =>
            Write(farmId, runOrdinal, envelope, isHost, create: true);

        public SaveResult Overwrite(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost) =>
            Write(farmId, runOrdinal, envelope, isHost, create: false);

        private SaveResult Write(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost, bool create)
        {
            if (!isHost)
                return SaveResult.Failure(SaveErrorCode.InvariantViolation, "Only the host can write RunSave.");
            string? path = SlotPath(farmId, runOrdinal);
            if (path == null) return InvalidRun();
            bool exists = File.Exists(path);
            if (create && exists)
                return SaveResult.Failure(SaveErrorCode.InvariantViolation, "This run already has a save slot.");
            if (!create && !exists)
                return SaveResult.Failure(SaveErrorCode.FileNotFound, "This run has no save slot to overwrite.");
            if (envelope == null || envelope.Kind != SaveKind.RunSave || envelope.SchemaVersion != RunSaveSnapshot.SchemaVersion)
                return SaveResult.Failure(SaveErrorCode.InvalidFormat, "Expected a current RunSave envelope.");

            return create
                ? SaveFileStore.Write(path, envelope, File.Move)
                : SaveFileStore.Write(path, envelope, (temp, destination) => File.Replace(temp, destination, null));
        }

        private string? SlotPath(string farmId, int runOrdinal)
        {
            if (string.IsNullOrWhiteSpace(farmId) || runOrdinal < 1) return null;
            try
            {
                using var sha = SHA256.Create();
                string farm = BitConverter.ToString(sha.ComputeHash(SnapshotRules.Utf8.GetBytes(farmId))).Replace("-", "");
                return Path.Combine(_directory, $"run-{farm}-{runOrdinal.ToString(CultureInfo.InvariantCulture)}.json");
            }
            catch (EncoderFallbackException)
            {
                return null;
            }
        }

        private static SaveResult InvalidRun() =>
            SaveResult.Failure(SaveErrorCode.InvariantViolation, "A farm ID and positive run ordinal are required.");
    }
}
