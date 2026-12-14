import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
