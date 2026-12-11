from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import ObyG.app as obyg_app
from ObyG.core.config import RuntimeBatchConfig, load_checkpoint, normalize_box_2d, save_checkpoint
from ObyG.core.editor_state import (
    EditPageHistory,
    EditSnapshot,
    append_edit_items,
    merge_edit_items,
    reorder_edit_item,
    split_edit_item_at_cursor,
)
from ObyG.core.export import format_chapter_export_text
from ObyG.core.image_utils import (
    OCR_TARGET_SIZE,
    box_2d_to_display_rect,
    hit_test_box_2d,
    normalize_crop_box_to_box_2d,
    render_boxes_overlay,
)
from ObyG.core.prompts import PROMPT, PROMPT_VI, OcrBoxItem, parse_ocr_response_items, parse_ocr_response_texts
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.preview_crop import PreviewCropMixin


class TestBox2dSchemaAndParsing(unittest.TestCase):
    def test_normalize_box_2d_clamps_and_rejects_invalid(self) -> None:
        self.assertEqual(normalize_box_2d([10, 20, 100, 200]), [10, 20, 100, 200])
        self.assertEqual(normalize_box_2d([-5, 10.6, 1020, 999.4]), [0, 11, 1000, 999])
        self.assertIsNone(normalize_box_2d(None))
        self.assertIsNone(normalize_box_2d([100, 20, 100, 50]))
        self.assertIsNone(normalize_box_2d([10, 50, 20, 40]))
        self.assertIsNone(normalize_box_2d([True, 10, 20, 30]))
        self.assertIsNone(normalize_box_2d([10, 20, 30]))

    def test_parse_ocr_response_items_handles_valid_fenced_and_missing_boxes(self) -> None:
        raw_valid = '[{"text": "Hello", "box_2d": [10, 20, 110, 220]}, {"text": " ", "box_2d": [0, 0, 10, 10]}]'
        items, has_invalid = parse_ocr_response_items(raw_valid)
        self.assertFalse(has_invalid)
        self.assertEqual(items, [{"text": "Hello", "box_2d": [10, 20, 110, 220]}])

        raw_mixed = '```json\n[{"text": "Line 1", "box_2d": [10, 20, 30, 40]}, {"text": "Line 2"}]\n```'
        items2, has_invalid2 = parse_ocr_response_items(raw_mixed)
        self.assertTrue(has_invalid2)
        self.assertEqual(
            items2,
            [
                {"text": "Line 1", "box_2d": [10, 20, 30, 40]},
                {"text": "Line 2", "box_2d": None},
            ],
        )

        raw_legacy = '["Dòng A", "Dòng B"]'
        items3, has_invalid3 = parse_ocr_response_items(raw_legacy)
        self.assertTrue(has_invalid3)
        self.assertEqual(
            items3,
            [
                {"text": "Dòng A", "box_2d": None},
                {"text": "Dòng B", "box_2d": None},
            ],
        )
        self.assertEqual(parse_ocr_response_texts(raw_valid), ["Hello"])
        self.assertEqual(parse_ocr_response_texts(raw_legacy), ["Dòng A", "Dòng B"])

    def test_ocr_single_page_retries_once_on_missing_box_then_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "001.png"
            Image.new("RGB", (200, 300), "white").save(img_path)
            cfg = RuntimeBatchConfig(
                api_key="AIzaSyTestKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            )

            calls: list[dict] = []
            responses = [
                SimpleNamespace(text='[{"text": "Line 1"}]'),
                SimpleNamespace(text='[{"text": "Line 1", "box_2d": [50, 100, 150, 300]}]'),
            ]

            class FakeModels:
                def generate_content(self, **kwargs):
                    calls.append(kwargs)
                    return responses[len(calls) - 1]

            fake_client = SimpleNamespace(models=FakeModels())
            logs: list[str] = []
            dummy_self = SimpleNamespace(
                log=logs.append,
                _build_edit_items_from_parsed=obyg_app.ObyGApp._build_edit_items_from_parsed,
            )

            with patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fake_client):
                dummy_self._prepare_page_request = lambda p, c: obyg_app.ObyGApp._prepare_page_request(dummy_self, p, c)
                res = obyg_app.ObyGApp._ocr_single_page(dummy_self, img_path, cfg)

            self.assertEqual(len(calls), 2)
            self.assertEqual(res, [{"id": 1, "text": "Line 1", "box_2d": [50, 100, 150, 300]}])

            # Still missing after 1 retry -> falls back to box_2d omitted (None) without raising
            calls.clear()
            responses[:] = [
                SimpleNamespace(text='[{"text": "Keep text"}]'),
                SimpleNamespace(text='[{"text": "Keep text", "box_2d": [0, 0, 0, 0]}]'),
            ]
            with patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=fake_client):
                res_fb = obyg_app.ObyGApp._ocr_single_page(dummy_self, img_path, cfg)

            self.assertEqual(len(calls), 2)
            self.assertEqual(res_fb, [{"id": 1, "text": "Keep text"}])

    def test_ocr_box_item_schema_and_prompts_put_box_2d_before_text(self) -> None:
        self.assertEqual(list(OcrBoxItem.model_fields.keys()), ["box_2d", "text"])
        schema_props = list(OcrBoxItem.model_json_schema()["properties"].keys())
        self.assertEqual(schema_props, ["box_2d", "text"])

        for prompt_text in (PROMPT, PROMPT_VI):
            self.assertIn("[top, left, bottom, right]", prompt_text)
            self.assertIn("bubble tails", prompt_text)
            box_pos = prompt_text.find('"box_2d": [')
            text_pos = prompt_text.find('"text": "')
            self.assertGreater(box_pos, -1)
            self.assertGreater(text_pos, box_pos)

        self.assertEqual(OCR_TARGET_SIZE, 900)


class TestGeometryHitTestAndOverlayRender(unittest.TestCase):
    def test_normalize_crop_box_and_display_rect(self) -> None:
        box = normalize_crop_box_to_box_2d((100, 200, 300, 600), (1000, 2000))
        self.assertEqual(box, [100, 100, 300, 300])
        rect = box_2d_to_display_rect(box, (500, 1000), offset=(10.0, 20.0))
        self.assertEqual(rect, (60.0, 120.0, 160.0, 320.0))

    def test_hit_test_box_2d_picks_smallest_overlapping_box(self) -> None:
        items = [
            {"id": 1, "text": "Outer", "box_2d": [100, 100, 500, 500]},
            {"id": 2, "text": "Inner", "box_2d": [200, 200, 300, 300]},
            {"id": 3, "text": "NoBox"},
        ]
        # Inside both -> picks smaller Inner (index 1)
        self.assertEqual(hit_test_box_2d(items, (250, 250), (1000, 1000)), 1)
        # Inside only Outer -> picks Outer (index 0)
        self.assertEqual(hit_test_box_2d(items, (120, 120), (1000, 1000)), 0)
        # Outside all -> -1
        self.assertEqual(hit_test_box_2d(items, (900, 900), (1000, 1000)), -1)

    def test_render_boxes_overlay_composites_green_and_blue_boxes(self) -> None:
        base = Image.new("RGB", (200, 200), (255, 255, 255))
        items = [
            {"id": 1, "text": "A", "box_2d": [100, 100, 400, 400]},
            {"id": 2, "text": "B", "box_2d": [500, 500, 850, 850]},
            {"id": 3, "text": "C"},
        ]
        out = render_boxes_overlay(base, items, selected_index=1)
        self.assertEqual(out.size, (200, 200))
        self.assertEqual(out.mode, "RGB")
        # Box 0 interior (normal green tint): G > R and G > B
        r0, g0, b0 = out.getpixel((50, 50))
        self.assertGreater(g0, r0)
        self.assertGreater(g0, b0)
        # Box 1 interior (selected blue tint): B > R
        r1, g1, b1 = out.getpixel((135, 135))
        self.assertGreater(b1, r1)

    def test_render_boxes_overlay_uses_outer_stroked_label_without_inner_solid_badge_and_zero_padding(self) -> None:
        base = Image.new("RGB", (200, 200), (255, 255, 255))
        items = [{"id": 7, "text": "Bubble", "box_2d": [200, 200, 600, 600]}]
        out = render_boxes_overlay(base, items, selected_index=-1)

        # Exact box bounds: (40, 40, 120, 120). Interior top-left (45, 45) must stay light tint (no solid opaque badge)
        r_in, g_in, b_in = out.getpixel((45, 45))
        self.assertGreater(r_in, 180)
        self.assertGreater(g_in, r_in)

        # Outer top-left label sits above iy1=40
        outer_has_label = any(
            out.getpixel((x, y)) != (255, 255, 255)
            for y in range(20, 40)
            for x in range(40, 65)
        )
        self.assertTrue(outer_has_label)

        # Zero render-time padding outside right (x=120) and bottom (y=120) borders
        self.assertEqual(out.getpixel((122, 80)), (255, 255, 255))
        self.assertEqual(out.getpixel((80, 122)), (255, 255, 255))

    def test_render_boxes_overlay_clamps_outer_label_at_top_left_image_edge(self) -> None:
        base = Image.new("RGB", (200, 200), (255, 255, 255))
        items = [{"id": 12, "text": "Edge", "box_2d": [0, 0, 300, 300]}]
        out = render_boxes_overlay(base, items, selected_index=0)
        self.assertEqual(out.size, (200, 200))
        self.assertEqual(out.mode, "RGB")

        edge_has_blue_label = any(
            out.getpixel((x, y))[2] > out.getpixel((x, y))[0]
            for y in range(0, 22)
            for x in range(0, 32)
        )
        self.assertTrue(edge_has_blue_label)


class TestEditorStateAndCheckpointBox2d(unittest.TestCase):
    def test_split_merge_move_reorder_append_and_undo_redo_preserve_box_2d(self) -> None:
        b1 = [10, 20, 100, 200]
        b2 = [150, 20, 250, 200]
        b_crop = [400, 400, 500, 600]
        items = [
            {"id": 1, "text": "First Second", "box_2d": b1},
            {"id": 2, "text": "Third", "box_2d": b2},
        ]

        # Split keeps box_2d on upper row, None on lower row
        split_items, new_idx = split_edit_item_at_cursor(items, 0, len("First "))
        self.assertEqual(new_idx, 1)
        self.assertEqual(split_items[0].get("box_2d"), b1)
        self.assertIsNone(split_items[1].get("box_2d"))

        # Reorder carries box_2d along; No. follows the new position
        reordered, moved_idx = reorder_edit_item(split_items, 2, 0)
        self.assertEqual(moved_idx, 0)
        self.assertEqual(reordered[0], {"id": 1, "text": "Third", "box_2d": b2})

        # Smart merge keeps upper row's box_2d
        merged, _, _ = merge_edit_items(reordered, 0)
        self.assertEqual(merged[0].get("box_2d"), b2)

        # Region OCR append attaches crop box_2d
        appended, first_new = append_edit_items(merged, ["Cropped"], box_2d=b_crop)
        self.assertEqual(first_new, len(merged))
        self.assertEqual(appended[first_new].get("box_2d"), b_crop)

        # EditSnapshot Undo/Redo preserves box_2d
        history = EditPageHistory()
        s0 = EditSnapshot.from_items(items, selected_row=0, cursor_pos=0)
        s1 = EditSnapshot.from_items(appended, selected_row=first_new, cursor_pos=0)
        history.reset(s0)
        self.assertTrue(history.push(s1))
        restored_undo = history.undo()
        self.assertIsNotNone(restored_undo)
        self.assertEqual(restored_undo.to_items(), items)
        restored_redo = history.redo()
        self.assertIsNotNone(restored_redo)
        self.assertEqual(restored_redo.to_items(), appended)

    def test_checkpoint_persists_box_2d_and_loads_legacy_without_box_2d(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / "cp.json"
            pages = {
                "001.png": [
                    {"id": 1, "text": "Modern", "box_2d": [10, 20, 30, 40]},
                    {"id": 2, "text": "NoBox"},
                ]
            }
            self.assertTrue(save_checkpoint(cp_path, pages))
            loaded = load_checkpoint(cp_path)
            self.assertEqual(loaded.pages["001.png"], pages["001.png"])

            # Legacy checkpoint without box_2d
            cp_path.write_text('{"version": 1, "pages": {"002.png": [{"id": 1, "text": "Legacy"}]}}', encoding="utf-8")
            loaded_legacy = load_checkpoint(cp_path)
            self.assertEqual(loaded_legacy.pages["002.png"], [{"id": 1, "text": "Legacy"}])
            self.assertIsNone(loaded_legacy.pages["002.png"][0].get("box_2d"))

            # Text-only export never leaks coordinates
            txt = format_chapter_export_text([Path("001.png")], {0: pages["001.png"]})
            self.assertEqual(txt, "/001.png\nModern\nNoBox\n\n\n".rstrip("\n") + "\n")
            self.assertNotIn("box_2d", txt)


class TestOverlayUiWiring(unittest.TestCase):
    def test_toggle_and_2way_sync_methods_wired(self) -> None:
        import inspect

        settings_src = inspect.getsource(PreviewCropMixin.setup_left_panel)
        self.assertIn("btn_toggle_overlay", settings_src)
        self.assertIn("_on_canvas_primary_press", settings_src)
        self.assertIn("<Shift-ButtonPress-1>", settings_src)

        editor_src = inspect.getsource(EditorPanelMixin.select_row)
        self.assertIn("refresh_preview_overlay", editor_src)

        # A plain click (press + release without dragging) selects; the hit test lives in _select_box_at.
        self.assertIn("_on_canvas_primary_release", settings_src)
        release_src = inspect.getsource(PreviewCropMixin._on_canvas_primary_release)
        self.assertIn("_select_box_at", release_src)
        preview_src = inspect.getsource(PreviewCropMixin._select_box_at)
        self.assertIn("hit_test_box_2d", preview_src)
        self.assertIn("select_row(hit_idx, cursor_to_start=True)", preview_src)

    def test_overlay_render_cache_skips_redundant_redraw_and_debounces(self) -> None:
        class _FakeCanvas:
            def __init__(self) -> None:
                self.next_id = 1
                self.deleted: list[str] = []
                self.created_rects: list[tuple] = []
                self.created_texts: list[tuple] = []
                self.itemconfigs: list[dict] = []
                self.raised: list[int] = []

            def delete(self, tag: str) -> None:
                self.deleted.append(tag)

            def create_rectangle(self, *args, **kwargs) -> int:
                cid = self.next_id
                self.next_id += 1
                self.created_rects.append((cid, args, kwargs))
                return cid

            def create_text(self, *args, **kwargs) -> int:
                cid = self.next_id
                self.next_id += 1
                self.created_texts.append((cid, args, kwargs))
                return cid

            def itemconfigure(self, item_id, **kwargs) -> None:
                self.itemconfigs.append({"id": item_id, **kwargs})

            def tag_raise(self, item_id) -> None:
                self.raised.append(item_id)

            def bbox(self, _tag):
                return (0, 0, 100, 100)

            def winfo_width(self):
                return 100

            def winfo_height(self):
                return 100

        app = obyg_app.ObyGApp.__new__(obyg_app.ObyGApp)
        app.is_edit_mode = True
        app.show_box_overlay = True
        app.current_img_index = 0
        app.selected_row_index = 0
        app._preview_canvas_img_id = 1
        app._overlay_boxes_key = None
        app._overlay_active_idx = -1
        app._overlay_canvas_items = {}
        app._overlay_debounce_id = None
        canvas = _FakeCanvas()
        app.img_canvas = canvas
        app.preview_meta = {"displayed_size": (100, 100), "offset": (0, 0)}
        app.ocr_results = {
            0: [
                {"id": 1, "text": "NoBox A"},
                {"id": 2, "text": "NoBox B"},
                {"id": 3, "text": "Box C", "box_2d": [100, 100, 300, 300]},
            ]
        }

        app.refresh_preview_overlay(scroll_to_selected=False)
        self.assertEqual(len(canvas.deleted), 1)
        # 1 box rect + 1 badge rect = 2 rectangles; 1 label text
        self.assertEqual(len(canvas.created_rects), 2)
        self.assertEqual(len(canvas.created_texts), 1)
        self.assertEqual(app._overlay_active_idx, -1)

        # Selecting another row that ALSO has box_2d=None skips any canvas redraw or restyle
        app.selected_row_index = 1
        app.refresh_preview_overlay(scroll_to_selected=False)
        self.assertEqual(len(canvas.deleted), 1)
        self.assertEqual(len(canvas.created_rects), 2)
        self.assertEqual(len(canvas.itemconfigs), 0)

        # Selecting row 2 (has box_2d) updates O(1) via itemconfigure + tag_raise without recreating items
        app.selected_row_index = 2
        app.refresh_preview_overlay(scroll_to_selected=False)
        self.assertEqual(len(canvas.deleted), 1)
        self.assertEqual(len(canvas.created_rects), 2)
        self.assertGreaterEqual(len(canvas.itemconfigs), 2)
        self.assertEqual(len(canvas.raised), 3)
        self.assertEqual(app._overlay_active_idx, 2)

        # Debounce cancels prior timer before scheduling a new one
        scheduled: list[tuple[int, object]] = []
        cancelled: list[str] = []
        app.after = lambda ms, fn: (scheduled.append((ms, fn)), f"t{len(scheduled)}")[1]
        app.after_cancel = lambda tid: cancelled.append(tid)
        app._schedule_preview_overlay_refresh(scroll_to_selected=True)
        app._schedule_preview_overlay_refresh(scroll_to_selected=True)
        self.assertEqual(len(scheduled), 2)
        self.assertEqual(cancelled, ["t1"])


if __name__ == "__main__":
    unittest.main()
