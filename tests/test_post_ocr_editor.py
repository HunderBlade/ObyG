from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ObyG.core.editor_state import (
    MOVE_DOWN_ICON,
    MOVE_UP_ICON,
    EditPageHistory,
    EditSnapshot,
    append_edit_items,
    compute_drop_slot_from_y,
    compute_next_selected_row,
    get_default_selected_row,
    map_drop_slot_to_target_index,
    merge_edit_items,
    move_edit_item,
    next_edit_item_id,
    normalize_pasted_single_line,
    renumber_edit_items,
    reorder_edit_item,
    smart_join_texts,
    split_edit_item_at_cursor,
)
from ObyG.core.export import (
    build_default_export_path,
    format_chapter_export_text,
    format_page_export_lines,
)
from ObyG.core.image_utils import map_canvas_rect_to_image_box, prepare_cropped_image_bytes
from ObyG.ui.theme import BTN_PRIMARY

ROOT = Path(__file__).resolve().parent.parent


class TestSplitAndPaste(unittest.TestCase):
    def test_renumber_edit_items_assigns_sequential_ids(self) -> None:
        items = [{"id": 5, "text": "A"}, {"id": 9, "text": "B"}, {"id": 2, "text": "C"}]
        result = renumber_edit_items(items)
        self.assertEqual(
            result,
            [{"id": 1, "text": "A"}, {"id": 2, "text": "B"}, {"id": 3, "text": "C"}],
        )

    def test_split_at_middle_splits_text_and_renumbers(self) -> None:
        items = [
            {"id": 1, "text": "Xin chào thế giới"},
            {"id": 2, "text": "Câu tiếp theo"},
        ]
        updated, new_idx = split_edit_item_at_cursor(items, 0, len("Xin chào "))
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [
                {"id": 1, "text": "Xin chào"},
                {"id": 3, "text": "thế giới"},
                {"id": 2, "text": "Câu tiếp theo"},
            ],
        )

    def test_split_at_start_keeps_first_empty_and_moves_text_below(self) -> None:
        items = [{"id": 1, "text": "Đoạn văn"}]
        updated, new_idx = split_edit_item_at_cursor(items, 0, 0)
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [{"id": 1, "text": ""}, {"id": 2, "text": "Đoạn văn"}],
        )

    def test_split_at_end_creates_empty_row_below(self) -> None:
        items = [{"id": 1, "text": "Hết câu"}]
        updated, new_idx = split_edit_item_at_cursor(items, 0, len("Hết câu"))
        self.assertEqual(new_idx, 1)
        self.assertEqual(
            updated,
            [{"id": 1, "text": "Hết câu"}, {"id": 2, "text": ""}],
        )

    def test_split_empty_box_and_clamp_cursor(self) -> None:
        items = [{"id": 1, "text": ""}]
        updated, new_idx = split_edit_item_at_cursor(items, 0, 99)
        self.assertEqual(new_idx, 1)
        self.assertEqual(updated, [{"id": 1, "text": ""}, {"id": 2, "text": ""}])

        items2 = [{"id": 1, "text": "ABC"}]
        updated2, _ = split_edit_item_at_cursor(items2, 0, -5)
        self.assertEqual(updated2, [{"id": 1, "text": ""}, {"id": 2, "text": "ABC"}])

    def test_split_out_of_bounds_raises_index_error(self) -> None:
        with self.assertRaises(IndexError):
            split_edit_item_at_cursor([{"id": 1, "text": "A"}], 1, 0)

    def test_normalize_pasted_single_line_collapses_newlines(self) -> None:
        self.assertEqual(
            normalize_pasted_single_line("Dòng 1\r\nDòng 2\nDòng 3\rDòng 4"),
            "Dòng 1 Dòng 2 Dòng 3 Dòng 4",
        )


class TestMoveArrowsRegression(unittest.TestCase):
    def test_move_buttons_use_standard_arrow_icons_not_broken_carets(self) -> None:
        src = (ROOT / "src" / "ObyG" / "ui" / "editor_panel.py").read_text(encoding="utf-8")
        self.assertEqual(MOVE_UP_ICON, "↑")
        self.assertEqual(MOVE_DOWN_ICON, "↓")
        self.assertIn("text=MOVE_UP_ICON", src)
        self.assertIn("text=MOVE_DOWN_ICON", src)
        self.assertNotIn('text="∧"', src)
        self.assertNotIn('text="∨"', src)

    def test_move_edit_item_up_down_bounds_and_invalid_direction(self) -> None:
        items = [{"id": 1, "text": "A"}, {"id": 2, "text": "B"}, {"id": 3, "text": "C"}]

        moved_up, new_idx_up = move_edit_item(items, 1, -1)
        self.assertEqual(new_idx_up, 0)
        self.assertEqual(
            moved_up,
            [{"id": 2, "text": "B"}, {"id": 1, "text": "A"}, {"id": 3, "text": "C"}],
        )

        moved_down, new_idx_down = move_edit_item(moved_up, 1, 1)
        self.assertEqual(new_idx_down, 2)
        self.assertEqual(
            moved_down,
            [{"id": 2, "text": "B"}, {"id": 3, "text": "C"}, {"id": 1, "text": "A"}],
        )

        at_top, idx_top = move_edit_item(items, 0, -1)
        self.assertEqual(idx_top, 0)
        self.assertEqual(at_top, items)

        at_bottom, idx_bottom = move_edit_item(items, 2, 1)
        self.assertEqual(idx_bottom, 2)
        self.assertEqual(at_bottom, items)

        with self.assertRaises(ValueError):
            move_edit_item(items, 0, 2)


class TestToolbarAndExport(unittest.TestCase):
    def test_draw_box_removed_and_core_toolbar_buttons_kept(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py", "ui/editor_panel.py", "ui/ocr_workflow.py")
        )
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
            format_page_export_lines(items),
            ["Dòng một", "Dòng hai"],
        )
        self.assertEqual(
            format_page_export_lines([{"id": 1, "text": ""}, {"id": 2, "text": "   "}]),
            [],
        )
        src = (ROOT / "src" / "ObyG" / "ui" / "ocr_workflow.py").read_text(encoding="utf-8")
        self.assertIn("format_chapter_export_text", src)


class _FakeWidget:
    def __init__(self, text: str | None = None) -> None:
        self.fg_color = None
        self.text = text
        self.focus_count = 0
        self.selection_cleared = 0
        self.icursor_calls: list[int] = []
        self.xview_calls: list[float] = []
        self.exists = True

    def configure(self, **kwargs) -> None:
        if "fg_color" in kwargs:
            self.fg_color = kwargs["fg_color"]
        if "text" in kwargs:
            self.text = kwargs["text"]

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

    def destroy(self) -> None:
        self.exists = False


class TestEditorKeyboardNavigation(unittest.TestCase):
    def _make_headless_app(self, row_count: int):
        from ObyG import app as obyg_app

        app = obyg_app.ObyGApp.__new__(obyg_app.ObyGApp)
        app.edit_rows = [
            {"frame": _FakeWidget(), "lbl": _FakeWidget(), "entry": _FakeWidget()}
            for _ in range(row_count)
        ]
        app.selected_row_index = -1
        app.scroll_list = None
        app.after_idle_callbacks = []
        app.after_idle = lambda fn: app.after_idle_callbacks.append(fn)
        return app, obyg_app

    def test_get_default_selected_row_handles_empty_and_non_empty(self) -> None:
        self.assertEqual(get_default_selected_row(0), -1)
        self.assertEqual(get_default_selected_row(-3), -1)
        self.assertEqual(get_default_selected_row(1), 0)
        self.assertEqual(get_default_selected_row(16), 0)

    def test_compute_next_selected_row_clamps_bounds_and_handles_empty(self) -> None:
        self.assertEqual(compute_next_selected_row(0, 0, 1), -1)
        self.assertEqual(compute_next_selected_row(-1, 5, 1), 0)
        self.assertEqual(compute_next_selected_row(-1, 5, -1), 4)
        self.assertEqual(compute_next_selected_row(0, 1, 1), 0)
        self.assertEqual(compute_next_selected_row(0, 1, -1), 0)
        self.assertEqual(compute_next_selected_row(0, 4, -1), 0)
        self.assertEqual(compute_next_selected_row(0, 4, 1), 1)
        self.assertEqual(compute_next_selected_row(2, 4, -1), 1)
        self.assertEqual(compute_next_selected_row(3, 4, 1), 3)

    def test_select_row_cursor_to_start_true_vs_false_option_b(self) -> None:
        app, obyg_app = self._make_headless_app(3)

        app.select_row(0, cursor_to_start=True)
        self.assertEqual(app.selected_row_index, 0)
        self.assertEqual(app.edit_rows[0]["frame"].fg_color, BTN_PRIMARY)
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
        self.assertEqual(app.edit_rows[1]["frame"].fg_color, BTN_PRIMARY)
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

    def test_obyg_wires_default_select_and_arrow_bindings(self) -> None:
        src = (ROOT / "src" / "ObyG" / "ui" / "editor_panel.py").read_text(encoding="utf-8")
        self.assertIn("get_default_selected_row(len(self.edit_rows))", src)
        self.assertIn('entry.bind("<Up>", lambda e: self.navigate_edit_row(-1))', src)
        self.assertIn('entry.bind("<Down>", lambda e: self.navigate_edit_row(1))', src)
        self.assertIn("self.select_row(source_idx, cursor_to_start=True)", src)
        self.assertIn("self.select_row(idx, cursor_to_start=False)", src)
        self.assertIn("self._scroll_row_into_view(index)", src)


class _FakeEditEntry(_FakeWidget):
    def __init__(self, text: str = "", cursor: int = 0, has_selection: bool = False) -> None:
        super().__init__()
        self.text = text
        self.cursor = cursor
        self.has_selection = has_selection

    def get(self) -> str:
        return self.text

    def index(self, what) -> int:
        return self.cursor

    def selection_present(self) -> bool:
        return self.has_selection

    def icursor(self, pos: int) -> None:
        super().icursor(pos)
        self.cursor = pos

    def delete(self, start, end=None) -> None:
        if start == 0 and end is not None:
            self.text = ""
        elif isinstance(start, int):
            self.text = self.text[:start]

    def insert(self, pos, text: str) -> None:
        if pos == 0:
            self.text = text + self.text
        else:
            self.text = self.text + text


class _FakeButton:
    def __init__(self) -> None:
        self.state = None

    def configure(self, **kwargs) -> None:
        if "state" in kwargs:
            self.state = kwargs["state"]


class TestSmartMergeAndReorder(unittest.TestCase):
    def test_smart_join_texts_rules(self) -> None:
        # Empty cases
        self.assertEqual(smart_join_texts("", "Hello"), ("Hello", 0))
        self.assertEqual(smart_join_texts("Hello", ""), ("Hello", 5))

        # CJK & CJK punctuation join directly
        self.assertEqual(smart_join_texts("こんにちは", "世界"), ("こんにちは世界", 5))
        self.assertEqual(smart_join_texts("おい、", "待て！"), ("おい、待て！", 3))
        self.assertEqual(smart_join_texts("カタカナ", "漢字"), ("カタカナ漢字", 4))

        # Whitespace boundary joins directly
        self.assertEqual(smart_join_texts("Hello ", "world"), ("Hello world", 6))
        self.assertEqual(smart_join_texts("Hello", " world"), ("Hello world", 5))

        # Latin / digits insert single space and place cursor right after space
        self.assertEqual(smart_join_texts("Hello", "world"), ("Hello world", 6))
        self.assertEqual(smart_join_texts("Page", "2"), ("Page 2", 5))
        self.assertEqual(smart_join_texts("Tiếng", "Việt"), ("Tiếng Việt", 6))

        # Western clause-ending punctuation + Latin/digit (Option A) inserts space
        self.assertEqual(smart_join_texts("Wait,", "don't go!"), ("Wait, don't go!", 6))
        self.assertEqual(smart_join_texts("End.", "Next"), ("End. Next", 5))
        self.assertEqual(smart_join_texts("Why?", "Because"), ("Why? Because", 5))
        self.assertEqual(smart_join_texts("Note:", "123"), ("Note: 123", 6))

    def test_merge_edit_items_merges_renumbers_and_validates_bounds(self) -> None:
        items = [
            {"id": 1, "text": "Hello"},
            {"id": 2, "text": "world"},
            {"id": 3, "text": "Next"},
        ]
        updated, target_idx, cursor_pos = merge_edit_items(items, 0)
        self.assertEqual(target_idx, 0)
        self.assertEqual(cursor_pos, 6)
        self.assertEqual(updated, [{"id": 1, "text": "Hello world"}, {"id": 3, "text": "Next"}])

        with self.assertRaises(IndexError):
            merge_edit_items(items, -1)
        with self.assertRaises(IndexError):
            merge_edit_items(items, 2)

    def test_reorder_edit_item_arbitrary_and_noop(self) -> None:
        items = [
            {"id": 1, "text": "A"},
            {"id": 2, "text": "B"},
            {"id": 3, "text": "C"},
            {"id": 4, "text": "D"},
        ]
        moved_down, new_idx = reorder_edit_item(items, 0, 2)
        self.assertEqual(new_idx, 2)
        self.assertEqual(
            moved_down,
            [{"id": 2, "text": "B"}, {"id": 3, "text": "C"}, {"id": 1, "text": "A"}, {"id": 4, "text": "D"}],
        )

        moved_up, new_idx2 = reorder_edit_item(moved_down, 3, 1)
        self.assertEqual(new_idx2, 1)
        self.assertEqual(
            moved_up,
            [{"id": 2, "text": "B"}, {"id": 4, "text": "D"}, {"id": 3, "text": "C"}, {"id": 1, "text": "A"}],
        )

        same, same_idx = reorder_edit_item(items, 1, 1)
        self.assertEqual(same_idx, 1)
        self.assertEqual(same, items)

    def test_compute_drop_slot_from_y_and_slot_to_index_mapping(self) -> None:
        bounds = [(100.0, 30.0), (132.0, 30.0), (164.0, 30.0)]  # midpoints: 115, 147, 179
        self.assertEqual(compute_drop_slot_from_y(90.0, bounds), 0)
        self.assertEqual(compute_drop_slot_from_y(114.0, bounds), 0)
        self.assertEqual(compute_drop_slot_from_y(120.0, bounds), 1)
        self.assertEqual(compute_drop_slot_from_y(148.0, bounds), 2)
        self.assertEqual(compute_drop_slot_from_y(185.0, bounds), 3)
        self.assertEqual(compute_drop_slot_from_y(100.0, [(100.0, 30.0)]), -1)

        # Mapping from_index=1 across 4 rows (slots 0..4)
        self.assertEqual(map_drop_slot_to_target_index(1, 0, 4), 0)
        self.assertEqual(map_drop_slot_to_target_index(1, 1, 4), 1)  # adjacent no-op
        self.assertEqual(map_drop_slot_to_target_index(1, 2, 4), 1)  # adjacent no-op
        self.assertEqual(map_drop_slot_to_target_index(1, 3, 4), 2)
        self.assertEqual(map_drop_slot_to_target_index(1, 4, 4), 3)


class TestEditPageHistoryAndUndoRedo(unittest.TestCase):
    def test_history_undo_redo_clears_redo_on_new_push_and_skips_item_noop(self) -> None:
        history = EditPageHistory(max_steps=50)
        s0 = EditSnapshot.from_items([{"id": 1, "text": "A"}], selected_row=0, cursor_pos=0)
        s1 = EditSnapshot.from_items([{"id": 1, "text": "AB"}], selected_row=0, cursor_pos=2)
        s1_cursor_only = EditSnapshot.from_items([{"id": 1, "text": "AB"}], selected_row=0, cursor_pos=1)
        s2 = EditSnapshot.from_items([{"id": 1, "text": "ABC"}], selected_row=0, cursor_pos=3)

        history.reset(s0)
        self.assertFalse(history.can_undo)
        self.assertFalse(history.can_redo)

        self.assertTrue(history.push(s1))
        self.assertTrue(history.can_undo)
        # Same items, different cursor -> no-op push (does not add undo step)
        self.assertFalse(history.push(s1_cursor_only))

        undone = history.undo()
        self.assertEqual(undone, s0)
        self.assertFalse(history.can_undo)
        self.assertTrue(history.can_redo)

        redone = history.redo()
        self.assertEqual(redone, s1_cursor_only)
        self.assertFalse(history.can_redo)

        self.assertEqual(history.undo(), s0)
        # New edit after undo clears redo stack
        self.assertTrue(history.push(s2))
        self.assertFalse(history.can_redo)

    def test_history_enforces_50_step_cap(self) -> None:
        history = EditPageHistory(max_steps=50)
        history.reset(EditSnapshot.from_items([{"id": 1, "text": "0"}], 0, 1))
        for i in range(1, 61):
            history.push(EditSnapshot.from_items([{"id": 1, "text": str(i)}], 0, 1))

        undo_count = 0
        last_snap = None
        while history.can_undo:
            last_snap = history.undo()
            undo_count += 1

        self.assertEqual(undo_count, 50)
        self.assertIsNotNone(last_snap)
        self.assertEqual(last_snap.to_items(), [{"id": 1, "text": "10"}])


class TestEditorHandlersAndBindings(unittest.TestCase):
    def _make_headless_editor(self, texts: list[str], page_idx: int = 0):
        from ObyG import app as obyg_app

        app = obyg_app.ObyGApp.__new__(obyg_app.ObyGApp)
        app.is_edit_mode = True
        app.current_img_index = page_idx
        app.image_files = [Path(f"p{i}.png") for i in range(3)]
        app.ocr_results = {page_idx: [{"id": i + 1, "text": t} for i, t in enumerate(texts)]}
        app.edit_histories = {}
        app._typing_debounce_id = None
        app._restoring_snapshot = False
        app._drag_state = None
        app._drag_indicator = None
        app.btn_undo = _FakeButton()
        app.btn_redo = _FakeButton()
        app.scroll_list = None
        app.after_idle_callbacks = []
        app.after_idle = lambda fn: app.after_idle_callbacks.append(fn)
        app.selected_row_index = 0 if texts else -1
        app.edit_rows = [
            {
                "id": i + 1,
                "frame": _FakeWidget(),
                "lbl": _FakeWidget(text=str(i + 1)),
                "entry": _FakeEditEntry(text=t, cursor=0),
            }
            for i, t in enumerate(texts)
        ]

        def fake_populate(idx: int, select_default: bool = True) -> None:
            items = app.ocr_results.get(idx, [])
            app.edit_rows = [
                {
                    "id": int(it["id"]),
                    "frame": _FakeWidget(),
                    "lbl": _FakeWidget(text=str(it["id"])),
                    "entry": _FakeEditEntry(text=it["text"], cursor=0),
                }
                for it in items
            ]
            app._get_page_history(idx)
            if select_default and app.edit_rows:
                app.select_row(0, cursor_to_start=True)
            app._update_undo_redo_buttons()

        def fake_add_row_ui(idx: int, item: dict, insert_at: int | None = None) -> None:
            row_data = {
                "id": int(item["id"]),
                "frame": _FakeWidget(),
                "lbl": _FakeWidget(text=str(item["id"])),
                "entry": _FakeEditEntry(text=item["text"], cursor=0),
                "box_2d": list(item["box_2d"]) if item.get("box_2d") is not None else None,
            }
            if insert_at is None or insert_at >= len(app.edit_rows):
                app.edit_rows.append(row_data)
            else:
                app.edit_rows.insert(max(0, insert_at), row_data)

        app.add_row_ui = fake_add_row_ui
        app.populate_edit_table = fake_populate
        app._get_page_history(page_idx)
        app._update_undo_redo_buttons()
        return app, obyg_app

    def test_select_row_supports_exact_cursor_pos_and_undo_redo_restores(self) -> None:
        app, _ = self._make_headless_editor(["Hello", "World"])
        app.select_row(1, cursor_pos=3)
        self.assertEqual(app.selected_row_index, 1)
        self.assertEqual(app.edit_rows[1]["entry"].icursor_calls, [3])

        # Simulate mid-typing edit without waiting 500ms, then Undo flushes and reverts
        app.edit_rows[1]["entry"].text = "World!"
        app.edit_rows[1]["entry"].cursor = 6
        app.undo_edit()
        self.assertEqual(app.ocr_results[0], [{"id": 1, "text": "Hello"}, {"id": 2, "text": "World"}])
        self.assertEqual(app.btn_redo.state, "normal")

        app.redo_edit()
        self.assertEqual(app.ocr_results[0], [{"id": 1, "text": "Hello"}, {"id": 2, "text": "World!"}])
        self.assertEqual(app.selected_row_index, 1)
        self.assertEqual(app.edit_rows[1]["entry"].icursor_calls[-1], 6)

    def test_smart_merge_backspace_delete_and_selection_guard(self) -> None:
        app, _ = self._make_headless_editor(["Hello", "world"])
        # Selection present -> returns None (normal delete, no merge)
        app.edit_rows[1]["entry"].has_selection = True
        self.assertIsNone(app.handle_smart_merge_backspace(app.edit_rows[1]))
        self.assertEqual(len(app.edit_rows), 2)

        # Backspace at cursor 0 on row 1 -> merges and returns "break"
        app.edit_rows[1]["entry"].has_selection = False
        app.edit_rows[1]["entry"].cursor = 0
        self.assertEqual(app.handle_smart_merge_backspace(app.edit_rows[1]), "break")
        self.assertEqual(app.ocr_results[0], [{"id": 1, "text": "Hello world"}])
        self.assertEqual(app.edit_rows[0]["entry"].icursor_calls, [6])

        # Undo restores both rows
        app.undo_edit()
        self.assertEqual(app.ocr_results[0], [{"id": 1, "text": "Hello"}, {"id": 2, "text": "world"}])

        # Delete at end of row 0 -> merges row 1 into row 0
        app.edit_rows[0]["entry"].cursor = len("Hello")
        self.assertEqual(app.handle_smart_merge_delete(app.edit_rows[0]), "break")
        self.assertEqual(app.ocr_results[0], [{"id": 1, "text": "Hello world"}])

    def test_drag_threshold_click_vs_reorder_and_single_undo(self) -> None:
        app, _ = self._make_headless_editor(["A", "B", "C"])

        class _Ev:
            def __init__(self, y_root: int) -> None:
                self.y_root = y_root

        # Click (< 5px) selects row 2 with cursor at start, no reorder
        app._collect_drag_bounds = lambda: ([(100.0, 30.0), (132.0, 30.0), (164.0, 30.0)], [(0, 30), (32, 30), (64, 30)])
        app._on_drag_start(_Ev(100), app.edit_rows[2])
        app._on_drag_motion(_Ev(103), app.edit_rows[2])
        app._on_drag_release(_Ev(103), app.edit_rows[2])
        self.assertEqual(app.selected_row_index, 2)
        self.assertEqual([r["entry"].text for r in app.edit_rows], ["A", "B", "C"])
        self.assertFalse(app._get_page_history(0).can_undo)

        # Drag (>= 5px) updates indicator between rows and updates in-place on release (no populate_edit_table)
        shown_slots: list[int] = []
        hide_calls: list[bool] = []
        populate_calls: list[int] = []
        app._show_drag_indicator = lambda slot, bounds: shown_slots.append(slot)
        app._hide_drag_indicator = lambda: hide_calls.append(True)
        orig_populate = app.populate_edit_table
        app.populate_edit_table = lambda *a, **kw: (populate_calls.append(1), orig_populate(*a, **kw))

        app._on_drag_start(_Ev(170), app.edit_rows[2])
        # Hovering over adjacent no-op slot (slot 2 or 3 for source 2) hides indicator
        app._on_drag_motion(_Ev(155), app.edit_rows[2])
        self.assertEqual(shown_slots, [])
        # Dragging to slot 0 (above row 0) shows indicator at slot 0
        app._on_drag_motion(_Ev(95), app.edit_rows[2])
        self.assertEqual(shown_slots, [0])
        app._on_drag_release(_Ev(95), app.edit_rows[2])

        self.assertEqual(populate_calls, [])
        self.assertEqual([r["entry"].text for r in app.edit_rows], ["C", "A", "B"])
        self.assertTrue(app._get_page_history(0).can_undo)
        self.assertGreaterEqual(len(hide_calls), 1)

        app.undo_edit()
        self.assertEqual([r["entry"].text for r in app.edit_rows], ["A", "B", "C"])

    def test_multiple_drag_reorders_preserve_sticky_ids_and_undo_redo(self) -> None:
        app, _ = self._make_headless_editor(["A", "B", "C", "D", "E"])

        # Drag #1: move row 4 (id=5, "E") to index 0 -> [5, 1, 2, 3, 4]
        app.reorder_row_to(4, 0)
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [5, 1, 2, 3, 4])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "A", "B", "C", "D"])
        self.assertEqual([r["id"] for r in app.edit_rows], [5, 1, 2, 3, 4])
        self.assertEqual([r["lbl"].text for r in app.edit_rows], ["5", "1", "2", "3", "4"])

        # Drag #2: move row 2 (id=2, "B") to index 4 -> [5, 1, 3, 4, 2]
        app.reorder_row_to(2, 4)
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [5, 1, 3, 4, 2])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "A", "C", "D", "B"])
        self.assertEqual([r["id"] for r in app.edit_rows], [5, 1, 3, 4, 2])
        self.assertEqual([r["lbl"].text for r in app.edit_rows], ["5", "1", "3", "4", "2"])

        # Drag #3: move row 3 (id=4, "D") to index 1 -> [5, 4, 1, 3, 2]
        app.reorder_row_to(3, 1)
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [5, 4, 1, 3, 2])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "D", "A", "C", "B"])
        self.assertEqual([r["id"] for r in app.edit_rows], [5, 4, 1, 3, 2])
        self.assertEqual([r["lbl"].text for r in app.edit_rows], ["5", "4", "1", "3", "2"])

        # Undo 3 times restores each intermediate sticky ID order
        app.undo_edit()
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [5, 1, 3, 4, 2])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "A", "C", "D", "B"])

        app.undo_edit()
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [5, 1, 2, 3, 4])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "A", "B", "C", "D"])

        app.undo_edit()
        self.assertEqual([x["id"] for x in app.ocr_results[0]], [1, 2, 3, 4, 5])
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["A", "B", "C", "D", "E"])

        # Redo 3 times restores back to [5, 4, 1, 3, 2]
        for expected_ids in ([5, 1, 2, 3, 4], [5, 1, 3, 4, 2], [5, 4, 1, 3, 2]):
            app.redo_edit()
            self.assertEqual([x["id"] for x in app.ocr_results[0]], expected_ids)
        self.assertEqual([x["text"] for x in app.ocr_results[0]], ["E", "D", "A", "C", "B"])

    def test_split_merge_add_and_undo_redo_update_in_place_without_populate(self) -> None:
        app, _ = self._make_headless_editor(["Hello world", "Next"])
        populate_calls = []
        app.populate_edit_table = lambda *a, **kw: populate_calls.append(1)

        # Split row 0 in-place
        app.edit_rows[0]["entry"].cursor = len("Hello ")
        self.assertEqual(app.split_box_at_cursor(app.edit_rows[0]), "break")
        self.assertEqual(populate_calls, [])
        self.assertEqual([r["entry"].get() for r in app.edit_rows], ["Hello", "world", "Next"])

        # Add row in-place
        app.add_box()
        self.assertEqual(populate_calls, [])
        self.assertEqual(len(app.edit_rows), 4)

        # Undo & Redo in-place
        app.undo_edit()
        self.assertEqual(populate_calls, [])
        self.assertEqual(len(app.edit_rows), 3)
        app.redo_edit()
        self.assertEqual(populate_calls, [])
        self.assertEqual(len(app.edit_rows), 4)

        # Smart merge in-place
        app._perform_smart_merge(0)
        self.assertEqual(populate_calls, [])
        self.assertEqual(len(app.edit_rows), 3)

    def test_obyg_wires_undo_merge_shortcuts_and_no_merge_button(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py", "ui/editor_panel.py")
        )
        for required in (
            "btn_undo",
            "btn_redo",
            "UNDO_ICON",
            "REDO_ICON",
            "<Control-z>",
            "<Control-y>",
            "<Control-Shift-Z>",
            "<Control-Up>",
            "<Control-Down>",
            "<Control-Delete>",
            "<Control-BackSpace>",
            "<Control-Left>",
            "<Control-Right>",
            "<BackSpace>",
            "<Delete>",
            "DRAG_THRESHOLD_PX",
            "_drag_indicator",
            "place_forget",
            "compute_drop_slot_from_y",
            "map_drop_slot_to_target_index",
        ):
            self.assertIn(required, src)
        self.assertNotIn("<Alt-Up>", src)
        self.assertNotIn("<Alt-Down>", src)
        self.assertNotIn("<Alt-Delete>", src)
        self.assertNotIn("btn_merge", src)
        self.assertNotIn("border_width=2", src)


class TestExportAndRegionOcrHelpers(unittest.TestCase):
    def test_build_default_export_path_and_format_chapter_export_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chap_dir = Path(tmp) / "Chap 15"
            chap_dir.mkdir()
            imgs = [chap_dir / "001.png", chap_dir / "002.png", chap_dir / "003.png"]
            default_path = build_default_export_path(imgs)
            self.assertEqual(default_path, chap_dir / "Chap 15.txt")

            root_drive_imgs = [Path("D:/001.png")]
            self.assertEqual(build_default_export_path(root_drive_imgs), Path("D:/chapter_ocr.txt"))

            exported = format_chapter_export_text(
                imgs,
                {
                    0: [{"id": 1, "text": "  Line 1  "}, {"id": 2, "text": ""}],
                    1: [],
                    2: [{"id": 1, "text": "Page 3"}],
                },
            )
            self.assertEqual(exported, "/001.png\nLine 1\n\n\n/002.png\n\n\n/003.png\nPage 3\n")

    def test_append_edit_items_filters_empty_and_returns_first_new_index(self) -> None:
        base = [{"id": 1, "text": "Existing"}]
        updated, first_idx = append_edit_items(base, ["  ", "New A", "New B\n"])
        self.assertEqual(first_idx, 1)
        self.assertEqual(
            updated,
            [{"id": 1, "text": "Existing"}, {"id": 2, "text": "New A"}, {"id": 3, "text": "New B"}],
        )
        same, empty_idx = append_edit_items(base, ["", "   "])
        self.assertEqual(empty_idx, -1)
        self.assertEqual(same, base)

        gapped = [{"id": 1, "text": "One"}, {"id": 3, "text": "Three"}]
        appended, gap_idx = append_edit_items(gapped, ["Four", "Five"])
        self.assertEqual(gap_idx, 2)
        self.assertEqual(
            appended,
            [
                {"id": 1, "text": "One"},
                {"id": 3, "text": "Three"},
                {"id": 4, "text": "Four"},
                {"id": 5, "text": "Five"},
            ],
        )

    def test_next_edit_item_id_and_sticky_no_end_to_end_sequence(self) -> None:
        self.assertEqual(next_edit_item_id([]), 1)
        self.assertEqual(next_edit_item_id([{"id": 1, "text": "a"}, {"id": 3, "text": "c"}]), 4)

        items = [
            {"id": 1, "text": "Line 1"},
            {"id": 2, "text": "Line 2"},
            {"id": 3, "text": "Line 3A Line 3B"},
        ]
        history = EditPageHistory(max_steps=50)

        # Move 3 up to front: [3, 1, 2]
        history.push(EditSnapshot.from_items(items, selected_row=2, cursor_pos=0))
        items, _ = reorder_edit_item(items, 2, 0)
        self.assertEqual([x["id"] for x in items], [3, 1, 2])

        # Delete 1: [3, 2]
        items.pop(1)
        self.assertEqual([x["id"] for x in items], [3, 2])

        # Add new line: [3, 2, 4]
        items.append({"id": next_edit_item_id(items), "text": "Line 4"})
        self.assertEqual([x["id"] for x in items], [3, 2, 4])

        # Split line 3: [3, 5, 2, 4]
        items, _ = split_edit_item_at_cursor(items, 0, len("Line 3A "))
        self.assertEqual([x["id"] for x in items], [3, 5, 2, 4])
        history.push(EditSnapshot.from_items(items, selected_row=1, cursor_pos=0))

        # Merge 2 into 5: [3, 5, 4]
        items, _, _ = merge_edit_items(items, 1)
        self.assertEqual([x["id"] for x in items], [3, 5, 4])
        history.push(EditSnapshot.from_items(items, selected_row=1, cursor_pos=0))

        # Undo/Redo preserves sticky IDs
        prev = history.undo()
        self.assertIsNotNone(prev)
        self.assertEqual([x["id"] for x in prev.to_items()], [3, 5, 2, 4])
        redone = history.redo()
        self.assertIsNotNone(redone)
        self.assertEqual([x["id"] for x in redone.to_items()], [3, 5, 4])

        # Export writes strictly in display order without No. prefixes
        exported = format_chapter_export_text([Path("001.png")], {0: items})
        self.assertEqual(exported, "/001.png\nLine 3A\nLine 3B Line 2\nLine 4\n")

    def test_map_canvas_rect_to_image_box_across_zoom_offset_and_bounds(self) -> None:
        # 50% zoom: displayed 500x400 for orig 1000x800, offset (20, 10)
        box = map_canvas_rect_to_image_box((120, 110, 220, 210), (20, 10), (500, 400), (1000, 800))
        self.assertEqual(box, (200, 200, 400, 400))

        # 150% zoom with reverse drag & out-of-bounds clamp
        box_rev = map_canvas_rect_to_image_box((900, 700, -10, -5), (0, 0), (1500, 1200), (1000, 800))
        self.assertEqual(box_rev, (0, 0, 600, 467))

        # Tiny < 4px selection returns None
        self.assertIsNone(map_canvas_rect_to_image_box((10, 10, 11, 11), (0, 0), (500, 400), (1000, 800)))

    def test_prepare_cropped_image_bytes_preserves_full_resolution(self) -> None:
        import io
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "hi_res.png"
            Image.new("RGB", (2000, 1500), color="white").save(img_path, format="PNG")
            raw_bytes, mime = prepare_cropped_image_bytes(img_path, (100, 200, 700, 600))
            self.assertEqual(mime, "image/png")
            with Image.open(io.BytesIO(raw_bytes)) as cropped:
                self.assertEqual(cropped.size, (600, 400))

    def test_app_wires_checkpoints_export_reocr_and_region_ocr(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py", "ui/preview_crop.py", "ui/editor_panel.py", "ui/ocr_workflow.py")
        )
        for required in (
            "CHECKPOINTS_DIR",
            "build_checkpoint_path",
            "clear_on_complete=False",
            "build_default_export_path",
            "format_chapter_export_text",
            "btn_save_draft",
            "btn_cancel_edit",
            "btn_reocr",
            "btn_reocr_menu",
            "btn_crop_ocr",
            "frame_crop_confirm",
            "canvasx",
            "canvasy",
            "\"Đang OCR...\"",
            "<Control-s>",
            "<Control-Shift-S>",
        ):
            self.assertIn(required, src)

        editor_src = (ROOT / "src" / "ObyG" / "ui" / "editor_panel.py").read_text(encoding="utf-8")
        populate_section = editor_src.split("def populate_edit_table", 1)[1].split("def add_row_ui", 1)[0]
        self.assertNotIn("self.model_options =", populate_section)
        self.assertNotIn("self.is_loading_models =", populate_section)

    def test_get_live_edit_items_preserves_sticky_row_ids(self) -> None:
        from ObyG import app as obyg_app

        class _FakeEntry:
            def __init__(self, value: str) -> None:
                self._value = value

            def get(self) -> str:
                return self._value

        class _DummyApp:
            current_img_index = 0
            ocr_results = {
                0: [
                    {"id": 3, "text": "old-3"},
                    {"id": 5, "text": "old-5"},
                    {"id": 4, "text": "old-4"},
                ]
            }
            edit_rows = [
                {"id": 3, "entry": _FakeEntry("Line 3")},
                {"entry": _FakeEntry("Line 5")},  # fallback to stored ocr_results id
                {"id": 4, "entry": _FakeEntry("Line 4")},
            ]

        live = obyg_app.ObyGApp._get_live_edit_items(_DummyApp())
        self.assertEqual(
            live,
            [
                {"id": 3, "text": "Line 3"},
                {"id": 5, "text": "Line 5"},
                {"id": 4, "text": "Line 4"},
            ],
        )

    def test_vietnamese_editor_font_is_segoe_ui(self) -> None:
        import inspect
        from ObyG.ui import editor_panel, theme

        self.assertEqual(theme.FONT_FAMILY_UI, "Segoe UI")
        self.assertEqual(theme.FONT_VI[0], "Segoe UI")
        self.assertEqual(theme.FONT_EDITOR[0], "Segoe UI")
        self.assertEqual(theme.FONT_JP, theme.FONT_EDITOR)
        add_row_src = inspect.getsource(editor_panel.EditorPanelMixin.add_row_ui)
        self.assertIn("font=FONT_EDITOR", add_row_src)

    def test_ctrl_row_shortcuts_bound_and_guarded(self) -> None:
        import inspect
        from ObyG.ui import editor_panel

        bind_src = inspect.getsource(editor_panel.EditorPanelMixin._bind_edit_shortcuts_to_widget)
        self.assertIn("<Control-Up>", bind_src)
        self.assertIn("<Control-Down>", bind_src)
        self.assertIn("<Control-Delete>", bind_src)
        self.assertIn("<Control-KP_Delete>", bind_src)
        self.assertIn("<Control-BackSpace>", bind_src)
        self.assertNotIn("<Alt-Up>", bind_src)
        self.assertNotIn("<Alt-Down>", bind_src)
        self.assertNotIn("<Alt-Delete>", bind_src)

        actions = []

        class _Dummy:
            is_edit_mode = False
            is_reocr_running = False

            def move_box_up(self) -> None:
                actions.append("up")

            def move_box_down(self) -> None:
                actions.append("down")

            def delete_box(self) -> None:
                actions.append("delete")

        dummy = _Dummy()
        self.assertIsNone(editor_panel.EditorPanelMixin._on_shortcut_move_up(dummy))
        self.assertIsNone(editor_panel.EditorPanelMixin._on_shortcut_move_down(dummy))
        self.assertIsNone(editor_panel.EditorPanelMixin._on_shortcut_delete_box(dummy))
        self.assertEqual(actions, [])

        dummy.is_edit_mode = True
        self.assertEqual(editor_panel.EditorPanelMixin._on_shortcut_move_up(dummy), "break")
        self.assertEqual(editor_panel.EditorPanelMixin._on_shortcut_move_down(dummy), "break")
        dummy.is_reocr_running = True
        self.assertIsNone(editor_panel.EditorPanelMixin._on_shortcut_delete_box(dummy))
        self.assertEqual(actions, ["up", "down"])

        dummy.is_reocr_running = False
        self.assertEqual(editor_panel.EditorPanelMixin._on_shortcut_delete_box(dummy), "break")
        self.assertEqual(actions, ["up", "down", "delete"])

    def test_ctrl_delete_resolves_focused_entry_and_blocks_smart_merge(self) -> None:
        from types import SimpleNamespace
        from ObyG.ui import editor_panel

        class _FakeInner:
            def __init__(self, text: str) -> None:
                self._text = text

            def selection_present(self) -> bool:
                return False

            def index(self, _where) -> int:
                return len(self._text)

        class _FakeEntry:
            def __init__(self, text: str) -> None:
                self._entry = _FakeInner(text)
                self._text = text

            def get(self) -> str:
                return self._text

        class _FakeHost:
            is_edit_mode = True
            is_reocr_running = False
            selected_row_index = -1

            def __init__(self) -> None:
                self.edit_rows = [
                    {"entry": _FakeEntry("first")},
                    {"entry": _FakeEntry("second")},
                    {"entry": _FakeEntry("third")},
                ]
                self.deleted_indices: list[int] = []
                self.merged_indices: list[int] = []

            def _resolve_row_index_from_widget(self, widget):
                return editor_panel.EditorPanelMixin._resolve_row_index_from_widget(self, widget)

            def _on_shortcut_delete_box(self, event=None, fallback_row=None):
                return editor_panel.EditorPanelMixin._on_shortcut_delete_box(
                    self, event=event, fallback_row=fallback_row
                )

            def delete_box(self) -> None:
                self.deleted_indices.append(self.selected_row_index)

            def _perform_smart_merge(self, target_index: int) -> None:
                self.merged_indices.append(target_index)

        host = _FakeHost()
        # Even with stale selected_row_index == -1, pressing Ctrl+Delete inside inner _entry deletes row 1
        res = editor_panel.EditorPanelMixin._on_shortcut_delete_box(
            host, event=SimpleNamespace(widget=host.edit_rows[1]["entry"]._entry)
        )
        self.assertEqual(res, "break")
        self.assertEqual(host.deleted_indices, [1])

        # Control+Delete routed via <Delete> with Control state bit (0x0004) must delete row, not smart-merge
        host.selected_row_index = 0
        res_ctrl_del = editor_panel.EditorPanelMixin.handle_smart_merge_delete(
            host, host.edit_rows[2], event=SimpleNamespace(widget=host.edit_rows[2]["entry"], state=0x0004)
        )
        self.assertEqual(res_ctrl_del, "break")
        self.assertEqual(host.deleted_indices, [1, 2])
        self.assertEqual(host.merged_indices, [])

        # Plain Delete (state=0) at end of row 0 keeps Smart Merge behavior
        res_plain_del = editor_panel.EditorPanelMixin.handle_smart_merge_delete(
            host, host.edit_rows[0], event=SimpleNamespace(widget=host.edit_rows[0]["entry"]._entry, state=0)
        )
        self.assertEqual(res_plain_del, "break")
        self.assertEqual(host.merged_indices, [0])

    def test_ctrl_delete_consecutive_and_undo_restores_rows(self) -> None:
        from types import SimpleNamespace
        from ObyG.core.editor_state import EditPageHistory, EditSnapshot
        from ObyG.ui import editor_panel

        class _FakeFrame:
            def __init__(self) -> None:
                self.destroyed = False

            def destroy(self) -> None:
                self.destroyed = True

            def configure(self, **_kwargs) -> None:
                pass

        class _FakeEntry:
            def __init__(self, text: str) -> None:
                self._text = text
                self._entry = self

            def get(self) -> str:
                return self._text

        class _Host:
            is_edit_mode = True
            is_reocr_running = False
            current_img_index = 0
            selected_row_index = -1

            def __init__(self) -> None:
                self.ocr_results = {
                    0: [
                        {"id": 1, "text": "one"},
                        {"id": 2, "text": "two"},
                        {"id": 3, "text": "three"},
                    ]
                }
                history = EditPageHistory()
                history.reset(EditSnapshot.from_items(self.ocr_results[0]))
                self.edit_histories = {0: history}
                self.edit_rows = [
                    {"id": item["id"], "frame": _FakeFrame(), "entry": _FakeEntry(item["text"])}
                    for item in self.ocr_results[0]
                ]

            def _flush_typing_snapshot(self) -> None:
                pass

            def save_current_edit_text(self) -> None:
                pass

            def _update_undo_redo_buttons(self) -> None:
                pass

            def select_row(self, index: int, cursor_to_start: bool = False, cursor_pos=None) -> None:
                self.selected_row_index = index

            def _record_structural_snapshot(self) -> None:
                self.edit_histories[0].push(
                    EditSnapshot.from_items(self.ocr_results[0], selected_row=self.selected_row_index)
                )

            def _resolve_row_index_from_widget(self, widget):
                return editor_panel.EditorPanelMixin._resolve_row_index_from_widget(self, widget)

            def delete_box(self) -> None:
                editor_panel.EditorPanelMixin.delete_box(self)

        host = _Host()
        # Delete middle row (idx 1) -> auto-selects next row (idx 1, "three")
        self.assertEqual(
            editor_panel.EditorPanelMixin._on_shortcut_delete_box(
                host, event=SimpleNamespace(widget=host.edit_rows[1]["entry"]._entry)
            ),
            "break",
        )
        self.assertEqual([r["text"] for r in host.ocr_results[0]], ["one", "three"])
        self.assertEqual(host.selected_row_index, 1)

        # Consecutive Ctrl+Delete deletes last row (idx 1, "three") -> selects previous row (idx 0, "one")
        self.assertEqual(
            editor_panel.EditorPanelMixin._on_shortcut_delete_box(
                host, event=SimpleNamespace(widget=host.edit_rows[1]["entry"]._entry)
            ),
            "break",
        )
        self.assertEqual([r["text"] for r in host.ocr_results[0]], ["one"])
        self.assertEqual(host.selected_row_index, 0)

        # Undo restores deleted rows in reverse order
        restored = host.edit_histories[0].undo()
        self.assertIsNotNone(restored)
        self.assertEqual([r["text"] for r in restored.to_items()], ["one", "three"])
        restored2 = host.edit_histories[0].undo()
        self.assertIsNotNone(restored2)
        self.assertEqual([r["text"] for r in restored2.to_items()], ["one", "two", "three"])

        # Deleting the only remaining row clears selection cleanly
        self.assertEqual(
            editor_panel.EditorPanelMixin._on_shortcut_delete_box(
                host, event=SimpleNamespace(widget=host.edit_rows[0]["entry"]._entry)
            ),
            "break",
        )
        self.assertEqual(host.ocr_results[0], [])
        self.assertEqual(host.selected_row_index, -1)

    def test_ctrl_backspace_deletes_row_and_plain_backspace_smart_merges(self) -> None:
        from types import SimpleNamespace
        from ObyG.ui import editor_panel

        class _FakeInner:
            def __init__(self, cursor_pos: int) -> None:
                self._cursor_pos = cursor_pos

            def selection_present(self) -> bool:
                return False

            def index(self, _where) -> int:
                return self._cursor_pos

        class _FakeEntry:
            def __init__(self, text: str, cursor_pos: int) -> None:
                self._entry = _FakeInner(cursor_pos)
                self._text = text

            def get(self) -> str:
                return self._text

        class _Host:
            is_edit_mode = True
            is_reocr_running = False
            selected_row_index = 0

            def __init__(self) -> None:
                self.edit_rows = [
                    {"entry": _FakeEntry("first", 0)},
                    {"entry": _FakeEntry("second", 0)},
                ]
                self.deleted_indices: list[int] = []
                self.merged_indices: list[int] = []

            def _on_shortcut_delete_box(self, event=None, fallback_row=None):
                return editor_panel.EditorPanelMixin._on_shortcut_delete_box(
                    self, event=event, fallback_row=fallback_row
                )

            def delete_box(self) -> None:
                self.deleted_indices.append(self.selected_row_index)

            def _perform_smart_merge(self, target_index: int) -> None:
                self.merged_indices.append(target_index)

        host = _Host()
        # Ctrl+Backspace at cursor 0 on row 1 deletes row 1 instead of smart-merging into row 0
        res_ctrl_bs = editor_panel.EditorPanelMixin.handle_smart_merge_backspace(
            host, host.edit_rows[1], event=SimpleNamespace(widget=host.edit_rows[1]["entry"]._entry, state=0x0004)
        )
        self.assertEqual(res_ctrl_bs, "break")
        self.assertEqual(host.deleted_indices, [1])
        self.assertEqual(host.merged_indices, [])

        # Plain Backspace (state=0) at cursor 0 on row 1 preserves Smart Merge into row 0
        res_plain_bs = editor_panel.EditorPanelMixin.handle_smart_merge_backspace(
            host, host.edit_rows[1], event=SimpleNamespace(widget=host.edit_rows[1]["entry"]._entry, state=0)
        )
        self.assertEqual(res_plain_bs, "break")
        self.assertEqual(host.merged_indices, [0])

    def test_reocr_blocks_shortcuts_and_empty_delete_or_undo_refreshes_ruby(self) -> None:
        from ObyG.ui import editor_panel

        calls: list[str] = []
        app = editor_panel.EditorPanelMixin()
        app.is_edit_mode = True
        app.is_reocr_running = True
        app.undo_edit = lambda: calls.append("undo")
        app.redo_edit = lambda: calls.append("redo")
        app.move_box_up = lambda: calls.append("up")
        app.move_box_down = lambda: calls.append("down")

        self.assertEqual(app._on_shortcut_undo(), "break")
        self.assertEqual(app._on_shortcut_redo(), "break")
        self.assertEqual(app._on_shortcut_move_up(), "break")
        self.assertEqual(app._on_shortcut_move_down(), "break")
        self.assertEqual(calls, [])

        ruby_refreshes: list[int] = []
        app2, _ = TestEditorHandlersAndBindings()._make_headless_editor(["Only row"])
        app2.refresh_ruby_view = lambda: ruby_refreshes.append(1)
        app2.select_row(0)
        app2.delete_box()
        self.assertEqual(app2.edit_rows, [])
        self.assertEqual(len(ruby_refreshes), 1)

        app2._apply_snapshot(EditSnapshot.from_items([], selected_row=-1, cursor_pos=0))
        self.assertEqual(len(ruby_refreshes), 2)

    def test_show_context_menu_always_calls_grab_release(self) -> None:
        from ObyG.ui import editor_panel

        events: list[str] = []

        class _FakeMenu:
            def __init__(self, *_a, **_kw) -> None:
                pass

            def add_command(self, **_kw) -> None:
                pass

            def tk_popup(self, _x: int, _y: int) -> None:
                events.append("popup")

            def grab_release(self) -> None:
                events.append("grab_release")

        host = editor_panel.EditorPanelMixin()
        with (
            patch("ObyG.ui.editor_panel.tk.Menu", _FakeMenu),
            patch("ObyG.ui.editor_panel.menu_style", return_value={}),
        ):
            host.show_context_menu(SimpleNamespace(x_root=10, y_root=20), SimpleNamespace(_entry=None))

        self.assertEqual(events, ["popup", "grab_release"])


if __name__ == "__main__":
    unittest.main()
