"""Behavioral tests for OCR workflow export, finish/cancel, stop-and-review, and Re-OCR/Region OCR."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from ObyG.core.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_VI,
    RuntimeBatchConfig,
)
from ObyG.core.gemini_client import FatalOcrError, ModelOption
from ObyG.core.prompts import REGION_RUBY_PROMPT
from ObyG.ui.ocr_workflow import OcrWorkflowMixin, _call_gemini


class _DummyWorkflowHost(OcrWorkflowMixin):
    def __init__(self, image_files: list[Path], checkpoint_file: Path | None = None) -> None:
        self.image_files = list(image_files)
        self.output_file = image_files[0].parent / f"{image_files[0].parent.name}.txt" if image_files else None
        self.saved_output_path: Path | None = None
        self.active_checkpoint_file = checkpoint_file
        self.is_edit_mode = True
        self.is_reocr_running = False
        self.is_running = False
        self.current_img_index = 0
        self.selected_row_index = -1
        self.edit_rows: list[dict] = []
        self.preview_meta = {"orig_size": (200, 200)}
        self.ocr_results = {0: [{"id": 1, "text": "Line 1"}]}
        self.original_ocr_results = {0: [{"id": 1, "text": "Line 1"}]}
        self.model_options = {"gemini-3.5-flash-lite": ModelOption("gemini-3.5-flash-lite", True)}
        self.reocr_model_override = None
        self.reocr_thinking_override = None
        self.entry_api = SimpleNamespace(get=lambda: "AIzaDummyKey")
        self.logs: list[str] = []
        self.exit_calls: list[bool] = []
        self.enter_edit_calls = 0
        self.busy_states: list[bool] = []
        self._cfg = RuntimeBatchConfig(
            api_key="AIzaDummyKey",
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            num_threads=1,
            prompt_mode=PROMPT_MODE_MANGA_JP_EN,
        )

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def after(self, _ms: int, fn):
        fn()

    def _flush_typing_snapshot(self) -> None:
        pass

    def save_current_edit_text(self) -> None:
        pass

    def _validate_api_key(self, api_key: str, _action: str) -> bool:
        return bool(api_key)

    def _build_runtime_config(self) -> RuntimeBatchConfig:
        return self._cfg

    def _set_reocr_busy(self, busy: bool) -> None:
        self.is_reocr_running = busy
        self.busy_states.append(busy)

    def _set_stop_button(self, _state: str) -> None:
        pass

    def exit_edit_mode(self, cancelled: bool = False) -> None:
        self.is_edit_mode = False
        self.exit_calls.append(cancelled)

    def enter_edit_mode(self) -> None:
        self.is_edit_mode = True
        self.enter_edit_calls += 1

    def populate_edit_table(self, _idx: int, **_kw) -> None:
        pass

    def _get_live_edit_items(self) -> list[dict]:
        return list(self.ocr_results.get(self.current_img_index, []))

    def add_row_ui(self, _idx: int, item: dict) -> None:
        self.edit_rows.append({"id": item["id"], "text": item["text"]})

    def select_row(self, idx: int, **_kw) -> None:
        self.selected_row_index = idx

    def _record_structural_snapshot(self) -> None:
        pass

    def _exit_crop_mode(self) -> None:
        pass

    def refresh_preview_overlay(self, **_kw) -> None:
        pass


class _ImmediateThread:
    def __init__(self, target=None, daemon: bool = False) -> None:
        self._target = target

    def start(self) -> None:
        if self._target is not None:
            self._target()


class TestOcrWorkflowExportAndCheckpoint(unittest.TestCase):
    def test_finish_editing_retains_and_updates_checkpoint_after_successful_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 1"
            root.mkdir()
            img = root / "001.png"
            img.write_bytes(b"img")
            cp = Path(tmp) / "cp.json"
            cp.write_text('{"version":1,"pages":{}}', encoding="utf-8")
            out_txt = root / "Chap 1.txt"

            host = _DummyWorkflowHost([img], checkpoint_file=cp)
            with (
                patch("ObyG.ui.ocr_workflow.filedialog.asksaveasfilename", return_value=str(out_txt)),
                patch("ObyG.ui.ocr_workflow.messagebox.showinfo"),
                patch("ObyG.ui.ocr_workflow.os.startfile", create=True),
            ):
                host.finish_editing()

            self.assertTrue(cp.exists())
            self.assertEqual(host.active_checkpoint_file, cp)
            self.assertEqual(host.exit_calls, [False])
            self.assertEqual(out_txt.read_text(encoding="utf-8"), "/001.png\nLine 1\n")

    def test_finish_editing_preserves_checkpoint_when_save_cancelled_or_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 1"
            root.mkdir()
            img = root / "001.png"
            img.write_bytes(b"img")
            cp = Path(tmp) / "cp.json"
            cp.write_text('{"version":1,"pages":{}}', encoding="utf-8")

            host = _DummyWorkflowHost([img], checkpoint_file=cp)
            with patch("ObyG.ui.ocr_workflow.filedialog.asksaveasfilename", return_value=""):
                host.finish_editing()
            self.assertTrue(cp.exists())
            self.assertEqual(host.exit_calls, [])

            host.saved_output_path = root / "locked.txt"
            with (
                patch.object(Path, "write_text", side_effect=OSError("read-only")),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as err_box,
            ):
                host.finish_editing()
            err_box.assert_called_once()
            self.assertTrue(cp.exists())

    def test_cancel_editing_exit_without_export_preserves_existing_txt_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 2"
            root.mkdir()
            img = root / "001.png"
            img.write_bytes(b"img")
            existing_txt = root / "Chap 2.txt"
            existing_txt.write_text("HAND EDITED", encoding="utf-8")
            cp = Path(tmp) / "cp.json"
            cp.write_text('{"version":1,"pages":{}}', encoding="utf-8")

            host = _DummyWorkflowHost([img], checkpoint_file=cp)
            with patch("ObyG.ui.ocr_workflow.ask_choice", return_value="discard"):
                host.cancel_editing()

            self.assertEqual(host.exit_calls, [True])
            self.assertEqual(existing_txt.read_text(encoding="utf-8"), "HAND EDITED")
            self.assertTrue(cp.exists())

    def test_stop_and_review_keeps_checkpoint_and_opens_edit_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 3"
            root.mkdir()
            p1, p2 = root / "01.png", root / "02.png"
            p1.write_bytes(b"1")
            p2.write_bytes(b"2")
            cp = Path(tmp) / "cp.json"
            cp.write_text('{"version":1,"pages":{}}', encoding="utf-8")

            host = _DummyWorkflowHost([p1, p2], checkpoint_file=cp)
            host.is_running = True
            host.is_edit_mode = False
            host.batch_runner = SimpleNamespace(
                stop=lambda: {0: SimpleNamespace(failed=False, items=[{"id": 1, "text": "Done page 1"}])}
            )
            with patch("ObyG.ui.ocr_workflow.ask_choice", return_value="stop"):
                host.stop_and_review()

            self.assertTrue(cp.exists())
            self.assertIsNone(host.active_checkpoint_file)
            self.assertEqual(host.enter_edit_calls, 1)
            self.assertEqual(host.ocr_results[0], [{"id": 1, "text": "Done page 1"}])


class TestCallGeminiAndSinglePageWorker(unittest.TestCase):
    def test_call_gemini_rejects_empty_and_none_responses(self) -> None:
        cfg = RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=1)
        for bad_text in (None, "", "   \n\t "):
            client = SimpleNamespace(
                models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=bad_text))
            )
            with self.assertRaises(ValueError):
                _call_gemini(client, cfg, ["prompt"], list[str])

        ok_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text="[]"))
        )
        self.assertEqual(_call_gemini(ok_client, cfg, ["prompt"], list[str]), "[]")

    def test_region_ocr_worker_gates_ruby_prompt_by_mode_and_retries_empty_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "page.png"
            Image.new("RGB", (200, 200), "white").save(img)

            # JP/EN mode appends REGION_RUBY_PROMPT and retries blank response once
            host_jp = _DummyWorkflowHost([img])
            host_jp._cfg = RuntimeBatchConfig(
                api_key="AIzaKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
                prompt_mode=PROMPT_MODE_MANGA_JP_EN,
            )
            seen_prompts: list[str] = []
            answers = [SimpleNamespace(text="   "), SimpleNamespace(text='["Text《てきすと》"]')]

            def fake_gen_jp(**kwargs):
                seen_prompts.append(kwargs["contents"][-1])
                return answers[len(seen_prompts) - 1]

            fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_gen_jp))
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fake_client),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.time.sleep"),
            ):
                host_jp._run_single_page_ocr_worker(0, crop_box=(10, 10, 100, 100))

            self.assertEqual(len(seen_prompts), 2)
            self.assertIn(REGION_RUBY_PROMPT.strip(), seen_prompts[0])
            self.assertEqual(host_jp.ocr_results[0][-1]["text"], "Text《てきすと》")
            self.assertEqual(host_jp.busy_states, [True, False])

            # VI mode must NOT append Japanese REGION_RUBY_PROMPT
            host_vi = _DummyWorkflowHost([img])
            host_vi._cfg = RuntimeBatchConfig(
                api_key="AIzaKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
                prompt_mode=PROMPT_MODE_MANGA_VI,
            )
            vi_prompts: list[str] = []

            def fake_gen_vi(**kwargs):
                vi_prompts.append(kwargs["contents"][-1])
                return SimpleNamespace(text='["Xin chào"]')

            fake_vi_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_gen_vi))
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fake_vi_client),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host_vi._run_single_page_ocr_worker(0, crop_box=(10, 10, 100, 100))

            self.assertEqual(len(vi_prompts), 1)
            self.assertNotIn("FURIGANA", vi_prompts[0])
            self.assertNotIn(REGION_RUBY_PROMPT.strip(), vi_prompts[0])
            self.assertEqual(host_vi.ocr_results[0][-1]["text"], "Xin chào")

    def test_full_page_reocr_delegates_to_ocr_single_page_and_stops_on_fatal_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "page.png"
            Image.new("RGB", (200, 200), "white").save(img)

            host = _DummyWorkflowHost([img])
            calls: list[Path] = []

            def fake_single(path: Path, _cfg: RuntimeBatchConfig):
                calls.append(path)
                raise FatalOcrError("401 UNAUTHENTICATED")

            host._ocr_single_page = fake_single
            with (
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as err_box,
            ):
                host._run_single_page_ocr_worker(0, crop_box=None)

            self.assertEqual(len(calls), 1)
            err_box.assert_called_once()
            self.assertEqual(host.busy_states, [True, False])

    def test_ocr_single_page_and_crop_worker_close_client_on_success_and_error(self) -> None:
        class _TrackingClient:
            def __init__(self, response_text: str = "[]", exc: Exception | None = None) -> None:
                self.closed = 0
                self._response_text = response_text
                self._exc = exc
                self.models = self

            def generate_content(self, **_kwargs):
                if self._exc is not None:
                    raise self._exc
                return SimpleNamespace(text=self._response_text)

            def close(self) -> None:
                self.closed += 1

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "page.png"
            Image.new("RGB", (200, 200), "white").save(img)

            host = _DummyWorkflowHost([img])
            cfg = RuntimeBatchConfig(
                api_key="AIzaKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            )
            host._cfg = cfg

            ok_page_client = _TrackingClient('[{"box_2d": [10, 10, 50, 50], "text": "hello"}]')
            with patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=ok_page_client):
                items = host._ocr_single_page(img, cfg)
            self.assertEqual(len(items), 1)
            self.assertEqual(ok_page_client.closed, 1)

            fatal_page_client = _TrackingClient(exc=RuntimeError("401 UNAUTHENTICATED"))
            with patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fatal_page_client):
                with self.assertRaises(FatalOcrError):
                    host._ocr_single_page(img, cfg)
            self.assertEqual(fatal_page_client.closed, 1)

            crop_ok_client = _TrackingClient('["cropped"]')
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=crop_ok_client),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host._run_single_page_ocr_worker(0, crop_box=(10, 10, 100, 100))
            self.assertEqual(crop_ok_client.closed, 1)

            crop_err_client = _TrackingClient(exc=RuntimeError("403 PERMISSION_DENIED"))
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=crop_err_client),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror"),
            ):
                host._run_single_page_ocr_worker(0, crop_box=(10, 10, 100, 100))
            self.assertEqual(crop_err_client.closed, 1)

    def test_reocr_and_region_retry_up_to_10_times_with_status_and_capped_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "page.png"
            Image.new("RGB", (200, 200), "white").save(img)

            # 1) Exhaust all 10 retries on full-page Re-OCR
            host_page = _DummyWorkflowHost([img])
            status_updates: list[str] = []
            host_page.lbl_reocr_status = SimpleNamespace(configure=lambda **kw: status_updates.append(kw["text"]))
            sleeps: list[float] = []
            calls = 0

            def always_503(_img_path, _cfg):
                nonlocal calls
                calls += 1
                raise RuntimeError("503 UNAVAILABLE")

            host_page._ocr_single_page = always_503
            with (
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.time.sleep", side_effect=sleeps.append),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as showerror,
            ):
                host_page._run_single_page_ocr_worker(0, crop_box=None)

            self.assertEqual(calls, 11)
            self.assertEqual(sleeps, [2, 4, 8, 10, 10, 10, 10, 10, 10, 10])
            self.assertEqual(status_updates, [f"Thử lại {i}/10..." for i in range(1, 11)])
            self.assertEqual(len(host_page.logs), 10)
            showerror.assert_called_once()
            self.assertIn("sau 10 lần thử lại", showerror.call_args[0][1])

            # 2) Region OCR recovers on retry #4 (5th attempt)
            host_region = _DummyWorkflowHost([img])
            region_statuses: list[str] = []
            host_region.lbl_reocr_status = SimpleNamespace(configure=lambda **kw: region_statuses.append(kw["text"]))
            region_sleeps: list[float] = []
            region_calls = 0

            def fake_region_gen(**_kw):
                nonlocal region_calls
                region_calls += 1
                if region_calls <= 4:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                return SimpleNamespace(text='["Recovered"]')

            fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_region_gen))
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fake_client),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.time.sleep", side_effect=region_sleeps.append),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as showerror,
            ):
                host_region._run_single_page_ocr_worker(0, crop_box=(10, 10, 100, 100))

            self.assertEqual(region_calls, 5)
            self.assertEqual(region_sleeps, [2, 4, 8, 10])
            self.assertEqual(region_statuses, ["Thử lại 1/10...", "Thử lại 2/10...", "Thử lại 3/10...", "Thử lại 4/10..."])
            self.assertEqual(host_region.ocr_results[0][-1]["text"], "Recovered")
            showerror.assert_not_called()

            # 3) Fatal error stops immediately with 0 retries
            host_fatal = _DummyWorkflowHost([img])
            fatal_sleeps: list[float] = []
            fatal_calls = 0

            def fatal_page(_img_path, _cfg):
                nonlocal fatal_calls
                fatal_calls += 1
                raise FatalOcrError("401 UNAUTHENTICATED")

            host_fatal._ocr_single_page = fatal_page
            with (
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
                patch("ObyG.ui.ocr_workflow.time.sleep", side_effect=fatal_sleeps.append),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as showerror,
            ):
                host_fatal._run_single_page_ocr_worker(0, crop_box=None)

            self.assertEqual(fatal_calls, 1)
            self.assertEqual(fatal_sleeps, [])
            showerror.assert_called_once()
            self.assertNotIn("lần thử lại", showerror.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
