"""Unit tests for 003-fast-reocr-and-translate optimizations."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from PIL import Image

from ObyG.infra.gemini_client import DEFAULT_GENAI_TIMEOUT_MS, create_genai_client
from ObyG.server.state import ServerAppState
from ObyG.translation.translator import TranslationResult
from ObyG.workspace.state import WorkspacePhase


def test_create_genai_client_attaches_http_timeout() -> None:
    captured: dict[str, object] = {}

    class _FakeHttpOptions:
        def __init__(self, *, timeout: int) -> None:
            self.timeout = timeout

    class _FakeTypes:
        HttpOptions = _FakeHttpOptions

    class _FakeGenai:
        types = _FakeTypes

        @staticmethod
        def Client(**kwargs):
            captured.update(kwargs)
            return object()

    create_genai_client("test-key", genai_module=_FakeGenai)
    http_opts = captured.get("http_options")
    assert isinstance(http_opts, _FakeHttpOptions)
    assert http_opts.timeout == DEFAULT_GENAI_TIMEOUT_MS


def test_build_key_pool_reuses_session_pool_and_refreshes_on_config_change() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = ServerAppState(root / "config.json", root / "checkpoints")
        state.update_config({"api_key": "key-1", "ocr_api_keys": ["key-2"]})

        pool_a = state.build_key_pool()
        pool_a.pause_key("key-1", 60.0)
        pool_b = state.build_key_pool()
        assert pool_b is pool_a

        # Changing keys updates pool in place while preserving unchanged key cooldown
        state.update_config({"api_key": "key-1", "ocr_api_keys": ["key-2", "key-3"]})
        pool_c = state.build_key_pool()
        assert pool_c is pool_a
        assert pool_c.all_keys() == ("key-1", "key-2", "key-3")


def test_reocr_regions_uses_minimal_thinking_and_skips_paused_key() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        img_path = root / "p01.png"
        Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

        state = ServerAppState(root / "config.json", root / "checkpoints")
        state.update_config({
            "api_key": "key-1",
            "ocr_api_keys": ["key-2"],
            "thinking_level": "high",
            "translation_thinking_level": "high",
        })
        state.image_files = [img_path]
        state.has_page_images = [True]
        state._workspace.phase = WorkspacePhase.EDITING
        state._workspace.has_images = True
        state._workspace.has_ocr_results = True
        state.doc.set_page_ocr_result(
            0,
            [{"id": i + 1, "text": f"t{i}", "vi_text": f"v{i}", "box_2d": [10, 10, 50, 50]} for i in range(20)],
        )

        # Pause key-1 so key-2 must be tried first
        pool = state.build_key_pool()
        pool.pause_key("key-1", 60.0)

        seen_keys: list[str] = []
        seen_thinking: list[str] = []

        def _fake_call_gemini(_client, cfg, _contents, _schema):
            seen_keys.append(cfg.api_key)
            seen_thinking.append(cfg.thinking_level)
            return json.dumps(["すごい"])

        with (
            patch("ObyG.server.ocr_service.create_genai_client", return_value=object()),
            patch.object(state._ocr, "call_gemini", side_effect=_fake_call_gemini),
            patch("ObyG.server.translation_service.create_genai_client") as mock_eager_client,
            patch(
                "ObyG.server.translation_service.translate_chapter",
                return_value=TranslationResult(translations={0: ["Tuyệt!"]}, completed_pages={0}),
            ) as mock_tr,
        ):
            state.reocr_page(0, regions=[[100, 100, 200, 200]])

        assert seen_keys == ["key-2"]
        assert seen_thinking == ["minimal"]
        assert mock_eager_client.call_count == 0
        assert mock_tr.call_args.kwargs["thinking_level"] == "low"
        assert len(mock_tr.call_args.kwargs["initial_context_tail"]) == 10
        assert mock_tr.call_args.kwargs["client"] is None


def test_start_translation_does_not_create_unused_eager_client() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = ServerAppState(root / "config.json", root / "checkpoints")
        state.update_config({"api_key": "key-1", "source_language": "jp", "target_language": "vi"})
        state._workspace.phase = WorkspacePhase.EDITING
        state._workspace.has_ocr_results = True
        state.doc.set_page_ocr_result(0, [{"id": 1, "text": "おはよう", "box_2d": [10, 10, 50, 50]}])

        threads = []

        class _InlineThread:
            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self):
                threads.append(self)
                if self._target:
                    self._target()

        with (
            patch("ObyG.server.translation_service.threading.Thread", side_effect=_InlineThread),
            patch("ObyG.server.translation_service.create_genai_client") as mock_eager_client,
            patch(
                "ObyG.server.translation_service.translate_chapter",
                return_value=TranslationResult(translations={0: ["Chào buổi sáng"]}, completed_pages={0}),
            ) as mock_tr,
        ):
            state.start_translation(scope="page", page_index=0)

        assert mock_eager_client.call_count == 0
        assert mock_tr.call_args.kwargs["client"] is None


def test_start_translation_emits_translate_error_and_uses_180s_timeout() -> None:
    from ObyG.server.translation_service import TRANSLATION_GENAI_TIMEOUT_MS

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = ServerAppState(root / "config.json", root / "checkpoints")
        state.update_config({"api_key": "key-1", "source_language": "jp", "target_language": "vi"})
        state._workspace.phase = WorkspacePhase.EDITING
        state._workspace.has_ocr_results = True
        state.doc.set_page_ocr_result(0, [{"id": 1, "text": "おはよう", "box_2d": [10, 10, 50, 50]}])

        events: list[tuple[str, dict]] = []
        orig_publish = state.publish
        state.publish = lambda kind, payload: (events.append((kind, payload)), orig_publish(kind, payload))[1]

        class _InlineThread:
            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self):
                if self._target:
                    self._target()

        def _fake_translate_chapter(**kwargs):
            kwargs["client_factory"]("key-1")
            return TranslationResult(failed_pages={0}, error_message="504 DEADLINE_EXCEEDED")

        with (
            patch("ObyG.server.translation_service.threading.Thread", side_effect=_InlineThread),
            patch("ObyG.server.translation_service.create_genai_client") as mock_client,
            patch("ObyG.server.translation_service.translate_chapter", side_effect=_fake_translate_chapter),
        ):
            state.start_translation(scope="page", page_index=0)

        assert mock_client.call_args.kwargs["timeout_ms"] == TRANSLATION_GENAI_TIMEOUT_MS
        done_events = [payload for kind, payload in events if kind == "job_done"]
        assert len(done_events) == 1
        assert done_events[0]["kind"] == "translate_error"


def test_cancel_reocr_detaches_and_drops_stale_result() -> None:
    import threading

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        img_path = root / "p01.png"
        Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

        state = ServerAppState(root / "config.json", root / "checkpoints")
        state.update_config({"api_key": "key-1"})
        state.image_files = [img_path]
        state.has_page_images = [True]
        state._workspace.phase = WorkspacePhase.EDITING
        state._workspace.has_images = True
        state._workspace.has_ocr_results = True
        original = [{"id": 1, "text": "元の台詞", "box_2d": [10, 10, 50, 50]}]
        state.doc.set_page_ocr_result(0, original)

        entered = threading.Event()
        release = threading.Event()
        result_box: list[dict] = []

        def _blocking_ocr(_img_path, _cfg, *, generate_fn=None):
            entered.set()
            release.wait(timeout=5.0)
            return [{"id": 1, "text": "古い結果", "box_2d": [10, 10, 50, 50]}]

        with patch.object(state._ocr, "ocr_single_page", side_effect=_blocking_ocr):
            worker = threading.Thread(target=lambda: result_box.append(state.reocr_page(0)), daemon=True)
            worker.start()
            assert entered.wait(timeout=2.0)
            assert state.is_reocr_running is True

            cancel_res = state.cancel_reocr()
            assert cancel_res == {"cancelling": True}
            assert state.is_reocr_running is False

            release.set()
            worker.join(timeout=3.0)

        assert result_box == [{"index": 0, "items": [], "cancelled": True}]
        assert [it["text"] for it in state.ocr_results[0]] == ["元の台詞"]
