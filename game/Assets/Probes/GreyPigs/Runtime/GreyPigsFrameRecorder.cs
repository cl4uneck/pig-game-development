using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

namespace Pig.Probes.GreyPigs
{
    /// <summary>
    /// Записывает длительность каждого кадра хоста (мс) от старта сценария: интервал между соседними
    /// вызовами Update этого компонента, который выполняется первым в кадре, по монотонному Stopwatch.
    /// После прогрева, окна и хвоста пишет сырой повтор в <c>Library/GreyPigsPerf/run-N.txt</c> (в редакторе)
    /// или в <c>Application.persistentDataPath/GreyPigsPerf/run-N.txt</c> (в standalone-сборке);
    /// три повтора сводит в perf.json v1 редакторный <c>GreyPigsPerfReport.Write</c>.
    /// </summary>
    [DefaultExecutionOrder(-32000)]
    public sealed class GreyPigsFrameRecorder : MonoBehaviour
    {
        public const string RunFolder = "Library/GreyPigsPerf";
        public const string StandaloneRunFolder = "GreyPigsPerf";

        [SerializeField] private float warmupSeconds = 10f;
        [SerializeField] private float windowSeconds = 60f;
        [SerializeField] private float tailSeconds = 1f;
        [SerializeField] private bool disableVSync = true;

        private readonly List<double> frames = new List<double>(8192);
        private long previous;
        private double elapsedMs;

        /// <summary>Повтор записан на диск (для опроса из <c>unity command script eval</c>).</summary>
        public static bool Completed { get; private set; }

        /// <summary>Путь последнего записанного повтора.</summary>
        public static string LastRunPath { get; private set; }

        public float WarmupSeconds => warmupSeconds;
        public float WindowSeconds => windowSeconds;

        public void Configure(float warmup, float window, float tail, bool noVSync)
        {
            warmupSeconds = warmup;
            windowSeconds = window;
            tailSeconds = tail;
            disableVSync = noVSync;
        }

        private void Awake()
        {
            Completed = false;
            LastRunPath = null;
            if (disableVSync)
            {
                QualitySettings.vSyncCount = 0;
                Application.targetFrameRate = -1;
            }
        }

        private void Update()
        {
            long now = Stopwatch.GetTimestamp();
            if (previous == 0)
            {
                // t = 0: начало первого кадра сценария.
                previous = now;
                return;
            }
            if (Completed)
            {
                return;
            }

            // Округление до 1 мкс: точнее таймера кадра не нужно, а perf.json втрое короче.
            double ms = Math.Round((now - previous) * 1000.0 / Stopwatch.Frequency, 3);
            previous = now;
            if (ms <= 0)
            {
                ms = 0.001;
            }
            frames.Add(ms);
            elapsedMs += ms;

            if (elapsedMs >= (warmupSeconds + windowSeconds + tailSeconds) * 1000.0)
            {
                LastRunPath = WriteRun();
                Completed = true;
            }
        }

        /// <summary>
        /// Папка для сырых повторов: в редакторе — <c>&lt;projectRoot&gt;/Library/GreyPigsPerf</c> (для
        /// <c>GreyPigsPerfReport</c>), в standalone-сборке — <c>Application.persistentDataPath/GreyPigsPerf</c>.
        /// </summary>
        public static string ResolveRunFolder(bool isEditor, string dataPath, string persistentDataPath)
        {
            if (!isEditor)
            {
                return Path.Combine(persistentDataPath, StandaloneRunFolder);
            }
            var projectRoot = Path.GetDirectoryName(dataPath) ?? ".";
            return Path.Combine(projectRoot, RunFolder);
        }

        private string WriteRun()
        {
            var folder = ResolveRunFolder(Application.isEditor, Application.dataPath, Application.persistentDataPath);
            Directory.CreateDirectory(folder);
            int index = 0;
            while (File.Exists(Path.Combine(folder, $"run-{index}.txt")))
            {
                index++;
            }

            var inv = CultureInfo.InvariantCulture;
            var text = new StringBuilder();
            text.Append("device=").Append(SystemInfo.deviceModel).Append(" | ")
                .Append(SystemInfo.processorType).Append(" | ")
                .Append(SystemInfo.graphicsDeviceName).Append(" (").Append(SystemInfo.graphicsDeviceType).Append(") | ")
                .Append(SystemInfo.systemMemorySize.ToString(inv)).Append(" MB | ")
                .Append(SystemInfo.operatingSystem).Append('\n');
            text.Append("width=").Append(Screen.width.ToString(inv)).Append('\n');
            text.Append("height=").Append(Screen.height.ToString(inv)).Append('\n');
            text.Append("editor=").Append(Application.isEditor ? "true" : "false").Append('\n');
            text.Append("unity=").Append(Application.unityVersion).Append('\n');
            text.Append("vsync=").Append(QualitySettings.vSyncCount.ToString(inv)).Append('\n');
            text.Append("warmup_s=").Append(warmupSeconds.ToString("R", inv)).Append('\n');
            text.Append("window_s=").Append(windowSeconds.ToString("R", inv)).Append('\n');
            text.Append("quality=").Append(QualitySettings.names[QualitySettings.GetQualityLevel()]).Append('\n');
            text.Append("frames_ms\n");
            foreach (var ms in frames)
            {
                text.Append(ms.ToString("R", inv)).Append('\n');
            }

            var path = Path.Combine(folder, $"run-{index}.txt");
            File.WriteAllText(path, text.ToString());
            return path;
        }
    }
}
