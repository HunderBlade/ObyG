"""Box cases met on real pages, rebuilt as drawn pages."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import set_of_mark as som  # noqa: E402

from test_text_boxes import blank, draw_column as column, px, to_box_2d  # noqa: E402


def mark_of(page, box: tuple) -> int:
    """The number of the candidate lying on a drawn column."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return next(i + 1 for i, r in enumerate(page.rects) if r[0] <= cx <= r[2] and r[1] <= cy <= r[3])


def item(text: str, box: tuple, columns: list) -> dict:
    return {
        "marks": sorted({m for marks, _ in columns for m in marks}),
        "box_2d": to_box_2d(*box),
        "text": text,
        "columns": [{"marks": marks, "text": words} for marks, words in columns],
        "sfx": False, "incidental": False, "ruby": [],
    }


def pixels(entry: dict) -> tuple:
    return px(entry["box_2d"])


class TestShiftedBoxLandsOnTheNeighbour(unittest.TestCase):
    def test_an_item_keeps_its_own_number_when_its_box_lies_on_another_item(self) -> None:
        img = blank()
        right = column(img, 600, 200, 3)
        left = column(img, 510, 230, 5)
        page = som.find_columns(img)
        a, b = mark_of(page, right), mark_of(page, left)
        raw = json.dumps([
            item("リリ！", (508, 205, 536, 395), [([a], "リリ！")]),        # box slid onto the left column
            item("どうした？", (455, 225, 506, 400), [([b], "どうした？")]),
        ])

        items, _ = som.resolve_response(raw, page)

        first, second = pixels(items[0]), pixels(items[1])
        self.assertGreaterEqual(first[0], 590)
        self.assertLessEqual(second[2], 545)


class TestShiftedBoxLandsOnBlankPaper(unittest.TestCase):
    def test_an_item_keeps_its_own_number_when_its_box_holds_no_ink(self) -> None:
        img = blank()
        right = column(img, 600, 200, 3)
        left = column(img, 480, 230, 5)
        page = som.find_columns(img)
        a, b = mark_of(page, right), mark_of(page, left)
        img[190:380, 552:554] = 0                        # a bubble edge under the box is ink, but no text
        raw = json.dumps([
            item("リリ！", (540, 205, 568, 330), [([a], "リリ！")]),
            item("どうした？", (478, 230, 506, 365), [([b], "どうした？")]),
        ])

        items, _ = som.resolve_response(raw, page)

        self.assertGreaterEqual(pixels(items[0])[0], 590)


class TestTailOfAColumnOutsideTheBox(unittest.TestCase):
    def test_marks_below_a_kept_mark_of_the_same_column_stay(self) -> None:
        img = blank()
        right = column(img, 560, 200, 4)
        head = column(img, 500, 200, 3)
        tail = column(img, 502, 340, 2, size=20)       # a missed glyph above it, and the box beside it
        page = som.find_columns(img)
        r, h, t = mark_of(page, right), mark_of(page, head), mark_of(page, tail)
        self.assertNotEqual(h, t)
        raw = json.dumps([
            item("いや全然よくない!!", (535, 150, 600, 420), [([r], "いや全然"), ([h, t], "よくない!!")]),
        ])

        items, _ = som.resolve_response(raw, page)

        self.assertGreaterEqual(pixels(items[0])[3], tail[3] - 3)


class TestFaintStrokeDoesNotBlockTheSplit(unittest.TestCase):
    def test_two_staggered_groups_split_although_a_stray_stroke_was_named(self) -> None:
        img = blank()
        upper = [column(img, x, 200, 5) for x in (700, 660, 620, 580)]
        lower = [column(img, x, 300, 4) for x in (510, 470, 430, 390)]
        for k in range(60):                              # a thin slanted line, as of a drawn cheek
            img[340 + k, 350 - k // 2:352 - k // 2] = 0
        page = som.find_columns(img)
        marks = [mark_of(page, c) for c in upper + lower]
        stroke = next(i + 1 for i, r in enumerate(page.rects) if r[2] <= 360 and r[0] >= 310)
        words = ["つまりまず", "リリのいる", "ところでの", "勉強すれば", "寂しくも", "ないしね", "勉強もだ", "できるよ"]
        columns = [([m], w) for m, w in zip(marks, words)]
        columns[2] = ([marks[0]], words[2])              # numbers reused, as the model does
        columns[7] = ([marks[7], stroke], words[7])
        raw = json.dumps([item("".join(words), (320, 200, 724, 412), columns)])

        items, _ = som.resolve_response(raw, page)

        self.assertEqual([i["text"] for i in items], ["".join(words[:4]), "".join(words[4:])])
        self.assertGreaterEqual(pixels(items[1])[0], 380)


class TestRightFuriganaCoverage(unittest.TestCase):
    def test_multi_column_bubble_absorbs_furigana_on_rightmost_column(self) -> None:
        img = blank()
        cols = [column(img, 700 - i * 40, 220, 5) for i in range(2)]
        # Furigana on the rightmost column (outside the main column rects)
        for k in range(3):
            img[225 + k * 14:233 + k * 14, cols[0][2] + 6:cols[0][2] + 14] = 0
        page = som.find_columns(img)
        marks = [mark_of(page, c) for c in cols]
        raw = json.dumps([
            item("あいうえおかきくけこ", (cols[1][0], cols[0][1], cols[0][2] + 14, cols[0][3]), [([marks[0]], "あいうえお"), ([marks[1]], "かきくけこ")]),
        ])
        items, _ = som.resolve_response(raw, page)
        self.assertGreaterEqual(pixels(items[0])[2], cols[0][2] + 14)


class TestWhiteTextOnDarkGround(unittest.TestCase):
    def test_dark_colored_bubble_with_tiny_inner_mark_does_not_collapse(self) -> None:
        img = blank()
        column(img, 820, 120, 4)
        img[250:550, 400:580] = 85
        for k in range(4):
            img[290 + k * 34:314 + k * 34, 486:510] = 252
        page = som.find_columns(img)
        raw = json.dumps([item("あいうえ", (400, 250, 580, 550), [])])
        items, _ = som.resolve_response(raw, page)
        got = pixels(items[0])
        self.assertGreaterEqual(got[3], 414, got)
        self.assertLessEqual(got[1], 292, got)
        self.assertLess(got[2] - got[0], 90, got)

        repaired = som._repair_box((492, 310, 508, 345), "あいうえ", (400, 250, 580, 550), page)
        self.assertGreaterEqual(repaired[3], 414, repaired)
        self.assertLessEqual(repaired[1], 292, repaired)


class TestBottomPunctuationCoverage(unittest.TestCase):
    def test_bottom_punctuation_and_screentone_guard(self) -> None:
        img = blank()
        cols = [column(img, 700 - i * 40, 200, 5) for i in range(2)]
        left = cols[1]
        for k in range(3):
            img[left[3] + 8 + k * 9:left[3] + 12 + k * 9, left[0] + 10:left[0] + 14] = 0
        page = som.find_columns(img)
        marks = [mark_of(page, c) for c in cols]
        raw = json.dumps([
            item("あいうえおかきくけこ…", (left[0], 200, cols[0][2], left[3] + 34), [([marks[0]], "あいうえお"), ([marks[1]], "かきくけこ…")]),
        ])
        items, _ = som.resolve_response(raw, page)
        got = pixels(items[0])
        self.assertGreaterEqual(got[3], left[3] + 30, got)

        # Dense 2-row dot grid below a non-ellipsis column is screentone and must not be absorbed
        img_t = blank()
        col_t = column(img_t, 500, 200, 5)
        for yy in range(col_t[3] + 10, col_t[3] + 28, 9):
            for xx in range(col_t[0] - 10, col_t[2] + 20, 9):
                img_t[yy:yy + 4, xx:xx + 4] = 0
        page_t = som.find_columns(img_t)
        m_t = mark_of(page_t, col_t)
        raw_t = json.dumps([item("あいうえお", col_t, [([m_t], "あいうえお")])])
        got_t = pixels(som.resolve_response(raw_t, page_t)[0][0])
        self.assertLess(got_t[3], col_t[3] + 10, got_t)


class TestOuterColumnAndAntiSplit(unittest.TestCase):
    def test_short_outer_column_inside_guess_is_recovered(self) -> None:
        img = blank()
        right = column(img, 700, 200, 6)
        left = column(img, 650, 240, 2)  # shorter staggered outer column
        page = som.find_columns(img)
        r_mark = mark_of(page, right)
        raw = json.dumps([
            item("あいうえおかきく", (left[0] - 4, 196, right[2] + 4, right[3] + 4), [([r_mark], "あいうえおかきく")]),
        ])
        items, _ = som.resolve_response(raw, page)
        self.assertEqual(len(items), 1)
        got = pixels(items[0])
        self.assertLessEqual(got[0], left[0] + 2, got)


if __name__ == "__main__":
    unittest.main()
