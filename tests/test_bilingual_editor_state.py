"""Unit tests for paired 1-1 JP/VI editor state, Undo/Redo, and checkpoint round-trip."""

from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from ObyG.workspace.checkpoints import load_checkpoint, save_checkpoint
from ObyG.editor.state import (
    EditPageHistory,
    EditSnapshot,
    merge_edit_items,
    move_edit_item,
    renumber_edit_items,
    reorder_edit_item,
    split_edit_item_at_cursor,
)


class TestBilingualEditorState(unittest.TestCase):
    def test_renumber_preserves_vi_text_and_omits_empty(self) -> None:
        items = [
            {"id": 9, "text": "おはよう", "vi_text": "Chào buổi sáng", "box_2d": [10, 20, 30, 40]},
            {"id": 12, "text": "うん", "vi_text": ""},
        ]
        renumbered = renumber_edit_items(items)
        self.assertEqual(renumbered[0], {"id": 1, "text": "おはよう", "box_2d": [10, 20, 30, 40], "vi_text": "Chào buổi sáng"})
        self.assertEqual(renumbered[1], {"id": 2, "text": "うん"})
        self.assertNotIn("vi_text", renumbered[1])

    def test_split_on_jp_or_vi_creates_empty_counterpart(self) -> None:
        items = [{"id": 1, "text": "こんにちは 世界", "vi_text": "Xin chào thế giới"}]

        split_jp, new_idx = split_edit_item_at_cursor(items, 0, 5, field="text")
        self.assertEqual(new_idx, 1)
        self.assertEqual(split_jp[0]["text"], "こんにちは")
        self.assertEqual(split_jp[0]["vi_text"], "Xin chào thế giới")
        self.assertEqual(split_jp[1]["text"], "世界")
        self.assertNotIn("vi_text", split_jp[1])

        split_vi, new_idx_vi = split_edit_item_at_cursor(items, 0, 8, field="vi_text")
        self.assertEqual(new_idx_vi, 1)
        self.assertEqual(split_vi[0]["text"], "こんにちは 世界")
        self.assertEqual(split_vi[0]["vi_text"], "Xin chào")
        self.assertEqual(split_vi[1]["text"], "")
        self.assertEqual(split_vi[1]["vi_text"], "thế giới")

    def test_merge_move_and_reorder_keep_pairs_together(self) -> None:
        items = [
            {"id": 1, "text": "行く", "vi_text": "Đi"},
            {"id": 2, "text": "よ", "vi_text": "nào"},
            {"id": 3, "text": "待って", "vi_text": "Đợi đã"},
        ]
        moved, idx = move_edit_item(items, 2, -1)
        self.assertEqual(idx, 1)
        self.assertEqual([x["vi_text"] for x in moved], ["Đi", "Đợi đã", "nào"])

        reordered, r_idx = reorder_edit_item(moved, 0, 2)
        self.assertEqual(r_idx, 2)
        self.assertEqual([x["text"] for x in reordered], ["待って", "よ", "行く"])
        self.assertEqual([x["vi_text"] for x in reordered], ["Đợi đã", "nào", "Đi"])

        merged, m_idx, _ = merge_edit_items(items, 0)
        self.assertEqual(m_idx, 0)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "行くよ")
        self.assertEqual(merged[0]["vi_text"], "Đi nào")

    def test_history_undo_redo_restores_vi_text_and_selected_field(self) -> None:
        history = EditPageHistory()
        s0 = EditSnapshot.from_items([{"id": 1, "text": "A", "vi_text": "Một"}], selected_row=0, cursor_pos=1, selected_field="vi_text")
        s1 = EditSnapshot.from_items([{"id": 1, "text": "A", "vi_text": "Một hai"}], selected_row=0, cursor_pos=7, selected_field="vi_text")
        history.reset(s0)
        self.assertTrue(history.push(s1))

        undone = history.undo()
        self.assertIsNotNone(undone)
        self.assertEqual(undone.selected_field, "vi_text")
        self.assertEqual(undone.to_items()[0]["vi_text"], "Một")

        redone = history.redo()
        self.assertIsNotNone(redone)
        self.assertEqual(redone.to_items()[0]["vi_text"], "Một hai")

    def test_checkpoint_roundtrip_preserves_vi_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp) / "cp.json"
            pages = {
                "001.png": [
                    {"id": 1, "text": "やあ", "vi_text": "Chào", "box_2d": [1, 2, 3, 4]},
                    {"id": 2, "text": "はい"},
                ]
            }
            self.assertTrue(save_checkpoint(cp, pages))
            loaded = load_checkpoint(cp)
            self.assertEqual(loaded.pages["001.png"][0]["vi_text"], "Chào")
            self.assertNotIn("vi_text", loaded.pages["001.png"][1])


if __name__ == "__main__":
    unittest.main()
