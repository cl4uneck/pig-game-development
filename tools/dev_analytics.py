from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dev_analytics.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
