from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.ui.preview_crop import PAN_DRAG_THRESHOLD, PreviewCropMixin  # noqa: E402


class _FakeCanvas:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def scan_mark(self, x, y):
        self.calls.append(("mark", x, y))

    def scan_dragto(self, x, y, gain=10):
        self.calls.append(("drag", x, y, gain))

    def configure(self, **kwargs):
        self.calls.append(("configure", kwargs))

    def xview_scroll(self, n, what):
        self.calls.append(("xscroll", n, what))

    def yview_scroll(self, n, what):
        self.calls.append(("yscroll", n, what))


class _Preview(PreviewCropMixin):
    def __init__(self) -> None:
        self.img_canvas = _FakeCanvas()
        self.image_files = [Path("p1.png")]
        self.is_crop_mode = False
        self.zoom_percent = 50
        self.selected: list[SimpleNamespace] = []
        self.zoom_calls: list[tuple] = []

    def _select_box_at(self, event) -> None:
        self.selected.append(event)

    def _zoom_to(self, percent, anchor_xy=None, fast=False) -> None:
        self.zoom_calls.append((percent, anchor_xy, fast))


def ev(x=0, y=0, delta=0, state=0) -> SimpleNamespace:
    return SimpleNamespace(x=x, y=y, delta=delta, state=state)


class TestPreviewPanAndZoom(unittest.TestCase):
    def test_click_without_drag_selects_box(self) -> None:
        p = _Preview()
        p._on_canvas_primary_press(ev(100, 100))
        p._on_canvas_primary_motion(ev(101, 102))  # jitter below the threshold
        p._on_canvas_primary_release(ev(101, 102))
        self.assertEqual(len(p.selected), 1)
        self.assertNotIn("drag", [c[0] for c in p.img_canvas.calls])

    def test_drag_pans_and_does_not_select(self) -> None:
        p = _Preview()
        p._on_canvas_primary_press(ev(100, 100))
        p._on_canvas_primary_motion(ev(100 + PAN_DRAG_THRESHOLD + 10, 140))
        p._on_canvas_primary_release(ev(100 + PAN_DRAG_THRESHOLD + 10, 140))
        self.assertEqual(p.selected, [])
        self.assertIn(("drag", 100 + PAN_DRAG_THRESHOLD + 10, 140, 1), p.img_canvas.calls)

    def test_mouse_wheel_notch_zooms_at_cursor(self) -> None:
        p = _Preview()
        self.assertEqual(p._on_canvas_wheel(ev(30, 40, delta=120)), "break")
        percent, anchor, fast = p.zoom_calls[-1]
        self.assertGreater(percent, 50)
        self.assertEqual(anchor, (30, 40))
        self.assertTrue(fast)
        p._on_canvas_wheel(ev(30, 40, delta=-120))
        self.assertLess(p.zoom_calls[-1][0], 50)

    def test_touchpad_pinch_zooms_and_two_finger_scroll_pans(self) -> None:
        p = _Preview()
        p._on_canvas_wheel(ev(10, 10, delta=37, state=0x0004))  # pinch arrives as Ctrl+wheel with small deltas
        self.assertEqual(len(p.zoom_calls), 1)
        p._on_canvas_wheel(ev(10, 10, delta=-45))  # precision touchpad scroll: not a 120 notch
        self.assertEqual(len(p.zoom_calls), 1)
        self.assertEqual(p.img_canvas.calls[-1][0], "yscroll")
        p._on_canvas_wheel(ev(10, 10, delta=120, state=0x0001))  # Shift+wheel scrolls sideways
        self.assertEqual(p.img_canvas.calls[-1][0], "xscroll")

    def test_crop_mode_keeps_left_drag_for_region_selection(self) -> None:
        p = _Preview()
        p.is_crop_mode = True
        seen: list[str] = []
        p._on_canvas_crop_press = lambda e: seen.append("press")
        p._on_canvas_crop_motion = lambda e: seen.append("motion")
        p._on_canvas_crop_release = lambda e: seen.append("release")
        p._on_canvas_primary_press(ev(1, 1))
        p._on_canvas_primary_motion(ev(50, 50))
        p._on_canvas_primary_release(ev(50, 50))
        self.assertEqual(seen, ["press", "motion", "release"])
        self.assertEqual(p.selected, [])


class TestMenuStyle(unittest.TestCase):
    def test_menu_font_is_pixel_sized_and_follows_ui_scaling(self) -> None:
        from unittest.mock import patch

        import customtkinter as ctk

        from ObyG.ui.theme import FONT_MENU_SIZE, menu_style

        base = menu_style(None)
        self.assertEqual(base["tearoff"], 0)
        self.assertEqual(base["font"][1], -FONT_MENU_SIZE)  # negative = pixels, like CustomTkinter fonts
        with patch.object(ctk.ScalingTracker, "get_widget_scaling", return_value=1.75):
            scaled = menu_style(object())
        self.assertEqual(scaled["font"][1], -round(FONT_MENU_SIZE * 1.75))


if __name__ == "__main__":
    unittest.main()
