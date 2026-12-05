"""Zooming a very large page: the tile must already cover the view when the screen is next painted."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from ObyG.ui.preview_crop import PreviewCropMixin


class _Canvas:
    """Just enough of a Tk canvas to follow where the view is."""

    def __init__(self) -> None:
        self.region, self.x, self.y = (0, 0, 500, 400), 0.0, 0.0

    def winfo_width(self) -> int:
        return 500

    def winfo_height(self) -> int:
        return 400

    def canvasx(self, v):
        return self.x + v

    def canvasy(self, v):
        return self.y + v

    def configure(self, scrollregion=None, **_kw) -> None:
        if scrollregion:
            self.region = scrollregion

    def xview_moveto(self, f) -> None:
        self.x = self.region[0] + f * (self.region[2] - self.region[0])

    def yview_moveto(self, f) -> None:
        self.y = self.region[1] + f * (self.region[3] - self.region[1])

    def xview(self):
        return ((self.x - self.region[0]) / (self.region[2] - self.region[0]), 1.0)

    def yview(self):
        return ((self.y - self.region[1]) / (self.region[3] - self.region[1]), 1.0)

    def bbox(self, _tag):
        return self.region

    def create_image(self, *_a, **_kw):
        return 1

    def update_idletasks(self) -> None:
        pass

    def delete(self, *_a) -> None:
        pass

    def coords(self, *_a) -> None:
        pass

    def itemconfigure(self, *_a, **_kw) -> None:
        pass


def _host(path: Path) -> PreviewCropMixin:
    app = PreviewCropMixin()
    app.image_files, app.current_img_index = [path], 0
    app.manual_zoom, app.zoom_percent, app.is_edit_mode = True, 400, False
    app.is_running = app.is_paused = False
    app._overlay_debounce_id = None
    app.img_canvas = _Canvas()
    for name in ("lbl_page", "lbl_zoom", "btn_zoom_in", "btn_zoom_out", "btn_prev", "btn_next"):
        setattr(app, name, SimpleNamespace(configure=lambda **_kw: None))
    app._clear_pending_crop_ui = lambda: None
    app.after = lambda _ms, _fn: "timer"
    app.after_cancel = lambda _id: None
    return app


class TestNoBlankFrameWhileZooming(unittest.TestCase):
    def _assert_view_is_drawn(self, app) -> None:
        canvas, (off_x, off_y) = app.img_canvas, app.preview_meta["offset"]
        left, top = canvas.canvasx(0) - off_x, canvas.canvasy(0) - off_y
        x1, y1, x2, y2 = app._tile
        self.assertTrue(x1 <= left and y1 <= top and x2 >= left + 500 - 1 and y2 >= top + 400 - 1,
                        f"view {left, top} outside tile {app._tile}")

    def test_zoom_and_the_sharp_redraw_both_draw_the_place_being_looked_at(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch("ObyG.ui.preview_crop.ImageTk.PhotoImage", return_value="tk"):
            path = Path(tmp) / "page.png"
            Image.new("RGB", (1000, 1400), "white").save(path)
            app = _host(path)
            app.load_preview_image(0)
            app.img_canvas.xview_moveto(0.7)
            app.img_canvas.yview_moveto(0.8)

            app._zoom_to(450, anchor_xy=(250, 200), fast=True)
            self._assert_view_is_drawn(app)

            app._smooth_rerender()
            self._assert_view_is_drawn(app)


if __name__ == "__main__":
    unittest.main()
