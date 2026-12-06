from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import reading_layout as layout  # noqa: E402
from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from test_set_of_mark import TestDotsAndGroups, answer  # noqa: E402
from test_text_boxes import H, W, blank, covers, draw_char, px, to_box_2d  # noqa: E402

number = TestDotsAndGroups.number


def draw_column(img, x, y, n, step=34):
    """Column with clear space between characters, as in real lettering."""
    for k in range(n):
        draw_char(img, x, y + k * step)
    return (x, y, x + 24, y + (n - 1) * step + 24)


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
        order = [layout.panel_index(panels, r) for r in ((450, 300, 500, 340), (600, 900, 650, 940), (150, 900, 200, 940))]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(order)), 3)

    def test_items_follow_panel_order_even_if_the_model_listed_the_left_panel_first(self) -> None:
        img = blank()
        frame(img, 40, 640, 420, 1360)
        frame(img, 460, 640, 960, 1360)
        left = draw_column(img, 200, 800, 5)
        right = draw_column(img, 700, 800, 5)
        page = som.find_columns(img)
        raw = answer(
            {"marks": [number(page, left)], "box_2d": to_box_2d(*left), "text": "ひだりのぶ"},
            {"marks": [number(page, right)], "box_2d": to_box_2d(*right), "text": "みぎのぶん"},
        )
        items, _ = som.resolve_response(raw, page)
        self.assertEqual([i["text"] for i in items], ["みぎのぶん", "ひだりのぶ"])


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestMergeByDistance(unittest.TestCase):
    def two_items(self, second_x: int, second_y: int, first_text: str = "あいうえお", wall: bool = False):
        img = blank()
        first = draw_column(img, 700, 300, 5)
        second = draw_column(img, second_x, second_y, 5)
        if wall:
            mid = (second[2] + first[0]) // 2
            img[270:500, mid - 1:mid + 2] = 0
        page = som.find_columns(img)
        raw = answer(
            {"marks": [number(page, first)], "box_2d": to_box_2d(*first), "text": first_text},
            {"marks": [number(page, second)], "box_2d": to_box_2d(*second), "text": "かきくけこ"},
        )
        return [i["text"] for i in som.resolve_response(raw, page)[0]], first, second

    def test_neighbouring_columns_split_by_the_model_are_joined(self) -> None:
        self.assertEqual(self.two_items(660, 300)[0], ["あいうえおかきくけこ"])

    def test_far_apart_stepped_or_finished_sentences_stay_separate(self) -> None:
        self.assertEqual(len(self.two_items(560, 300)[0]), 2)                    # wide gap
        self.assertEqual(len(self.two_items(660, 390)[0]), 2)                    # starts much lower
        self.assertEqual(len(self.two_items(660, 300, first_text="あいうえ。")[0]), 2)  # sentence ended

    def test_a_bubble_outline_between_the_columns_blocks_the_merge(self) -> None:
        self.assertEqual(len(self.two_items(660, 300, wall=True)[0]), 2)

    def test_horizontal_ink_wall_and_mild_stagger_rules(self) -> None:
        img = blank()
        top = (200, 300, 420, 330)
        bot = (200, 350, 420, 380)
        self.assertFalse(layout.has_horizontal_ink_wall(img, top, bot))
        img[338:341, 190:430] = 0
        self.assertTrue(layout.has_horizontal_ink_wall(img, top, bot))

        # Mild vertical stagger with overlap >= 0.5 and no ink wall merges
        a = {"text": "あいうえお", "box": (700, 300, 724, 460), "width": 24}
        b = {"text": "かきくけこ", "box": (652, 330, 676, 490), "width": 24}
        self.assertTrue(layout.same_utterance(a, b, 24.0, blank()))

    def test_split_columns_guards_modest_same_guess_stagger_without_wall(self) -> None:
        img = blank()
        prev = (700, 200, 724, 340)
        modest_cur = (650, 243, 674, 383)  # step=43 (~1.8*ch), gap=26 (~1.08*width)
        guess = (646, 196, 728, 387)
        cols = [("あいうえお", prev), ("かきくけこ", modest_cur)]
        self.assertEqual(layout.split_columns(cols, 24.0, gray=img, guess=guess), [[0, 1]])

        # Adding a vertical ink wall between them restores the split
        walled = img.copy()
        walled[235:350, 686:689] = 0
        self.assertEqual(layout.split_columns(cols, 24.0, gray=walled, guess=guess), [[0], [1]])

        # Large stagger inside guess still splits even without a wall
        far_cur = (636, 272, 660, 412)    # step=72 (3.0*ch), gap=40 (~1.67*width)
        big_guess = (632, 196, 728, 416)
        self.assertEqual(
            layout.split_columns([("あいうえお", prev), ("かきくけこ", far_cur)], 24.0, gray=img, guess=big_guess),
            [[0], [1]],
        )


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestAnswerCleanup(unittest.TestCase):
    def test_digits_only_and_incidental_writing_are_dropped(self) -> None:
        img = blank()
        col = draw_column(img, 700, 300, 5)
        page = som.find_columns(img)
        raw = answer(
            {"marks": [], "box_2d": [0, 0, 50, 50], "text": "34"},
            {"marks": [], "box_2d": [0, 0, 50, 50], "text": "問題用紙", "incidental": True},
            {"marks": [number(page, col)], "box_2d": to_box_2d(*col), "text": "成績が34点"},
        )
        self.assertEqual([i["text"] for i in som.resolve_response(raw, page)[0]], ["成績が34点"])

    def test_stray_mark_far_from_the_block_does_not_stretch_the_box(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 40, 600, 5) for i in range(2)]
        stray = draw_column(img, 200, 150, 2)
        page = som.find_columns(img)
        marks = [number(page, c) for c in cols] + [number(page, stray)]
        guess = to_box_2d(660, 600, 730, 740)
        raw = answer({"marks": marks, "box_2d": guess, "text": "あいうえおかきくけこ"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, cols[0]) and covers(got, cols[1]))
        self.assertGreater(got[0], 600)

    def test_screentone_next_to_a_column_is_not_absorbed(self) -> None:
        img = blank()
        col = draw_column(img, 500, 600, 5)
        for yy in range(480, 590, 11):
            for xx in range(440, 580, 11):
                img[yy:yy + 4, xx:xx + 4] = 0
        page = som.find_columns(img)
        raw = answer({"marks": [number(page, col)], "box_2d": to_box_2d(*col), "text": "あいうえお"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertGreater(got[1], col[1] - 20, got)

    def test_column_reading_wins_over_a_slightly_different_block_text(self) -> None:
        columns = [([1], "するべき"), ([2], "なのでは？")]
        self.assertEqual(som._choose_text("するべきなのはでは？", columns), "するべきなのでは？")
        self.assertEqual(som._choose_text("まったく違う長い文章がここにある", columns), "まったく違う長い文章がここにある")

    def test_tracked_latin_title_is_collapsed(self) -> None:
        self.assertEqual(
            som.collapse_letter_spacing("M a o - s a m a ,  R e  R e  R e v e n g e !"),
            "Mao-sama, Re Re Revenge!",
        )
        self.assertEqual(som.collapse_letter_spacing("I am a cat"), "I am a cat")


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestBoxFinishing(unittest.TestCase):
    def test_point_of_a_closing_question_mark_is_inside_the_box(self) -> None:
        img = blank()
        col = draw_column(img, 500, 600, 5)
        img[col[3] + 3:col[3] + 10, 508:515] = 0  # the dot under the hook
        page = som.find_columns(img)
        raw = answer({"marks": [number(page, col)], "box_2d": to_box_2d(*col), "text": "あいうえ？"})
        self.assertGreaterEqual(px(som.resolve_response(raw, page)[0][0]["box_2d"])[3], col[3] + 9)

    def test_short_gasp_with_wrong_numbers_keeps_the_model_box(self) -> None:
        img = blank()
        elsewhere = draw_column(img, 200, 900, 4)
        draw_column(img, 700, 200, 2)
        page = som.find_columns(img)
        raw = answer({"marks": [number(page, elsewhere)], "box_2d": to_box_2d(700, 200, 724, 258), "text": "はっ…"})
        self.assertLess(px(som.resolve_response(raw, page)[0][0]["box_2d"])[3], 500)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestSplitByInkLength(unittest.TestCase):
    def test_split_still_works_when_the_model_lists_fewer_columns_than_the_ink_shows(self) -> None:
        img = blank()
        first = [draw_column(img, 800 - i * 40, 300, 6) for i in range(2)]
        second = [draw_column(img, 690 - i * 40, 420, 6) for i in range(2)]
        page = som.find_columns(img)
        marks = [number(page, c) for c in first + second]
        columns = [{"marks": marks[:2], "text": "あ" * 12}, {"marks": marks[2:3], "text": "か" * 6}, {"marks": marks[3:], "text": "さ" * 6}]
        raw = answer({"marks": marks, "box_2d": [0, 0, 600, 900], "text": "あ" * 12 + "か" * 6 + "さ" * 6, "columns": columns})
        self.assertEqual([i["text"] for i in som.resolve_response(raw, page)[0]], ["あ" * 12, "か" * 6 + "さ" * 6])


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestNamedMarksAreTrusted(unittest.TestCase):
    def test_column_outside_a_shifted_or_narrow_model_box_is_kept(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 40, 600, 5) for i in range(4)]
        page = som.find_columns(img)
        marks = [number(page, c) for c in cols]
        narrow = to_box_2d(cols[2][0], 640, cols[1][2], 720)  # covers only the two middle columns
        raw = answer({"marks": marks, "box_2d": narrow, "text": "あいうえお" * 4})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        for c in cols:
            self.assertTrue(covers(got, c), (got, c))

    def test_unmarked_item_takes_the_candidate_inside_its_loose_box(self) -> None:
        img = blank()
        col = draw_column(img, 500, 600, 4)
        page = som.find_columns(img)
        loose = to_box_2d(430, 590, 535, 740)
        raw = answer({"marks": [], "box_2d": loose, "text": "えっと。"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, col))
        self.assertGreater(got[0], 480)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestFuriganaStripStandsInForKanji(unittest.TestCase):
    def test_a_thin_strip_listed_in_the_same_column_stays_in_the_box(self) -> None:
        img = blank()
        body = draw_column(img, 640, 600, 5)
        for k in range(5):  # narrow furigana-like strip set apart to the right
            img[600 + k * 14:610 + k * 14, 700:710] = 0
            img[603 + k * 14:607 + k * 14, 703:707] = 255
        page = som.find_columns(img)
        strip = next((n for n, r in enumerate(page.rects, 1) if r[0] >= 695), None)
        if strip is None:
            self.skipTest("detector did not mark the strip")
        marks = [number(page, body), strip]
        raw = answer({"marks": marks, "box_2d": to_box_2d(*body), "text": "あいうえおかきくけ",
                      "columns": [{"marks": marks, "text": "あいうえおかきくけ"}]})
        self.assertGreaterEqual(px(som.resolve_response(raw, page)[0][0]["box_2d"])[2], 708)


if __name__ == "__main__":
    unittest.main()
