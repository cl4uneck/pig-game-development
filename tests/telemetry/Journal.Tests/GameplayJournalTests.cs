using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Xunit;
using Xunit.Abstractions;

namespace Pig.Game.Telemetry.Tests
{
    public sealed class GameplayJournalTests(ITestOutputHelper log)
    {
        private static readonly DateTimeOffset Start =
            new DateTimeOffset(2026, 12, 16, 1, 2, 3, 456, TimeSpan.FromHours(2)).AddTicks(7890);
        private static readonly CountermeasureSlot Slot = new("gate", "locked");
        private static readonly CountermeasureCondition Condition = new("after_escape", "gate");

        private static RunScoreTag Tag(double rawScore = 14.125) =>
            new(2, RunOutcome.Death, 100, 1.25, 0.5, 0.75, 1.1, 0.9, 0.7425, 7, 8, rawScore);

        [Fact]
        public async Task MixedStreamSurvivesValidationAndPrivacyExport()
        {
            using var stream = new MemoryStream();
            var host = new SessionJournal(stream, "qa-01", "host", "1.2.3");
            var client = new SessionJournal(stream, "qa-01", "tester-02", "1.2.3");
            var culture = CultureInfo.CurrentCulture;
            try
            {
                CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("fr-FR");
                host.RecordSessionCreated(Start, "direct", "ip");
                client.RecordConnectAttempt(Start, "direct", "ip", "a1", Start);
                host.RecordRunStarted(Start.AddSeconds(1), 3);
                client.RecordConnectResult(Start, "direct", "ip", "a1", "ok", "connected", 50);
                client.RecordControlGranted(Start.AddSeconds(2), 3);
                client.RecordForkBranchChosen(Start, long.MaxValue, "layout", "profile", "memory", "v1",
                    ForkBranch.Yard, ["a", "b"], 12.125, 0.12345678901234567, ForkOutcome.Fail, ["late", "blocked"]);
                host.RecordCountermeasureApplied(Start, 0, "v2", "stage_2",
                    [Slot, new("door", "open")], [Condition, new("after_death", "door")]);
                client.RecordMemoryObserved(Start, 3, "tag.passage.narrow_gap");
                host.RecordPigDied(Start, 3, "caught", 2, 0.25);
                host.RecordRunScoreTag(Start, 456, "breed_2", RunOutcome.Escape, 1, 18.5, Tag());
            }
            finally
            {
                CultureInfo.CurrentCulture = culture;
            }

            string text = new UTF8Encoding(false, true).GetString(stream.ToArray());
            Assert.StartsWith("{", text);
            Assert.EndsWith("\n", text);
            Assert.DoesNotContain("\r", text);
            var directory = Directory.CreateTempSubdirectory("gameplay-journal-");
            try
            {
                File.WriteAllBytes(Path.Combine(directory.FullName, "input.jsonl"), stream.ToArray());
                File.WriteAllText(Path.Combine(directory.FullName, "labels.txt"), "synthetic-alias\n");
                await Run(directory, 0, "validate_session_log.py", "input.jsonl");
                await Run(directory, 0, "export_session_log.py", "input.jsonl", "--labels", "labels.txt", "--out", "export.jsonl");
                await Run(directory, 0, "validate_session_log.py", "export.jsonl");

                var rows = File.ReadLines(Path.Combine(directory.FullName, "export.jsonl"))
                    .Select(line => JsonSerializer.Deserialize<JsonElement>(line)).ToArray();
                Assert.Equal(new[] { "session_created", "connect_attempt", "run_started", "connect_result",
                    "control_granted", "fork_branch_chosen", "countermeasure_applied", "memory_observed",
                    "pig_died", "run_score_tag" }, rows.Select(row => row.GetProperty("event").GetString()));
                var lines = text.TrimEnd('\n').Split('\n');
                Assert.Equal(rows.Length, lines.Length);
                for (int i = 0; i < rows.Length; i++)
                {
                    var row = rows[i];
                    Assert.True(JsonElement.DeepEquals(JsonSerializer.Deserialize<JsonElement>(lines[i]), row));
                    Assert.Equal("qa-01", row.GetProperty("testSessionId").GetString());
                    Assert.Equal("1.2.3", row.GetProperty("gameVersion").GetString());
                    Assert.Equal(i is 1 or 3 or 4 or 5 or 7 ? "tester-02" : "host", row.GetProperty("testerSlot").GetString());
                    string utc = i switch { 2 => "23:02:04", 4 => "23:02:05", _ => "23:02:03" };
                    Assert.Equal($"2026-12-15T{utc}.456Z", row.GetProperty("tUtc").GetString());
                    Assert.Equal(i is 0 or 1 or 3, row.TryGetProperty("joinMethod", out _));
                    Assert.Equal(i is 0 or 1 or 3, row.TryGetProperty("joinMode", out _));
                    Assert.Equal(i is 1 or 3, row.TryGetProperty("attemptId", out _));
                }
                foreach (int i in new[] { 2, 4, 7, 8 })
                    Assert.Equal(3, rows[i].GetProperty("runNumber").GetInt32());
                AssertFields(rows[5], """
                    {"seed":9223372036854775807,"layoutId":"layout","profileId":"profile","farmMemoryId":"memory",
                     "contentVersion":"v1","branchId":"yard","routeIds":["a","b"],"distanceMeters":12.125,
                     "guardExposureSeconds":0.12345678901234566,"outcome":"fail","errors":["late","blocked"]}
                    """);
                AssertFields(rows[6], """
                    {"runSeed":0,"contentVersion":"v2","stageId":"stage_2",
                     "slots":[{"slotId":"gate","variationId":"locked"},{"slotId":"door","variationId":"open"}],
                     "conditions":[{"id":"after_escape","params":{"slotId":"gate"}},{"id":"after_death","params":{"slotId":"door"}}]}
                    """);
                Assert.Equal("tag.passage.narrow_gap", rows[7].GetProperty("escape_tag").GetString());
                AssertFields(rows[8], """{"deathReason":"caught","stage":2,"deathScore":0.25}""");
                AssertFields(rows[9], """
                    {"seed":456,"breed":"breed_2","outcome":"escape","stage":1,"raw_score":18.5,
                     "tag":{"stage":2,"outcome":"death","base_escape_score":100,"stage_mult":1.25,
                     "outcome_factor":0.5,"breed_mult":0.75,"generation_mult":1.1,"trait_mult":0.9,
                     "total_player_mult":0.7425,"stage_clear_bonus":7,"full_path_bonus":8,"raw_score":14.125}}
                    """);
            }
            finally
            {
                directory.Delete(recursive: true);
            }
        }

        private static void AssertFields(JsonElement row, string expected)
        {
            foreach (var field in JsonSerializer.Deserialize<JsonElement>(expected).EnumerateObject())
                Assert.True(JsonElement.DeepEquals(field.Value, row.GetProperty(field.Name)), field.Name);
        }

        [Fact]
        public async Task KnownPrivateLabelInsideConditionBlocksExportWithoutEchoingIt()
        {
            var directory = Directory.CreateTempSubdirectory("gameplay-private-");
            try
            {
                const string label = "synthetic-alias";
                File.WriteAllText(Path.Combine(directory.FullName, "labels.txt"), label);
                using (var stream = File.Create(Path.Combine(directory.FullName, "input.jsonl")))
                {
                    var journal = new SessionJournal(stream, "qa-01", "tester-01", "v1");
                    journal.RecordCountermeasureApplied(Start, 1, "v1", "s", [Slot], [new("after_escape", label)]);
                }
                string report = await Run(directory, 1, "export_session_log.py", "input.jsonl", "--labels", "labels.txt",
                    "--out", "export.jsonl");
                Assert.DoesNotContain(label, report);
                Assert.Equal(1, JsonSerializer.Deserialize<JsonElement>(report).GetProperty("network_name").GetInt32());
                Assert.False(File.Exists(Path.Combine(directory.FullName, "export.jsonl")));
            }
            finally
            {
                directory.Delete(recursive: true);
            }
        }

        private async Task<string> Run(DirectoryInfo directory, int expected, string script, params string[] args)
        {
            var root = new DirectoryInfo(AppContext.BaseDirectory);
            while (!File.Exists(Path.Combine(root.FullName, "tools", "telemetry", script)))
                root = root.Parent ?? throw new FileNotFoundException(script);
            var info = new ProcessStartInfo("python3")
            {
                WorkingDirectory = directory.FullName, UseShellExecute = false,
                RedirectStandardOutput = true, RedirectStandardError = true,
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
            string report = await stdout;
            Assert.Empty(await stderr);
            Assert.Equal(expected, process.ExitCode);
            log.WriteLine($"{script} {string.Join(" ", args)} -> {process.ExitCode} {report}");
            return report;
        }

        [Fact]
        public void InvalidRowsAreRejectedBeforeWritingWithoutEchoingPrivateData()
        {
            using var stream = new MemoryStream();
            var journal = new SessionJournal(stream, "qa-01", "host", "v1");
            journal.RecordSessionCreated(Start, "relay", "code");
            var before = stream.ToArray();
            const string secret = "private-marker\n";
            void Reject(Action action)
            {
                var error = Assert.ThrowsAny<ArgumentException>(action);
                Assert.DoesNotContain("private-marker", error.ToString());
                Assert.DoesNotContain("-123456", error.ToString());
                if (error is ArgumentOutOfRangeException range)
                    Assert.Null(range.ActualValue);
                Assert.Equal(before, stream.ToArray());
            }
            void Fork(string[] routes, string[] errors, ForkBranch branch = ForkBranch.Service,
                ForkOutcome outcome = ForkOutcome.Pass, double exposure = 0) =>
                journal.RecordForkBranchChosen(Start, 1, "l", "p", "m", "v", branch, routes, 0, exposure, outcome, errors);
            void Apply(CountermeasureSlot[] slots, CountermeasureCondition[] conditions) =>
                journal.RecordCountermeasureApplied(Start, 1, "v", "stage", slots, conditions);

            Reject(() => journal.RecordRunStarted(Start, 0));
            Reject(() => journal.RecordControlGranted(Start, -123456));
            Reject(() => journal.RecordMemoryObserved(Start, 1, "tag.a.b.c.d.e"));
            Reject(() => journal.RecordMemoryObserved(Start, 1, "tag." + secret));
            Reject(() => journal.RecordPigDied(Start, 1, secret, 1, 0));
            Reject(() => journal.RecordPigDied(Start, 1, new string('x', 65), 1, 0));
            Reject(() => journal.RecordPigDied(Start, 1, "caught", 0, 0));
            Reject(() => journal.RecordRunScoreTag(Start, -123456, "b", RunOutcome.Death, 1, 0, Tag()));
            Reject(() => journal.RecordRunScoreTag(Start, 1, "b", (RunOutcome)99, 1, 0, Tag()));
            Reject(() => journal.RecordRunScoreTag(Start, 1, "b", RunOutcome.Death, 1, 0, default));
            foreach (double value in new[] { double.NaN, double.PositiveInfinity, double.NegativeInfinity, -123456d })
            {
                Reject(() => journal.RecordPigDied(Start, 1, "caught", 1, value));
                Reject(() => journal.RecordRunScoreTag(Start, 1, "b", RunOutcome.Death, 1, 0, Tag(value)));
                Reject(() => Fork(["r"], [], exposure: value));
            }
            Reject(() => Fork([], []));
            Reject(() => Fork(Enumerable.Repeat("r", 17).ToArray(), []));
            Reject(() => Fork(["r"], Enumerable.Repeat("e", 33).ToArray()));
            Reject(() => Fork(["r"], [], (ForkBranch)99));
            Reject(() => Fork(["r"], [], outcome: (ForkOutcome)99));
            Reject(() => Fork(["r", null!], []));
            Reject(() => Fork(["r"], ["valid", secret]));
            Reject(() => Apply([], []));
            Reject(() => Apply(Enumerable.Repeat(Slot, 65).ToArray(), []));
            Reject(() => Apply([Slot], Enumerable.Repeat(Condition, 9).ToArray()));
            Reject(() => Apply([Slot, new("a", secret)], []));
            Reject(() => Apply([Slot], [Condition, new("a", secret)]));
            Reject(() => Apply([Slot], null!));

            Fork(Enumerable.Repeat("r", 16).ToArray(), Enumerable.Repeat("e", 32).ToArray());
            Apply(Enumerable.Repeat(Slot, 64).ToArray(), Enumerable.Repeat(Condition, 8).ToArray());
            Apply([Slot], []);
            Fork(["r"], []);
            Assert.Equal(5, Encoding.UTF8.GetString(stream.ToArray()).Count(c => c == '\n'));
        }
    }
}
