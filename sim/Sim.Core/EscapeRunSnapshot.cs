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
        public const string SectionKey = "escape.run.v1";
        private const string PositionKey = "escape.rng.v1";

        private const byte FormatVersion = 1;
        private const int HeaderSize = 4 + 1;
        private static readonly byte[] Magic = { (byte)'P', (byte)'K', (byte)'E', (byte)'R' };

        private readonly long[] _committedAttemptIds;

        public RunFlowSnapshot Flow { get; }

        /// <summary>Accepted escape attempt IDs in ascending order.</summary>
        public IReadOnlyList<long> CommittedAttemptIds { get; }

        public EscapeRunSnapshot(RunFlowSnapshot flow, IEnumerable<long>? committedAttemptIds = null)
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
            CommittedAttemptIds = Array.AsReadOnly(_committedAttemptIds);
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
            world.SetPrivateState(SectionKey, CanonicalBytes());
            if (_committedAttemptIds.Length == 0 || world.Rng == null)
            {
                world.RemovePrivateState(PositionKey);
                return;
            }

            // Bind the accepted history to its exact stream position, including any prior draws.
            Span<byte> position = stackalloc byte[sizeof(ulong)];
            BinaryPrimitives.WriteUInt64LittleEndian(position,
                world.Rng.Get(RunScoringCalculator.DefaultEscapeStreamName).State);
            world.SetPrivateState(PositionKey, position);
        }

        /// <summary>Reads the section back; missing, truncated or non-canonical data throws <see cref="FormatException"/>.</summary>
        public static EscapeRunSnapshot Restore(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            foreach (var section in snapshot.PrivateState)
            {
                if (!string.Equals(section.Key, SectionKey, StringComparison.Ordinal)) continue;
                return Parse(section.Data.Span);
            }
            throw new FormatException($"Missing private section '{SectionKey}'.");
        }

        /// <summary>
        /// RunSave treats private sections as opaque. Stage the load so a malformed escape section
        /// cannot replace the live world or advance its RNG. Bind a fresh commit only on success.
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
                run = Restore(snapshot);
            }
            catch (FormatException error)
            {
                return SaveOperationResult<(string, EscapeRunSnapshot)>.Failure(
                    SaveErrorCode.InvariantViolation, error.Message);
            }

            if (!run.MatchesEscapeStream(snapshot, streams, scoring))
                return SaveOperationResult<(string, EscapeRunSnapshot)>.Failure(
                    SaveErrorCode.InvariantViolation, "Escape RNG does not match the saved attempts.");

            world.Apply(snapshot);
            return SaveOperationResult<(string, EscapeRunSnapshot)>.Success((result.Value, run));
        }

        private bool MatchesEscapeStream(SimSnapshot snapshot, RngStreams streams, ScoringConfig scoring)
        {
            if (_committedAttemptIds.Length == 0) return true;
            const string name = RunScoringCalculator.DefaultEscapeStreamName;
            ulong savedState = streams.Get(name).State;
            foreach (var section in snapshot.PrivateState)
            {
                if (section.Key != PositionKey) continue;
                if (section.Data.Length != sizeof(ulong) ||
                    BinaryPrimitives.ReadUInt64LittleEndian(section.Data.Span) != savedState) return false;
                return HasRequiredDraws(streams.RunSeed, savedState, scoring);
            }
            // A legacy history without a position cannot prove that no roll was lost.
            return false;
        }

        private bool HasRequiredDraws(ulong seed, ulong savedState, ScoringConfig scoring)
        {
            // StoreIn can also be given an already mismatched world. Each return took two
            // rolls. So did every death until a stage with guaranteed death on failure.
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

            var probe = RngStreams.Create(seed, RunScoringCalculator.DefaultEscapeStreamName);
            for (long i = 0; i < minimum; i++)
            {
                if (probe.State == savedState) return false;
                probe.NextUInt();
            }
            return true;
        }

        private static EscapeRunSnapshot Parse(ReadOnlySpan<byte> data)
        {
            const int minimumSize = HeaderSize + RunFlowSnapshot.SerializedSize + 4;
            if (data.Length < minimumSize)
                throw new FormatException("Escape run snapshot is truncated.");
            if (!data.Slice(0, Magic.Length).SequenceEqual(Magic))
                throw new FormatException("Bad escape run snapshot magic.");
            if (data[Magic.Length] != FormatVersion)
                throw new FormatException($"Unsupported escape run snapshot version {data[Magic.Length]}.");

            RunFlowSnapshot flow;
            try
            {
                flow = RunFlowSnapshot.Deserialize(data.Slice(HeaderSize, RunFlowSnapshot.SerializedSize));
            }
            catch (FormatException error)
            {
                throw new FormatException("Invalid escape run snapshot flow: " + error.Message, error);
            }

            int idsOffset = HeaderSize + RunFlowSnapshot.SerializedSize;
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
            return new EscapeRunSnapshot(flow, ids);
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
