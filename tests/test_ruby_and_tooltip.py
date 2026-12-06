"""Tests for HoverTip lifecycle safety and RubyView scrolling/font caching."""

import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ObyG.ui.dialogs import HoverTip
from ObyG.ui.ruby_view import RubyViewMixin


class _DestroyedWidget:
    def __init__(self, *, raise_tcl: bool = False) -> None:
        self.raise_tcl = raise_tcl
        self.bindings: list[str] = []

    def bind(self, sequence, _handler, add=None) -> None:
        self.bindings.append(sequence)

    def winfo_exists(self) -> bool:
        if self.raise_tcl:
            raise tk.TclError("invalid command name")
        return False

    def after_cancel(self, _timer_id) -> None:
        if self.raise_tcl:
            raise tk.TclError("invalid command name")


class TestHoverTipSafety(unittest.TestCase):
    def test_show_and_hide_ignore_destroyed_widget(self) -> None:
        for raise_tcl in (False, True):
            widget = _DestroyedWidget(raise_tcl=raise_tcl)
            tip = HoverTip(widget, "Hint")
            tip._timer = "after#1"
            with patch("ObyG.ui.dialogs.tk.Toplevel") as toplevel:
                tip.show()
                toplevel.assert_not_called()
            tip._timer = "after#2"
            tip.hide()
            self.assertIsNone(tip._timer)
            self.assertIsNone(tip._window)

    def test_hover_tip_decoupled_from_page_picker(self) -> None:
        ui_dir = Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui"
        self.assertNotIn("class HoverTip", (ui_dir / "page_picker.py").read_text(encoding="utf-8"))
        for filename in ("editor_panel.py", "preview_crop.py"):
            content = (ui_dir / filename).read_text(encoding="utf-8")
            self.assertNotIn("from ObyG.ui.page_picker import HoverTip", content)
            self.assertIn("from ObyG.ui.dialogs import HoverTip", content)

    def test_hover_tip_falls_back_to_child_buttons_when_bind_not_implemented(self) -> None:
        btn_a, btn_b = _DestroyedWidget(), _DestroyedWidget()

        class _SegmentedDummy:
            _buttons_dict = {"A": btn_a, "B": btn_b}

            def bind(self, *_args, **_kwargs):
                raise NotImplementedError

        HoverTip(_SegmentedDummy(), "Export hint")
        self.assertEqual(btn_a.bindings, ["<Enter>", "<Leave>", "<ButtonPress>"])
        self.assertEqual(btn_b.bindings, ["<Enter>", "<Leave>", "<ButtonPress>"])


class _DummyRubyHost(RubyViewMixin):
    def __init__(self) -> None:
        self.current_img_index = 0
        self.ocr_results = {}
        self.edit_rows = []
        self.selected_row_index = -1
        self.ruby_canvas = MagicMock()
        self.scroll_list = SimpleNamespace(_parent_canvas=MagicMock())
        self.scroll_list._parent_canvas.canvasy.return_value = 0.0


class TestRubyViewWheelAndFontCache(unittest.TestCase):
    def test_wheel_handles_zero_touchpad_and_mouse_deltas(self) -> None:
        host = _DummyRubyHost()
        table = host.scroll_list._parent_canvas

        self.assertEqual(host._on_ruby_wheel(SimpleNamespace(delta=0)), "break")
        table.yview_scroll.assert_not_called()

        for delta, expected in ((2, -1), (-2, 1), (120, -20), (-120, 20)):
            table.yview_scroll.reset_mock()
            self.assertEqual(host._on_ruby_wheel(SimpleNamespace(delta=delta)), "break")
            table.yview_scroll.assert_called_once_with(expected, "units")

    def test_draw_ruby_rows_caches_font_for_same_scale(self) -> None:
        host = _DummyRubyHost()
        with patch("ObyG.ui.ruby_view.ctk.ScalingTracker.get_widget_scaling", side_effect=[1.0, 1.0, 1.5]), \
                patch("ObyG.ui.ruby_view.tkfont.Font", side_effect=[object(), object()]) as font_cls:
            host._draw_ruby_rows()
            host._draw_ruby_rows()
            self.assertEqual(font_cls.call_count, 1)

            host._draw_ruby_rows()
            self.assertEqual(font_cls.call_count, 2)


if __name__ == "__main__":
    unittest.main()
