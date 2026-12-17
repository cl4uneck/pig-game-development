using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Xunit;

namespace Pig.Game.Telemetry.Tests
{
    public sealed class SessionJournalClientTests
    {
        private const string SessionId = "qa-m2-01";
        private const string GameVersion = "1.2.3";
        private const string Slot = "tester-01";
        private static readonly DateTimeOffset PressTime =
            new DateTimeOffset(2026, 12, 14, 17, 15, 40, 5, TimeSpan.FromHours(2)).AddTicks(9999);
        private static readonly DateTimeOffset EventTime = PressTime.AddMilliseconds(250);

        [Fact]
        public void WritesClientAttemptResultAndPlayStartInCallOrder()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);

            journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime);
            journal.RecordConnectAttempt(EventTime.AddSeconds(1), "relay", "code", "a-01", PressTime);
            journal.RecordConnectResult(EventTime.AddSeconds(2), "relay", "code", "a-01", "ok", "connected", 1995);
            journal.RecordNetPlayStarted(EventTime.AddSeconds(3), "relay", "code", "a-01", 1);

            string[] lines = ReadLines(output);
            Assert.Equal(5, lines.Length);
            Assert.Empty(lines[4]);

            using var attempt = JsonDocument.Parse(lines[0]);
            using var retry = JsonDocument.Parse(lines[1]);
            using var result = JsonDocument.Parse(lines[2]);
            using var play = JsonDocument.Parse(lines[3]);
            AssertCommon(attempt.RootElement, "connect_attempt", Slot, "2026-12-14T15:15:40.255Z", 9);
            Assert.Equal("a-01", attempt.RootElement.GetProperty("attemptId").GetString());
            Assert.Equal("2026-12-14T15:15:40.005Z", attempt.RootElement.GetProperty("tPressUtc").GetString());
            AssertCommon(retry.RootElement, "connect_attempt", Slot, "2026-12-14T15:15:41.255Z", 9);
            Assert.Equal("2026-12-14T15:15:40.005Z", retry.RootElement.GetProperty("tPressUtc").GetString());
            AssertCommon(result.RootElement, "connect_result", Slot, "2026-12-14T15:15:42.255Z", 11);
            Assert.Equal("ok", result.RootElement.GetProperty("outcome").GetString());
            Assert.Equal("connected", result.RootElement.GetProperty("reason").GetString());
            Assert.Equal(1995, result.RootElement.GetProperty("connectMs").GetInt64());
            AssertCommon(play.RootElement, "net_play_started", Slot, "2026-12-14T15:15:43.255Z", 9);
            Assert.Equal(1, play.RootElement.GetProperty("tick").GetInt64());
        }

        [Fact]
        public void HostWritesOwnNetPlayStartWithoutClientAttempt()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);

            journal.RecordSessionCreated(EventTime, "direct", "ip");
            journal.RecordNetPlayStarted(EventTime.AddSeconds(1), "direct", "ip", "host-01", 42);

            string[] lines = ReadLines(output);
            using var play = JsonDocument.Parse(lines[1]);
            AssertCommon(play.RootElement, "net_play_started", "host", "2026-12-14T15:15:41.255Z", 9);
            Assert.Equal("host-01", play.RootElement.GetProperty("attemptId").GetString());
            Assert.Equal(42, play.RootElement.GetProperty("tick").GetInt64());
        }

        [Fact]
        public void ClientSlotRejectsHostEvents()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);

            Assert.Throws<InvalidOperationException>(() => journal.RecordSessionCreated(EventTime, "relay", "code"));
            Assert.Throws<InvalidOperationException>(() => journal.RecordPlayersJoined(EventTime, "relay", "code", 2));
            Assert.Equal(0, output.Length);
        }

        [Fact]
        public void HostSlotRejectsClientEvents()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);

            Assert.Throws<InvalidOperationException>(
                () => journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime));
            Assert.Throws<InvalidOperationException>(
                () => journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "ok", "connected", 1));
            Assert.Equal(0, output.Length);
        }

        [Fact]
        public void RejectsNewPressWithReusedAttemptId()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);
            journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime);
            byte[] before = output.ToArray();

            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime.AddMilliseconds(1)));

            Assert.Equal(before, output.ToArray());
        }

        [Fact]
        public void RejectsOrphanAndDuplicateResults()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);

            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "ok", "connected", 1));
            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordNetPlayStarted(EventTime, "relay", "code", "a-01", 1));
            Assert.Equal(0, output.Length);

            journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime);
            journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "timeout", "transport_timeout", 30000);
            journal.RecordNetPlayStarted(EventTime, "relay", "code", "a-01", 7);
            byte[] before = output.ToArray();

            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "ok", "connected", 1));
            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordNetPlayStarted(EventTime, "relay", "code", "a-01", 8));
            Assert.Equal(before, output.ToArray());
        }

        [Fact]
        public void HostRejectsDuplicateNetPlayStart()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);
            journal.RecordNetPlayStarted(EventTime, "direct", "ip", "host-01", 1);
            byte[] before = output.ToArray();

            Assert.Throws<InvalidOperationException>(() =>
                journal.RecordNetPlayStarted(EventTime, "direct", "ip", "host-01", 2));
            Assert.Equal(before, output.ToArray());
        }

        [Theory]
        [InlineData("", "attemptId")]
        [InlineData("-leading-dash", "attemptId")]
        [InlineData("private attempt marker", "attemptId")]
        public void RejectsInvalidAttemptIdWithoutWritingOrEchoingValue(string attemptId, string field)
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);

            var error = Assert.Throws<ArgumentException>(() =>
                journal.RecordConnectAttempt(EventTime, "relay", "code", attemptId, PressTime));

            Assert.Equal(field, error.ParamName);
            if (attemptId.Length > 0)
                Assert.DoesNotContain(attemptId, error.ToString());
            Assert.Equal(0, output.Length);
        }

        [Fact]
        public void RejectsTooLongAttemptId()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);

            var error = Assert.Throws<ArgumentException>(() =>
                journal.RecordConnectAttempt(EventTime, "relay", "code", new string('a', 65), PressTime));

            Assert.Equal("attemptId", error.ParamName);
            Assert.Equal(0, output.Length);
        }

        [Theory]
        [InlineData("private-outcome-marker", "connected", 1, "outcome")]
        [InlineData("ok", "private-reason-marker", 1, "reason")]
        public void RejectsUnknownOutcomeOrReasonWithoutWritingOrEchoingValue(
            string outcome, string reason, long connectMs, string field)
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);
            journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime);
            byte[] before = output.ToArray();

            var error = Assert.Throws<ArgumentException>(() =>
                journal.RecordConnectResult(EventTime, "relay", "code", "a-01", outcome, reason, connectMs));

            Assert.Equal(field, error.ParamName);
            Assert.DoesNotContain("private-", error.ToString());
            Assert.Equal(before, output.ToArray());

            journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "ok", "connected", 0);
        }

        [Fact]
        public void RejectsNegativeConnectTimeAndNonPositiveTick()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, Slot, GameVersion);
            journal.RecordConnectAttempt(EventTime, "relay", "code", "a-01", PressTime);
            byte[] before = output.ToArray();

            var ms = Assert.Throws<ArgumentOutOfRangeException>(() =>
                journal.RecordConnectResult(EventTime, "relay", "code", "a-01", "ok", "connected", -987654));
            var tick = Assert.Throws<ArgumentOutOfRangeException>(() =>
                journal.RecordNetPlayStarted(EventTime, "relay", "code", "a-01", 0));

            Assert.Equal("connectMs", ms.ParamName);
            Assert.Null(ms.ActualValue);
            Assert.DoesNotContain("-987654", ms.ToString());
            Assert.Equal("tick", tick.ParamName);
            Assert.Equal(before, output.ToArray());
        }

        [Theory]
        [InlineData("tester-1")]
        [InlineData("tester-0001")]
        [InlineData("Host")]
        public void RejectsMalformedSlot(string slot)
        {
            using var output = new MemoryStream();

            var error = Assert.Throws<ArgumentException>(() => new SessionJournal(output, SessionId, slot, GameVersion));

            Assert.Equal("testerSlot", error.ParamName);
            Assert.Equal(0, output.Length);
        }

        private static string[] ReadLines(MemoryStream output)
        {
            string jsonl = new UTF8Encoding(false, true).GetString(output.ToArray());
            Assert.DoesNotContain("\r", jsonl);
            return jsonl.Split('\n');
        }

        private static void AssertCommon(JsonElement row, string name, string slot, string timestamp, int fields)
        {
            Assert.Equal(name, row.GetProperty("event").GetString());
            Assert.Equal(SessionId, row.GetProperty("testSessionId").GetString());
            Assert.Equal(slot, row.GetProperty("testerSlot").GetString());
            Assert.Equal(GameVersion, row.GetProperty("gameVersion").GetString());
            Assert.Equal(timestamp, row.GetProperty("tUtc").GetString());
            Assert.Equal(fields, row.EnumerateObject().Count());
        }
    }
}
