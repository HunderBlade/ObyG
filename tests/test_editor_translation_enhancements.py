import json
from pathlib import Path
import sys
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core.config import (  # noqa: E402
    DEFAULT_HONORIFICS_MODE,
    HONORIFICS_DROP,
    HONORIFICS_KEEP,
    HONORIFICS_LABELS,
    AppConfig,
    RuntimeBatchConfig,
    load_config,
    normalize_honorifics_mode,
    save_config,
)
from ObyG.core.translator import (  # noqa: E402
    MANGA_TRANSLATION_PROMPT,
    build_translation_system_prompt,
    load_context_text_file,
    translate_chapter,
)
from ObyG.ui.editor_panel import EditorPanelMixin  # noqa: E402
from ObyG.ui.ocr_workflow import OcrWorkflowMixin  # noqa: E402
from ObyG.ui.preview_crop import PreviewCropMixin  # noqa: E402
from ObyG.ui.ruby_view import wrap_ruby_units  # noqa: E402
from ObyG.ui.theme import BG_INPUT, ROW_SELECTED, resolve_color  # noqa: E402
from ObyG.ui.translation_workflow import TranslationWorkflowMixin  # noqa: E402
from ObyG.ui.wrap_text import AutoWrapTextEntry  # noqa: E402


class _FakeCanvas:
    def __init__(self) -> None:
        self._next_id = 1
        self.items: dict[int, dict] = {}
        self.deleted: list[int] = []

    def canvasx(self, x: float) -> float:
        return float(x)

    def canvasy(self, y: float) -> float:
        return float(y)

    def create_rectangle(self, *coords, **kwargs) -> int:
        cid = self._next_id
        self._next_id += 1
        self.items[cid] = {"kind": "rect", "coords": coords, **kwargs}
        return cid

    def create_text(self, *coords, **kwargs) -> int:
        cid = self._next_id
        self._next_id += 1
        self.items[cid] = {"kind": "text", "coords": coords, **kwargs}
        return cid

    def coords(self, cid: int, *new_coords) -> None:
        if cid in self.items:
            self.items[cid]["coords"] = new_coords

    def itemconfigure(self, cid: int, **kwargs) -> None:
        if cid in self.items:
            self.items[cid].update(kwargs)

    def delete(self, cid: int) -> None:
        self.deleted.append(cid)
        self.items.pop(cid, None)


class _FakeLabel:
    def __init__(self) -> None:
        self.text = ""

    def configure(self, **kwargs) -> None:
        if "text" in kwargs:
            self.text = kwargs["text"]


class _FakeFrame:
    def __init__(self) -> None:
        self.packed = False

    def pack(self, **_kwargs) -> None:
        self.packed = True

    def pack_forget(self) -> None:
        self.packed = False


class _MultiCropHost(PreviewCropMixin):
    def __init__(self) -> None:
        self.is_edit_mode = True
        self.is_crop_mode = True
        self.is_reocr_running = False
        self.image_files = [Path("page1.png")]
        self.current_img_index = 0
        self.img_canvas = _FakeCanvas()
        self.canvas_frame = object()
        self.frame_crop_confirm = _FakeFrame()
        self.lbl_crop_confirm = _FakeLabel()
        self.btn_confirm_crop = _FakeLabel()
        self.preview_meta = {
            "offset": (0, 0),
            "displayed_size": (1000, 1000),
            "orig_size": (1000, 1000),
        }
        self.crop_rect_id = None
        self.crop_start_xy = None
        self.pending_crop_canvas_rect = None
        self.pending_crop_items = []
        self.bound_keys: dict[str, object] = {}
        self.worker_calls: list[dict] = []

    def bind(self, seq, fn=None, **_kwargs):
        self.bound_keys[seq] = fn

    def unbind(self, seq):
        self.bound_keys.pop(seq, None)

    def _run_single_page_ocr_worker(self, page_idx: int, crop_box=None, crop_boxes=None) -> None:
        self.worker_calls.append(
            {"page_idx": page_idx, "crop_box": crop_box, "crop_boxes": crop_boxes}
        )


class TestMultiCropOcr(unittest.TestCase):
    def test_draw_multiple_boxes_renumber_remove_and_confirm_order(self) -> None:
        host = _MultiCropHost()
        boxes = [(10, 10, 110, 110), (200, 50, 320, 150), (400, 300, 520, 420)]
        for x0, y0, x1, y1 in boxes:
            host._on_canvas_crop_press(SimpleNamespace(x=x0, y=y0))
            host._on_canvas_crop_motion(SimpleNamespace(x=x1, y=y1))
            host._on_canvas_crop_release(SimpleNamespace(x=x1, y=y1))

        self.assertEqual(len(host.pending_crop_items), 3)
        self.assertEqual(host.lbl_crop_confirm.text, "Đã chọn 3 vùng")
        self.assertEqual(host.btn_confirm_crop.text, "OCR 3 vùng")
        self.assertTrue(host.frame_crop_confirm.packed)

        # Right-click inside box #2 removes it and renumbers remaining badges to 1, 2
        host._on_canvas_right_press(SimpleNamespace(x=250, y=100))
        self.assertEqual(len(host.pending_crop_items), 2)
        badge_texts = [
            host.img_canvas.items[it["badge_text_id"]]["text"]
            for it in host.pending_crop_items
        ]
        self.assertEqual(badge_texts, ["1", "2"])
        self.assertEqual(host.lbl_crop_confirm.text, "Đã chọn 2 vùng")

        # Confirm passes remaining 2 boxes in drawn order
        host.confirm_crop_ocr()
        self.assertEqual(len(host.worker_calls), 1)
        self.assertEqual(
            host.worker_calls[0]["crop_boxes"],
            [(10, 10, 110, 110), (400, 300, 520, 420)],
        )

        # Backspace removes last box, Esc cancels
        host._on_crop_remove_last()
        self.assertEqual(len(host.pending_crop_items), 1)
        host._on_crop_cancel_escape()
        self.assertEqual(len(host.pending_crop_items), 0)
        self.assertFalse(host.is_crop_mode)
        self.assertFalse(host.frame_crop_confirm.packed)

    def test_worker_processes_multiple_crop_boxes_and_appends_in_order(self) -> None:
        class _Host(OcrWorkflowMixin):
            def __init__(self, img_path: Path) -> None:
                self.is_edit_mode = True
                self.is_reocr_running = False
                self.current_img_index = 0
                self.image_files = [img_path]
                self.ocr_results = {0: [{"id": 1, "text": "既存の行", "box_2d": [10, 10, 50, 50]}]}
                self.edit_rows = [
                    {
                        "id": 1,
                        "entry": SimpleNamespace(get=lambda: "既存の行"),
                        "jp_entry": None,
                        "vi_entry": None,
                    }
                ]
                self.preview_meta = {"orig_size": (1000, 1000)}
                self.model_options = {}
                self.reocr_model_override = None
                self.reocr_thinking_override = None
                self.entry_api = SimpleNamespace(get=lambda: "AIzaDummyKey")
                self.combo_model = SimpleNamespace(get=lambda: "gemini-3.5-flash-lite")
                self.combo_thinking = SimpleNamespace(get=lambda: "high")
                self.combo_threads = SimpleNamespace(get=lambda: "1")
                self.combo_api_mode = SimpleNamespace(get=lambda: "Google AI Studio")
                self.combo_prompt_mode = SimpleNamespace(get=lambda: "Manga (JP / EN)")
                self.lbl_reocr_status = _FakeLabel()
                self.logs: list[str] = []
                self.added_rows: list[tuple[int, dict]] = []
                self.selected: list[int] = []
                self.snapshots = 0

            def after(self, _ms, fn):
                fn()

            def log(self, msg: str) -> None:
                self.logs.append(msg)

            def _flush_typing_snapshot(self) -> None:
                return None

            def _validate_api_key(self, *_a) -> bool:
                return True

            def _build_runtime_config(self) -> RuntimeBatchConfig:
                return RuntimeBatchConfig(
                    api_key="AIzaDummyKey",
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                )

            def save_current_edit_text(self) -> None:
                return None

            def _set_reocr_busy(self, busy: bool) -> None:
                self.is_reocr_running = busy

            def _exit_crop_mode(self) -> None:
                return None

            def _get_live_edit_items(self):
                return list(self.ocr_results[0])

            def add_row_ui(self, idx: int, item: dict) -> None:
                self.added_rows.append((idx, item))
                self.edit_rows.append({"id": item["id"], "entry": SimpleNamespace(get=lambda t=item["text"]: t)})

            def populate_edit_table(self, _idx: int, select_default: bool = True) -> None:
                return None

            def select_row(self, idx: int, cursor_to_start: bool = True) -> None:
                self.selected.append(idx)

            def _record_structural_snapshot(self) -> None:
                self.snapshots += 1

        class _ImmediateThread:
            def __init__(self, target=None, daemon=None) -> None:
                self._target = target

            def start(self) -> None:
                self._target()

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "p.png"
            Image.new("RGB", (1000, 1000), (255, 255, 255)).save(img_path)
            host = _Host(img_path)
            answers = [
                json.dumps(
                    [
                        {"region_index": 1, "texts": ["補1"]},
                        {"region_index": 2, "texts": []},
                        {"region_index": 3, "texts": ["補2", "補3"]},
                    ],
                    ensure_ascii=False,
                )
            ]

            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=SimpleNamespace(close=lambda: None)),
                patch("ObyG.ui.ocr_workflow._call_gemini", side_effect=lambda *_a, **_kw: answers.pop(0)),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host._run_single_page_ocr_worker(
                    0,
                    crop_box=(100, 100, 200, 200),
                    crop_boxes=[(100, 100, 200, 200), (300, 300, 400, 400), (500, 500, 600, 600)],
                )

        self.assertEqual([it["text"] for it in host.ocr_results[0]], ["既存の行", "補1", "補2", "補3"])
        self.assertEqual(host.ocr_results[0][1]["box_2d"], [100, 100, 200, 200])
        self.assertEqual(host.ocr_results[0][2]["box_2d"], [500, 500, 600, 600])
        self.assertEqual(host.selected, [1])
        self.assertEqual(host.snapshots, 1)


class TestTranslationEnhancements(unittest.TestCase):
    def test_config_round_trip_honorifics_and_context(self) -> None:
        self.assertEqual(normalize_honorifics_mode(None), DEFAULT_HONORIFICS_MODE)
        self.assertEqual(normalize_honorifics_mode(HONORIFICS_LABELS[HONORIFICS_KEEP]), HONORIFICS_KEEP)
        self.assertEqual(normalize_honorifics_mode("keep"), HONORIFICS_KEEP)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(
                cfg_path,
                AppConfig(
                    translation_honorifics=HONORIFICS_KEEP,
                    translation_context_enabled=True,
                    translation_context_text="Tanaka: anh\nSato: em",
                ),
            )
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.translation_honorifics, HONORIFICS_KEEP)
            self.assertTrue(loaded.translation_context_enabled)
            self.assertEqual(loaded.translation_context_text, "Tanaka: anh\nSato: em")

    def test_prompt_rules_honorifics_context_and_global_brief(self) -> None:
        self.assertIn("ĐỌC HIỂU TOÀN BỘ TRƯỚC KHI DỊCH", MANGA_TRANSLATION_PROMPT)
        self.assertIn("DẤU CUỐI CÂU", MANGA_TRANSLATION_PROMPT)
        self.assertIn("[SFX]", MANGA_TRANSLATION_PROMPT)

        prompt_keep = build_translation_system_prompt(
            honorifics_mode=HONORIFICS_KEEP,
            custom_context="Nhân vật A xưng tôi",
            global_brief="Tóm tắt: A đang tìm B.",
        )
        self.assertIn("GIỮ NGUYÊN hậu tố", prompt_keep)
        self.assertIn("Nhân vật A xưng tôi", prompt_keep)
        self.assertIn("Tóm tắt: A đang tìm B.", prompt_keep)

        prompt_drop = build_translation_system_prompt(honorifics_mode=HONORIFICS_DROP)
        self.assertIn("BỎ các hậu tố", prompt_drop)

    def test_translate_chapter_global_brief_only_when_over_40_pages(self) -> None:
        calls: list[dict] = []

        def fake_generate(**kwargs):
            calls.append(kwargs)
            sys_inst = kwargs["config"].system_instruction
            if "biên tập viên manga" in sys_inst:
                return SimpleNamespace(text="Nhân vật chính: Kenji (xưng tôi).")
            contents = kwargs["contents"]
            if '"page_index": 40' in contents:
                pages = [{"page_index": p, "lines": [f"Câu {p}."]} for p in range(40, 45)]
            else:
                pages = [{"page_index": p, "lines": [f"Câu {p}."]} for p in range(40)]
            return SimpleNamespace(text=json.dumps({"pages": pages}, ensure_ascii=False))

        client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(45)}
        statuses: list[str] = []
        res = translate_chapter(
            client=client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results=ocr_results,
            honorifics_mode=HONORIFICS_KEEP,
            custom_context="Kenji -> anh",
            enable_global_brief=True,
            on_status=statuses.append,
        )
        self.assertEqual(len(calls), 3)  # 1 summary + 2 chunks
        self.assertEqual(statuses, ["Đang đọc toàn bộ file để tổng hợp ngữ cảnh..."])
        self.assertIn("Nhân vật chính: Kenji (xưng tôi).", calls[1]["config"].system_instruction)
        self.assertIn("GIỮ NGUYÊN hậu tố", calls[1]["config"].system_instruction)
        self.assertIn("Kenji -> anh", calls[1]["config"].system_instruction)
        self.assertEqual(len(res.completed_pages), 45)

    def test_translate_chapter_cancel_during_global_brief(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()
        client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_kw: (_ for _ in ()).throw(AssertionError("Must not call API"))
            )
        )
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(45)}
        res = translate_chapter(
            client=client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results=ocr_results,
            cancel_event=cancel_event,
            enable_global_brief=True,
        )
        self.assertTrue(res.cancelled)
        self.assertEqual(len(res.failed_pages), 45)

    def test_load_context_text_file_txt_md_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_md = Path(tmp) / "ctx.md"
            p_md.write_text("\ufeff# Nhân vật\n- Akira: cậu\n", encoding="utf-8")
            self.assertEqual(load_context_text_file(p_md), "# Nhân vật\n- Akira: cậu")

            p_empty = Path(tmp) / "empty.txt"
            p_empty.write_text("   \n  ", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_context_text_file(p_empty)

            with self.assertRaises(ValueError):
                load_context_text_file(Path(tmp) / "missing.txt")

    def test_translation_workflow_active_context_toggle(self) -> None:
        host = TranslationWorkflowMixin()
        host.translation_context_enabled = False
        host.translation_context_text = "Glossary"
        self.assertEqual(host._get_active_translation_context(), "")
        host.translation_context_enabled = True
        self.assertEqual(host._get_active_translation_context(), "Glossary")


class TestAutoWrapAndRubyWrap(unittest.TestCase):
    def test_wrap_ruby_units_splits_lines_within_width(self) -> None:
        units = [(0.0, 40.0, "あ", ""), (40.0, 40.0, "い", ""), (80.0, 40.0, "う", "")]
        wrapped = wrap_ruby_units(units, max_width=85.0)
        self.assertEqual(
            wrapped,
            [
                (0, 0.0, 40.0, "あ", ""),
                (0, 40.0, 40.0, "い", ""),
                (1, 0.0, 40.0, "う", ""),
            ],
        )

    def test_handle_vertical_arrow_prefers_internal_move_before_row_nav(self) -> None:
        navigated: list[int] = []
        host = EditorPanelMixin()
        host.navigate_edit_row = lambda delta: navigated.append(delta)

        entry_internal = SimpleNamespace(move_vertical=lambda _d: True)
        res_internal = host._handle_vertical_arrow(entry_internal, 1)
        self.assertEqual(res_internal, "break")
        self.assertEqual(navigated, [])

        entry_edge = SimpleNamespace(move_vertical=lambda _d: False)
        res_edge = host._handle_vertical_arrow(entry_edge, -1)
        self.assertEqual(res_edge, "break")
        self.assertEqual(navigated, [-1])

    def test_auto_wrap_text_entry_single_line_contract(self) -> None:
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Tk display not available")
        try:
            cell = AutoWrapTextEntry(root, placeholder_text="Bản dịch tiếng Việt...")
            self.assertEqual(cell.get(), "")
            cell.insert(0, "Dòng một\nDòng hai")
            self.assertEqual(cell.get(), "Dòng một Dòng hai")
            self.assertEqual(cell._entry.get(), "Dòng một Dòng hai")
            cell._entry.icursor(4)
            self.assertEqual(cell.index(tk.INSERT), 4)
            cell.delete(0, 4)
            self.assertEqual(cell.get(), " một Dòng hai")
            cell.set_row_bg(ROW_SELECTED)
            self.assertEqual(cell._text.cget("bg"), resolve_color(ROW_SELECTED))
            cell.set_row_bg("transparent")
            self.assertEqual(cell._text.cget("bg"), resolve_color(BG_INPUT))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
