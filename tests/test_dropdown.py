"""Unit tests for unified ModernPopupMenu, drill-down menus, and popup geometry."""

from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ObyG.core.gemini_client import ModelOption
from ObyG.ui.dropdown import (
    MenuAction,
    MenuDrilldown,
    MenuSection,
    MenuSeparator,
    ModernOptionMenu,
    compute_popup_geometry,
)
from ObyG.ui.ocr_workflow import OcrWorkflowMixin
from ObyG.ui.ruby_view import RubyViewMixin
from ObyG.ui.translation_workflow import TranslationWorkflowMixin


class TestPopupGeometry(unittest.TestCase):
    def test_places_below_anchor_when_space_permits(self) -> None:
        x, y = compute_popup_geometry(
            anchor_x=100,
            anchor_y=200,
            anchor_w=160,
            anchor_h=32,
            popup_w=200,
            popup_h=150,
            screen_w=1920,
            screen_h=1080,
        )
        self.assertEqual((x, y), (100, 236))

    def test_flips_above_anchor_when_near_bottom_edge(self) -> None:
        x, y = compute_popup_geometry(
            anchor_x=100,
            anchor_y=960,
            anchor_w=160,
            anchor_h=32,
            popup_w=200,
            popup_h=150,
            screen_w=1920,
            screen_h=1080,
        )
        self.assertEqual((x, y), (100, 806))

    def test_clamps_horizontal_edges_and_supports_align_right(self) -> None:
        x_right, _ = compute_popup_geometry(
            anchor_x=1850,
            anchor_y=100,
            anchor_w=50,
            anchor_h=30,
            popup_w=220,
            popup_h=100,
            screen_w=1920,
            screen_h=1080,
        )
        self.assertEqual(x_right, 1692)

        x_aligned, _ = compute_popup_geometry(
            anchor_x=400,
            anchor_y=100,
            anchor_w=100,
            anchor_h=30,
            popup_w=220,
            popup_h=100,
            screen_w=1920,
            screen_h=1080,
            align_right=True,
        )
        self.assertEqual(x_aligned, 280)

        x_left, _ = compute_popup_geometry(
            anchor_x=-20,
            anchor_y=100,
            anchor_w=50,
            anchor_h=30,
            popup_w=220,
            popup_h=100,
            screen_w=1920,
            screen_h=1080,
        )
        self.assertEqual(x_left, 8)


class TestDrilldownMenus(unittest.TestCase):
    def test_reocr_menu_builds_drilldown_entries_and_anchors_below_button(self) -> None:
        captured: dict = {}

        class _FakePopup:
            def __init__(self, _master, entries, **kwargs) -> None:
                captured["entries"] = list(entries)
                captured["kwargs"] = kwargs

            def show_below(self, widget, align_right: bool = False) -> None:
                captured["below"] = (widget, align_right)

            def show_at(self, x: int, y: int) -> None:
                captured["at"] = (x, y)

        class _Host(OcrWorkflowMixin):
            def __init__(self) -> None:
                self.is_edit_mode = True
                self.is_reocr_running = False
                self.reocr_model_override = None
                self.reocr_thinking_override = None
                self.combo_model = SimpleNamespace(get=lambda: "gemini-3.5-flash-lite")
                self.combo_thinking = SimpleNamespace(get=lambda: "high")
                self.model_options = {
                    "gemini-3.5-flash-lite": ModelOption("gemini-3.5-flash-lite", True),
                    "gemini-2.5-pro": ModelOption("gemini-2.5-pro", True),
                }
                self.btn_reocr_menu = object()

        host = _Host()
        with patch("ObyG.ui.ocr_workflow.ModernPopupMenu", _FakePopup):
            host.show_reocr_options_menu()

        entries = captured["entries"]
        self.assertIsInstance(entries[0], MenuSection)
        self.assertIsInstance(entries[1], MenuAction)
        self.assertTrue(entries[1].checked)
        self.assertIsInstance(entries[2], MenuSeparator)
        drilldowns = [e for e in entries if isinstance(e, MenuDrilldown)]
        self.assertEqual([d.label for d in drilldowns], ["Model tạm thời", "Thinking Level"])
        self.assertEqual(drilldowns[0].value_hint, "gemini-3.5-flash-lite")
        self.assertEqual([i.label for i in drilldowns[0].items], ["gemini-3.5-flash-lite", "gemini-2.5-pro"])
        self.assertEqual(captured["below"][0], host.btn_reocr_menu)

    def test_translate_menu_builds_scope_and_drilldowns(self) -> None:
        captured: dict = {}

        class _FakePopup:
            def __init__(self, _master, entries, **kwargs) -> None:
                captured["entries"] = list(entries)

            def show_below(self, widget, align_right: bool = False) -> None:
                captured["below"] = widget

            def show_at(self, x: int, y: int) -> None:
                captured["at"] = (x, y)

        class _Host(TranslationWorkflowMixin):
            def __init__(self) -> None:
                self.is_edit_mode = True
                self.is_reocr_running = False
                self.is_translating = False
                self.translate_model_override = "gemini-2.5-pro"
                self.translate_thinking_override = None
                self.combo_model = SimpleNamespace(get=lambda: "gemini-3.5-flash-lite")
                self.combo_thinking = SimpleNamespace(get=lambda: "high")
                self.model_options = {
                    "gemini-3.5-flash-lite": ModelOption("gemini-3.5-flash-lite", True),
                    "gemini-2.5-pro": ModelOption("gemini-2.5-pro", False),
                }
                self.btn_translate_menu = object()

        host = _Host()
        with patch("ObyG.ui.translation_workflow.ModernPopupMenu", _FakePopup):
            host.show_translate_options_menu()

        entries = captured["entries"]
        actions = [e.label for e in entries if isinstance(e, MenuAction)]
        self.assertIn("Dịch cả chương", actions)
        self.assertIn("Dịch các trang chưa dịch", actions)
        self.assertIn("Dịch lại trang này", actions)
        # gemini-2.5-pro has supports_thinking=False so Thinking Level drilldown is omitted
        drilldowns = [e for e in entries if isinstance(e, MenuDrilldown)]
        self.assertEqual([d.label for d in drilldowns], ["Model dịch", "Hậu tố tiếng Nhật"])
        self.assertEqual(drilldowns[0].value_hint, "gemini-2.5-pro")
        self.assertEqual(captured["below"], host.btn_translate_menu)

    def test_ruby_menu_builds_modern_popup_at_cursor(self) -> None:
        captured: dict = {}

        class _FakePopup:
            def __init__(self, _master, entries, **_kw) -> None:
                captured["entries"] = list(entries)

            def show_at(self, x: int, y: int) -> None:
                captured["at"] = (x, y)

        class _Host(RubyViewMixin):
            def copy_ruby_selection(self, *_a, **_kw) -> str:
                return "break"

            def select_all_ruby(self, *_a) -> str:
                return "break"

        host = _Host()
        with patch("ObyG.ui.ruby_view.ModernPopupMenu", _FakePopup):
            host._on_ruby_menu(SimpleNamespace(x_root=55, y_root=77))

        actions = [e.label for e in captured["entries"] if isinstance(e, MenuAction)]
        self.assertEqual(actions, ["Copy kèm furigana", "Copy chữ thuần", "Chọn tất cả"])
        self.assertEqual(captured["at"], (55, 77))

    def test_modern_option_menu_single_click_opens_and_second_click_closes(self) -> None:
        import customtkinter as ctk

        root = ctk.CTk()
        try:
            root.geometry("400x300+100+100")
            menu = ModernOptionMenu(root, values=["Không dịch", "Dịch sau", "Dịch trước"])
            menu.pack(padx=20, pady=20)
            root.update()

            click_bindings = menu._lbl_value._label.bind("<Button-1>") or ""
            self.assertEqual(click_bindings.count("_on_click"), 1)

            menu._lbl_value._label.event_generate("<Button-1>", x=10, y=10)
            root.update()
            self.assertIsNotNone(menu._popup)
            self.assertTrue(menu._popup._win.winfo_ismapped())

            menu._lbl_value._label.event_generate("<Button-1>", x=10, y=10)
            root.update()
            self.assertIsNone(menu._popup)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
