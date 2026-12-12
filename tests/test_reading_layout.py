from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import reading_layout as layout  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from test_text_boxes import blank  # noqa: E402


def frame(img, x1, y1, x2, y2, t=4):
    img[y1:y1 + t, x1:x2] = 0
    img[y2 - t:y2, x1:x2] = 0
    img[y1:y2, x1:x1 + t] = 0
    img[y1:y2, x2 - t:x2] = 0


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestPanelOrder(unittest.TestCase):
    def test_rows_top_to_bottom_and_panels_right_to_left(self) -> None:
        img = blank()
        frame(img, 40, 40, 960, 600)
        frame(img, 40, 640, 300, 1360)   # bottom left
        frame(img, 340, 640, 960, 1360)  # bottom right
        panels = layout.panels_in_reading_order(img)
        order = [
            layout.panel_index(panels, r)
            for r in ((450, 300, 500, 340), (600, 900, 650, 940), (150, 900, 200, 940))
        ]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(order)), 3)


if __name__ == "__main__":
    unittest.main()
