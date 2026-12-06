"""Tests for HoverTip lifecycle safety and RubyView scrolling/font caching."""

import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from ObyG.ui.dialogs import HoverTip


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


if __name__ == "__main__":
    unittest.main()
