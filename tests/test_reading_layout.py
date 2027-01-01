from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.ocr import reading_layout as layout  # noqa: E402
from ObyG.ocr import text_boxes  # noqa: E402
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

    def test_bubble_outline_crossing_horizontal_gutter_still_splits_panels(self) -> None:
        img = blank()
        # 2x2 grid: top row (y: 40..600), bottom row (y: 640..1360)
        frame(img, 40, 40, 480, 600)    # top left
        frame(img, 520, 40, 960, 600)   # top right
        frame(img, 40, 640, 480, 1360)  # bottom left
        frame(img, 520, 640, 960, 1360) # bottom right
        # Thin speech-bubble outline (~2% of width) crossing the horizontal gutter
        img[595:645, 700:704] = 0
        img[595:645, 716:720] = 0

        panels = layout.panels_in_reading_order(img, reading_direction="rtl")
        p_top_right = layout.panel_index(panels, (650, 250, 750, 350))
        p_top_left = layout.panel_index(panels, (200, 250, 300, 350))
        p_bot_right = layout.panel_index(panels, (650, 900, 750, 1000))
        p_bot_left = layout.panel_index(panels, (200, 900, 300, 1000))
        self.assertEqual(len({p_top_right, p_top_left, p_bot_right, p_bot_left}), 4)
        self.assertLessEqual(panels[p_top_right][3], 640)
        self.assertGreaterEqual(panels[p_bot_right][1], 600)
        self.assertLess(p_top_right, p_top_left)
        self.assertLess(p_top_left, p_bot_right)
        self.assertLess(p_bot_right, p_bot_left)

    def test_dark_shadow_inside_panel_does_not_cause_false_black_gutter_cut(self) -> None:
        img = blank()
        # Full-height dark region extending from the left edge (white edge only on the right):
        # two_sided=True for black_runs must NOT cut here.
        img[:, 0:340] = 0
        panels_shadow = layout.panels_in_reading_order(img, reading_direction="rtl")
        self.assertEqual(len(panels_shadow), 1)

        # Full-height black gutter with bright white regions on BOTH sides SHOULD split into 2 RTL panels.
        img2 = blank()
        img2[:, 480:510] = 0
        panels_real = layout.panels_in_reading_order(img2, reading_direction="rtl")
        self.assertEqual(len(panels_real), 2)
        self.assertGreater(panels_real[0][0], panels_real[1][0])

        img4 = blank()
        img4[:, 0:420] = 0
        img4[0:150, 120:200] = 255
        panels_dark_edge = layout.panels_in_reading_order(img4, reading_direction="rtl")
        self.assertEqual(len(panels_dark_edge), 1)

    def test_black_horizontal_gutter_between_bright_and_dark_panel_splits(self) -> None:
        img = blank()
        img[400:430, :] = 0
        img[430:, :] = 20
        # ~29% bright content at top of dark bottom panel
        img[430:460, 200:490] = 240
        panels = layout.panels_in_reading_order(img, reading_direction="rtl")
        self.assertEqual(len(panels), 2)
        self.assertLess(panels[0][3], panels[1][3])
        self.assertEqual(layout.panel_index(panels, (500, 150, 560, 250)), 0)
        self.assertEqual(layout.panel_index(panels, (500, 600, 560, 700)), 1)

    def test_black_vertical_gutter_between_bright_and_dark_panel_splits_rtl(self) -> None:
        img = blank()
        img[:, 480:500] = 0
        img[:, :470] = 69
        img[:, 470:480] = 20
        img[50:190, 470:480] = 240
        img[200:900, 150:260] = 240
        panels = layout.panels_in_reading_order(img, reading_direction="rtl")
        self.assertEqual(len(panels), 2)
        self.assertGreater(panels[0][0], panels[1][0])
        self.assertEqual(layout.panel_index(panels, (700, 500, 760, 600)), 0)
        self.assertEqual(layout.panel_index(panels, (200, 500, 260, 600)), 1)


if __name__ == "__main__":
    unittest.main()
