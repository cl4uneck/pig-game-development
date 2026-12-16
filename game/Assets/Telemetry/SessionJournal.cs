#nullable enable

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace Pig.Game.Telemetry
{
    /// <summary>
    /// Writes one side of a session (host or tester) as telemetry JSONL at the current position of a
    /// caller-owned writable stream. Rows follow content/schemas/session-event.schema.json; invalid
    /// values and broken attempt keys are rejected before anything is written.
    /// </summary>
    public sealed partial class SessionJournal
    {
        private const string HostSlot = "host";
        private static readonly Regex SessionIdPattern = new Regex(@"\A[a-z0-9][a-z0-9_-]{1,63}\z");
        private static readonly Regex SlotPattern = new Regex(@"\A(host|tester-[0-9]{2,3})\z");
        private static readonly Regex GameVersionPattern = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\z");
        private static readonly Regex AttemptIdPattern = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\z");
        private readonly Stream output;
        private readonly string testSessionId;
        private readonly string testerSlot;
        private readonly string gameVersion;
        private readonly object writeLock = new object();

        // Client attempt key state (testSessionId and testerSlot are fixed per journal), mirroring
        // duplicate_attempt and orphan_attempt in tools/telemetry/validate_session_log.py.
        private readonly Dictionary<string, Attempt> attempts = new Dictionary<string, Attempt>(StringComparer.Ordinal);

        /// <param name="output">The caller owns the stream and positions it for append if needed.</param>
        /// <param name="testSessionId">The assigned QA session identifier.</param>
        /// <param name="testerSlot">The QA slot: host or tester-NN.</param>
        /// <param name="gameVersion">The build version or commit SHA.</param>
        public SessionJournal(Stream output, string testSessionId, string testerSlot, string gameVersion)
        {
            if (output == null)
                throw new ArgumentNullException(nameof(output));
            if (!output.CanWrite)
                throw new ArgumentException("Expected a writable journal stream.", nameof(output));
            if (testSessionId == null || !SessionIdPattern.IsMatch(testSessionId))
                throw new ArgumentException("Invalid test session identifier.", nameof(testSessionId));
            if (testerSlot == null || !SlotPattern.IsMatch(testerSlot))
                throw new ArgumentException("Expected the host slot or a tester slot.", nameof(testerSlot));
            if (gameVersion == null || !GameVersionPattern.IsMatch(gameVersion))
                throw new ArgumentException("Invalid game version.", nameof(gameVersion));

            this.output = output;
            this.testSessionId = testSessionId;
            this.testerSlot = testerSlot;
            this.gameVersion = gameVersion;
        }

        private bool IsHost => testerSlot == HostSlot;

        public void RecordSessionCreated(DateTimeOffset timestamp, string joinMode, string joinMethod)
        {
            RequireHost();
            WriteNetwork("session_created", timestamp, joinMode, joinMethod, "");
        }

        public void RecordPlayersJoined(DateTimeOffset timestamp, string joinMode, string joinMethod, int playerCount)
        {
            RequireHost();
            if (playerCount < 1)
                throw new ArgumentOutOfRangeException(nameof(playerCount), "Expected at least one player.");

            WriteNetwork("players_joined", timestamp, joinMode, joinMethod,
                ",\"playerCount\":" + playerCount.ToString(CultureInfo.InvariantCulture));
        }

        /// <summary>
        /// A player pressed Connect. A transport retry repeats the same attemptId and press time;
        /// a new press needs a new attemptId.
        /// </summary>
        public void RecordConnectAttempt(
            DateTimeOffset timestamp, string joinMode, string joinMethod, string attemptId, DateTimeOffset pressTime)
        {
            RequireClient();
            RequireAttemptId(attemptId);
            string press = FormatUtc(pressTime);
            string extra = ",\"attemptId\":\"" + attemptId + "\",\"tPressUtc\":\"" + press + "\"";

            WriteNetwork("connect_attempt", timestamp, joinMode, joinMethod, extra, () =>
            {
                if (attempts.TryGetValue(attemptId, out Attempt? known))
                {
                    if (known.PressUtc != press)
                        throw new InvalidOperationException("A new press needs a new attempt identifier.");
                    return () => { };
                }
                return () => attempts.Add(attemptId, new Attempt(press));
            });
        }

        public void RecordConnectResult(
            DateTimeOffset timestamp, string joinMode, string joinMethod, string attemptId,
            string outcome, string reason, long connectMs)
        {
            RequireClient();
            RequireAttemptId(attemptId);
            if (outcome != "ok" && outcome != "fail" && outcome != "timeout" && outcome != "cancel")
                throw new ArgumentException("Invalid connect outcome.", nameof(outcome));
            if (reason != "connected" && reason != "transport_timeout")
                throw new ArgumentException("Invalid connect reason.", nameof(reason));
            if (connectMs < 0)
                throw new ArgumentOutOfRangeException(nameof(connectMs), "Expected a non-negative duration.");

            string extra = ",\"attemptId\":\"" + attemptId + "\",\"outcome\":\"" + outcome +
                "\",\"reason\":\"" + reason + "\",\"connectMs\":" + connectMs.ToString(CultureInfo.InvariantCulture);
            WriteNetwork("connect_result", timestamp, joinMode, joinMethod, extra, () =>
            {
                Attempt attempt = StartedAttempt(attemptId);
                if (attempt.HasResult)
                    throw new InvalidOperationException("The attempt already has a result.");
                return () => attempt.HasResult = true;
            });
        }

        /// <summary>
        /// First replicated game tick. On a tester slot the attempt must be recorded first; the host
        /// passes its own attemptId.
        /// </summary>
        public void RecordNetPlayStarted(
            DateTimeOffset timestamp, string joinMode, string joinMethod, string attemptId, long tick)
        {
            RequireAttemptId(attemptId);
            if (tick < 1)
                throw new ArgumentOutOfRangeException(nameof(tick), "Expected a replicated tick of at least one.");

            string extra = ",\"attemptId\":\"" + attemptId + "\",\"tick\":" + tick.ToString(CultureInfo.InvariantCulture);
            WriteNetwork("net_play_started", timestamp, joinMode, joinMethod, extra, () =>
            {
                Attempt attempt;
                if (IsHost)
                {
                    if (!attempts.TryGetValue(attemptId, out Attempt? hostAttempt))
                    {
                        hostAttempt = new Attempt("");
                        return () =>
                        {
                            hostAttempt.HasPlayStarted = true;
                            attempts.Add(attemptId, hostAttempt);
                        };
                    }
                    attempt = hostAttempt;
                }
                else
                {
                    attempt = StartedAttempt(attemptId);
                }

                if (attempt.HasPlayStarted)
                    throw new InvalidOperationException("Play already started for the attempt.");
                return () => attempt.HasPlayStarted = true;
            });
        }

        private void RequireHost()
        {
            if (!IsHost)
                throw new InvalidOperationException("Session events require the host slot.");
        }

        private void RequireClient()
        {
            if (IsHost)
                throw new InvalidOperationException("Connect events require a tester slot.");
        }

        private static void RequireAttemptId(string attemptId)
        {
            if (attemptId == null || !AttemptIdPattern.IsMatch(attemptId))
                throw new ArgumentException("Invalid attempt identifier.", nameof(attemptId));
        }

        private Attempt StartedAttempt(string attemptId)
        {
            if (!attempts.TryGetValue(attemptId, out Attempt? attempt))
                throw new InvalidOperationException("The attempt was not recorded in this journal.");
            return attempt;
        }

        private static string FormatUtc(DateTimeOffset timestamp)
        {
            return timestamp.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
        }

        private void WriteNetwork(
            string eventName, DateTimeOffset timestamp, string joinMode, string joinMethod, string extra,
            Func<Action>? check = null)
        {
            if (joinMode != "direct" && joinMode != "relay")
                throw new ArgumentException("Invalid join mode.", nameof(joinMode));
            if (joinMethod != "code" && joinMethod != "ip" && joinMethod != "overlay")
                throw new ArgumentException("Invalid join method.", nameof(joinMethod));

            Write(eventName, timestamp, $",\"joinMode\":\"{joinMode}\",\"joinMethod\":\"{joinMethod}\"{extra}", check);
        }

        /// <param name="extra">Pre-validated event fields, each starting with a comma.</param>
        /// <param name="check">
        /// Runs under the write lock before writing; throws to reject the row, otherwise returns the
        /// state change to apply once the row is written.
        /// </param>
        private void Write(string eventName, DateTimeOffset timestamp, string extra, Func<Action>? check = null)
        {
            // The schema allowlists exclude characters that require JSON escaping.
            string line = $"{{\"event\":\"{eventName}\",\"testSessionId\":\"{testSessionId}\"," +
                $"\"testerSlot\":\"{testerSlot}\",\"gameVersion\":\"{gameVersion}\",\"tUtc\":\"{FormatUtc(timestamp)}\"{extra}}}\n";
            byte[] bytes = Encoding.UTF8.GetBytes(line);

            lock (writeLock)
            {
                Action commit = check == null ? () => { } : check();
                output.Write(bytes, 0, bytes.Length);
                output.Flush();
                commit();
            }
        }

        private sealed class Attempt
        {
            public Attempt(string pressUtc)
            {
                PressUtc = pressUtc;
            }

            public string PressUtc { get; }
            public bool HasResult { get; set; }
            public bool HasPlayStarted { get; set; }
        }
    }
}
