"""Unit tests for paired 1-1 JP/VI editor state, Undo/Redo, and checkpoint round-trip."""

from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from ObyG.workspace.checkpoints import load_checkpoint, save_checkpoint
from ObyG.editor.state import (
    EditPageHistory,
    EditSnapshot,
    renumber_edit_items,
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
