using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Canonical private section of <see cref="SimWorldState"/> that carries the host run flow
    /// snapshot and the IDs of accepted escape attempts (R16, R30, ADR-006). Restoring it resumes
    /// the flow with its generation, day, phase, wariness and kill-test flag, and keeps
    /// re-delivered crossings from drawing RNG or rolling the escape again.
    /// </summary>
    public sealed class EscapeRunSnapshot
    {
        public const string SectionKey = "escape.run.v2";
        private const string LegacySectionKey = "escape.run.v1";
        private const string PositionKey = "escape.rng.v1";

        private const byte FormatVersion = 2;
        private const int HeaderSize = 4 + 1;
        private static readonly byte[] Magic = { (byte)'P', (byte)'K', (byte)'E', (byte)'R' };

        private readonly long[] _committedAttemptIds;

        public RunFlowSnapshot Flow { get; }
        internal ulong? CommittedPosition { get; }

        /// <summary>Accepted escape attempt IDs in ascending order.</summary>
        public IReadOnlyList<long> CommittedAttemptIds { get; }

        /// <summary>Pass <see cref="EscapeAttemptCommit.CommittedAttemptIds"/> directly to preserve
        /// the position. Plain ID lists can describe a flow but cannot verify its RNG on resume.</summary>
        public EscapeRunSnapshot(RunFlowSnapshot flow, IEnumerable<long>? committedAttemptIds = null)
            : this(flow, committedAttemptIds, (committedAttemptIds as EscapeAttemptHistory)?.Position) { }

        private EscapeRunSnapshot(RunFlowSnapshot flow, IEnumerable<long>? committedAttemptIds, ulong? position)
        {
            Flow = flow ?? throw new ArgumentNullException(nameof(flow));
            var ids = new List<long>();
            if (committedAttemptIds != null)
            {
                foreach (long attemptId in committedAttemptIds) ids.Add(attemptId);
                ids.Sort();
                for (int i = 1; i < ids.Count; i++)
                {
                    if (ids[i] == ids[i - 1])
                        throw new ArgumentException($"Duplicate escape attempt ID {ids[i]}.", nameof(committedAttemptIds));
                }
            }
            if (!IsPossibleCount(flow, ids.Count))
                throw new ArgumentException("Attempt IDs do not match the run flow.", nameof(committedAttemptIds));
            _committedAttemptIds = ids.ToArray();
            CommittedPosition = position;
            CommittedAttemptIds = new EscapeAttemptHistory(_committedAttemptIds, position);
        }

        private static bool IsPossibleCount(RunFlowSnapshot flow, int count)
        {
            if (flow.Stage == 0) return count == 0;
            // Each return consumes one distinct ID. Death and solo escape consume another
            // without raising wariness. Earlier deaths may have already resumed the day.
            bool extraAttempt = flow.State == RunFlowState.DeathTag ||
                (!flow.GroupEnding && (flow.State == RunFlowState.Ending || flow.EndReason == RunEndReason.Escaped));
            return extraAttempt ? count > flow.Wariness : count >= flow.Wariness;
        }

        public void StoreIn(SimWorldState world)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (!CommittedPosition.HasValue && _committedAttemptIds.Length != 0)
                throw new InvalidOperationException(
                    "Missing escape RNG position. Pass EscapeAttemptCommit.CommittedAttemptIds directly without copying.");
            // Before the first attempt, even a pre-advanced stream is valid. Afterwards only
            // the captured position can witness history, since the shared RNG may be rewound.
            ulong state = CommittedPosition ?? world.Rng?.Get(RunScoringCalculator.DefaultEscapeStreamName).State
                ?? throw new ArgumentException("World has no shared RNG streams.", nameof(world));
            byte[] history = CanonicalBytes();
            Span<byte> position = stackalloc byte[2 * sizeof(ulong)];
            BinaryPrimitives.WriteUInt64LittleEndian(position, state);
            BinaryPrimitives.WriteUInt64LittleEndian(position.Slice(sizeof(ulong)), HistoryHash(position, history));
            world.RemovePrivateState(LegacySectionKey);
            world.SetPrivateState(SectionKey, history);
            world.SetPrivateState(PositionKey, position);
        }

        private static ulong HistoryHash(ReadOnlySpan<byte> position, ReadOnlySpan<byte> history) =>
            StableHash.Fnv1a64(history, StableHash.Fnv1a64(position.Slice(0, sizeof(ulong))));

        /// <summary>Reads the section back; missing, truncated or non-canonical data throws <see cref="FormatException"/>.</summary>
        public static EscapeRunSnapshot Restore(SimSnapshot snapshot) => Restore(snapshot, out _);

        private static EscapeRunSnapshot Restore(SimSnapshot snapshot, out bool legacy)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            legacy = false;
            ReadOnlyMemory<byte>? history = null;
            ReadOnlyMemory<byte>? position = null;
            foreach (var section in snapshot.PrivateState)
            {
                if (section.Key == PositionKey) position = section.Data;
                if (section.Key != SectionKey && section.Key != LegacySectionKey) continue;
                if (history.HasValue) throw new FormatException("Conflicting escape snapshot versions.");
                legacy = section.Key == LegacySectionKey;
                history = section.Data;
            }
            if (!history.HasValue) throw new FormatException($"Missing private section '{SectionKey}'.");
            if (!legacy && !position.HasValue)
                throw new FormatException($"Missing private section '{PositionKey}'.");
            ulong? state = null;
            if (position.HasValue)
            {
                var bytes = position.Value.Span;
                if (legacy || bytes.Length != 2 * sizeof(ulong) ||
                    BinaryPrimitives.ReadUInt64LittleEndian(bytes.Slice(sizeof(ulong))) != HistoryHash(bytes, history.Value.Span))
                    throw new FormatException("Escape RNG position does not match the saved history.");
                state = BinaryPrimitives.ReadUInt64LittleEndian(bytes);
            }
            return Parse(history.Value.Span, legacy, state);
        }

        /// <summary>
        /// RunSave treats private sections as opaque. Stage the load so a malformed escape section
        /// cannot replace the live world or advance its RNG. Bind a fresh commit only on success.
        /// Legacy saves are migrated with <see cref="ScoringConfig.Default"/>. For a run using a
        /// custom scoring configuration, pass that configuration to the overload accepting scoring.
        /// </summary>
        public static SaveOperationResult<(string Layout, EscapeRunSnapshot Run)> RestoreRunSave(
            SaveEnvelope envelope, SimWorldState world) => RestoreRunSave(envelope, world, ScoringConfig.Default);

        /// <summary>Use the run's scoring configuration when it permits one-roll deaths before stage four.</summary>
        public static SaveOperationResult<(string Layout, EscapeRunSnapshot Run)> RestoreRunSave(
            SaveEnvelope envelope, SimWorldState world, ScoringConfig scoring)
        {
            if (scoring == null) throw new ArgumentNullException(nameof(scoring));
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (world.Rng == null)
                throw new ArgumentException("Restored world has no shared RNG streams.", nameof(world));

            var streams = new RngStreams(world.Rng.RunSeed);
            var candidate = new SimWorldState(rng: streams);
            var result = RunSaveSnapshot.Restore(envelope, candidate);
            if (!result.IsSuccess)
                return SaveOperationResult<(string, EscapeRunSnapshot)>.Failure(result.ErrorCode, result.ErrorMessage);

            var snapshot = candidate.Capture();
            EscapeRunSnapshot run;
            try
            {
                run = Restore(snapshot, out bool legacy);
                if (legacy)
                {
                    run = run.MigrateV1(streams, scoring);
                    run.StoreIn(candidate);
                    snapshot = candidate.Capture();
                }
                if (!run.MatchesPosition(streams))
                    throw new FormatException("Escape RNG does not match the saved attempts.");
            }
            catch (FormatException error)
            {
                return SaveOperationResult<(string, EscapeRunSnapshot)>.Failure(
                    SaveErrorCode.InvariantViolation, error.Message);
            }

            world.Apply(snapshot);
            return SaveOperationResult<(string, EscapeRunSnapshot)>.Success((result.Value, run));
        }

        internal bool MatchesPosition(RngStreams streams) =>
            CommittedPosition == streams.Get(RunScoringCalculator.DefaultEscapeStreamName).State;

        // V1 has no independent position witness. It cannot detect erased IDs after a
        // resolved death or rollbacks above the minimum. Anchor the surviving state in v2.
        private EscapeRunSnapshot MigrateV1(RngStreams streams, ScoringConfig scoring)
        {
            ulong savedState = streams.Get(RunScoringCalculator.DefaultEscapeStreamName).State;
            long minimum = (long)_committedAttemptIds.Length + Flow.Wariness;
            bool oneRollDeathPossible = false;
            for (int stage = 1; stage <= Flow.Stage; stage++)
                oneRollDeathPossible |= RunScoringCalculator.IsDeathCertainOnFailure(stage, scoring.GetFailDeathProb(stage));
            if (!oneRollDeathPossible)
            {
                // A solo escape ends attempts. Closing or abandoning can interrupt that ending.
                bool possibleEscape = !Flow.GroupEnding && (Flow.State == RunFlowState.Ending ||
                    Flow.State == RunFlowState.RunEnded || Flow.State == RunFlowState.SessionClosed);
                minimum = Math.Max(minimum, 2L * _committedAttemptIds.Length - (possibleEscape ? 1 : 0));
            }

            var probe = RngStreams.Create(streams.RunSeed, RunScoringCalculator.DefaultEscapeStreamName);
            for (long i = 0; i < minimum; i++)
            {
                if (probe.State == savedState) throw new FormatException("Legacy escape RNG precedes the saved attempts.");
                probe.NextUInt();
            }
            return new EscapeRunSnapshot(Flow, _committedAttemptIds, savedState);
        }

        private static EscapeRunSnapshot Parse(ReadOnlySpan<byte> data, bool legacy, ulong? position)
        {
            const int minimumSize = HeaderSize + RunFlowSnapshot.SerializedSize + 4;
            if (data.Length < minimumSize)
                throw new FormatException("Escape run snapshot is truncated.");
            if (!data.Slice(0, Magic.Length).SequenceEqual(Magic))
                throw new FormatException("Bad escape run snapshot magic.");
            if (data[Magic.Length] != (legacy ? 1 : FormatVersion))
                throw new FormatException($"Unsupported escape run snapshot version {data[Magic.Length]}.");

            RunFlowSnapshot flow;
            int flowLength;
            try
            {
                flow = RunFlowSnapshot.DeserializePrefix(data.Slice(HeaderSize), out flowLength);
            }
            catch (FormatException error)
            {
                throw new FormatException("Invalid escape run snapshot flow: " + error.Message, error);
            }

            int idsOffset = HeaderSize + flowLength;
            if (data.Length - idsOffset < 4)
                throw new FormatException("Escape run snapshot is truncated.");
            int count = BinaryPrimitives.ReadInt32LittleEndian(data.Slice(idsOffset, 4));
            idsOffset += 4;
            if ((long)count * sizeof(long) != data.Length - idsOffset || !IsPossibleCount(flow, count))
                throw new FormatException($"Bad escape attempt count {count}.");

            var ids = new long[count];
            for (int i = 0; i < count; i++)
            {
                ids[i] = BinaryPrimitives.ReadInt64LittleEndian(data.Slice(idsOffset + i * sizeof(long), sizeof(long)));
                if (i > 0 && ids[i] <= ids[i - 1])
                    throw new FormatException("Escape attempt IDs must be unique and in ascending order.");
            }
            return new EscapeRunSnapshot(flow, ids, position);
        }

        private byte[] CanonicalBytes()
        {
            byte[] flowBytes = Flow.Serialize();
            int size = HeaderSize + flowBytes.Length + 4 + checked(_committedAttemptIds.Length * sizeof(long));
            var bytes = new byte[size];
            var span = bytes.AsSpan();
            Magic.AsSpan().CopyTo(span);
            span[Magic.Length] = FormatVersion;
            flowBytes.AsSpan().CopyTo(span.Slice(HeaderSize));
            int offset = HeaderSize + flowBytes.Length;
            BinaryPrimitives.WriteInt32LittleEndian(span.Slice(offset), _committedAttemptIds.Length);
            offset += 4;
            foreach (long attemptId in _committedAttemptIds)
            {
                BinaryPrimitives.WriteInt64LittleEndian(span.Slice(offset), attemptId);
                offset += sizeof(long);
            }
            return bytes;
        }
    }
}
