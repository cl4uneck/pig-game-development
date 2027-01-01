import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
CONTACT_SHEET = "models/contact_sheet.png"


class Asset3dGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "--quiet"], cwd=self.repo, check=True, timeout=60)
        (self.repo / ".git/info/exclude").write_text(".evidence/\n", encoding="utf-8")
        self.dod_dir = root / "dod"
        self.dod_dir.mkdir()
        self.builder = root / "build_models.py"
        self.builder.write_text(
            "import json\n"
            "from pathlib import Path\n"
            "import sys\n"
            "report = Path(sys.argv[1])\n"
            "report.parent.mkdir(parents=True, exist_ok=True)\n"
            "report.write_text(json.dumps({'attachments': sys.argv[2:]}), encoding='utf-8')\n",
            encoding="utf-8",
        )

    def run_gate(self, attachments):
        path = TOOLS / "dod/asset-3d.yaml"
        definition = json.loads(path.read_text(encoding="utf-8"))
        build = next(check for check in definition["checks"] if check["id"] == "asset.build")
        build["cmd"] = ["{python}", str(self.builder), "{evidence}/models/summary.json", *attachments]
        (self.dod_dir / path.name).write_text(json.dumps(definition), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(TOOLS / "harness/run_gate.py"), "--type", "asset-3d",
             "--task", "asset-fixture", "--dod-dir", str(self.dod_dir)],
            cwd=self.repo, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        output = json.loads(result.stdout)
        manifest = json.loads((self.repo / output["manifest"]).read_text(encoding="utf-8"))
        check = next(check for check in manifest["checks"] if check["id"] == "asset.build")
        sheet = next(item for item in manifest["attachments"] if item["path"] == CONTACT_SHEET)
        return result.returncode, output, check, sheet

    def test_missing_contact_sheet_when_build_is_skipped(self):
        code, output, check, sheet = self.run_gate(["contact_sheet.png"])
        self.assertEqual((code, output["overall"], output["red"]), (3, "incomplete", []))
        self.assertEqual(check["status"], "skipped")
        self.assertFalse(sheet["required"])
        self.assertFalse(sheet["present"])

    def test_missing_contact_sheet_when_build_runs(self):
        asset = self.repo / "content/art/model.json"
        asset.parent.mkdir(parents=True)
        asset.write_text("{}", encoding="utf-8")

        for attachments in (["contact_sheet.png"], []):
            with self.subTest(attachments=attachments):
                code, output, check, sheet = self.run_gate(attachments)
                self.assertEqual((code, output["overall"]), (1, "red"))
                self.assertIn("asset.build", output["red"])
                self.assertEqual(check["exit"], 0)
                self.assertEqual(check["reason"], f"missing evidence: {CONTACT_SHEET}")
                self.assertFalse(sheet["present"])
                if attachments:
                    self.assertTrue(sheet["required"])
                    self.assertIn(f"attachment:{CONTACT_SHEET}", output["red"])
