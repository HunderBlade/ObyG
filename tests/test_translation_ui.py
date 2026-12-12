"""Headless UI tests for 3 Vietnamese view modes, JP/VI toggle, Ctrl+T, ruby hiding, and config persistence."""

from __future__ import annotations

import tempfile
from pathlib import Path
import tkinter as tk
import unittest

from ObyG.core.config import (
    AppConfig,
    DEFAULT_TRANSLATION_MODE,
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_VI,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
    TRANSLATION_MODE_NONE,
    TRANSLATION_VIEW_INTERLEAVED,
    TRANSLATION_VIEW_SPLIT3,
    TRANSLATION_VIEW_TOGGLE,
    load_config,
    normalize_translation_mode,
    save_config,
)
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.ruby_view import RubyViewMixin, _clip_text_to_width
from ObyG.ui.theme import BTN_IDLE, BTN_PRIMARY, TEXT_MUTED
from ObyG.ui.translation_workflow import TranslationWorkflowMixin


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

    def test_config_persists_and_normalizes_translation_mode(self) -> None:
        self.assertEqual(normalize_translation_mode(None), DEFAULT_TRANSLATION_MODE)
        self.assertEqual(DEFAULT_TRANSLATION_MODE, TRANSLATION_MODE_AFTER)
        self.assertEqual(normalize_translation_mode("Không dịch"), TRANSLATION_MODE_AFTER)
        self.assertEqual(normalize_translation_mode("none"), TRANSLATION_MODE_AFTER)
        self.assertEqual(normalize_translation_mode("Dịch sau"), TRANSLATION_MODE_AFTER)
        self.assertEqual(normalize_translation_mode("Dịch trước"), TRANSLATION_MODE_BEFORE)
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = AppConfig(translation_mode=TRANSLATION_MODE_BEFORE)
            self.assertTrue(save_config(cfg_file, cfg))
            loaded = load_config(cfg_file)
            self.assertEqual(loaded.translation_mode, TRANSLATION_MODE_BEFORE)

    def test_maybe_prompt_and_translate_routes_by_mode_without_popup(self) -> None:
        class _PromptHost(TranslationWorkflowMixin):
            def __init__(self, mode_label: str, prompt_label: str = "Manga (JP / EN)") -> None:
                self.combo_translation_mode = _FakeWidget(mode_label)
                self.combo_prompt_mode = _FakeWidget(prompt_label)
                self.ocr_results = {0: [{"id": 1, "text": "日本語"}]}
                self.started_translate = False
                self.entered_edit = False

            def start_post_ocr_translation(self) -> None:
                self.started_translate = True

            def enter_edit_mode(self, just_translated: bool = False) -> None:
                self.entered_edit = True

        h_before = _PromptHost("Dịch trước")
        h_before._maybe_prompt_and_translate()
        self.assertTrue(h_before.started_translate)
        self.assertFalse(h_before.entered_edit)

        h_after = _PromptHost("Dịch sau")
        h_after._maybe_prompt_and_translate()
        self.assertFalse(h_after.started_translate)
        self.assertTrue(h_after.entered_edit)

        h_vi_prompt = _PromptHost("Dịch trước", prompt_label="Manga Tiếng Việt (VI)")
        h_vi_prompt._maybe_prompt_and_translate()
        self.assertFalse(h_vi_prompt.started_translate)
        self.assertTrue(h_vi_prompt.entered_edit)

    def test_edit_mode_controls_by_translation_mode(self) -> None:
        host = _DummyBilingualEditor()
        host.frame_trans_bar = _FakeWidget()
        host.frame_header = _FakeWidget()
        host.btn_translate = _FakeWidget()
        host.btn_translate_menu = _FakeWidget()
        host.lbl_reocr_status = _FakeWidget()

        # 1. 'none': hides trans bar & translate buttons, forces single-column JP, Ctrl+T no-op
        host.combo_prompt_mode = _FakeWidget("Manga Tiếng Việt (VI)")
        host.translation_view_mode = TRANSLATION_VIEW_SPLIT3
        host.show_vi_in_toggle = True
        host._apply_translation_view_layout(repopulate=False)
        self.assertFalse(host.frame_trans_bar.winfo_ismapped())
        self.assertFalse(host.btn_translate.winfo_ismapped())
        self.assertFalse(host.btn_translate_menu.winfo_ismapped())
        self.assertEqual(host._effective_translation_view_mode(), TRANSLATION_VIEW_TOGGLE)
        self.assertEqual(host._on_shortcut_toggle_lang(), "break")
        self.assertTrue(host.show_vi_in_toggle)  # unchanged because toggle is disabled

        # 2. 'after' before translating: shows trans bar + prominent 'Dịch toàn bộ' button
        host.__dict__.pop("combo_prompt_mode", None)
        host.translation_mode = TRANSLATION_MODE_AFTER
        host.ocr_results = {0: [{"id": 1, "text": "漢字"}]}
        host._apply_translation_view_layout(repopulate=False)
        self.assertTrue(host.frame_trans_bar.winfo_ismapped())
        self.assertTrue(host.btn_translate.winfo_ismapped())
        self.assertTrue(host.btn_translate_menu.winfo_ismapped())
        self.assertEqual(host.btn_translate._cfg.get("text"), "Dịch toàn bộ")
        self.assertEqual(host.btn_translate._cfg.get("fg_color"), BTN_PRIMARY)

        # 3. 'after' after translating: switches back to normal 'Dịch' button
        host.ocr_results = {0: [{"id": 1, "text": "漢字", "vi_text": "Chữ Hán"}]}
        host._apply_translation_view_layout(repopulate=False)
        self.assertEqual(host.btn_translate._cfg.get("text"), "Dịch")
        self.assertEqual(host.btn_translate._cfg.get("fg_color"), BTN_IDLE)

    def test_persist_translation_checkpoint_preserves_furigana(self) -> None:
        from unittest.mock import patch

        host = _DummyBilingualEditor()
        host.log = lambda *_a: None
        host.image_files = [Path("01.png")]
        host.active_checkpoint_file = Path("dummy_cp.json")
        host.ocr_results[0][0]["vi_text"] = "Chữ Hán"
        saved_payloads: list[dict] = []

        with (
            patch("ObyG.ui.translation_workflow.build_page_checkpoint_keys", return_value=["01.png"]),
            patch(
                "ObyG.ui.translation_workflow.save_checkpoint",
                side_effect=lambda _f, p, **_kw: saved_payloads.append(p),
            ),
        ):
            TranslationWorkflowMixin._persist_translation_checkpoint(host)

        self.assertEqual(len(saved_payloads), 1)
        self.assertEqual(saved_payloads[0]["01.png"][0]["text"], "漢字《かんじ》")
        self.assertEqual(saved_payloads[0]["01.png"][0]["vi_text"], "Chữ Hán")

    def test_ruby_tooltip_explains_disabled_reason(self) -> None:
        host = _DummyBilingualEditor()
        host._tip_ruby = type("Tip", (), {"text": ""})()
        host.combo_prompt_mode = _FakeWidget("Manga Tiếng Việt (VI)")
        host._sync_ruby_view()
        self.assertEqual(host._tip_ruby.text, "Bật/tắt hiển thị furigana")

        host.ocr_results[0][0]["text"] = "かな"
        host.__dict__.pop("page_ruby", None)
        host._sync_ruby_view()
        self.assertEqual(host._tip_ruby.text, "Trang này không có furigana")

    def test_plain_ocr_fallback_keeps_ruby_prompt(self) -> None:
        from unittest.mock import patch
        from ObyG.core.config import RuntimeBatchConfig
        from ObyG.core.prompts import REGION_RUBY_PROMPT
        from ObyG.ui.ocr_workflow import OcrWorkflowMixin

        host = OcrWorkflowMixin()
        cfg = RuntimeBatchConfig(
            api_key="k",
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            num_threads=1,
            prompt_mode=PROMPT_MODE_MANGA_JP_EN,
        )
        with (
            patch("ObyG.ui.ocr_workflow.build_request", return_value=None),
            patch("ObyG.ui.ocr_workflow.prepare_image_bytes", return_value=(b"img", "image/png")),
        ):
            contents, _schema, _parse = host._prepare_page_request(Path("p1.png"), cfg)

        self.assertIn(REGION_RUBY_PROMPT, contents[1])

    def test_toggle_ruby_without_furigana_stays_hoverable_and_shows_status(self) -> None:
        host = _DummyBilingualEditor()
        host.combo_prompt_mode = _FakeWidget("Manga Tiếng Việt (VI)")
        host.ocr_results[0][0]["text"] = "かな"
        host.__dict__.pop("page_ruby", None)
        host._sync_ruby_view()

        # Hoverable/clickable even when page has no furigana
        self.assertEqual(host.btn_ruby._cfg.get("state"), "normal")
        self.assertEqual(host.btn_ruby._cfg.get("text_color"), TEXT_MUTED)

        host.toggle_ruby_view()
        self.assertFalse(host.ruby_view_visible)
        self.assertEqual(host.lbl_reocr_status._cfg.get("text"), "Trang này không có furigana")

        # Only disabled when busy (e.g. translating)
        host.is_translating = True
        host._sync_ruby_view()
        self.assertEqual(host.btn_ruby._cfg.get("state"), "disabled")

    def test_reocr_busy_false_resyncs_ruby_button(self) -> None:
        from ObyG.ui.ocr_workflow import OcrWorkflowMixin

        host = _DummyBilingualEditor()
        host.combo_prompt_mode = _FakeWidget("Manga Tiếng Việt (VI)")
        host.image_files = [Path("p1.png")]
        host._update_undo_redo_buttons = lambda: None
        host.btn_undo = _FakeWidget()
        host.btn_redo = _FakeWidget()

        OcrWorkflowMixin._set_reocr_busy(host, True)
        self.assertEqual(host.btn_ruby._cfg.get("state"), "disabled")

        OcrWorkflowMixin._set_reocr_busy(host, False)
        self.assertEqual(host.btn_ruby._cfg.get("state"), "normal")


if __name__ == "__main__":
    unittest.main()
