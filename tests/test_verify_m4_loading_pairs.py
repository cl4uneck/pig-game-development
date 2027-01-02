"""Тесты валидатора пар (cold, warm): tools/verify_m4_loading_pairs.py (п. 3.3.1)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import verify_m4_loading_pairs as vlp  # noqa: E402

SCRIPT = REPO / "tools" / "verify_m4_loading_pairs.py"

CANON_BUILD = "build=sha-A gameVersion=gv-1 contentVersion=cv-1 kind=player backend=il2cpp"


def series_journal(*, cold=CANON_BUILD, warm=CANON_BUILD, cold_code="code=0",
                   warm_code="code=0", pre="", between="", post="", cold_menu=True,
                   warm_menu=True, reboot_begin=True, reboot_done=True,
                   warm_start=True, warm_exit=True, cold_exit=True):
    lines = ["# синтетический журнал серии 1 (прогон не выполнялся; заполнители)"]
    if reboot_begin:
        lines.append("2026-12-14T09:00:00Z  device  reboot-begin  SteamOS 3.5; серия 1 начинается")
    if reboot_done:
        lines.append("2026-12-14T09:02:10Z  device  reboot-done  приложение игры до этого шага не запускалось")
    if pre:
        lines.append(pre)
    lines.append(f"2026-12-14T09:05:00Z  game  process-start  pid=1201 {cold}")
    if cold_menu:
        lines.append("2026-12-14T09:05:41Z  perf  first-menu  С1: launchToMenuMs=41000")
    if cold_exit:
        lines.append(f"2026-12-14T09:12:30Z  game  process-exit  pid=1201 {cold_code}")
    if between:
        lines.append(between)
    if warm_start:
        lines.append(f"2026-12-14T09:13:05Z  game  process-start  pid=1240 {warm}")
    if warm_menu:
        lines.append("2026-12-14T09:13:38Z  perf  first-menu  С2: launchToMenuMs=38000")
    if warm_exit:
        lines.append(f"2026-12-14T09:20:10Z  game  process-exit  pid=1240 {warm_code}")
    lines.append("2026-12-14T09:20:40Z  device  reboot-begin  конец серии 1")
    if post:
        lines.append(post)
    return "\n".join(lines) + "\n"


def perf_doc(*, run_id="example-r1", run_mode="cold", sha="sha-A", gv="gv-1", cv="cv-1",
             kind="player", backend="il2cpp", launch_to_menu=41000, platform="steam-deck"):
    return {
        "runId": run_id,
        "dateUtc": "2026-12-14T09:05:41Z",
        "task": "M4-LOADING-MEMORY-MEASUREMENT",
        "build": {
            "codeSha": sha,
            "gameVersion": gv,
            "contentVersion": cv,
            "kind": kind,
            "scriptingBackend": backend,
        },
        "environment": {
            "platform": platform,
            "machineId": "deck-01",
            "os": "SteamOS 3.5",
            "cpu": "van Gogh",
            "gpu": "van Gogh",
            "ramGb": 16,
            "runtime": "native-linux",
            "resolution": "1280x800",
            "graphicsSettings": "Deck-профиль",
            "runMode": run_mode,
        },
        "scenario": {"id": "S1" if run_mode == "cold" else "S2", "repeatIndex": None,
                     "seed": None, "pigCount": None},
        "metrics": {
            "memory": {"processPeakRssMb": 2048, "gcReservedMb": None,
                       "gcReservedGrowthMb": None, "vramPeakMb": None, "vramNotSampled": True},
            "timings": {"launchToMenuMs": launch_to_menu, "levelLoadMs": None,
                        "stageTransitionMs": None, "runTransitionMs": None},
            "frameSpikesFirst60s": {"count": 3, "worstFrameMs": 41.0, "fpsObserved": 58.0},
        },
        "verification": {"recountMatches": True, "verdict": "executed"},
        "artifacts": {"perfJson": "perf.json", "sessionLog": "session.log",
                      "runReport": None, "notes": None},
    }


def write_fixtures(directory: Path, journal_text, cold=None, warm=None,
                   cold_missing=False, warm_missing=False):
    (directory / "journal.txt").write_text(journal_text, encoding="utf-8")
    if not cold_missing:
        (directory / "cold.json").write_text(
            json.dumps(cold if cold is not None else perf_doc()), encoding="utf-8")
    if not warm_missing:
        (directory / "warm.json").write_text(
            json.dumps(warm if warm is not None else perf_doc(
                run_id="example-r2", run_mode="warm", launch_to_menu=38000)),
            encoding="utf-8")
    return (directory / "journal.txt", directory / "cold.json", directory / "warm.json")


def check_pair(journal_text, cold=None, warm=None, cold_missing=False,
               warm_missing=False):
    with tempfile.TemporaryDirectory() as td:
        journal, cold_path, warm_path = write_fixtures(
            Path(td), journal_text, cold=cold, warm=warm,
            cold_missing=cold_missing, warm_missing=warm_missing)
        return vlp.verify_pair(journal.read_text(encoding="utf-8"),
                               str(cold_path), str(warm_path))


class PositiveSeriesTests(unittest.TestCase):
    def test_canonical_series_confirmed(self):
        ok, report = check_pair(series_journal())
        self.assertTrue(ok, report)
        text = "\n".join(report)
        self.assertIn("cold подтверждён", text)
        self.assertIn("warm подтверждён", text)
        self.assertIn("допустима", text)
        self.assertFalse(any("Отказ" in line for line in report))

    def test_modes_from_event_order_not_labels(self):
        ok, report = check_pair(series_journal())
        self.assertTrue(ok, report)

    def test_ignores_comments_blank_lines_and_free_text(self):
        journal = series_journal(
            post="2026-12-14T09:25:00Z  device  idle  свободный текст без key=value")
        ok, report = check_pair(journal)
        self.assertTrue(ok, report)

    def test_extra_device_events_do_not_break_series(self):
        journal = series_journal(
            between="2026-12-14T09:12:45Z  device  idle  фон; ничего не происходит")
        ok, report = check_pair(journal)
        self.assertTrue(ok, report)


class RejectATests(unittest.TestCase):
    """Отказ A: подмена сборки между запусками (п. 3.3.1)."""

    def check_field_mismatch(self, *, journal_warm=None, journal_cold=None,
                             perf_cold=None, perf_warm=None, field=""):
        journal = series_journal(cold=journal_cold or CANON_BUILD,
                                 warm=journal_warm or CANON_BUILD)
        cold = perf_doc(**perf_cold) if perf_cold else perf_doc()
        warm = perf_doc(run_id="example-r2", run_mode="warm", **perf_warm) if perf_warm \
            else perf_doc(run_id="example-r2", run_mode="warm")
        ok, report = check_pair(journal, cold=cold, warm=warm)
        text = "\n".join(report)
        self.assertFalse(ok, text)
        self.assertIn("Отказ A", text)
        if field:
            self.assertIn(field, text)

    def test_sha_mismatch_in_journal(self):
        self.check_field_mismatch(journal_warm=CANON_BUILD.replace("build=sha-A", "build=sha-B"),
                                  field="codeSha")

    def test_game_version_mismatch(self):
        self.check_field_mismatch(
            journal_warm=CANON_BUILD.replace("gameVersion=gv-1", "gameVersion=gv-2"),
            field="gameVersion")

    def test_content_version_mismatch(self):
        self.check_field_mismatch(
            journal_warm=CANON_BUILD.replace("contentVersion=cv-1", "contentVersion=cv-2"),
            field="contentVersion")

    def test_kind_mismatch(self):
        self.check_field_mismatch(journal_warm=CANON_BUILD.replace("kind=player", "kind=dev"),
                                  field="kind")

    def test_backend_mismatch(self):
        self.check_field_mismatch(
            journal_warm=CANON_BUILD.replace("backend=il2cpp", "backend=mono"),
            field="scriptingBackend")

    def test_perf_sha_differs_from_journal(self):
        self.check_field_mismatch(perf_warm={"sha": "sha-B"}, field="codeSha")

    def test_perf_cold_sha_differs_from_journal(self):
        self.check_field_mismatch(perf_cold={"sha": "sha-C"}, field="codeSha")

    def test_rebuild_between_runs(self):
        journal = series_journal(
            between="2026-12-14T09:12:50Z  build  rebuild  gameVersion=gv-2 contentVersion=cv-2",
            warm=CANON_BUILD.replace("build=sha-A", "build=sha-B"))
        ok, report = check_pair(journal)
        text = "\n".join(report)
        self.assertFalse(ok, text)
        self.assertIn("rebuild", text)


class RejectBTests(unittest.TestCase):
    """Отказ B: смешанная строка cold/warm и неверные подписи режима (п. 3.3.1)."""

    def check_reject_b(self, cold=None, warm=None):
        ok, report = check_pair(series_journal(), cold=cold, warm=warm)
        text = "\n".join(report)
        self.assertFalse(ok, text)
        self.assertIn("Отказ B", text)
        return text

    def test_mixed_run_mode_string(self):
        self.check_reject_b(warm=perf_doc(run_id="example-bad", run_mode="cold/warm"))

    def test_cold_file_labeled_warm(self):
        self.check_reject_b(cold=perf_doc(run_id="r1", run_mode="warm"))

    def test_warm_file_labeled_cold(self):
        self.check_reject_b(warm=perf_doc(run_id="r2", run_mode="cold"))


class RejectOtherTests(unittest.TestCase):
    def check_rejected(self, journal_text, cold=None, warm=None, **kw):
        ok, report = check_pair(journal_text, cold=cold, warm=warm, **kw)
        self.assertFalse(ok, "\n".join(report))
        return "\n".join(report)

    def test_abnormal_exit_of_cold(self):
        text = self.check_rejected(series_journal(cold_code="code=1"))
        self.assertIn("code=1", text)

    def test_missing_exit_code(self):
        self.check_rejected(series_journal(cold_code=""))

    def test_reboot_between_cold_and_warm(self):
        journal = series_journal(
            between="2026-12-14T09:12:45Z  device  reboot-begin  внеплановая")
        text = self.check_rejected(journal)
        self.assertIn("перезагрузк", text)

    def test_no_reboot_begin(self):
        self.check_rejected(series_journal(reboot_begin=False))

    def test_no_reboot_done(self):
        self.check_rejected(series_journal(reboot_done=False))

    def test_no_cold_start(self):
        self.check_rejected(series_journal(reboot_done=True, cold_exit=False,
                                           warm_start=False, warm_exit=False,
                                           warm_menu=False, cold_menu=False))

    def test_extra_launch_between_reboot_done_and_cold_rejected(self):
        journal = series_journal(
            pre="2026-12-14T09:03:00Z  game  process-start  pid=1100 " + CANON_BUILD)
        self.check_rejected(journal)

    def test_menu_frame_between_reboot_done_and_cold(self):
        journal = series_journal(pre="2026-12-14T09:03:00Z  perf  first-menu  чужой прогон")
        text = self.check_rejected(journal)
        self.assertIn("reboot-done", text)

    def test_no_warm_start(self):
        self.check_rejected(series_journal(warm_start=False, warm_menu=False,
                                           warm_exit=False))

    def test_missing_cold_first_menu(self):
        self.check_rejected(series_journal(cold_menu=False))

    def test_missing_warm_first_menu(self):
        self.check_rejected(series_journal(warm_menu=False))

    def test_missing_cold_exit(self):
        self.check_rejected(series_journal(cold_exit=False))

    def test_exit_of_another_pid(self):
        self.check_rejected(series_journal(cold_code="pid=9999 code=0"))

    def test_missing_cold_perf_file(self):
        text = self.check_rejected(series_journal(), cold_missing=True)
        self.assertIn("perf.json", text)

    def test_missing_warm_perf_file(self):
        text = self.check_rejected(series_journal(), warm_missing=True)
        self.assertIn("perf.json", text)

    def test_launch_to_menu_not_recorded(self):
        cold = perf_doc()
        cold["metrics"]["timings"]["launchToMenuMs"] = None
        text = self.check_rejected(series_journal(), cold=cold)
        self.assertIn("launchToMenuMs", text)


class DataErrorTests(unittest.TestCase):
    def check_data_error(self, journal_text, cold=None, warm=None):
        with self.assertRaises(vlp.DataError):
            check_pair(journal_text, cold=cold, warm=warm)

    def test_empty_journal(self):
        self.check_data_error("")

    def test_only_comments(self):
        self.check_data_error("# пусто\n")

    def test_short_line(self):
        self.check_data_error("2026-12-14T09:00:00Z  device\n")

    def test_invalid_perf_json(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "journal.txt").write_text(series_journal(), encoding="utf-8")
            (d / "cold.json").write_text("{not json", encoding="utf-8")
            (d / "warm.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(vlp.DataError):
                vlp.verify_pair((d / "journal.txt").read_text(encoding="utf-8"),
                                str(d / "cold.json"), str(d / "warm.json"))

    def test_perf_without_build(self):
        self.check_data_error(series_journal(), cold={"runId": "r1"})

    def test_perf_without_run_mode(self):
        doc = perf_doc()
        del doc["environment"]["runMode"]
        self.check_data_error(series_journal(), cold=doc)

    def test_process_start_without_build_fields(self):
        self.check_data_error(series_journal(warm="pid=1240"))


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        proc = subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
        return proc.returncode, proc.stdout, proc.stderr

    def make_fixtures(self, td):
        return write_fixtures(Path(td), series_journal())

    def test_help(self):
        code, out, _ = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("--journal", out)
        self.assertIn("--cold-perf", out)
        self.assertIn("--warm-perf", out)

    def test_pass_exit_code_and_report(self):
        with tempfile.TemporaryDirectory() as td:
            journal, cold, warm = self.make_fixtures(td)
            code, out, _ = self.run_cli("--journal", str(journal),
                                        "--cold-perf", str(cold),
                                        "--warm-perf", str(warm))
        self.assertEqual(code, 0, out)
        self.assertIn("допустима", out)

    def test_reject_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            journal, cold, warm = self.make_fixtures(td)
            doc = json.loads(warm.read_text(encoding="utf-8"))
            doc["build"]["codeSha"] = "sha-B"
            warm.write_text(json.dumps(doc), encoding="utf-8")
            code, out, _ = self.run_cli("--journal", str(journal),
                                        "--cold-perf", str(cold),
                                        "--warm-perf", str(warm))
        self.assertEqual(code, 1)
        self.assertIn("Отказ A", out)

    def test_missing_journal_file(self):
        with tempfile.TemporaryDirectory() as td:
            journal, cold, warm = self.make_fixtures(td)
            code, _, err = self.run_cli("--journal", str(Path(td) / "nope.txt"),
                                        "--cold-perf", str(cold),
                                        "--warm-perf", str(warm))
        self.assertEqual(code, 2)
        self.assertIn("ошибка", err)

    def test_invalid_perf_json(self):
        with tempfile.TemporaryDirectory() as td:
            journal, cold, warm = self.make_fixtures(td)
            cold.write_text("[1, 2", encoding="utf-8")
            code, _, err = self.run_cli("--journal", str(journal),
                                        "--cold-perf", str(cold),
                                        "--warm-perf", str(warm))
        self.assertEqual(code, 2)

    def test_missing_required_argument(self):
        code, _, _ = self.run_cli("--journal", "/dev/null")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
