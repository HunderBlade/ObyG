import inspect
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import ObyG.app as obyg_app
import ObyG.engine as ocr_engine
from ObyG.ui.settings_panel import classify_log_level


class TestDataDirAndFriendlyErrors(unittest.TestCase):
    def test_resolve_data_dir_uses_local_appdata_when_frozen_and_cwd_in_dev(self) -> None:
        frozen_dir = ocr_engine.resolve_data_dir(is_frozen=True, local_appdata=r"C:\Users\Demo\AppData\Local")
        self.assertEqual(frozen_dir, Path(r"C:\Users\Demo\AppData\Local") / "ObyG" / "ObyG_Data")

        dev_dir = ocr_engine.resolve_data_dir(is_frozen=False)
        self.assertEqual(dev_dir, Path(os.getcwd()) / "ObyG_Data")

    def test_format_friendly_api_error_maps_common_codes_and_redacts_key(self) -> None:
        secret = "AIzaSySecretKey123456"
        msg_503 = ocr_engine.format_friendly_api_error(
            RuntimeError(f"503 UNAVAILABLE. {{'error': {{'code': 503, 'message': 'high demand'}}}} key={secret}"),
            api_key=secret,
        )
        self.assertEqual(msg_503, "503 Máy chủ Gemini đang quá tải tạm thời")
        self.assertNotIn(secret, msg_503)

        self.assertIn("429", ocr_engine.format_friendly_api_error("429 RESOURCE_EXHAUSTED"))
        self.assertIn("401/403", ocr_engine.format_friendly_api_error("403 PERMISSION_DENIED"))
        self.assertIn("404", ocr_engine.format_friendly_api_error("404 NOT_FOUND"))
        self.assertIn("400", ocr_engine.format_friendly_api_error("400 INVALID_ARGUMENT"))
        self.assertIn("Timeout", ocr_engine.format_friendly_api_error("ConnectTimeoutError: timed out"))

        custom = ocr_engine.format_friendly_api_error(f"Unexpected error with {secret}", api_key=secret)
        self.assertNotIn(secret, custom)
        self.assertIn("***", custom)


class TestBatchRunnerLoggingAndDeduplication(unittest.TestCase):
    def test_checkpoint_error_logged_once_and_batch_summary_emitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = [tmp_dir / f"00{i}.png" for i in range(1, 4)]
            for p in images:
                p.write_bytes(b"img")

            logs: list[str] = []
            cfg = ocr_engine.RuntimeBatchConfig(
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

            runner = ocr_engine.OcrBatchRunner(
                image_files=images,
                output_file=tmp_dir / "out.txt",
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

        src = inspect.getsource(obyg_app.SettingsPanelMixin.setup_right_panel)
        self.assertIn("btn_copy_log", src)
        self.assertIn("btn_clear_log", src)
        self.assertIn("_configure_log_tags", src)


if __name__ == "__main__":
    unittest.main()
