"""Tests for multi-select No. rows, group drag-drop, group move up/down, and group delete."""

from __future__ import annotations

from types import SimpleNamespace
import unittest

from ObyG.core.editor_state import (
    EditPageHistory,
    EditSnapshot,
    delete_edit_items,
    is_multi_drop_noop,
    move_edit_items,
    reorder_edit_items,
)
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.theme import BTN_PRIMARY, ROW_SELECTED, TEXT_MAIN, TEXT_ON_ACCENT


class _FakeWidget:
    def __init__(self, text: str = "", y: int = 0, height: int = 30) -> None:
        self._text = text
        self._y = y
        self._height = height
        self.cfg: dict = {}
        self.destroyed = False

    def get(self) -> str:
        return self._text

    def delete(self, _start, _end=None) -> None:
        self._text = ""

    def insert(self, _idx, text: str) -> None:
        self._text += text

    def configure(self, **kwargs) -> None:
        self.cfg.update(kwargs)
        if "text" in kwargs:
            self._text = kwargs["text"]

    def winfo_rooty(self) -> int:
        return self._y

    def winfo_y(self) -> int:
        return self._y

    def winfo_height(self) -> int:
        return self._height

    def focus_set(self) -> None:
        pass

    def destroy(self) -> None:
        self.destroyed = True

    def set_row_bg(self, bg) -> None:
        self.cfg["bg"] = bg


class _DummyMultiEditor(EditorPanelMixin):
    def __init__(self, texts: list[str]) -> None:
        self.is_edit_mode = True
        self.is_reocr_running = False
        self.current_img_index = 0
        self.selected_row_index = 0
        self.selected_row_indices = {0}
        self._selection_anchor_index = 0
        self.selected_field = "text"
        self.translation_view_mode = "toggle"
        self.show_vi_in_toggle = False
        self.ruby_view_visible = False
        self.edit_histories: dict[int, EditPageHistory] = {}
        self.ocr_results = {
            0: [{"id": i + 1, "text": t} for i, t in enumerate(texts)],
        }
        self.edit_rows = []
        for i, t in enumerate(texts):
            frame = _FakeWidget(y=i * 30, height=30)
            lbl = _FakeWidget(str(i + 1))
            entry = _FakeWidget(t)
            self.edit_rows.append(
                {
                    "id": i + 1,
                    "frame": frame,
                    "lbl": lbl,
                    "entry": entry,
                    "jp_entry": entry,
                    "vi_entry": None,
                    "jp_text": t,
                    "vi_text": "",
                    "box_2d": None,
                }
            )
        self._get_page_history(0)

    def _is_translation_ui_enabled(self) -> bool:
        return False

    def _update_undo_redo_buttons(self) -> None:
        pass

    def _sync_ruby_view(self) -> None:
        pass

    def _scroll_row_into_view(self, _index: int) -> None:
        pass

    def _show_drag_indicator(self, _slot_index: int, _local_bounds: list[tuple[int, int]]) -> None:
        pass

    def _hide_drag_indicator(self) -> None:
        pass

    def add_row_ui(self, _index: int, item: dict, insert_at: int | None = None) -> None:
        idx = len(self.edit_rows) if insert_at is None else insert_at
        frame = _FakeWidget(y=idx * 30, height=30)
        lbl = _FakeWidget(str(item["id"]))
        entry = _FakeWidget(str(item.get("text", "")))
        row_data = {
            "id": int(item["id"]),
            "frame": frame,
            "lbl": lbl,
            "entry": entry,
            "jp_entry": entry,
            "vi_entry": None,
            "jp_text": str(item.get("text", "")),
            "vi_text": "",
            "box_2d": None,
        }
        self.edit_rows.insert(idx, row_data)


class TestMultiSelectStateHelpers(unittest.TestCase):
    def test_is_multi_drop_noop(self) -> None:
        self.assertTrue(is_multi_drop_noop([], 1, 4))
        self.assertTrue(is_multi_drop_noop([1, 2], 1, 4))
        self.assertTrue(is_multi_drop_noop([1, 2], 2, 4))
        self.assertTrue(is_multi_drop_noop([1, 2], 3, 4))
        self.assertFalse(is_multi_drop_noop([1, 2], 0, 4))
        self.assertFalse(is_multi_drop_noop([1, 2], 4, 4))
        # Non-contiguous selection dropped between its own items is NOT a noop (it packs them together)
        self.assertFalse(is_multi_drop_noop([0, 2], 1, 4))

    def test_reorder_edit_items_contiguous_and_non_contiguous(self) -> None:
        items = [{"id": i + 1, "text": f"L{i + 1}"} for i in range(5)]

        # Move non-contiguous [0, 2] to end (slot 5)
        moved, new_idx = reorder_edit_items(items, [0, 2], 5)
        self.assertEqual([x["text"] for x in moved], ["L2", "L4", "L5", "L1", "L3"])
        self.assertEqual([x["id"] for x in moved], [1, 2, 3, 4, 5])
        self.assertEqual(new_idx, [3, 4])

        # Move contiguous [2, 3] to top (slot 0)
        moved2, new_idx2 = reorder_edit_items(items, [2, 3], 0)
        self.assertEqual([x["text"] for x in moved2], ["L3", "L4", "L1", "L2", "L5"])
        self.assertEqual(new_idx2, [0, 1])

    def test_move_edit_items_preserves_order_and_clamps(self) -> None:
        items = [{"id": i + 1, "text": f"L{i + 1}"} for i in range(4)]

        up, up_idx = move_edit_items(items, [1, 3], -1)
        self.assertEqual([x["text"] for x in up], ["L2", "L1", "L4", "L3"])
        self.assertEqual(up_idx, [0, 2])

        # Moving [0, 1] up is clamped (no-op)
        clamped, clamped_idx = move_edit_items(items, [0, 1], -1)
        self.assertEqual([x["text"] for x in clamped], ["L1", "L2", "L3", "L4"])
        self.assertEqual(clamped_idx, [0, 1])

    def test_delete_edit_items(self) -> None:
        items = [{"id": i + 1, "text": f"L{i + 1}"} for i in range(4)]
        remaining, next_idx = delete_edit_items(items, [1, 3])
        self.assertEqual([x["text"] for x in remaining], ["L1", "L3"])
        self.assertEqual([x["id"] for x in remaining], [1, 2])
        self.assertEqual(next_idx, 1)

        empty, next_empty = delete_edit_items(items, [0, 1, 2, 3])
        self.assertEqual(empty, [])
        self.assertEqual(next_empty, -1)


class TestEditorMultiSelectUI(unittest.TestCase):
    def test_ctrl_click_and_shift_click_selection(self) -> None:
        ed = _DummyMultiEditor(["A", "B", "C", "D"])
        # Ctrl+Click row 2 -> {0, 2}
        ed._on_drag_start(SimpleNamespace(state=0x0004, y_root=65), ed.edit_rows[2])
        ed._on_drag_release(SimpleNamespace(state=0x0004, y_root=65), ed.edit_rows[2])
        self.assertEqual(ed._get_selected_indices(), [0, 2])
        self.assertEqual(ed.edit_rows[0]["frame"].cfg.get("bg_color", ed.edit_rows[0]["frame"].cfg.get("fg_color")), ROW_SELECTED)
        self.assertEqual(ed.edit_rows[2]["lbl"].cfg.get("fg_color"), BTN_PRIMARY)
        self.assertEqual(ed.edit_rows[2]["lbl"].cfg.get("text_color"), TEXT_ON_ACCENT)

        # Ctrl+Click row 0 -> toggles off -> {2}, anchor=0; Shift+Click row 2 -> range {0, 1, 2}
        ed._on_drag_start(SimpleNamespace(state=0x0004, y_root=10), ed.edit_rows[0])
        ed._on_drag_release(SimpleNamespace(state=0x0004, y_root=10), ed.edit_rows[0])
        self.assertEqual(ed._get_selected_indices(), [2])
        self.assertEqual(ed.edit_rows[2]["lbl"].cfg.get("fg_color"), "transparent")
        self.assertEqual(ed.edit_rows[2]["lbl"].cfg.get("text_color"), TEXT_MAIN)

        # Shift+Click row 2 -> range {0, 1, 2}
        ed._on_drag_start(SimpleNamespace(state=0x0001, y_root=65), ed.edit_rows[2])
        ed._on_drag_release(SimpleNamespace(state=0x0001, y_root=65), ed.edit_rows[2])
        self.assertEqual(ed._get_selected_indices(), [0, 1, 2])

        # Escape clears back to single row
        res = ed._on_shortcut_escape()
        self.assertEqual(res, "break")
        self.assertEqual(len(ed._get_selected_indices()), 1)

    def test_group_drag_and_undo(self) -> None:
        ed = _DummyMultiEditor(["A", "B", "C", "D"])
        ed._set_multi_selection([0, 2], active_idx=0, anchor_idx=0)

        # Drag selected row 2 down past row 3 (y_root=120 -> slot 4)
        ed._on_drag_start(SimpleNamespace(state=0, y_root=70), ed.edit_rows[2])
        ed._on_drag_motion(SimpleNamespace(state=0, y_root=120), ed.edit_rows[2])
        ed._on_drag_release(SimpleNamespace(state=0, y_root=120), ed.edit_rows[2])

        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["B", "D", "A", "C"])
        self.assertEqual(ed._get_selected_indices(), [2, 3])

        # Single Undo restores original order
        ed.undo_edit()
        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["A", "B", "C", "D"])

    def test_group_move_and_delete_with_single_undo(self) -> None:
        ed = _DummyMultiEditor(["A", "B", "C", "D"])
        ed._set_multi_selection([1, 2], active_idx=1, anchor_idx=1)

        ed.move_box_up()
        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["B", "C", "A", "D"])
        self.assertEqual(ed._get_selected_indices(), [0, 1])

        ed.undo_edit()
        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["A", "B", "C", "D"])

        # Re-select [1, 3] and delete both in one step
        ed._set_multi_selection([1, 3], active_idx=1, anchor_idx=1)
        ed.delete_box()
        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["A", "C"])
        self.assertEqual(len(ed.edit_rows), 2)

        ed.undo_edit()
        self.assertEqual([x["text"] for x in ed.ocr_results[0]], ["A", "B", "C", "D"])
        self.assertEqual(len(ed.edit_rows), 4)


if __name__ == "__main__":
    unittest.main()
