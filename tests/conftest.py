"""Test isolation: never let tests touch the user's real ObyG_Data (config, checkpoints, logs)."""

from __future__ import annotations

import atexit
import os
from pathlib import Path
import shutil
import tempfile

# Must run before any `ObyG` module is imported: config.py resolves BASE_DIR at import time.
_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="obyg_test_data_"))
os.environ["OBYG_DATA_DIR"] = str(_TEST_DATA_DIR)
atexit.register(shutil.rmtree, _TEST_DATA_DIR, ignore_errors=True)

REAL_DATA_DIR = Path(__file__).resolve().parents[1] / "ObyG_Data"
