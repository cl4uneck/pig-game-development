using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace Pig.Game.Telemetry
{
    /// <summary>Writes host telemetry JSONL at the current position of a caller-owned writable stream.</summary>
    public sealed class SessionJournal
    {
        private static readonly Regex SessionIdPattern = new Regex(@"\A[a-z0-9][a-z0-9_-]{1,63}\z");
        private static readonly Regex GameVersionPattern = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\z");
        private readonly Stream output;
        private readonly string testSessionId;
        private readonly string gameVersion;
        private readonly object writeLock = new object();

        /// <param name="output">The caller owns the stream and positions it for append if needed.</param>
        /// <param name="testSessionId">The assigned QA session identifier.</param>
        /// <param name="testerSlot">The QA slot for the host.</param>
        /// <param name="gameVersion">The build version or commit SHA.</param>
        public SessionJournal(Stream output, string testSessionId, string testerSlot, string gameVersion)
        {
            if (output == null)
                throw new ArgumentNullException(nameof(output));
            if (!output.CanWrite)
                throw new ArgumentException("Expected a writable journal stream.", nameof(output));
            if (testSessionId == null || !SessionIdPattern.IsMatch(testSessionId))
                throw new ArgumentException("Invalid test session identifier.", nameof(testSessionId));
            if (testerSlot != "host")
                throw new ArgumentException("Expected the host slot.", nameof(testerSlot));
            if (gameVersion == null || !GameVersionPattern.IsMatch(gameVersion))
                throw new ArgumentException("Invalid game version.", nameof(gameVersion));

            this.output = output;
            this.testSessionId = testSessionId;
            this.gameVersion = gameVersion;
        }

        public void RecordSessionCreated(DateTimeOffset timestamp, string joinMode, string joinMethod)
        {
            WriteEvent("session_created", timestamp, joinMode, joinMethod);
        }

        public void RecordPlayersJoined(DateTimeOffset timestamp, string joinMode, string joinMethod, int playerCount)
        {
            if (playerCount < 1)
                throw new ArgumentOutOfRangeException(nameof(playerCount), "Expected at least one player.");

            WriteEvent("players_joined", timestamp, joinMode, joinMethod, playerCount);
        }

        private void WriteEvent(
            string eventName, DateTimeOffset timestamp, string joinMode, string joinMethod, int? playerCount = null)
        {
            if (joinMode != "direct" && joinMode != "relay")
                throw new ArgumentException("Invalid join mode.", nameof(joinMode));

            if (joinMethod != "code" && joinMethod != "ip" && joinMethod != "overlay")
                throw new ArgumentException("Invalid join method.", nameof(joinMethod));

            string utc = timestamp.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
            string count = playerCount.HasValue
                ? ",\"playerCount\":" + playerCount.Value.ToString(CultureInfo.InvariantCulture)
                : "";
            // The schema allowlists exclude characters that require JSON escaping.
            string line = $"{{\"event\":\"{eventName}\",\"testSessionId\":\"{testSessionId}\"," +
                $"\"testerSlot\":\"host\",\"gameVersion\":\"{gameVersion}\",\"tUtc\":\"{utc}\"," +
                $"\"joinMode\":\"{joinMode}\",\"joinMethod\":\"{joinMethod}\"{count}}}\n";
            byte[] bytes = Encoding.UTF8.GetBytes(line);

            lock (writeLock)
            {
                output.Write(bytes, 0, bytes.Length);
                output.Flush();
            }
        }
    }
}
