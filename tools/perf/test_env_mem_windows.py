"""Фикстуры Windows для задачи 2.10. Реальные процессы и счётчики не читаются."""
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import env_mem_sample as sampler
import env_mem_windows as windows


def snapshot():
    return {
        "TotalVisibleMemorySize": 16 * 1024**2, "boot": "2026-12-16T00:00:00.0000000Z",
        "memory": {"AvailableBytes": 3 * 1024**3, "CommittedBytes": 17 * 1024**3,
                   "CommitLimit": 20 * 1024**3, "PagesInputPersec": 12, "PagesOutputPersec": 0},
        "files": [{"AllocatedBaseSize": 3072, "CurrentUsage": 3},
                  {"AllocatedBaseSize": 1024, "CurrentUsage": 0}],
        "processes": [{"Name": "Unity.exe", "Project": True, "WorkingSetSize": 2**31},
                      {"Name": "UNITY.EXE", "Project": True, "Worker": True, "WorkingSetSize": 2**29},
                      {"Name": "Python.exe", "WorkingSetSize": 2**19},
                      {"Name": "python3.12.exe", "WorkingSetSize": 2**20},
                      {"Name": "python.exe", "Mcp": True, "WorkingSetSize": 2**22},
                      {"Name": "other.exe", "WorkingSetSize": None}],
    }


class WindowsTests(unittest.TestCase):
    def test_units_and_raw_counters(self):
        reading = windows.parse_snapshot(snapshot())
        self.assertEqual(reading["errors"], [])
        self.assertEqual(reading["swap"], {"count": 2, "total_mb": 4096, "used_mb": 3, "free_mb": 4093})
        self.assertEqual(reading["vm"], {"total_mib": 16384, "available_mib": 3072,
                                        "committed_mib": 17408, "commit_limit_mib": 20480,
                                        "boot_utc": snapshot()["boot"], "pages_input_raw": 12,
                                        "pages_output_raw": 0})
        cats = reading["categories"]
        self.assertEqual(cats["unity_editor"]["working_set_mib"], 2048)
        self.assertEqual(cats["unity_import_workers"]["working_set_mib"], 512)
        self.assertEqual(cats["lane_python"], {"count": 2, "working_set_mib": 1.5, "max_working_set_mib": 1})
        self.assertEqual(cats["agent_mcp"]["count"], 1)

    def test_no_zero_or_partial_pagefile_sum_on_failure(self):
        for files in (None, [], [None], [{"AllocatedBaseSize": 1, "CurrentUsage": 2}],
                      [snapshot()["files"][0], {"AllocatedBaseSize": 1}]):
            with self.subTest(files=files):
                reading = windows.parse_snapshot(dict(snapshot(), files=files))
                self.assertTrue(reading["errors"])
                self.assertIsNone(reading["swap"]["used_mb"])
                self.assertEqual(reading["vm"]["pages_input_raw"], 12)

    def test_missing_counters_and_incomplete_process_do_not_erase_valid_data(self):
        for value in (None, -1, False, "0", 1.5):
            with self.subTest(value=value):
                data = snapshot()
                data["memory"]["PagesOutputPersec"] = value
                del data["processes"][2]["WorkingSetSize"]
                reading = windows.parse_snapshot(data)
                self.assertEqual(reading["errors"], ["PagesOutputPersec", "processes.working_set"])
                self.assertIsNone(reading["categories"])
                self.assertIsNone(reading["vm"]["pages_output_raw"])
                self.assertEqual(reading["swap"]["used_mb"], 3)

    def test_query_failures_are_explicit_and_private(self):
        for result in (OSError("private"), subprocess.TimeoutExpired("private", 60),
                       subprocess.CalledProcessError(1, "private", stderr=b"private"),
                       subprocess.CompletedProcess([], 0, b"private"), subprocess.CompletedProcess([], 0, b"[]")):
            with self.subTest(result=result), patch.object(subprocess, "run", side_effect=[result]):
                point = windows.sample()
                self.assertTrue(point["errors"])
                self.assertIsNone(point["vm"]["pages_output_raw"])
                self.assertIsNone(point["swap"]["used_mb"])
                self.assertNotIn("private", json.dumps(point))

    def test_series_survives_failure_and_keeps_order(self):
        good = subprocess.CompletedProcess([], 0, json.dumps(snapshot()).encode())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "series.ndjson"
            argv = ["sample", "--samples", "3", "--interval", "0", "--out", str(path)]
            with (patch.object(sys, "platform", "win32"), patch.object(sys, "argv", argv),
                  patch.object(sys, "stdout", new_callable=io.StringIO) as output,
                  patch.object(subprocess, "run", side_effect=[good, OSError(), good])):
                self.assertEqual(sampler.main(), 1)
            rows = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
            self.assertEqual(json.loads(output.getvalue())["samples"], rows)
            self.assertEqual([r["errors"] for r in rows], [[], ["OSError"], []])
            self.assertTrue(all(r["at"] and r["platform"] == "win32" for r in rows))
            with (patch.object(sys, "platform", "win32"), patch.object(sys, "argv", argv),
                  patch.object(subprocess, "run", side_effect=[good, KeyboardInterrupt]),
                  self.assertRaises(KeyboardInterrupt)):
                sampler.main()
            resumed = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
            self.assertEqual(resumed[:-1], rows)
            self.assertEqual(resumed[-1]["errors"], [])

    def test_damaged_tail_is_preserved_without_joining_records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "series.ndjson"
            previous = b'{"at":1}\n{"at":'
            path.write_bytes(previous)
            with (patch.object(sys, "argv", ["sample", "--samples", "1", "--out", str(path)]),
                  patch.object(sys, "stderr", new_callable=io.StringIO),
                  patch.object(sampler, "sample", return_value={"at": 2}),
                  self.assertRaises(SystemExit) as stop):
                sampler.main()
            self.assertEqual(stop.exception.code, 2)
            self.assertEqual(path.read_bytes(), previous)

    @unittest.skipUnless(shutil.which("pwsh") or shutil.which("powershell.exe"), "нужен PowerShell")
    def test_query_with_mock_cim_and_one_failing_class(self):
        fixture = r"""
function Get-CimInstance($ClassName, $Property) {
    switch ($ClassName) {
        'Win32_OperatingSystem' {
            [pscustomobject]@{TotalVisibleMemorySize=1024; LastBootUpTime=[datetime]'2026-12-16T00:00:00Z'}
        }
        'Win32_PerfRawData_PerfOS_Memory' {
            [pscustomobject]@{AvailableBytes=0; CommittedBytes=1; CommitLimit=2; PagesInputPersec=3; PagesOutputPersec=4}
        }
        'Win32_PageFileUsage' { throw 'private' }
        'Win32_Process' {
            [pscustomobject]@{Name='Unity.exe'; WorkingSetSize=1048576;
                CommandLine='"C:\Program Files\Unity.exe" -projectPath "private" -name "AssetImportWorker0"'}
        }
    }
}
"""
        result = subprocess.run([shutil.which("pwsh") or shutil.which("powershell.exe"),
                                 "-NonInteractive", "-NoProfile", "-Command", fixture + windows.CIM_QUERY],
                                capture_output=True, check=True, timeout=30)
        self.assertNotIn(b"private", result.stdout)
        point = windows.parse_snapshot(json.loads(result.stdout))
        self.assertEqual(point["errors"], ["pagefile"])
        self.assertEqual(point["categories"]["unity_import_workers"]["working_set_mib"], 1)
        self.assertEqual(point["vm"]["pages_output_raw"], 4)


if __name__ == "__main__":
    unittest.main()
