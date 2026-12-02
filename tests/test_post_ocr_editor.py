from __future__ import annotations

from pathlib import Path
import unittest

from manga_ocr import engine as ocr_engine

ROOT = Path(__file__).resolve().parent.parent


class TestSplitAndPaste(unittest.TestCase):
    def test_renumber_edit_items_assigns_sequential_ids(self) -> None:
        items = [{"id": 5, "text": "A"}, {"id": 9, "text": "B"}, {"id": 2, "text": "C"}]
        result = ocr_engine.renumber_edit_items(items)
        self.assertEqual(
            result,
            [{"id": 1, "text": "A"}, {"id": 2, "text": "B"}, {"id": 3, "text": "C"}],
        )

    def test_split_at_middle_splits_text_and_renumbers(self) -> None:
        items = [
            {"id": 1, "text": "Xin chào thế giới"},
            {"id": 2, "text": "Câu tiếp theo"},
        ]
        updated, new_idx = ocr_engine.split_edit_item_at_cursor(items, 0, len("Xin chào "))
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [
                {"id": 1, "text": "Xin chào"},
                {"id": 2, "text": "thế giới"},
                {"id": 3, "text": "Câu tiếp theo"},
            ],
        )

    def test_split_at_start_keeps_first_empty_and_moves_text_below(self) -> None:
        items = [{"id": 1, "text": "Đoạn văn"}]
        updated, new_idx = ocr_engine.split_edit_item_at_cursor(items, 0, 0)
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [{"id": 1, "text": ""}, {"id": 2, "text": "Đoạn văn"}],
        )

    def test_split_at_end_creates_empty_row_below(self) -> None:
        items = [{"id": 1, "text": "Hết câu"}]
        updated, new_idx = ocr_engine.split_edit_item_at_cursor(items, 0, len("Hết câu"))
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [{"id": 1, "text": "Hết câu"}, {"id": 2, "text": ""}],
        )

    def test_split_empty_box_and_clamp_cursor(self) -> None:
        items = [{"id": 1, "text": ""}]
        updated, new_idx = ocr_engine.split_edit_item_at_cursor(items, 0, 99)
        self.assertEqual(new_idx, 1)
        self.assertEqual(updated, [{"id": 1, "text": ""}, {"id": 2, "text": ""}])

        items2 = [{"id": 1, "text": "ABC"}]
        updated2, _ = ocr_engine.split_edit_item_at_cursor(items2, 0, -5)
        self.assertEqual(updated2, [{"id": 1, "text": ""}, {"id": 2, "text": "ABC"}])

    def test_split_out_of_bounds_raises_index_error(self) -> None:
        with self.assertRaises(IndexError):
            ocr_engine.split_edit_item_at_cursor([{"id": 1, "text": "A"}], 1, 0)

    def test_normalize_pasted_single_line_collapses_newlines(self) -> None:
        self.assertEqual(
            ocr_engine.normalize_pasted_single_line("Dòng 1\r\nDòng 2\nDòng 3\rDòng 4"),
            "Dòng 1 Dòng 2 Dòng 3 Dòng 4",
        )


class TestMoveArrowsRegression(unittest.TestCase):
    def test_move_buttons_use_standard_arrow_icons_not_broken_carets(self) -> None:
        src = (ROOT / "src" / "manga_ocr" / "app.py").read_text(encoding="utf-8")
        self.assertEqual(ocr_engine.MOVE_UP_ICON, "↑")
        self.assertEqual(ocr_engine.MOVE_DOWN_ICON, "↓")
        self.assertIn("text=MOVE_UP_ICON", src)
        self.assertIn("text=MOVE_DOWN_ICON", src)
        self.assertNotIn('text="∧"', src)
        self.assertNotIn('text="∨"', src)

    def test_move_edit_item_up_down_bounds_and_invalid_direction(self) -> None:
        items = [{"id": 1, "text": "A"}, {"id": 2, "text": "B"}, {"id": 3, "text": "C"}]

        moved_up, new_idx_up = ocr_engine.move_edit_item(items, 1, -1)
        self.assertEqual(new_idx_up, 0)
        self.assertEqual(
            moved_up,
            [{"id": 1, "text": "B"}, {"id": 2, "text": "A"}, {"id": 3, "text": "C"}],
        )

        moved_down, new_idx_down = ocr_engine.move_edit_item(moved_up, 1, 1)
        self.assertEqual(new_idx_down, 2)
        self.assertEqual(
            moved_down,
            [{"id": 1, "text": "B"}, {"id": 2, "text": "C"}, {"id": 3, "text": "A"}],
        )

        at_top, idx_top = ocr_engine.move_edit_item(items, 0, -1)
        self.assertEqual(idx_top, 0)
        self.assertEqual(at_top, items)

        at_bottom, idx_bottom = ocr_engine.move_edit_item(items, 2, 1)
        self.assertEqual(idx_bottom, 2)
        self.assertEqual(at_bottom, items)

        with self.assertRaises(ValueError):
            ocr_engine.move_edit_item(items, 0, 2)


class TestToolbarAndExport(unittest.TestCase):
    def test_draw_box_removed_and_core_toolbar_buttons_kept(self) -> None:
        src = (ROOT / "src" / "manga_ocr" / "app.py").read_text(encoding="utf-8")
        for removed in ("btn_draw_box", "toggle_draw_mode", "run_single_box_ocr", "<ButtonPress-3>"):
            self.assertNotIn(removed, src)

        for kept in ("btn_move_up", "btn_move_down", "btn_add_box", "btn_del_box", "btn_reset", "btn_done"):
            self.assertIn(kept, src)

    def test_format_page_export_lines_skips_empty_and_preserves_order(self) -> None:
        items = [
            {"id": 1, "text": "  Dòng một  "},
            {"id": 2, "text": ""},
            {"id": 3, "text": "   \t  "},
            {"id": 4, "text": "Dòng hai"},
        ]
        self.assertEqual(
            ocr_engine.format_page_export_lines(items),
            ["Dòng một", "Dòng hai"],
        )
        self.assertEqual(
            ocr_engine.format_page_export_lines([{"id": 1, "text": ""}, {"id": 2, "text": "   "}]),
            [],
        )
        src = (ROOT / "src" / "manga_ocr" / "app.py").read_text(encoding="utf-8")
        self.assertIn("format_page_export_lines", src)


class _FakeWidget:
    def __init__(self) -> None:
        self.fg_color = None
        self.focus_count = 0
        self.selection_cleared = 0
        self.icursor_calls: list[int] = []
        self.xview_calls: list[float] = []
        self.exists = True

    def configure(self, **kwargs) -> None:
        if "fg_color" in kwargs:
            self.fg_color = kwargs["fg_color"]

    def focus_set(self) -> None:
        self.focus_count += 1

    def selection_clear(self) -> None:
        self.selection_cleared += 1

    def icursor(self, pos: int) -> None:
        self.icursor_calls.append(pos)

    def xview_moveto(self, pos: float) -> None:
        self.xview_calls.append(pos)

    def winfo_exists(self) -> bool:
        return self.exists


class TestEditorKeyboardNavigation(unittest.TestCase):
    def _make_headless_app(self, row_count: int):
        from manga_ocr import app as manga_ocr

        app = manga_ocr.MangaOCRApp.__new__(manga_ocr.MangaOCRApp)
        app.edit_rows = [
            {"frame": _FakeWidget(), "lbl": _FakeWidget(), "entry": _FakeWidget()}
            for _ in range(row_count)
        ]
        app.selected_row_index = -1
        app.scroll_list = None
        app.after_idle_callbacks = []
        app.after_idle = lambda fn: app.after_idle_callbacks.append(fn)
        return app, manga_ocr

    def test_get_default_selected_row_handles_empty_and_non_empty(self) -> None:
        self.assertEqual(ocr_engine.get_default_selected_row(0), -1)
        self.assertEqual(ocr_engine.get_default_selected_row(-3), -1)
        self.assertEqual(ocr_engine.get_default_selected_row(1), 0)
        self.assertEqual(ocr_engine.get_default_selected_row(16), 0)

    def test_compute_next_selected_row_clamps_bounds_and_handles_empty(self) -> None:
        self.assertEqual(ocr_engine.compute_next_selected_row(0, 0, 1), -1)
        self.assertEqual(ocr_engine.compute_next_selected_row(-1, 5, 1), 0)
        self.assertEqual(ocr_engine.compute_next_selected_row(-1, 5, -1), 4)
        self.assertEqual(ocr_engine.compute_next_selected_row(0, 1, 1), 0)
        self.assertEqual(ocr_engine.compute_next_selected_row(0, 1, -1), 0)
        self.assertEqual(ocr_engine.compute_next_selected_row(0, 4, -1), 0)
        self.assertEqual(ocr_engine.compute_next_selected_row(0, 4, 1), 1)
        self.assertEqual(ocr_engine.compute_next_selected_row(2, 4, -1), 1)
        self.assertEqual(ocr_engine.compute_next_selected_row(3, 4, 1), 3)

    def test_select_row_cursor_to_start_true_vs_false_option_b(self) -> None:
        app, manga_ocr = self._make_headless_app(3)

        app.select_row(0, cursor_to_start=True)
        self.assertEqual(app.selected_row_index, 0)
        self.assertEqual(app.edit_rows[0]["frame"].fg_color, manga_ocr.BTN_PRIMARY)
        self.assertEqual(app.edit_rows[1]["frame"].fg_color, "transparent")
        self.assertEqual(app.edit_rows[0]["entry"].focus_count, 1)
        self.assertEqual(app.edit_rows[0]["entry"].icursor_calls, [0])
        self.assertEqual(app.edit_rows[0]["entry"].xview_calls, [0.0])
        self.assertEqual(app.edit_rows[0]["entry"].selection_cleared, 1)

        # Scheduled after_idle callback reinforces cursor at start while row 0 stays selected
        self.assertEqual(len(app.after_idle_callbacks), 1)
        app.after_idle_callbacks[0]()
        self.assertEqual(app.edit_rows[0]["entry"].icursor_calls, [0, 0])

        # Direct mouse click in text (Option B): cursor_to_start=False preserves click position
        app.select_row(1, cursor_to_start=False)
        self.assertEqual(app.selected_row_index, 1)
        self.assertEqual(app.edit_rows[1]["frame"].fg_color, manga_ocr.BTN_PRIMARY)
        self.assertEqual(app.edit_rows[0]["frame"].fg_color, "transparent")
        self.assertEqual(app.edit_rows[1]["entry"].focus_count, 1)
        self.assertEqual(app.edit_rows[1]["entry"].icursor_calls, [])

    def test_navigate_edit_row_moves_selection_with_cursor_at_start_and_returns_break(self) -> None:
        app, _ = self._make_headless_app(3)
        app.select_row(0, cursor_to_start=True)

        # Boundary at top stays at 0 without redundant cursor reset
        self.assertEqual(app.navigate_edit_row(-1), "break")
        self.assertEqual(app.selected_row_index, 0)

        self.assertEqual(app.navigate_edit_row(1), "break")
        self.assertEqual(app.selected_row_index, 1)
        self.assertEqual(app.edit_rows[1]["entry"].icursor_calls, [0])

        self.assertEqual(app.navigate_edit_row(1), "break")
        self.assertEqual(app.selected_row_index, 2)
        self.assertEqual(app.edit_rows[2]["entry"].icursor_calls, [0])

        # Boundary at bottom stays at 2
        self.assertEqual(app.navigate_edit_row(1), "break")
        self.assertEqual(app.selected_row_index, 2)

    def test_manga_ocr_wires_default_select_and_arrow_bindings(self) -> None:
        src = (ROOT / "src" / "manga_ocr" / "app.py").read_text(encoding="utf-8")
        self.assertIn("get_default_selected_row(len(self.edit_rows))", src)
        self.assertIn('entry.bind("<Up>", lambda e: self.navigate_edit_row(-1))', src)
        self.assertIn('entry.bind("<Down>", lambda e: self.navigate_edit_row(1))', src)
        self.assertIn("self.select_row(idx, cursor_to_start=True)", src)
        self.assertIn("self.select_row(idx, cursor_to_start=False)", src)
        self.assertIn("self._scroll_row_into_view(index)", src)


if __name__ == "__main__":
    unittest.main()
