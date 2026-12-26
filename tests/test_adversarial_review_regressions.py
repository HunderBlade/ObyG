"""Regression tests for post-v0.5.7 adversarial review fixes."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from ObyG.infra.api_errors import ApiErrorKind
from ObyG.infra.key_pool import KeyHealthResult
from ObyG.ocr import local_ocr_pipeline, onnx_detector, page_ocr
from ObyG.ocr.batch_runner import RuntimeBatchConfig
from ObyG.server.state import ServerAppState
from ObyG.translation.translator import TranslationResult, translate_chapter
from ObyG.workspace.checkpoints import save_checkpoint
from ObyG.workspace.config import AppConfig, apply_config_patch, write_text_atomic
from ObyG.workspace.state import JobKind, WorkspacePhase


class TestAdversarialReviewRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.img_dir = self.root / "manga"
        self.img_dir.mkdir(parents=True, exist_ok=True)
        for i in range(2):
            Image.new("RGB", (80, 120), (10 + i * 20, 20, 30)).save(self.img_dir / f"00{i + 1}.png")
        self.cp_dir = self.root / "checkpoints"
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_path = self.root / "config.json"
        self.state = ServerAppState(config_file=self.cfg_path, checkpoints_dir=self.cp_dir)
        self.state.load_paths([str(self.img_dir)])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _wait_job_done(self, events: list[tuple[str, dict]], timeout: float = 5.0) -> tuple[str, dict]:
        deadline = threading.Event()
        import time

        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for ev, payload in list(events):
                if ev == "job_done":
                    return ev, payload
            deadline.wait(0.02)
        self.fail(f"Timed out waiting for job_done; saw events={events}")

    def test_translation_applies_on_furigana_page_and_skips_stale_modified_page(self) -> None:
        self.state.update_config(
            {
                "api_key": "AIzaFakeKey1234567890",
                "source_language": "jp",
                "target_language": "vi",
            }
        )
        # Page 0 carries furigana in PageRuby; ocr_results stores stripped plain text.
        self.state.doc.set_page_ocr_result(0, [{"id": 1, "text": "漢字《かんじ》テスト"}])
        self.state.doc.set_page_ocr_result(1, [{"id": 1, "text": "元の文"}])
        events: list[tuple[str, dict]] = []
        sub_q = self.state.subscribe()

        def _fake_translate_chapter(**kwargs):
            # Simulate concurrent user edit on page 1 during background translation.
            self.state.doc.update_page_items(1, [{"id": 1, "text": "変更後の文"}])
            return TranslationResult(
                translations={0: ["Kiểm tra Kanji"], 1: ["Bản dịch cũ"]},
                completed_pages={0, 1},
            )

        with (
            patch("ObyG.server.translation_service.create_genai_client", return_value=object()),
            patch("ObyG.server.translation_service.translate_chapter", side_effect=_fake_translate_chapter),
        ):
            self.state.start_translation(scope="chapter")
            while True:
                ev, payload = sub_q.get(timeout=5.0)
                events.append((ev, payload))
                if ev == "job_done":
                    break
        self.state.unsubscribe(sub_q)

        self.assertEqual(self.state.ocr_results[0][0].get("vi_text"), "Kiểm tra Kanji")
        self.assertIsNone(self.state.ocr_results[1][0].get("vi_text"))
        self.assertEqual(events[-1][1]["kind"], "translate")

    def test_translation_scope_page_validates_page_index_before_starting_job(self) -> None:
        self.state.update_config(
            {"api_key": "AIzaFakeKey1234567890", "source_language": "jp", "target_language": "vi"}
        )
        self.state.doc.set_page_ocr_result(0, [{"id": 1, "text": "テスト"}])
        for bad_idx in (None, True, 99):
            with self.assertRaises(ValueError):
                self.state.start_translation(scope="page", page_index=bad_idx)  # type: ignore[arg-type]
            self.assertEqual(self.state._workspace.job, JobKind.IDLE)

    def test_translation_worker_crash_redacts_key_and_emits_translate_error(self) -> None:
        secret = "AIzaCrashSecretKey9876543210"
        self.state.update_config({"api_key": secret, "source_language": "jp", "target_language": "vi"})
        self.state.doc.set_page_ocr_result(0, [{"id": 1, "text": "テスト"}])
        sub_q = self.state.subscribe()
        events: list[tuple[str, dict]] = []

        with patch(
            "ObyG.server.translation_service.create_genai_client",
            side_effect=RuntimeError(f"boom {secret}"),
        ):
            self.state.start_translation(scope="chapter")
            while True:
                ev, payload = sub_q.get(timeout=5.0)
                events.append((ev, payload))
                if ev == "job_done":
                    break
        self.state.unsubscribe(sub_q)

        done_payload = events[-1][1]
        self.assertEqual(done_payload["kind"], "translate_error")
        self.assertEqual(self.state._workspace.job, JobKind.IDLE)
        self.assertNotIn(secret, self.state.status_text)
        self.assertTrue(all(secret not in line for line in self.state.get_snapshot()["logs"]))

    def test_ocr_service_preserves_checkpoint_on_runner_init_error_and_resets_on_start_error(self) -> None:
        self.state.update_config({"api_key": "AIzaFakeKey1234567890"})
        cp_file, _ = self.state._checkpoint_store.storage_paths(
            self.img_dir, self.state._config.checkpoint_storage_mode
        )
        save_checkpoint(cp_file, {"001.png": [{"id": 1, "text": "keep"}]}, source_dir=str(self.img_dir))
        self.assertTrue(cp_file.is_file())

        with patch("ObyG.server.ocr_service.OcrBatchRunner", side_effect=RuntimeError("init boom")):
            with self.assertRaises(RuntimeError):
                self.state.start_batch_ocr()
        self.assertTrue(cp_file.is_file())
        self.assertEqual(self.state._workspace.job, JobKind.IDLE)

        class _BoomStartRunner:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def start(self) -> None:
                raise RuntimeError("start boom")

        with patch("ObyG.server.ocr_service.OcrBatchRunner", _BoomStartRunner):
            with self.assertRaises(RuntimeError):
                self.state.start_batch_ocr()
        self.assertEqual(self.state._workspace.job, JobKind.IDLE)
        self.assertIsNone(self.state._runner)

    def test_ocr_on_complete_auto_translate_failure_enters_edit_with_page_zero(self) -> None:
        self.state.update_config(
            {
                "api_key": "AIzaFakeKey1234567890",
                "source_language": "jp",
                "target_language": "vi",
                "translation_mode": "before",
            }
        )
        captured: dict = {}

        class _CapturingRunner:
            def __init__(self, *args, **kwargs) -> None:
                captured["on_complete"] = kwargs["on_complete"]

            def start(self) -> None:
                pass

        sub_q = self.state.subscribe()
        with (
            patch("ObyG.server.ocr_service.OcrBatchRunner", _CapturingRunner),
            patch.object(self.state, "start_translation", side_effect=ValueError("no translation")),
        ):
            self.state.start_batch_ocr()
            self.state.doc.set_page_ocr_result(0, [{"id": 1, "text": "こんにちは"}])
            self.state.current_img_index = 1
            captured["on_complete"]({})

        done_events = []
        while not sub_q.empty():
            ev, payload = sub_q.get_nowait()
            if ev == "job_done":
                done_events.append(payload)
        self.state.unsubscribe(sub_q)

        self.assertEqual(len(done_events), 1)
        self.assertEqual(done_events[0]["kind"], "ocr")
        self.assertEqual(self.state._workspace.phase, WorkspacePhase.EDITING)
        self.assertEqual(self.state.current_img_index, 0)
        self.assertIn(0, self.state.doc.edit_histories)

    def test_check_keys_health_does_not_overwrite_concurrent_key_update(self) -> None:
        k1 = "AIzaKeyOne11111111111111"
        k2 = "AIzaKeyTwo22222222222222"
        k_new = "AIzaKeyNew33333333333333"
        self.state.update_config({"api_key": k1, "ocr_api_keys": [k2]})

        def _fake_check(keys, probe_fn):
            self.state.update_config({"api_key": k_new, "ocr_api_keys": []})
            return [
                KeyHealthResult(
                    index=0, key=k1, label="Key 1", ok=False, error_kind=ApiErrorKind.KEY_INVALID, message_vi="bad"
                ),
                KeyHealthResult(index=1, key=k2, label="Key 2", ok=True, error_kind=None, message_vi="ok"),
            ]

        with patch("ObyG.server.state.check_api_keys_health", side_effect=_fake_check):
            self.state.check_keys_health()

        self.assertEqual(self.state._config.api_key, k_new)
        self.assertEqual(self.state._config.ocr_api_keys, ())

    def test_export_same_source_and_target_language_does_not_overwrite_source(self) -> None:
        self.state.update_config(
            {
                "source_language": "en",
                "target_language": "en",
                "export_include_source": True,
                "export_include_vi": True,
                "export_include_bilingual": False,
            }
        )
        self.state.doc.set_page_ocr_result(0, [{"id": 1, "text": "Hello", "vi_text": "STALE_VI"}])
        dest = self.root / "chapter.txt"
        written = self.state._edit.export_to_path(dest)
        self.assertEqual(len(written), 1)
        written_path = Path(written[0])
        content = written_path.read_text(encoding="utf-8")
        self.assertIn("Hello", content)
        self.assertNotIn("STALE_VI", content)

    def test_translator_redacts_exception_starting_with_newline(self) -> None:
        secret = "AIzaNewlineLeakKey12345678"

        class _BoomClient:
            class models:
                @staticmethod
                def generate_content(**kwargs):
                    raise RuntimeError(f"\nAPI key leaked: {secret}")

        res = translate_chapter(
            client=_BoomClient(),
            model="gemini-2.5-flash",
            thinking_level="low",
            supports_thinking=False,
            ocr_results={0: [{"id": 1, "text": "テスト"}]},
            api_key=secret,
            max_retries=0,
        )
        self.assertTrue(res.error_message)
        self.assertNotIn(secret, res.error_message)

    def test_local_ocr_rejects_bool_crop_id_and_page_ocr_retries_empty_invalid_json(self) -> None:
        box = onnx_detector.DetectedBox(x1=10, y1=10, x2=50, y2=50, score=0.9, kind="text")
        raw = json.dumps(
            [
                {"id": True, "text": "should_ignore_true"},
                {"id": False, "is_sfx": True, "box_2d": [0, 0, 100, 100], "text": "should_ignore_false"},
                {"id": 1, "text": "valid"},
            ]
        )
        items, has_invalid = local_ocr_pipeline._parse_crop_response(raw, [box], 100, 100, False, True)
        self.assertFalse(has_invalid)
        self.assertEqual([it["text"] for it in items], ["valid"])

        calls = 0

        class _FakeReq:
            contents = []
            schema = None

            def parse(self, text: str):
                if text == "bad":
                    return [], True
                return [{"text": "ok", "box_2d": [0, 0, 100, 100]}], False

        def _fake_generate(contents, schema):
            nonlocal calls
            calls += 1
            return "bad" if calls == 1 else "good"

        cfg = RuntimeBatchConfig(api_key="k", model="m", thinking_level="low", num_threads=1)
        with (
            patch("ObyG.ocr.page_ocr.local_detector_supported", return_value=True),
            patch("ObyG.ocr.page_ocr.build_local_ocr_requests", return_value=[_FakeReq()]),
        ):
            result = page_ocr.ocr_page(self.img_dir / "001.png", cfg, _fake_generate)
        self.assertEqual(calls, 2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["text"], "ok")

    def test_must_read_before_is_asymmetric_on_thin_overlapping_boxes(self) -> None:
        upper = onnx_detector.DetectedBox(x1=10, y1=10, x2=100, y2=16, score=0.9, kind="text")
        lower = onnx_detector.DetectedBox(x1=10, y1=12, x2=100, y2=18, score=0.9, kind="text")
        self.assertTrue(onnx_detector._must_read_before(lower, upper))
        self.assertFalse(onnx_detector._must_read_before(upper, lower))
        gray = np.full((60, 120), 255, dtype=np.uint8)
        ordered = onnx_detector.sort_boxes_reading_order([lower, upper], gray, reading_direction="rtl")
        self.assertEqual(ordered[0], upper)

    def test_config_whitespace_model_patch_and_atomic_write(self) -> None:
        cfg = AppConfig(model="gemini-2.5-flash")
        patched = apply_config_patch(cfg, {"model": "   "})
        self.assertEqual(patched.model, "gemini-2.5-flash")

        target = self.root / "atomic.txt"
        write_text_atomic(target, "hello atomic")
        self.assertEqual(target.read_text(encoding="utf-8"), "hello atomic")
