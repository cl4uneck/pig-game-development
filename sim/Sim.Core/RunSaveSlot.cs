using System.Collections.Generic;

namespace Sim.Core
{
    public enum RunSaveSlotError
    {
        None,
        HostRequired,
        InvalidRun,
        AlreadyExists,
        NotFound,
        InvalidEnvelope
    }

    public sealed class RunSaveSlotResult
    {
        public bool IsSuccess => ErrorCode == RunSaveSlotError.None;
        public RunSaveSlotError ErrorCode { get; }
        public string ErrorMessage { get; }

        internal RunSaveSlotResult(RunSaveSlotError errorCode, string errorMessage)
        {
            ErrorCode = errorCode;
            ErrorMessage = errorMessage;
        }
    }

    public sealed class RunSaveSlots
    {
        private readonly Dictionary<(string FarmId, int RunOrdinal), SaveEnvelope> _slots = new();

        public SaveEnvelope? Read(string farmId, int runOrdinal) =>
            _slots.TryGetValue((farmId, runOrdinal), out var envelope) ? envelope : null;

        public RunSaveSlotResult Create(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost) =>
            Write(farmId, runOrdinal, envelope, isHost, create: true);

        public RunSaveSlotResult Overwrite(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost) =>
            Write(farmId, runOrdinal, envelope, isHost, create: false);

        private RunSaveSlotResult Write(string farmId, int runOrdinal, SaveEnvelope? envelope, bool isHost, bool create)
        {
            if (!isHost)
                return new RunSaveSlotResult(RunSaveSlotError.HostRequired, "Only the host can write RunSave.");
            if (string.IsNullOrWhiteSpace(farmId) || runOrdinal < 1)
                return new RunSaveSlotResult(RunSaveSlotError.InvalidRun, "A farm ID and positive run ordinal are required.");

            var key = (farmId, runOrdinal);
            bool exists = _slots.ContainsKey(key);
            if (create && exists)
                return new RunSaveSlotResult(RunSaveSlotError.AlreadyExists, "This run already has a save slot.");
            if (!create && !exists)
                return new RunSaveSlotResult(RunSaveSlotError.NotFound, "This run has no save slot to overwrite.");

            if (envelope == null || envelope.Kind != SaveKind.RunSave || envelope.SchemaVersion != RunSaveSnapshot.SchemaVersion)
                return new RunSaveSlotResult(RunSaveSlotError.InvalidEnvelope, "Expected a current RunSave envelope.");
            var validation = envelope.Validate();
            if (!validation.IsSuccess)
                return new RunSaveSlotResult(RunSaveSlotError.InvalidEnvelope, validation.ErrorMessage);

            _slots[key] = envelope;
            return new RunSaveSlotResult(RunSaveSlotError.None, string.Empty);
        }
    }
}
