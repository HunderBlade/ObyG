import logging
from pathlib import Path
import tempfile
import unittest

from ObyG.infra import error_log
from ObyG.infra.api_errors import classify_api_error


class TestErrorLog(unittest.TestCase):
    def tearDown(self) -> None:
        logger = logging.getLogger(error_log.LOGGER_NAME)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        error_log._configured_path = None

    def test_record_has_contract_fields_and_no_key(self) -> None:
        key = "AIzaSyDUMMYKEYDUMMYKEYDUMMYKEY12345"
        with tempfile.TemporaryDirectory() as tmp:
            path = error_log.configure_error_log(Path(tmp))
            err = classify_api_error(Exception(f"429 RESOURCE_EXHAUSTED PerMinute key={key}"), key)
            error_log.log_api_error(
                err, model="gemini-3.5-flash-lite", api_mode="ai_studio", page="007.png", attempt=1, wait_sec=60, api_key=key
            )
            error_log.log_event("rate_pause_start", wait=60)
            for h in logging.getLogger(error_log.LOGGER_NAME).handlers:
                h.flush()
                h.close()
            text = path.read_text(encoding="utf-8")
        for field in ("kind=RATE_LIMIT_RPM", "status=429", "model=gemini-3.5-flash-lite", "mode=ai_studio",
                      "page=007.png", "attempt=1", "wait=60.0", "rate_pause_start"):
            self.assertIn(field, text)
        self.assertNotIn(key, text)

    def test_unwritable_directory_does_not_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "file"
            blocker.write_text("x")
            self.assertIsNone(error_log.configure_error_log(blocker / "logs"))
            error_log.log_event("anything")  # must not raise

    def test_rotation_limits_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = error_log.configure_error_log(Path(tmp))
            handler = logging.getLogger(error_log.LOGGER_NAME).handlers[0]
            handler.maxBytes = 500
            for i in range(50):
                error_log.log_event("evt", n=i, pad="x" * 40)
            files = list(Path(tmp).glob("obyg.log*"))
            self.assertGreater(len(files), 1)
            self.assertLessEqual(len(files), 4)
            self.assertTrue(path.exists())
            handler.close()
            logging.getLogger(error_log.LOGGER_NAME).removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
