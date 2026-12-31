#nullable enable
using System.IO;
using System.Linq;
using NUnit.Framework;
using Pig.Audio;
using Sim.Core;
using UnityEngine;

namespace Pig.Audio.Tests
{
    public sealed class M2AudioBankTests
    {
        private static string BankPath => Path.Combine(Application.dataPath, "Audio", "stub-m2.json");

        [Test]
        public void FullBank_HasNoMissingEvents() =>
            Assert.AreEqual(0, M2AudioBank.Load(BankPath).EventsMissing);

        [Test]
        public void RequiredEvents_AreTen() => Assert.AreEqual(10, M2AudioBank.RequiredEvents.Length);

        [TestCaseSource(typeof(M2AudioBank), nameof(M2AudioBank.RequiredEvents))]
        public void RemovingAnyEvent_IsDetected(string id)
        {
            var bank = M2AudioBank.Load(BankPath);
            Assert.IsTrue(bank.Remove(id));
            Assert.Greater(bank.EventsMissing, 0);
            CollectionAssert.Contains(bank.MissingEvents(), id);
        }

        [Test]
        public void CriticalEventWithoutCaption_IsMissing()
        {
            var bank = M2AudioBank.Parse(
                "{\"event-map\":{\"worker.alarm\":{\"sound_id\":\"s\",\"class\":\"alarm\",\"clip\":\"signal.wav\",\"gameplay_critical\":true}}}");
            Assert.AreEqual("critical event without caption.key", bank.MissingReason("worker.alarm"));
        }

        [Test]
        public void MissingClipFile_IsMissing()
        {
            var bank = M2AudioBank.Load(BankPath);
            var path = Path.Combine(Path.GetTempPath(), "m2-bank-" + System.Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(path);
            try
            {
                File.Copy(BankPath, Path.Combine(path, "stub-m2.json"));
                var broken = M2AudioBank.Load(Path.Combine(path, "stub-m2.json"));
                Assert.AreEqual(10, broken.EventsMissing);
            }
            finally { Directory.Delete(path, true); }
        }

        [Test]
        public void Mapper_CoversAllFiveBuses()
        {
            Assert.AreEqual(M3Bus.Master, M2AudioBusMapper.Map(AudioBus.Master, false));
            Assert.AreEqual(M3Bus.Sfx, M2AudioBusMapper.Map(AudioBus.Sfx, false));
            Assert.AreEqual(M3Bus.Ambient, M2AudioBusMapper.Map(AudioBus.Ambience, false));
            Assert.AreEqual(M3Bus.Ambient, M2AudioBusMapper.Map(AudioBus.Music, false));
            Assert.AreEqual(M3Bus.Ui, M2AudioBusMapper.Map(AudioBus.Ui, false));
            Assert.AreEqual(M3Bus.Alert, M2AudioBusMapper.Map(AudioBus.Sfx, true));
            Assert.AreEqual(M3Bus.Alert, M2AudioBusMapper.Map(AudioBus.Sfx, false, "alarm"));
        }

        [Test]
        public void Mix_AllSnapshotsReachTargets_AndAlarmDucks()
        {
            var mix = new M2BusMix();
            foreach (MixSnapshot s in System.Enum.GetValues(typeof(MixSnapshot)))
            {
                mix.SetSnapshot(s);
                for (int i = 0; i < 100; i++) mix.Update(0.1f);
                foreach (M3Bus b in System.Enum.GetValues(typeof(M3Bus)))
                    Assert.AreEqual(M2BusMix.TargetVolume(s, b), mix.GetVolume(b), 1e-4f, $"{s}/{b}");
            }

            mix.SetSnapshot(MixSnapshot.Explore, true);
            float before = mix.GetVolume(M3Bus.Ambient);
            mix.SetSnapshot(MixSnapshot.Alarm);
            mix.Update(0.05f);
            Assert.Less(mix.GetVolume(M3Bus.Ambient), before);
            Assert.AreEqual(1f, mix.GetVolume(M3Bus.Alert), 1e-4f);
            mix.SetSnapshot(MixSnapshot.DeathClip, true);
            Assert.Less(mix.GetVolume(M3Bus.Ambient), 0.2f);
            Assert.AreEqual(0f, M2BusMix.TargetVolume(MixSnapshot.Pause, M3Bus.Sfx));
        }

        [Test]
        public void Pause_KeepsAlertAudible_WhileMutingSfxAndDuckingAmbient()
        {
            var mix = new M2BusMix();
            mix.SetSnapshot(MixSnapshot.Pause, immediate: true);
            Assert.AreEqual(1f, M2BusMix.TargetVolume(MixSnapshot.Pause, M3Bus.Alert), 1e-4f);
            Assert.Greater(mix.GetVolume(M3Bus.Alert), 0f);
            Assert.AreEqual(1f, mix.GetVolume(M3Bus.Alert), 1e-4f);
            Assert.AreEqual(0f, mix.GetVolume(M3Bus.Sfx), 1e-4f);
            Assert.Less(mix.GetVolume(M3Bus.Ambient), 1f);
            Assert.AreEqual(0.2f, mix.GetVolume(M3Bus.Ambient), 1e-4f);
        }

        [Test]
        public void Overload_NeverStealsCritical()
        {
            var router = new AudioCueRouter(new AudioMixLimits(maxTotalVoices: 6, sfxLimit: 6));
            var table = new M2VoiceTable(6);
            int tick = 0;
            for (int round = 0; round < 20; round++)
            {
                for (int i = 0; i < 10; i++)
                    router.Enqueue(new AudioCueRequest("worker.passage", AudioBus.Sfx, 1, 1000));
                router.Enqueue(new AudioCueRequest("worker.alarm", AudioBus.Sfx, 10, 1000, true, "a11y.sub.sfx.worker.alarm"));
                var result = router.ProcessTick(tick++);
                foreach (var s in result.StopCommands) table.Release(s.VoiceId);
                foreach (var p in result.PlayCommands)
                {
                    table.Admit(p.VoiceId, p.IsGameplayCritical, p.Priority, out long ev);
                    if (ev >= 0) table.Release(ev);
                }
            }
            Assert.AreEqual(0, router.StealsOfCritical);
            Assert.AreEqual(0, table.StealsOfCritical);
            Assert.Greater(router.StealsOfNonCritical + router.DroppedNonCritical + table.Dropped, 0);
        }
    }
}
