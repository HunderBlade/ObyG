"""Guard: the test run must be isolated from the real ObyG_Data directory."""

from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from ObyG.ocr.onnx_detector import _models_cache_dir
from ObyG.workspace import config
from conftest import REAL_DATA_DIR


class TestDataIsolation(unittest.TestCase):
    def test_test_run_uses_temp_data_dir_not_real_one(self) -> None:
        real = REAL_DATA_DIR.resolve()
        for p in (config.BASE_DIR, config.CONFIG_FILE, config.CHECKPOINTS_DIR, config.LOGS_DIR, _models_cache_dir()):
            resolved = Path(p).resolve()
            self.assertNotEqual(resolved, real)
            self.assertNotIn(real, resolved.parents)

    def test_env_override_wins_over_frozen_and_dev_defaults(self) -> None:
        with patch.dict(os.environ, {"OBYG_DATA_DIR": r"C:\tmp\obyg_x"}):
            self.assertEqual(config.resolve_data_dir(is_frozen=True, local_appdata=r"C:\L"), Path(r"C:\tmp\obyg_x"))
            self.assertEqual(config.resolve_data_dir(is_frozen=False), Path(r"C:\tmp\obyg_x"))


if __name__ == "__main__":
    unittest.main()
