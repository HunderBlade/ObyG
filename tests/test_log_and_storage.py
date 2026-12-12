import inspect
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core.batch_runner import OcrBatchRunner
from ObyG.core.config import (
    AppConfig,
    RuntimeBatchConfig,
    load_checkpoint,
    resolve_data_dir,
    save_checkpoint,
    save_config,
    write_text_atomic,
)
from ObyG.core.gemini_client import format_friendly_api_error
from ObyG.ui.settings_panel import SettingsPanelMixin, classify_log_level


class TestDataDirAndFriendlyErrors(unittest.TestCase):
    def test_resolve_data_dir_uses_local_appdata_when_frozen_and_cwd_in_dev(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "OBYG_DATA_DIR"}
        with patch.dict(os.environ, env, clear=True):
            frozen_dir = resolve_data_dir(is_frozen=True, local_appdata=r"C:\Users\Demo\AppData\Local")
            self.assertEqual(frozen_dir, Path(r"C:\Users\Demo\AppData\Local") / "ObyG" / "ObyG_Data")

            dev_dir = resolve_data_dir(is_frozen=False)
            self.assertEqual(dev_dir, Path(os.getcwd()) / "ObyG_Data")

    def test_format_friendly_api_error_maps_common_codes_and_redacts_key(self) -> None:
        secret = "AIzaSySecretKey123456"
        msg_503 = format_friendly_api_error(
            RuntimeError(f"503 UNAVAILABLE. {{'error': {{'code': 503, 'message': 'high demand'}}}} key={secret}"),
            api_key=secret,
        )
        self.assertEqual(msg_503, "503 Máy chủ Gemini đang quá tải tạm thời")
        self.assertNotIn(secret, msg_503)

        self.assertIn("429", format_friendly_api_error("429 RESOURCE_EXHAUSTED"))
        self.assertIn("401/403", format_friendly_api_error("403 PERMISSION_DENIED"))
        self.assertIn("404", format_friendly_api_error("404 NOT_FOUND"))
        self.assertIn("400", format_friendly_api_error("400 INVALID_ARGUMENT"))
        self.assertIn("Timeout", format_friendly_api_error("ConnectTimeoutError: timed out"))

        custom = format_friendly_api_error(f"Unexpected error with {secret}", api_key=secret)
        self.assertNotIn(secret, custom)
        self.assertIn("***", custom)

    def test_save_config_writes_atomically_and_preserves_existing_file_on_replace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ObyG_Data" / "config.json"
            original = AppConfig(api_key="AIzaKeepMe", model="gemini-3.5-flash-lite", num_threads=2)
            self.assertTrue(save_config(cfg_path, original))

            errors: list[str] = []
            with patch("ObyG.core.config.os.replace", side_effect=OSError("disk locked")):
                ok = save_config(cfg_path, AppConfig(api_key="AIzaNew"), on_error=errors.append)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 1)
            self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["api_key"], "AIzaKeepMe")

    def test_write_text_atomic_preserves_target_on_failure_and_writes_new_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "export.txt"
            write_text_atomic(target, "initial content")
            self.assertEqual(target.read_text(encoding="utf-8"), "initial content")

            with patch("ObyG.core.config.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    write_text_atomic(target, "corrupted partial")

            self.assertEqual(target.read_text(encoding="utf-8"), "initial content")
            self.assertFalse(target.with_name(f"{target.name}.tmp").exists())

    def test_load_checkpoint_reuses_normalize_box_2d_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / "cp.json"
            cp_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "pages": {
                            "001.png": [
                                {"id": 1, "text": "ok", "box_2d": [-5, 10.6, 1020, 999.4]},
                                {"id": 2, "text": "bad", "box_2d": [100, 20, 100, 50]},
                                {"id": 3, "text": "bool", "box_2d": [True, 10, 20, 30]},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            loaded = load_checkpoint(cp_path)
            self.assertEqual(loaded.pages["001.png"][0]["box_2d"], [0, 11, 1000, 999])
            self.assertNotIn("box_2d", loaded.pages["001.png"][1])
            self.assertNotIn("box_2d", loaded.pages["001.png"][2])


class TestBatchRunnerLoggingAndDeduplication(unittest.TestCase):
    def test_checkpoint_error_logged_once_and_batch_summary_emitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = [tmp_dir / f"00{i}.png" for i in range(1, 4)]
            for p in images:
                p.write_bytes(b"img")

            logs: list[str] = []
            cfg = RuntimeBatchConfig(
                api_key="AIzaSyDummy",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            )

            def _fake_ocr(_path, _cfg):
                return [{"id": 1, "text": "Text"}]

            def _failing_save(_cp_file, _pages, on_error=None):
                if on_error is not None:
                    on_error("⚠️ Không thể lưu checkpoint test.json: Access is denied")
                return False

            runner = OcrBatchRunner(
                image_files=images,
                initial_config=cfg,
                ocr_page_fn=_fake_ocr,
                on_log=logs.append,
                checkpoint_file=tmp_dir / "cp.json",
                request_delay=0.0,
                clear_on_complete=False,
            )

            with patch("ObyG.core.batch_runner.save_checkpoint", side_effect=_failing_save):
                runner.start()
                self.assertTrue(runner.wait(timeout=5.0))

            cp_err_logs = [m for m in logs if "Không thể lưu checkpoint" in m]
            self.assertEqual(len(cp_err_logs), 1)
            self.assertFalse(any("-" * 60 in m for m in logs))
            self.assertTrue(any("✅ Hoàn tất lô: 3/3 trang" in m for m in logs))


class TestLogLevelClassificationAndUiToolbar(unittest.TestCase):
    def test_classify_log_level_and_toolbar_wiring(self) -> None:
        self.assertEqual(classify_log_level("❌ Lỗi nghiêm trọng"), "error")
        self.assertEqual(classify_log_level("FATAL ERROR: bad"), "error")
        self.assertEqual(classify_log_level("⚠️ Cảnh báo retry"), "warn")
        self.assertEqual(classify_log_level("[001/021] ✓ Đã hoàn tất"), "success")
        self.assertEqual(classify_log_level("✅ Hoàn tất lô: 21/21 trang"), "success")
        self.assertEqual(classify_log_level("[001/021] ⏳ Đang thực hiện OCR..."), "muted")
        self.assertEqual(classify_log_level("📁 Loaded 21 files."), "info")

        src = inspect.getsource(SettingsPanelMixin.setup_right_panel)
        self.assertIn("btn_copy_log", src)
        self.assertIn("btn_clear_log", src)
        self.assertIn("_configure_log_tags", src)

    def test_collect_image_files_accepts_one_shot_generator(self) -> None:
        from ObyG.core.image_utils import collect_image_files

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap"
            (root / "Part2").mkdir(parents=True)
            (root / "Part10").mkdir(parents=True)
            (root / "Part10" / "01.png").write_bytes(b"a")
            (root / "Part2" / "01.png").write_bytes(b"b")
            from_list = collect_image_files([root])
            from_gen = collect_image_files(p for p in [root])
            self.assertEqual(from_gen, from_list)
            self.assertEqual([p.parent.name for p in from_gen], ["Part2", "Part10"])


if __name__ == "__main__":
    unittest.main()
