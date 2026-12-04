from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core import text_boxes  # noqa: E402

W, H = 1000, 1400
CH = 24  # synthetic character size in pixels


def blank() -> np.ndarray:
    return np.full((H, W), 255, dtype=np.uint8)


def draw_char(img: np.ndarray, x: int, y: int, size: int = CH) -> None:
    """A glyph-like mark: box outline with a cross, like a simple kanji (not a solid blob)."""
    t = max(2, size // 8)
    img[y:y + t, x:x + size] = 0
    img[y + size - t:y + size, x:x + size] = 0
    img[y:y + size, x:x + t] = 0
    img[y:y + size, x + size - t:x + size] = 0
    img[y + size // 2 - t // 2:y + size // 2 + t // 2 + 1, x:x + size] = 0
    img[y:y + size, x + size // 2 - t // 2:x + size // 2 + t // 2 + 1] = 0


def draw_column(img: np.ndarray, x: int, y: int, n: int, size: int = CH) -> tuple[int, int, int, int]:
    """Vertical text column of n characters; returns its pixel box (x1, y1, x2, y2)."""
    step = int(size * 1.15)
    for k in range(n):
        draw_char(img, x, y + k * step, size)
    return (x, y, x + size, y + (n - 1) * step + size)


def to_box_2d(x1: float, y1: float, x2: float, y2: float) -> list[int]:
    return [round(y1 / H * 1000), round(x1 / W * 1000), round(y2 / H * 1000), round(x2 / W * 1000)]


def px(box_2d: list[int]) -> tuple[float, float, float, float]:
    y1, x1, y2, x2 = box_2d
    return (x1 / 1000 * W, y1 / 1000 * H, x2 / 1000 * W, y2 / 1000 * H)


def covers(outer: tuple[float, ...], inner: tuple[float, ...], slack: float = 4.0) -> bool:
    return (
        outer[0] <= inner[0] + slack and outer[1] <= inner[1] + slack
        and outer[2] >= inner[2] - slack and outer[3] >= inner[3] - slack
    )


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestInkRefine(unittest.TestCase):
    def test_box_on_one_column_grows_to_the_whole_block(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 34, 200, 6) for i in range(3)]  # 3 columns, right to left
        block = (min(c[0] for c in cols), min(c[1] for c in cols), max(c[2] for c in cols), max(c[3] for c in cols))
        rough = to_box_2d(*cols[0])  # Gemini boxed only the first column
        out = text_boxes.refine_boxes_on_gray(img, [{"text": "あ" * 18, "box_2d": rough}])
        self.assertTrue(covers(px(out[0]["box_2d"]), block), (px(out[0]["box_2d"]), block))

    def test_offset_box_snaps_onto_the_text(self) -> None:
        img = blank()
        col = draw_column(img, 300, 600, 5)
        x1, y1, x2, y2 = col
        rough = to_box_2d(x1 - 30, y1 + 40, x2 - 30, y2 + 40)  # drifted down-left but overlapping
        out = text_boxes.refine_boxes_on_gray(img, [{"text": "あいうえお", "box_2d": rough}])
        got = px(out[0]["box_2d"])
        self.assertTrue(covers(got, col), (got, col))
        self.assertLess(got[2] - got[0], (x2 - x1) * 2)

    def test_two_separate_bubbles_keep_their_own_boxes(self) -> None:
        img = blank()
        a = draw_column(img, 800, 100, 4)
        b = draw_column(img, 300, 900, 4)
        items = [{"text": "あいうえ", "box_2d": to_box_2d(*a)}, {"text": "かきくけ", "box_2d": to_box_2d(*b)}]
        out = text_boxes.refine_boxes_on_gray(img, items)
        self.assertTrue(covers(px(out[0]["box_2d"]), a))
        self.assertTrue(covers(px(out[1]["box_2d"]), b))
        self.assertLess(px(out[0]["box_2d"])[3], b[1])  # first box did not swallow the second bubble

    def test_trailing_ellipsis_dots_are_included(self) -> None:
        img = blank()
        col = draw_column(img, 500, 300, 3)
        for k in range(3):  # "…" under the column: dots too small to be characters
            yy = col[3] + 10 + k * 8
            img[yy:yy + 4, 510:514] = 0
        out = text_boxes.refine_boxes_on_gray(img, [{"text": "あいう…", "box_2d": to_box_2d(*col)}])
        self.assertGreaterEqual(px(out[0]["box_2d"])[3], col[3] + 10 + 2 * 8 + 4 - 3)

    def test_dense_artwork_is_not_taken_as_text(self) -> None:
        img = blank()
        rng = np.random.default_rng(0)
        for _ in range(2500):  # hatching / spiky texture: short strokes packed together
            x, y = int(rng.integers(100, 400)), int(rng.integers(900, 1200))
            img[y:y + 14, x:x + 3] = 0
        rough = to_box_2d(150, 950, 350, 1150)
        out = text_boxes.refine_boxes_on_gray(img, [{"text": "あいう", "box_2d": rough}])
        self.assertEqual(out[0]["box_2d"], rough)

    def test_items_without_box_or_text_are_left_alone(self) -> None:
        img = blank()
        draw_column(img, 500, 300, 3)
        items = [{"text": "abc", "box_2d": None}, {"text": "x"}]
        self.assertEqual(text_boxes.refine_boxes_on_gray(img, items), items)

    def test_refine_with_ink_reads_the_image_file_and_survives_bad_paths(self) -> None:
        img = blank()
        col = draw_column(img, 400, 400, 4)
        rough = to_box_2d(col[0] - 20, col[1] + 30, col[2] - 20, col[3] + 30)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page.png"
            Image.fromarray(img).save(path)
            out = text_boxes.refine_boxes_with_ink(path, [{"text": "あいうえ", "box_2d": rough}])
        self.assertTrue(covers(px(out[0]["box_2d"]), col))
        missing = text_boxes.refine_boxes_with_ink(Path("does/not/exist.png"), [{"text": "a", "box_2d": rough}])
        self.assertEqual(missing, [{"text": "a", "box_2d": rough}])


if __name__ == "__main__":
    unittest.main()
