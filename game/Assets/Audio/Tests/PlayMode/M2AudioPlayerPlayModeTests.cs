#nullable enable
using System.Collections;
using System.IO;
using NUnit.Framework;
using Pig.Audio;
using Sim.Core;
using Unity.Collections;
using UnityEngine;
using UnityEngine.TestTools;
#if UNITY_EDITOR
using UnityEditor;
#endif

namespace Pig.Audio.Tests
{
    public sealed class M2AudioPlayerPlayModeTests
    {
        private GameObject _root = null!;
        private M2AudioPlayer _player = null!;
        private M2AudioBank _bank = null!;
        private AudioCueRouter _router = null!;
        private long _tick;
        private bool _audioRendererRunning;

        private static AudioClip? LoadClip(string name)
        {
#if UNITY_EDITOR
            return AssetDatabase.LoadAssetAtPath<AudioClip>("Assets/Audio/" + name);
#else
            return null;
#endif
        }

        [SetUp]
        public void SetUp()
        {
            _root = new GameObject("audio-test");
            _root.AddComponent<AudioListener>();
            _player = _root.AddComponent<M2AudioPlayer>();
            _bank = M2AudioBank.Load(Path.Combine(Application.dataPath, "Audio", "stub-m2.json"));
            _player.Init(_bank, LoadClip, maxVoices: 8, occlusion: (from, to) => to.x > 50f);
            _router = new AudioCueRouter();
            _tick = 0;
        }

        [TearDown]
        public void TearDown()
        {
            if (_audioRendererRunning)
            {
                AudioRenderer.Stop();
                _audioRendererRunning = false;
            }
            Object.Destroy(_root);
        }

        private static int GetChannelCount() => AudioSettings.GetConfiguration().speakerMode switch
        {
            AudioSpeakerMode.Mono => 1,
            AudioSpeakerMode.Stereo => 2,
            AudioSpeakerMode.Quad => 4,
            AudioSpeakerMode.Surround => 5,
            AudioSpeakerMode.Mode5point1 => 6,
            AudioSpeakerMode.Mode7point1 => 8,
            AudioSpeakerMode.Prologic => 2,
            _ => 2,
        };

        private AudioTickResult Fire(string cue, bool critical, int durationTicks = 100, int priority = 5, AudioBus bus = AudioBus.Sfx)
        {
            _router.Enqueue(new AudioCueRequest(cue, bus, priority, durationTicks, critical,
                critical ? "a11y.sub.sfx." + cue : null));
            return _router.ProcessTick(_tick++);
        }

        [UnityTest]
        public IEnumerator Bank_IsComplete_AndNoMixerIsUsed()
        {
            yield return null;
            Assert.AreEqual(0, _player.EventsMissing);
            Assert.AreEqual(0, _player.StealsOfCritical);
        }

        [UnityTest]
        public IEnumerator WorkerNear_Loops_UntilStopped()
        {
            var r = Fire("worker.near", true, 50);
            _player.Apply(r, _ => new Vector3(3, 0, 0));
            yield return null;
            long id = r.PlayCommands[0].VoiceId;
            Assert.IsTrue(_player.TryGetVoice(id, out var src));
            Assert.IsTrue(src!.loop);
            Assert.IsTrue(src.isPlaying);
            Assert.AreEqual(1f, src.spatialBlend);

            var stop = _router.ProcessTick(_tick + 100);
            _player.Apply(stop);
            Assert.IsFalse(_player.TryGetVoice(id, out _));
            Assert.AreEqual(0, _player.ActiveVoiceCount);
        }

        [UnityTest]
        public IEnumerator Occlusion_LowersGain_AndSnapshotDucks()
        {
            var open = Fire("worker.passage", false);
            var blocked = Fire("worker.conversation_occluded", false);
            _player.Apply(open, _ => new Vector3(5, 0, 0));
            _player.Apply(blocked, _ => new Vector3(60, 0, 0));
            yield return null;
            float vOpen = _player.ExpectedVolume(open.PlayCommands[0].VoiceId);
            float vBlocked = _player.ExpectedVolume(blocked.PlayCommands[0].VoiceId);
            Assert.AreEqual(M2AudioPlayer.OccludedGain, vBlocked / vOpen, 1e-3f);

            _player.Mix.SetSnapshot(MixSnapshot.DeathClip, true);
            _player.Tick(0.01f);
            Assert.Less(_player.ExpectedVolume(open.PlayCommands[0].VoiceId), vOpen);
            _player.Mix.SetSnapshot(MixSnapshot.Pause, true);
            _player.Tick(0.01f);
            Assert.AreEqual(0f, _player.ExpectedVolume(open.PlayCommands[0].VoiceId));
        }

        [UnityTest]
        public IEnumerator Overload_KeepsAllCritical_OnLivePool()
        {
            var crit = new System.Collections.Generic.List<long>();
            for (int round = 0; round < 6; round++)
            {
                for (int i = 0; i < 12; i++) _player.Apply(Fire("worker.passage", false, 1000, 1));
                var r = Fire("worker.alarm", true, 1000, 9);
                _player.Apply(r);
                crit.Add(r.PlayCommands[0].VoiceId);
                yield return null;
            }
            foreach (var id in crit) Assert.IsTrue(_player.TryGetVoice(id, out _), "critical voice evicted");
            Assert.AreEqual(0, _player.StealsOfCritical);
            Assert.AreEqual(0, _player.EventsMissing);
        }

        [UnityTest]
        public IEnumerator SameTickEviction_DoesNotLeakEvictedVoice()
        {
            var limited = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 1, sfxLimit: 1));
            limited.Enqueue(new AudioCueRequest("worker.passage", AudioBus.Sfx, 1, 50));
            limited.Enqueue(new AudioCueRequest("worker.passage", AudioBus.Sfx, 1, 50));
            var result = limited.ProcessTick(_tick++);

            Assert.AreEqual(2, result.PlayCommands.Count);
            Assert.AreEqual(1, result.StopCommands.Count);
            Assert.AreEqual(AudioStopReason.Evicted, result.StopCommands[0].Reason);
            Assert.AreEqual(result.PlayCommands[0].VoiceId, result.StopCommands[0].VoiceId);

            long evictedId = result.StopCommands[0].VoiceId;
            long survivingId = result.PlayCommands[1].VoiceId;
            _player.Apply(result);
            yield return null;

            Assert.IsFalse(_player.TryGetVoice(evictedId, out _));
            Assert.IsTrue(_player.TryGetVoice(survivingId, out _));
            Assert.AreEqual(1, _player.ActiveVoiceCount);

            var done = limited.ProcessTick(_tick + 100);
            _player.Apply(done);
            yield return null;

            Assert.IsFalse(_player.TryGetVoice(survivingId, out _));
            Assert.AreEqual(0, _player.ActiveVoiceCount);
        }

        [UnityTest]
        public IEnumerator Render_StubClips_AreNonSilent()
        {
            foreach (var (cue, critical) in new[] { ("worker.alarm", true), ("worker.near", true), ("death_clip.stampede", false) })
            {
                _player.Apply(Fire(cue, critical, 200));
                yield return null;
                float peak = 0f;
                int channels = GetChannelCount();
                _audioRendererRunning = AudioRenderer.Start();
                try
                {
                    if (_audioRendererRunning)
                    {
                        for (int f = 0; f < 5; f++)
                        {
                            yield return null;
                            int n = AudioRenderer.GetSampleCountForCaptureFrame() * channels;
                            if (n <= 0) continue;
                            using var buf = new NativeArray<float>(n, Allocator.Temp);
                            if (AudioRenderer.Render(buf))
                                for (int i = 0; i < n; i++) peak = Mathf.Max(peak, Mathf.Abs(buf[i]));
                        }
                    }
                }
                finally
                {
                    if (_audioRendererRunning)
                    {
                        AudioRenderer.Stop();
                        _audioRendererRunning = false;
                    }
                }
                // The clip itself must carry signal and its voice must be live on the pool.
                var clip = LoadClip(_bank.Events[cue].Clip)!;
                var data = new float[clip.samples * clip.channels];
                Assert.IsTrue(clip.GetData(data, 0));
                float clipPeak = 0f;
                foreach (var x in data) clipPeak = Mathf.Max(clipPeak, Mathf.Abs(x));
                Assert.Greater(clipPeak, 0.01f, $"{cue} clip is silent");
                Assert.Greater(_player.ActiveVoiceCount, 0);
                // Unity's audio engine is disabled with -batchmode (no output device), so AudioRenderer returns
                // zeros there; the rendered mix is only asserted when the engine is running.
                if (!Application.isBatchMode) Assert.Greater(peak, 0.001f, $"{cue} rendered silence");
                _player.Apply(_router.ProcessTick(_tick + 1000));
            }
        }
    }
}
