"""Boxes that loosened or collapsed after the right-furigana and light-ink rules (synthetic pages)."""

import unittest
from types import SimpleNamespace

import numpy as np

from ObyG.core import som_box_repair as repair
from ObyG.core import text_boxes as tb

CH = 20
COLUMN = (100, 100, 120, 200)


def page_with(*shapes, background=255, ink=0):
    gray = np.full((400, 400), background, np.uint8)
    for x1, y1, x2, y2 in shapes:
        gray[y1:y2, x1:x2] = ink
    stats = tb.cv2.connectedComponentsWithStats((gray < 128).astype(np.uint8), connectivity=8)[2]
    return SimpleNamespace(gray=gray, ch=CH, stats=stats)


class TestSpecksBesideAColumn(unittest.TestCase):
    def test_a_lone_speck_or_sliver_does_not_widen_the_box(self) -> None:
        page = page_with((132, 105, 136, 108), (134, 150, 135, 159))
        self.assertEqual(repair._absorb_right_furigana(COLUMN, "最近恋愛", page), COLUMN)

    def test_kana_sized_shapes_still_widen_it(self) -> None:
        page = page_with((123, 110, 131, 118), (123, 122, 131, 130))
        self.assertEqual(repair._absorb_right_furigana(COLUMN, "最近恋愛", page)[2], 131)


class TestBrightScraps(unittest.TestCase):
    def test_a_few_bright_dots_do_not_stand_for_the_whole_text(self) -> None:
        page = page_with((150, 185, 155, 190), (150, 193, 155, 198), (150, 201, 155, 206), background=20, ink=255)
        self.assertIsNone(repair._light_ink_in_box((100, 100, 160, 220), "少し……", page))


if __name__ == "__main__":
    unittest.main()
