import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
import env_mem_sample as m  # noqa: E402

U = "/Applications/Unity/Hub/Editor/6000.3.30f1/Unity.app/Contents/MacOS/Unity"


class CategoryTests(unittest.TestCase):
    def test_editor(self):
        self.assertEqual(m.category(f"{U} -projectpath /x/game -batchmode"), "unity_editor")

    def test_worker(self):
        self.assertEqual(m.category(f"{U} -adb2 -batchMode -name AssetImportWorker0 -projectPath /x"), "unity_import_workers")

    def test_helper(self):
        self.assertEqual(m.category("/Applications/Unity/Hub/Editor/6000.3.30f1/Unity.app/Contents/Helpers/UnityShaderCompiler"), "unity_helpers")

    def test_agent_and_other(self):
        self.assertEqual(m.category("claude --output-format stream-json"), "agent_cli")
        self.assertIsNone(m.category("/Applications/Claude.app/Contents/MacOS/Claude"))

    def test_lanes(self):
        self.assertEqual(m.category("/usr/local/share/dotnet/dotnet test sim/Sim.sln"), "lane_dotnet")
        self.assertEqual(m.category("/usr/local/share/dotnet/dotnet /x/VBCSCompiler.dll -pipename:a"), "lane_dotnet")
        self.assertEqual(m.category("/opt/homebrew/bin/python3.12 tools/parallel_test_runner.py --full-gate"), "lane_python")
        self.assertEqual(m.category("python3 -m unittest"), "lane_python")
        self.assertIsNone(m.category("/usr/bin/pythonista"))

    def test_mcp_is_agent_not_lane(self):
        self.assertEqual(m.category("/u/.cache/uv/a/bin/python /u/.cache/uv/a/bin/mcp-atlassian"), "agent_mcp")
        self.assertEqual(m.category("/u/site-packages/mcp_grafana/bin/mcp-grafana"), "agent_mcp")


VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    10076.
Pages occupied by compressor:                   1024.
Pageouts:                                     785573.
Swapins:                                     9821369.
Swapouts:                                   15420041.
"""


class VmCountersTests(unittest.TestCase):
    def test_parse(self):
        vm = m.vm_counters(VM_STAT)
        self.assertEqual(vm["pageouts"], 785573)
        self.assertEqual(vm["swapins"], 9821369)
        self.assertEqual(vm["swapouts"], 15420041)
        self.assertEqual(vm["compressor_mb"], 16.0)

    def test_missing(self):
        vm = m.vm_counters("")
        self.assertIsNone(vm["swapouts"])
        self.assertIsNone(vm["compressor_mb"])

    def test_page_size_is_not_assumed(self):
        self.assertEqual(m.vm_counters(VM_STAT.replace("16384", "4096"))["compressor_mb"], 4.0)
        self.assertIsNone(m.vm_counters(VM_STAT.split("\n", 1)[1])["compressor_mb"])


class RecordingTests(unittest.TestCase):
    def test_append_survives_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "series.ndjson"
            path.write_text('{"at": 0}\n', encoding="utf-8")
            with (patch.object(sys, "argv", ["sample", "--out", str(path), "--samples", "2", "--interval", "0"]),
                  patch.object(m, "sample", side_effect=[{"at": 1}, KeyboardInterrupt]),
                  self.assertRaises(KeyboardInterrupt)):
                m.main()
            self.assertEqual(list(map(json.loads, path.read_text().splitlines())), [{"at": 0}, {"at": 1}])

    def test_duration_overrides_count_without_starting_late_sample(self):
        with (patch.object(sys, "argv", ["sample", "--samples", "1", "--duration", "15", "--interval", "10"]),
              patch.object(m.time, "monotonic", side_effect=[0, 1, 11, 12]),
              patch.object(m.time, "sleep") as sleep,
              patch.object(m, "sample", side_effect=[{"at": 1}, {"at": 12}]),
              patch.object(sys, "stdout", new_callable=io.StringIO) as output):
            self.assertEqual(m.main(), 0)
            sleep.assert_called_once_with(10)
            self.assertEqual(json.loads(output.getvalue()), {"samples": [{"at": 1}, {"at": 12}]})


if __name__ == "__main__":
    unittest.main()
