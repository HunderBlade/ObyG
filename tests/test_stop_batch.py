"""Stopping a batch keeps finished pages and the checkpoint."""

import tempfile
import threading
import unittest
from pathlib import Path

from ObyG.core.batch_runner import FatalOcrError, OcrBatchRunner, RuntimeBatchConfig
from ObyG.core.config import load_checkpoint


class TestStopBatch(unittest.TestCase):
    def _run(self, second_page_error: Exception) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pages = [folder / f"{n}.png" for n in range(1, 4)]
            blocked, release = threading.Event(), threading.Event()
            completed, fatal = [], []

            def ocr(path, _cfg):
                if path.name == "1.png":
                    return [{"id": 1, "text": "a"}]
                blocked.set()
                release.wait(5)
                raise second_page_error

            runner = OcrBatchRunner(
                image_files=pages, output_file=folder / "out.txt",
                initial_config=RuntimeBatchConfig(api_key="k", model="m", thinking_level="low", num_threads=1,
                                                  supports_thinking=True),
                ocr_page_fn=ocr, checkpoint_file=folder / "cp.json", request_delay=0, max_retry_delay=0,
                on_complete=completed.append, on_fatal_error=fatal.append,
            )
            runner.start()
            self.assertTrue(blocked.wait(5))
            finished = runner.stop()
            release.set()
            for thread in runner._threads:
                thread.join(5)
                self.assertFalse(thread.is_alive())
            self.assertEqual(sorted(finished), [0])
            self.assertEqual((completed, fatal), ([], []))
            self.assertEqual(list(load_checkpoint(folder / "cp.json").pages), ["1.png"])

    def test_stop_while_a_request_is_failing(self) -> None:
        self._run(RuntimeError("429"))

    def test_stop_ignores_a_late_fatal_error(self) -> None:
        self._run(FatalOcrError("403"))


if __name__ == "__main__":
    unittest.main()
