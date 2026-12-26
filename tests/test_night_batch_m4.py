"""Обёртка: прогон tools/test_night_batch_m4.py через tests/ (M4-TOOLS-NIGHT-BATCH-DRIVER, #1297)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

_SOURCE = Path(__file__).resolve().parents[1] / "tools" / "test_night_batch_m4.py"
_spec = importlib.util.spec_from_file_location("_tools_test_night_batch_m4", _SOURCE)
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)

NightBatchTests = _module.NightBatchTests

if __name__ == "__main__":
    unittest.main()
