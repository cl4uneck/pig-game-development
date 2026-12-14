using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using Pig.Perf;
using UnityEngine;

namespace Pig.Probes.GreyPigs.Building
{
    /// <summary>
    /// Сводит три сырых повтора <see cref="GreyPigsFrameRecorder"/> в perf.json v1 (<see cref="PerfCapture"/>,
    /// пересчёт — <c>tools/perf/compare.py</c>) и пишет рядом условия замера.
    /// Порядок: <c>Reset()</c>, три раза play mode до <c>GreyPigsFrameRecorder.Completed</c>, затем <c>Write(sha, machine)</c>.
    /// </summary>
    public static class GreyPigsPerfReport
    {
        public const string ReportFolder = GreyPigsProbeRecipe.Folder + "/Reports";
        private const string ScenarioPrefix = "2.3.2 grey pigs: 60 animated grey pigs (idle/walk/trot/eat/sniff), Unity ";
        public const double BudgetMs = 16.7;

        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        private static string ProjectRoot => Path.GetDirectoryName(Application.dataPath) ?? ".";
        private static string RunFolder => Path.Combine(ProjectRoot, GreyPigsFrameRecorder.RunFolder);

        /// <summary>Удаляет сырые повторы прошлого замера.</summary>
        public static string Reset()
        {
            if (Directory.Exists(RunFolder))
            {
                Directory.Delete(RunFolder, true);
            }
            return "GreyPigsPerf: reset";
        }

        /// <summary>Состояние для опроса: завершён ли текущий повтор и сколько повторов на диске.</summary>
        public static string Status()
        {
            int runs = Directory.Exists(RunFolder) ? Directory.GetFiles(RunFolder, "run-*.txt").Length : 0;
            return $"completed={GreyPigsFrameRecorder.Completed} runs={runs}";
        }

        /// <summary>Пишет <c>perf-&lt;machine&gt;.json</c> и <c>conditions-&lt;machine&gt;.json</c>, возвращает сводку p95.</summary>
        public static string Write(string buildSha, string machine) => WriteFromRoot(ProjectRoot, buildSha, machine);

        private static string WriteFromRoot(string projectRoot, string buildSha, string machine)
        {
            if (string.IsNullOrWhiteSpace(machine) || machine.Any(c => !(char.IsLetterOrDigit(c) || c == '-')))
            {
                throw new ArgumentException("GreyPigsPerf: имя машины — буквы, цифры и дефис", nameof(machine));
            }

            var runs = new List<Run>();
            for (int i = 0; i < 3; i++)
            {
                var path = Path.Combine(projectRoot, GreyPigsFrameRecorder.RunFolder, $"run-{i}.txt");
                if (!File.Exists(path))
                {
                    throw new InvalidOperationException($"GreyPigsPerf: нет повтора {path}");
                }
                runs.Add(Run.Parse(path));
            }
            var first = runs[0];
            foreach (var run in runs)
            {
                if (run.Editor != first.Editor || run.Header["device"] != first.Header["device"] || run.Width != first.Width ||
                    run.Height != first.Height || run.WarmupS != first.WarmupS || run.WindowS != first.WindowS ||
                    run.Header["vsync"] != first.Header["vsync"] || run.Header["quality"] != first.Header["quality"])
                {
                    throw new InvalidOperationException("GreyPigsPerf: повторы сняты в разных условиях");
                }
            }

            var (mode, launch) = first.Editor ? ("editor-playmode", "Editor play mode") : ("player", "Player");
            var scenario = $"{ScenarioPrefix}{launch}, vsync off";
            var folder = Path.Combine(projectRoot, ReportFolder);
            Directory.CreateDirectory(folder);
            var perfPath = Path.Combine(folder, $"perf-{machine}.json");
            PerfCapture.Write(perfPath, runs.Select(r => (IReadOnlyList<double>)r.Frames).ToList(), buildSha,
                scenario, GreyPigLayout.DefaultSeed, $"{machine}: {first.Header["device"]}", first.Width,
                first.Height, first.WarmupS, first.WarmupS + first.WindowS);

            var p95 = runs.Select(r => P95(r.WindowFrames())).ToArray();
            double spread = (p95.Max() - p95.Min()) / p95.Min();
            bool budgetOk = p95.All(v => v <= BudgetMs);

            var json = new StringBuilder("{\n");
            Field(json, "task", "2.3.2");
            Field(json, "machine", machine);
            Field(json, "build_sha", buildSha);
            Field(json, "perf_json", $"perf-{machine}.json");
            Field(json, "measured_utc", DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", Inv));
            Field(json, "unity", first.Header["unity"]);
            Field(json, "mode", mode);
            Field(json, "device", first.Header["device"]);
            Field(json, "quality_level", first.Header["quality"]);
            Raw(json, "vsync_count", first.Header["vsync"]);
            Raw(json, "resolution", $"{{\"width\":{first.Width},\"height\":{first.Height}}}");
            Raw(json, "pigs", GreyPigLayout.DefaultCount.ToString(Inv));
            Raw(json, "seed", GreyPigLayout.DefaultSeed.ToString(Inv));
            Raw(json, "clip_mix", ClipMix());
            Raw(json, "window_s", $"{{\"start\":{N(first.WarmupS)},\"end\":{N(first.WarmupS + first.WindowS)}}}");
            Field(json, "percentile", "nearest_rank q=95 over frames fully inside the window");
            Raw(json, "budget_ms", N(BudgetMs));
            json.Append("  \"runs\": [\n");
            for (int i = 0; i < runs.Count; i++)
            {
                var w = runs[i].WindowFrames();
                json.Append("    {\"frames_total\":").Append(runs[i].Frames.Count.ToString(Inv))
                    .Append(",\"frames_in_window\":").Append(w.Count.ToString(Inv))
                    .Append(",\"p95_ms\":").Append(N(p95[i]))
                    .Append(",\"mean_ms\":").Append(N(Math.Round(w.Average(), 3)))
                    .Append(",\"max_ms\":").Append(N(w.Max()))
                    .Append(",\"budget_ok\":").Append(p95[i] <= BudgetMs ? "true" : "false")
                    .Append(i + 1 < runs.Count ? "},\n" : "}\n");
            }
            json.Append("  ],\n");
            Raw(json, "spread_fraction", N(Math.Round(spread, 6)));
            Raw(json, "budget_ok", budgetOk ? "true" : "false");
            json.Append("  \"verdict\": \"").Append(budgetOk && spread < 0.05 ? "PASS" : "FAIL")
                .Append("\"\n}\n");
            File.WriteAllText(Path.Combine(folder, $"conditions-{machine}.json"), json.ToString());

            return $"GreyPigsPerf: p95_ms=[{string.Join(", ", p95.Select(N))}] spread={N(Math.Round(spread, 6))} " +
                   $"budget_ok={budgetOk} -> {perfPath}";
        }

        /// <summary>Nearest rank: k = ceil(95 n / 100), ранги с 1 (как tools/perf/compare.py).</summary>
        public static double P95(IReadOnlyList<double> values)
        {
            if (values == null || values.Count == 0)
            {
                throw new ArgumentException("GreyPigsPerf: пустой ряд", nameof(values));
            }
            var sorted = values.OrderBy(v => v).ToArray();
            int k = (95 * sorted.Length + 99) / 100;
            return sorted[k - 1];
        }

        private static string ClipMix()
        {
            var counts = new int[GreyPigsProbeRecipe.HerdClipIds.Length];
            foreach (var slot in GreyPigLayout.Build(GreyPigLayout.DefaultCount, GreyPigLayout.DefaultSeed))
            {
                counts[(int)slot.Clip]++;
            }
            return "{" + string.Join(",", GreyPigsProbeRecipe.HerdClipIds.Select((id, i) => $"\"{id}\":{counts[i]}")) + "}";
        }

        private static string N(double value) => value.ToString("R", Inv);

        private static void Field(StringBuilder json, string key, string value)
        {
            json.Append("  \"").Append(key).Append("\": \"")
                .Append(value.Replace("\\", "\\\\").Replace("\"", "\\\"")).Append("\",\n");
        }

        private static void Raw(StringBuilder json, string key, string value)
        {
            json.Append("  \"").Append(key).Append("\": ").Append(value).Append(",\n");
        }

        private sealed class Run
        {
            public readonly Dictionary<string, string> Header = new Dictionary<string, string>(StringComparer.Ordinal);
            public readonly List<double> Frames = new List<double>();
            public bool Editor;
            public int Width;
            public int Height;
            public double WarmupS;
            public double WindowS;

            public static Run Parse(string path)
            {
                var run = new Run();
                bool frames = false;
                foreach (var line in File.ReadAllLines(path))
                {
                    if (line.Length == 0)
                    {
                        continue;
                    }
                    if (frames)
                    {
                        run.Frames.Add(double.Parse(line, NumberStyles.Float, Inv));
                        continue;
                    }
                    if (line == "frames_ms")
                    {
                        frames = true;
                        continue;
                    }
                    int eq = line.IndexOf('=');
                    run.Header[line.Substring(0, eq)] = line.Substring(eq + 1);
                }
                if (!run.Header.TryGetValue("editor", out var editor) || !bool.TryParse(editor, out run.Editor))
                {
                    throw new InvalidOperationException($"GreyPigsPerf: некорректный режим editor в {path}");
                }
                run.Width = int.Parse(run.Header["width"], Inv);
                run.Height = int.Parse(run.Header["height"], Inv);
                run.WarmupS = double.Parse(run.Header["warmup_s"], Inv);
                run.WindowS = double.Parse(run.Header["window_s"], Inv);
                return run;
            }

            /// <summary>Кадры, целиком лежащие в окне [warmup, warmup + window] от старта сценария.</summary>
            public List<double> WindowFrames()
            {
                var result = new List<double>();
                double lo = WarmupS * 1000.0, hi = (WarmupS + WindowS) * 1000.0, t = 0;
                foreach (var d in Frames)
                {
                    double start = t;
                    t += d;
                    if (start >= lo && t <= hi)
                    {
                        result.Add(d);
                    }
                }
                return result;
            }
        }
    }
}
