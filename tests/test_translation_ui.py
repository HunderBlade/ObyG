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
from ObyG.ui.ruby_view import RubyViewMixin, _clip_text_to_width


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
        self.ocr_results[0] = self._take_furigana(0, self.ocr_results[0])
        self.ruby_canvas = type("RC", (), {"canvasy": lambda _s, y: y})()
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
        item = self.ocr_results[self.current_img_index][0]
        jp_txt = str(item.get("text", ""))
        vi_txt = str(item.get("vi_text", ""))
        row = self.edit_rows[0]
        row["jp_text"] = jp_txt
        row["vi_text"] = vi_txt
        if self.translation_view_mode in (TRANSLATION_VIEW_SPLIT3, TRANSLATION_VIEW_INTERLEAVED):
            row["jp_entry"] = _FakeWidget(jp_txt)
            row["vi_entry"] = _FakeWidget(vi_txt)
            row["entry"] = row["jp_entry"]
        elif self.show_vi_in_toggle:
            row["entry"] = _FakeWidget(vi_txt)
            row["jp_entry"] = None
            row["vi_entry"] = row["entry"]
        else:
            row["entry"] = _FakeWidget(jp_txt)
            row["jp_entry"] = row["entry"]
            row["vi_entry"] = None

    def select_row(self, idx: int, **_kw) -> None:
        self.selected_row_index = idx

    def _show_ruby_view(self) -> None:
        self.ruby_view_visible = True

    def _hide_ruby_view(self) -> None:
        self.ruby_view_visible = False

    def refresh_ruby_view(self) -> None:
        pass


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

    def test_ruby_enabled_and_toggleable_in_split3_and_interleaved(self) -> None:
        for mode_label, mode_key in (("3 cột", TRANSLATION_VIEW_SPLIT3), ("So le", TRANSLATION_VIEW_INTERLEAVED)):
            with self.subTest(mode=mode_key):
                host = _DummyBilingualEditor()
                host.on_translation_view_selected(mode_label)
                self.assertTrue(host.btn_ruby.winfo_ismapped())
                self.assertEqual(host.btn_ruby._cfg.get("state"), "normal")

                host.toggle_ruby_view()
                self.assertTrue(host.ruby_wanted)
                self.assertTrue(host.ruby_view_visible)

                host.toggle_ruby_view()
                self.assertFalse(host.ruby_wanted)
                self.assertFalse(host.ruby_view_visible)

    def test_ruby_wanted_preserved_across_views_and_hidden_only_in_pure_vi(self) -> None:
        host = _DummyBilingualEditor()
        host.on_translation_view_selected("3 cột")
        host.toggle_ruby_view()
        self.assertTrue(host.ruby_wanted)
        self.assertTrue(host.ruby_view_visible)

        host.on_translation_view_selected("So le")
        self.assertTrue(host.ruby_wanted)
        self.assertTrue(host.ruby_view_visible)

        # Switch to toggle mode (pure VI because show_vi_in_toggle=True)
        host.on_translation_view_selected("Đổi JP/VI")
        self.assertTrue(host.ruby_wanted)
        self.assertFalse(host.ruby_view_visible)
        self.assertFalse(host.btn_ruby.winfo_ismapped())

        # Toggle to JP in toggle mode -> ruby view comes back
        host.toggle_translation_language()
        self.assertFalse(host.show_vi_in_toggle)
        self.assertTrue(host.btn_ruby.winfo_ismapped())
        self.assertTrue(host.ruby_view_visible)

    def test_ruby_double_click_targets_vi_or_jp_field(self) -> None:
        host = _DummyBilingualEditor()
        host.on_translation_view_selected("3 cột")
        host.toggle_ruby_view()
        host._ruby_rows = [(10.0, 50.0)]
        host._ruby_numbers = [(0.0, 10.0, 40.0, 50.0)]
        host._ruby_vi_boxes = [(0, (250.0, 10.0, 450.0, 50.0))]

        # Double-click inside VI box
        vi_evt = type("E", (), {"x": 300, "y": 25})()
        host._on_ruby_double_click(vi_evt)
        self.assertEqual(host.selected_field, "vi_text")
        self.assertFalse(host.ruby_wanted)
        self.assertFalse(host.ruby_view_visible)

        # Re-enable ruby view and double-click inside JP area
        host.toggle_ruby_view()
        jp_evt = type("E", (), {"x": 100, "y": 25})()
        host._on_ruby_double_click(jp_evt)
        self.assertEqual(host.selected_field, "text")
        self.assertFalse(host.ruby_wanted)
        self.assertFalse(host.ruby_view_visible)

    def test_clip_text_to_width(self) -> None:
        measure = lambda s: len(s) * 10
        self.assertEqual(_clip_text_to_width("abcdef", 100, measure), "abcdef")
        self.assertEqual(_clip_text_to_width("abcdef", 35, measure), "abc")
        self.assertEqual(_clip_text_to_width("abcdef", 0, measure), "")
        self.assertEqual(_clip_text_to_width("", 50, measure), "")

    def test_toggle_ruby_noop_while_translating(self) -> None:
        host = _DummyBilingualEditor()
        host.on_translation_view_selected("3 cột")
        host.is_translating = True
        host._sync_ruby_view()
        self.assertEqual(host.btn_ruby._cfg.get("state"), "disabled")
        host.toggle_ruby_view()
        self.assertFalse(host.ruby_wanted)
        self.assertFalse(host.ruby_view_visible)


if __name__ == "__main__":
    unittest.main()
