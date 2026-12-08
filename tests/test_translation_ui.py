"""Headless UI tests for 3 Vietnamese view modes, JP/VI toggle, Ctrl+T, ruby hiding, and config persistence."""

from __future__ import annotations

import tempfile
from pathlib import Path
import tkinter as tk
import unittest

from ObyG.core.config import (
    AppConfig,
    TRANSLATION_VIEW_INTERLEAVED,
    TRANSLATION_VIEW_SPLIT3,
    TRANSLATION_VIEW_TOGGLE,
    load_config,
    save_config,
)
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.ruby_view import RubyViewMixin


class _FakeWidget:
    def __init__(self, initial: str = "") -> None:
        self._text = initial
        self._mapped = True
        self._cfg: dict = {}

    def get(self) -> str:
        return self._text

    def delete(self, start, end=None) -> None:
        if start == 0 and end == tk.END:
            self._text = ""

    def insert(self, _idx, text: str) -> None:
        self._text += text

    def configure(self, **kwargs) -> None:
        self._cfg.update(kwargs)

    def pack(self, **_kwargs) -> None:
        self._mapped = True

    def pack_forget(self) -> None:
        self._mapped = False

    def grid(self, **_kwargs) -> None:
        self._mapped = True

    def grid_forget(self) -> None:
        self._mapped = False

    def winfo_ismapped(self) -> bool:
        return self._mapped

    def set(self, val: str) -> None:
        self._text = val

    def destroy(self) -> None:
        pass


class _DummyBilingualEditor(EditorPanelMixin, RubyViewMixin):
    def __init__(self) -> None:
        self.is_edit_mode = True
        self.is_reocr_running = False
        self.is_translating = False
        self.current_img_index = 0
        self.selected_row_index = 0
        self.selected_field = "vi_text"
        self.translation_view_mode = TRANSLATION_VIEW_TOGGLE
        self.show_vi_in_toggle = True
        self.ruby_wanted = False
        self.ruby_view_visible = False
        self.edit_histories = {}
        self.ocr_results = {
            0: [{"id": 1, "text": "漢字《かんじ》", "vi_text": "Chữ Hán"}]
        }
        self.btn_ruby = _FakeWidget()
        self.btn_toggle_lang = _FakeWidget()
        self.seg_trans_view = _FakeWidget("Đổi JP/VI")
        self.lbl_col_text = _FakeWidget("Tiếng Việt")
        self.lbl_col_vi = _FakeWidget("Tiếng Việt")
        self.lbl_reocr_status = _FakeWidget()
        self.frame_header = type("FH", (), {"grid_columnconfigure": lambda *a, **kw: None})()
        self.saved_count = 0
        self.populated_modes: list[str] = []
        self.edit_rows = [
            {
                "id": 1,
                "frame": _FakeWidget(),
                "lbl": _FakeWidget("1"),
                "entry": _FakeWidget("Chữ Hán"),
                "jp_entry": None,
                "vi_entry": None,
                "jp_text": "漢字",
                "vi_text": "Chữ Hán",
                "box_2d": None,
            }
        ]
        self.edit_rows[0]["vi_entry"] = self.edit_rows[0]["entry"]

    def _flush_typing_snapshot(self) -> None:
        pass

    def save_settings(self) -> None:
        self.saved_count += 1

    def populate_edit_table(self, _idx: int, select_default: bool = True) -> None:
        self.populated_modes.append(self.translation_view_mode)

    def select_row(self, idx: int, **_kw) -> None:
        self.selected_row_index = idx


class TestTranslationUiModes(unittest.TestCase):
    def test_toggle_jp_vi_preserves_edits_and_hides_ruby_on_pure_vi(self) -> None:
        host = _DummyBilingualEditor()
        host._sync_ruby_view()
        self.assertFalse(host.btn_ruby.winfo_ismapped())

        # Edit Vietnamese text before toggling
        host.edit_rows[0]["entry"].delete(0, tk.END)
        host.edit_rows[0]["entry"].insert(0, "Chữ Hán đã sửa")

        res = host._on_shortcut_toggle_lang()
        self.assertEqual(res, "break")
        self.assertFalse(host.show_vi_in_toggle)
        self.assertEqual(host.ocr_results[0][0]["vi_text"], "Chữ Hán đã sửa")
        self.assertEqual(host.edit_rows[0]["entry"].get(), "漢字")
        self.assertTrue(host.btn_ruby.winfo_ismapped())

        # Toggle back to Vietnamese
        host.toggle_translation_language()
        self.assertTrue(host.show_vi_in_toggle)
        self.assertEqual(host.edit_rows[0]["entry"].get(), "Chữ Hán đã sửa")
        self.assertFalse(host.btn_ruby.winfo_ismapped())

    def test_switch_between_3_view_modes_and_persist(self) -> None:
        host = _DummyBilingualEditor()
        host.on_translation_view_selected("3 cột")
        self.assertEqual(host.translation_view_mode, TRANSLATION_VIEW_SPLIT3)
        self.assertFalse(host.btn_toggle_lang.winfo_ismapped())
        self.assertEqual(host.saved_count, 1)

        host.on_translation_view_selected("So le")
        self.assertEqual(host.translation_view_mode, TRANSLATION_VIEW_INTERLEAVED)
        self.assertEqual(host.saved_count, 2)

        host.on_translation_view_selected("Đổi JP/VI")
        self.assertEqual(host.translation_view_mode, TRANSLATION_VIEW_TOGGLE)
        self.assertTrue(host.btn_toggle_lang.winfo_ismapped())

    def test_config_persists_translation_view_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = AppConfig(translation_view_mode=TRANSLATION_VIEW_SPLIT3)
            self.assertTrue(save_config(cfg_file, cfg))
            loaded = load_config(cfg_file)
            self.assertEqual(loaded.translation_view_mode, TRANSLATION_VIEW_SPLIT3)


if __name__ == "__main__":
    unittest.main()
