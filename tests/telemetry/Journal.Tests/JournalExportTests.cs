using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace Pig.Game.Telemetry.Tests
{
    public sealed class JournalExportTests : IDisposable
    {
        private readonly DirectoryInfo directory = Directory.CreateTempSubdirectory("journal-export-");
        private string ExportPath => Path.Combine(directory.FullName, "export.jsonl");

        public void Dispose() => directory.Delete(recursive: true);

        [Fact]
        public async Task ExportPreservesHostAndClientEventsAndPassesValidation()
        {
            WriteJournals(removeAttempt: false);
            await Export(0);
            var report = await RunPython(0, "validate_session_log.py", "export.jsonl");
            Assert.Equal(0, report.GetProperty("errors").GetInt32());
            Assert.Equal(6, report.GetProperty("files")[0].GetProperty("lines").GetInt32());

            var rows = File.ReadLines(ExportPath).Select(line => JsonSerializer.Deserialize<JsonElement>(line));
            Assert.Collection(rows,
                row => Check(row, "session_created", "host", "2026-12-14T15:15:40.005Z", null),
                row => Check(row, "players_joined", "host", "2026-12-14T15:15:41.005Z", null),
                row => Check(row, "net_play_started", "host", "2026-12-14T15:15:42.005Z", "host-01"),
                row =>
                {
                    Check(row, "connect_attempt", "tester-01", "2026-12-14T15:15:40.255Z", "a-01");
                    Assert.Equal("2026-12-14T15:15:40.105Z", row.GetProperty("tPressUtc").GetString());
                },
                row => Check(row, "connect_result", "tester-01", "2026-12-14T15:15:41.105Z", "a-01"),
                row => Check(row, "net_play_started", "tester-01", "2026-12-14T15:15:42.105Z", "a-01"));
        }

        [Fact]
        public async Task MissingClientAttemptBlocksEntireExport()
        {
            WriteJournals(removeAttempt: true);
            var report = await Export(1);
            Assert.Equal(2, report.GetProperty("orphan_attempt").GetInt32());
            Assert.False(File.Exists(ExportPath));
        }

        private static void Check(JsonElement row, string name, string slot, string utc, string? attempt)
        {
            Assert.Equal(name, row.GetProperty("event").GetString());
            Assert.Equal("qa-m2-01", row.GetProperty("testSessionId").GetString());
            Assert.Equal(slot, row.GetProperty("testerSlot").GetString());
            Assert.Equal(utc, row.GetProperty("tUtc").GetString());
            if (attempt == null)
                Assert.False(row.TryGetProperty("attemptId", out _));
            else
                Assert.Equal(attempt, row.GetProperty("attemptId").GetString());
        }

        private void WriteJournals(bool removeAttempt)
        {
            var start = new DateTimeOffset(2026, 12, 14, 17, 15, 40, 5, TimeSpan.FromHours(2)).AddTicks(9999);
            using var hostStream = new MemoryStream();
            using var clientStream = new MemoryStream();
            var host = new SessionJournal(hostStream, "qa-m2-01", "host", "1.2.3");
            var client = new SessionJournal(clientStream, "qa-m2-01", "tester-01", "1.2.3");
            host.RecordSessionCreated(start, "relay", "code");
            host.RecordPlayersJoined(start.AddSeconds(1), "relay", "code", 2);
            host.RecordNetPlayStarted(start.AddSeconds(2), "relay", "code", "host-01", 1);
            client.RecordConnectAttempt(start.AddMilliseconds(250), "relay", "code", "a-01", start.AddMilliseconds(100));
            long afterAttempt = clientStream.Position;
            client.RecordConnectResult(start.AddMilliseconds(1100), "relay", "code", "a-01", "ok", "connected", 1000);
            client.RecordNetPlayStarted(start.AddMilliseconds(2100), "relay", "code", "a-01", 1);

            File.WriteAllText(Path.Combine(directory.FullName, "labels.txt"), "synthetic-alias\n");
            using var input = File.Create(Path.Combine(directory.FullName, "input.jsonl"));
            hostStream.Position = 0;
            hostStream.CopyTo(input);
            clientStream.Position = removeAttempt ? afterAttempt : 0;
            clientStream.CopyTo(input);
        }

        private Task<JsonElement> Export(int exitCode) =>
            RunPython(exitCode, "export_session_log.py", "input.jsonl", "--labels", "labels.txt", "--out", "export.jsonl");

        private async Task<JsonElement> RunPython(int exitCode, string script, params string[] args)
        {
            var root = new DirectoryInfo(AppContext.BaseDirectory);
            while (!File.Exists(Path.Combine(root.FullName, "tools", "telemetry", script)))
                root = root.Parent ?? throw new FileNotFoundException(script);

            var info = new ProcessStartInfo("python3")
            {
                WorkingDirectory = directory.FullName,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                ArgumentList = { "-B", Path.Combine(root.FullName, "tools", "telemetry", script) }
            };
            foreach (string arg in args)
                info.ArgumentList.Add(arg);

            using var process = Process.Start(info) ?? throw new InvalidOperationException(script);
            var stdout = process.StandardOutput.ReadToEndAsync();
            var stderr = process.StandardError.ReadToEndAsync();
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
            try
            {
                await process.WaitForExitAsync(timeout.Token);
            }
            catch (OperationCanceledException)
            {
                process.Kill(entireProcessTree: true);
                throw;
            }
            string output = await stdout;
            string error = await stderr;
            Assert.True(process.ExitCode == exitCode, $"{script}: expected {exitCode}, got {process.ExitCode}: {output} {error}");
            return JsonSerializer.Deserialize<JsonElement>(output);
        }
    }
}
