"""While a batch runs the preview cannot be paged by hand; very large pages are drawn by window."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from PIL import Image

from ObyG.core.image_utils import render_boxes_overlay
from ObyG.ui.preview_crop import ZOOM_MAX, PreviewCropMixin


class TestRunLockAndZoom(unittest.TestCase):
    def test_pages_cannot_be_switched_while_running_but_can_while_paused(self) -> None:
        app = PreviewCropMixin()
        app.image_files, app.current_img_index, app.is_edit_mode = ["a", "b"], 0, False
        app.load_preview_image = lambda index, fast=False: None
        app.is_running, app.is_paused = True, False
        app.go_to_page(1)
        self.assertEqual(app.current_img_index, 0)
        app._follow_processing(1)
        self.assertEqual(app.current_img_index, 1)
        app.is_paused = True
        app.go_to_page(0)
        self.assertEqual(app.current_img_index, 0)

    def test_window_of_a_large_page_draws_the_box_where_it_belongs(self) -> None:
        window = Image.new("RGB", (200, 200), "white")
        items = [{"id": 1, "box_2d": [500, 500, 600, 600]}]
        out = render_boxes_overlay(window, items, displayed_size=(1000, 1000), offset=(-450, -450))
        self.assertNotEqual(out.getpixel((100, 100)), (255, 255, 255))
        self.assertEqual(out.getpixel((20, 180)), (255, 255, 255))
        self.assertEqual(ZOOM_MAX, 500)

    def test_auto_fit_zoom_clamps_tiny_images_at_zoom_max(self) -> None:
        class _FakeCanvas:
            def update_idletasks(self):
                pass

            def winfo_height(self):
                return 1000

            def winfo_width(self):
                return 800

            def delete(self, *_a):
                pass

            def create_image(self, *_a, **_kw):
                return 1

            def configure(self, **_kw):
                pass

            def bbox(self, *_a):
                return (0, 0, 100, 100)

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "tiny.png"
            Image.new("RGB", (50, 50), "white").save(img_path)

            app = PreviewCropMixin()
            app.image_files = [img_path]
            app.manual_zoom = False
            app.zoom_percent = 50
            app.is_edit_mode = False
            app.is_running = False
            app.is_paused = False
            app._overlay_debounce_id = None
            app._tile_smooth_id = None
            app.img_canvas = _FakeCanvas()
            app.lbl_page = SimpleNamespace(configure=lambda **_kw: None)
            app.lbl_zoom = SimpleNamespace(configure=lambda **_kw: None)
            app.btn_zoom_in = SimpleNamespace(configure=lambda **_kw: None)
            app.btn_zoom_out = SimpleNamespace(configure=lambda **_kw: None)
            app.btn_prev = SimpleNamespace(configure=lambda **_kw: None)
            app.btn_next = SimpleNamespace(configure=lambda **_kw: None)
            app._clear_pending_crop_ui = lambda: None

            from unittest.mock import patch

            with patch("ObyG.ui.preview_crop.ImageTk.PhotoImage", return_value="fake-tk"):
                app.load_preview_image(0)

            self.assertEqual(app.zoom_percent, ZOOM_MAX)


if __name__ == "__main__":
    unittest.main()
