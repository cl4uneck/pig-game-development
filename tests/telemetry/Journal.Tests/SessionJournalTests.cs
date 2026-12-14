using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Xunit;

namespace Pig.Game.Telemetry.Tests
{
    public sealed class SessionJournalTests
    {
        private const string SessionId = "qa-m2-01";
        private const string GameVersion = "1.2.3";
        private static readonly DateTimeOffset EventTime =
            new DateTimeOffset(2026, 12, 14, 17, 15, 42, 123, TimeSpan.FromHours(2)).AddTicks(4567);

        [Fact]
        public void WritesExactUtf8JsonlInCallOrder()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);

            journal.RecordSessionCreated(EventTime, "direct", "ip");
            journal.RecordPlayersJoined(EventTime.AddMilliseconds(-1), "relay", "overlay", 4);
            journal.RecordPlayersJoined(EventTime, "relay", "code", 1);

            string jsonl = new UTF8Encoding(false, true).GetString(output.ToArray());
            string[] lines = jsonl.Split('\n');
            Assert.Equal(4, lines.Length);
            Assert.Empty(lines[3]);
            Assert.StartsWith("{", lines[0]);

            using var created = JsonDocument.Parse(lines[0]);
            using var joined = JsonDocument.Parse(lines[1]);
            using var joinedWithHostOnly = JsonDocument.Parse(lines[2]);
            AssertEvent(created.RootElement, "session_created", "2026-12-14T15:15:42.123Z", "direct", "ip");
            AssertEvent(joined.RootElement, "players_joined", "2026-12-14T15:15:42.122Z", "relay", "overlay", 4);
            AssertEvent(joinedWithHostOnly.RootElement, "players_joined", "2026-12-14T15:15:42.123Z", "relay", "code", 1);
            Assert.DoesNotContain("\r", jsonl);
        }

        [Theory]
        [InlineData("tester-01")]
        [InlineData("private-slot-marker")]
        public void RejectsNonHostSlotWithoutWritingOrEchoingValue(string slot)
        {
            using var output = new MemoryStream();

            var error = Assert.Throws<ArgumentException>(() => new SessionJournal(output, SessionId, slot, GameVersion));

            Assert.Equal("testerSlot", error.ParamName);
            Assert.DoesNotContain(slot, error.ToString());
            Assert.Equal(0, output.Length);
        }

        [Theory]
        [InlineData(true)]
        [InlineData(false)]
        public void RejectsInvalidJoinMethodWithoutWritingOrEchoingValue(bool sessionCreated)
        {
            const string privateMethod = "private-method-marker";
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);
            journal.RecordSessionCreated(EventTime, "direct", "ip");
            byte[] before = output.ToArray();

            var error = Assert.Throws<ArgumentException>(() =>
            {
                if (sessionCreated)
                    journal.RecordSessionCreated(EventTime, "direct", privateMethod);
                else
                    journal.RecordPlayersJoined(EventTime, "direct", privateMethod, 2);
            });

            Assert.Equal("joinMethod", error.ParamName);
            Assert.DoesNotContain(privateMethod, error.ToString());
            Assert.Equal(before, output.ToArray());
        }

        [Theory]
        [InlineData(0)]
        [InlineData(-123456)]
        public void RejectsInvalidPlayerCountWithoutWritingOrEchoingValue(int count)
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);
            journal.RecordSessionCreated(EventTime, "relay", "code");
            byte[] before = output.ToArray();

            var error = Assert.Throws<ArgumentOutOfRangeException>(
                () => journal.RecordPlayersJoined(EventTime, "relay", "code", count));

            Assert.Equal("playerCount", error.ParamName);
            Assert.Null(error.ActualValue);
            if (count < 0)
                Assert.DoesNotContain("-123456", error.ToString());
            Assert.Equal(before, output.ToArray());
        }

        [Theory]
        [InlineData("qa-invalid\n", GameVersion, "testSessionId")]
        [InlineData(SessionId, "private/version", "gameVersion")]
        [InlineData(SessionId, "example\n", "gameVersion")]
        public void RejectsInvalidIdentifiers(string sessionId, string gameVersion, string field)
        {
            using var output = new MemoryStream();

            var error = Assert.Throws<ArgumentException>(() =>
                new SessionJournal(output, sessionId, "host", gameVersion));

            Assert.Equal(field, error.ParamName);
            Assert.Equal(0, output.Length);
        }

        [Fact]
        public void RejectsUnknownModeWithoutWritingOrEchoingValue()
        {
            using var output = new MemoryStream();
            var journal = new SessionJournal(output, SessionId, "host", GameVersion);

            var error = Assert.Throws<ArgumentException>(() =>
                journal.RecordSessionCreated(EventTime, "private-mode-marker", "code"));

            Assert.Equal("joinMode", error.ParamName);
            Assert.DoesNotContain("private-mode-marker", error.ToString());
            Assert.Equal(0, output.Length);
        }

        private static void AssertEvent(
            JsonElement row, string name, string timestamp, string mode, string method, int? count = null)
        {
            Assert.Equal(name, row.GetProperty("event").GetString());
            Assert.Equal(SessionId, row.GetProperty("testSessionId").GetString());
            Assert.Equal("host", row.GetProperty("testerSlot").GetString());
            Assert.Equal(GameVersion, row.GetProperty("gameVersion").GetString());
            Assert.Equal(timestamp, row.GetProperty("tUtc").GetString());
            Assert.Equal(mode, row.GetProperty("joinMode").GetString());
            Assert.Equal(method, row.GetProperty("joinMethod").GetString());
            if (count.HasValue)
                Assert.Equal(count.Value, row.GetProperty("playerCount").GetInt32());
            Assert.Equal(count.HasValue ? 8 : 7, row.EnumerateObject().Count());
        }
    }
}
