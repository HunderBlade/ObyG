"""While a batch runs the preview cannot be paged by hand; very large pages are drawn by window."""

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


if __name__ == "__main__":
    unittest.main()
