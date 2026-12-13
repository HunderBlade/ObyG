import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ObyG.translation.translator import TranslationResult
from ObyG.workspace.state import WorkspacePhase
from ObyG.server.state import ServerAppState


class CancelTranslationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        cp = root / "checkpoints"
        cp.mkdir()
        self.state = ServerAppState(config_file=root / "config.json", checkpoints_dir=cp)
        self.state.update_config({"api_key": "AIzaTestKey1234567890abcdef"})
        self.state.ocr_results = {0: [{"id": 1, "text": "こんにちは", "vi_text": ""}]}
        self.state.image_files = [root / "p1.png"]
        self.state._workspace.has_ocr_results = True
        self.state._workspace.phase = WorkspacePhase.EDITING

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cancel_returns_to_idle_and_discards_late_result(self) -> None:
        in_call = threading.Event()
        release = threading.Event()
        worker_done = threading.Event()

        def fake_translate(**kwargs):
            in_call.set()
            release.wait(5)  # simulate a blocking API call that cannot be interrupted
            worker_done.set()
            return TranslationResult(translations={0: ["Xin chào"]}, completed_pages={0})

        with mock.patch("ObyG.server.translation_service.translate_chapter", fake_translate), mock.patch(
            "ObyG.server.translation_service.create_genai_client", mock.MagicMock()
        ):
            self.state.start_translation(scope="chapter")
            self.assertTrue(in_call.wait(5))
            self.assertTrue(self.state.is_translating)

            result = self.state.cancel_translation()
            self.assertTrue(result["cancelling"])
            # State is idle immediately, without waiting for the in-flight call.
            self.assertFalse(self.state.is_translating)

            release.set()
            self.assertTrue(worker_done.wait(5))
            # Give the worker thread time to run its post-call section.
            for _ in range(50):
                if threading.active_count() <= 1 or self.state._translate_cancel_event is None:
                    break
                threading.Event().wait(0.02)

        self.assertEqual(self.state.ocr_results[0][0]["vi_text"], "")
        self.assertFalse(self.state.is_translating)

    def test_cancel_when_idle_is_noop(self) -> None:
        self.assertFalse(self.state.cancel_translation()["cancelling"])


if __name__ == "__main__":
    unittest.main()
