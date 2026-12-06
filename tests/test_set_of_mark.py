from pathlib import Path
import json
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from ObyG.core.batch_runner import OcrBatchRunner  # noqa: E402
from ObyG.core.config import AppConfig, RuntimeBatchConfig, load_config, save_config  # noqa: E402
from test_text_boxes import H, W, blank, covers, draw_column, px, to_box_2d  # noqa: E402


def answer(*entries) -> str:
    return json.dumps(list(entries), ensure_ascii=False)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestSetOfMark(unittest.TestCase):
    def setUp(self) -> None:
        img = blank()
        self.cols = [draw_column(img, 700 - i * 40, 200, 5) for i in range(2)]
        self.other = draw_column(img, 200, 900, 5)
        self.page = som.find_columns(img)

    def mark_of(self, col) -> int:
        for n, r in enumerate(self.page.rects, 1):
            if r[0] <= col[0] + 2 and r[2] >= col[2] - 2 and r[1] <= col[1] + 2:
                return n
        self.fail(f"no mark for {col}: {self.page.rects}")

    def test_each_column_gets_a_mark_and_selected_marks_make_the_box(self) -> None:
        marks = [self.mark_of(c) for c in self.cols]
        self.assertEqual(len(set(marks)), 2)
        raw = answer({"marks": marks, "box_2d": [0, 0, 10, 10], "text": "あ" * 10, "sfx": False})
        items, invalid = som.resolve_response(raw, self.page)
        self.assertFalse(invalid)
        got = px(items[0]["box_2d"])
        for c in self.cols:
            self.assertTrue(covers(got, c), (got, c))
        self.assertLess(got[3], self.other[1])

    def test_sound_effects_are_dropped_and_marks_stay_aligned_with_their_item(self) -> None:
        raw = answer(
            {"marks": [], "box_2d": [0, 0, 100, 900], "text": "うわあ", "sfx": True},
            {"marks": [self.mark_of(self.other)], "box_2d": [0, 0, 10, 10], "text": "かきくけこ", "sfx": False},
        )
        items, _ = som.resolve_response(raw, self.page)
        self.assertEqual([i["text"] for i in items], ["かきくけこ"])
        self.assertTrue(covers(px(items[0]["box_2d"]), self.other))

    def test_leaked_mark_number_is_removed_but_real_digits_stay(self) -> None:
        self.assertEqual(som.strip_leaked_mark_number("寂しかった！！３"), "寂しかった！！")
        self.assertEqual(som.strip_leaked_mark_number("点数は34"), "点数は34")
        self.assertEqual(som.strip_leaked_mark_number("第10話"), "第10話")

    def test_unmarked_item_without_box_is_reported_invalid(self) -> None:
        items, invalid = som.resolve_response(answer({"marks": [999], "text": "x"}), self.page)
        self.assertTrue(invalid)
        self.assertIsNone(items[0]["box_2d"])

    def test_build_request_sends_clean_and_marked_images(self) -> None:
        img = blank()
        draw_column(img, 500, 300, 5)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.png"
            Image.fromarray(img).save(path)
            request = som.build_request(path, 900)
            self.assertEqual(len(request.contents), 5)
            Image.fromarray(blank()).save(path)
            self.assertIsNone(som.build_request(path, 900))  # no text found: caller falls back


def draw_dots(img, x: int, y: int, n: int, size: int = 6, step: int = 12) -> tuple[int, int, int, int]:
    for k in range(n):
        img[y + k * step:y + k * step + size, x:x + size] = 0
    return (x, y, x + size, y + (n - 1) * step + size)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestDotsAndGroups(unittest.TestCase):
    @staticmethod
    def number(page, box) -> int:
        for n, r in enumerate(page.rects, 1):
            if r[0] <= box[0] + 3 and r[2] >= box[2] - 3 and r[1] <= box[1] + 3 and r[3] >= box[3] - 3:
                return n
        raise AssertionError(f"no mark for {box}: {page.rects}")

    def test_dot_columns_become_marks_but_screentone_does_not(self) -> None:
        img = blank()
        draw_column(img, 800, 100, 5)
        chains = [draw_dots(img, 400 + i * 45, 600, 9) for i in range(3)]
        for yy in range(1000, 1200, 12):  # screentone lattice
            for xx in range(100, 400, 12):
                img[yy:yy + 5, xx:xx + 5] = 0
        found = som.find_dot_chains(img, 24)
        self.assertEqual(sorted((int(c[0]), c[4]) for c in found), [(400, 9), (445, 9), (490, 9)])
        page = som.find_columns(img)
        self.assertEqual(sorted(page.chains.values()), [9, 9, 9])
        for chain in chains:
            self.number(page, chain)

    def test_bubble_of_dot_columns_gives_one_item_per_column_even_with_a_loose_answer(self) -> None:
        img = blank()
        draw_column(img, 800, 100, 5)
        chains = [draw_dots(img, 400 + i * 45, 600, 9) for i in range(3)]
        page = som.find_columns(img)
        guess = to_box_2d(360, 560, 540, 760)  # the model boxed the whole bubble and named no mark
        items, _ = som.resolve_response(answer({"marks": [], "box_2d": guess, "text": ".........", "sfx": False}), page)
        self.assertEqual([i["text"] for i in items], ["………"] * 3)
        lefts = [px(i["box_2d"])[0] for i in items]
        self.assertEqual(lefts, sorted(lefts, reverse=True))  # right to left
        for item, chain in zip(items, reversed(chains)):
            self.assertTrue(covers(px(item["box_2d"]), chain), (px(item["box_2d"]), chain))
            self.assertLess(px(item["box_2d"])[2] - px(item["box_2d"])[0], 30)

    def test_interjection_set_apart_in_the_same_bubble_is_split(self) -> None:
        img = blank()
        head = draw_column(img, 700, 200, 2)                      # short interjection, top right
        body = [draw_column(img, 640 - i * 34, 262, 6) for i in range(2)]  # starts below it
        page = som.find_columns(img)
        columns = [{"marks": [self.number(page, head)], "text": "あら"}] + [
            {"marks": [self.number(page, c)], "text": t} for c, t in zip(body, ["かきくけこさ", "しすせそたち"])
        ]
        marks = [m for c in columns for m in c["marks"]]
        raw = answer({"marks": marks, "box_2d": [0, 0, 500, 900], "text": "あらかきくけこさしすせそたち", "columns": columns, "sfx": False})
        items, _ = som.resolve_response(raw, page)
        self.assertEqual([i["text"] for i in items], ["あら", "かきくけこさしすせそたち"])
        self.assertLessEqual(px(items[0]["box_2d"])[3], px(items[1]["box_2d"])[1] + 6)

    def test_second_cluster_after_a_wide_gap_and_a_step_down_is_split(self) -> None:
        img = blank()
        first = [draw_column(img, 800 - i * 34, 200, 5) for i in range(2)]
        second = [draw_column(img, 702 - i * 34, 262, 5) for i in range(3)]
        page = som.find_columns(img)
        texts = ["あいうえお"] * 2 + ["かきくけこ"] * 3
        columns = [{"marks": [self.number(page, c)], "text": t} for c, t in zip(first + second, texts)]
        raw = answer({"marks": [], "box_2d": [0, 0, 500, 900], "text": "".join(texts), "columns": columns, "sfx": False})
        items, _ = som.resolve_response(raw, page)
        self.assertEqual([i["text"] for i in items], ["あいうえお" * 2, "かきくけこ" * 3])

    def test_ordinary_block_and_mismatching_columns_stay_whole(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 32, 200, 6) for i in range(3)]
        page = som.find_columns(img)
        columns = [{"marks": [self.number(page, c)], "text": "あいうえおか"} for c in cols]
        whole = answer({"marks": [], "box_2d": [0, 0, 500, 900], "text": "あいうえおか" * 3, "columns": columns, "sfx": False})
        self.assertEqual(len(som.resolve_response(whole, page)[0]), 1)
        wrong = answer({"marks": [], "box_2d": [0, 0, 500, 900], "text": "べつの文", "columns": columns, "sfx": False})
        self.assertEqual(len(som.resolve_response(wrong, page)[0]), 1)

    def test_forgotten_column_is_taken_back(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 32, 200, 6) for i in range(3)]
        page = som.find_columns(img)
        marks = [self.number(page, c) for c in cols[1:]]
        raw = answer({"marks": marks, "box_2d": to_box_2d(600, 200, 700, 360), "text": "あ" * 18, "sfx": False})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, cols[0]), (got, cols[0]))

    def test_trailing_and_leading_dots_are_boxed_in_a_wide_block(self) -> None:
        img = blank()
        cols = [draw_column(img, 700 - i * 32, 300, 4) for i in range(5)]  # wider than tall
        last = cols[-1]
        tail = draw_dots(img, last[0] + 9, last[3] + 10, 3, size=5, step=9)
        lead = draw_dots(img, cols[0][2] + 14, 300, 6)
        page = som.find_columns(img)
        marks = [self.number(page, (c[0], c[1], c[2], c[3])) for c in cols]
        raw = answer({"marks": marks, "box_2d": to_box_2d(560, 300, 730, 410), "text": "……" + "あいうえ" * 5 + "…", "sfx": False})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, tail), (got, tail))
        self.assertTrue(covers(got, lead), (got, lead))

    def test_right_side_furigana_is_absorbed_without_crossing_wall_or_screentone(self) -> None:
        def marks_for(page, box) -> list[int]:
            return [
                n for n, r in enumerate(page.rects, 1)
                if r[0] >= box[0] - 3 and r[2] <= box[2] + 3 and r[1] >= box[1] - 3 and r[3] <= box[3] + 3
            ]

        img = blank()
        col = draw_column(img, 700, 200, 5)
        # Small furigana glyphs just to the right of the vertical column
        for k in range(3):
            img[205 + k * 14:213 + k * 14, col[2] + 6:col[2] + 13] = 0
        page = som.find_columns(img)
        raw = answer({"marks": marks_for(page, col), "box_2d": to_box_2d(*col), "text": "あいうえお"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertGreaterEqual(got[2], col[2] + 13, got)

        # Bubble wall between column and right-side glyphs blocks absorption
        img_walled = blank()
        col_w = draw_column(img_walled, 700, 200, 5)
        img_walled[190:380, col_w[2] + 4:col_w[2] + 6] = 0
        for k in range(3):
            img_walled[205 + k * 14:213 + k * 14, col_w[2] + 10:col_w[2] + 17] = 0
        page_w = som.find_columns(img_walled)
        raw_w = answer({"marks": marks_for(page_w, col_w), "box_2d": to_box_2d(*col_w), "text": "あいうえお"})
        got_w = px(som.resolve_response(raw_w, page_w)[0][0]["box_2d"])
        self.assertLess(got_w[2], col_w[2] + 12, got_w)

        # Dense screentone lattice to the right is not absorbed
        img_tone = blank()
        col_t = draw_column(img_tone, 700, 200, 5)
        for yy in range(200, 350, 10):
            for xx in range(col_t[2] + 6, col_t[2] + 36, 10):
                img_tone[yy:yy + 4, xx:xx + 4] = 0
        page_t = som.find_columns(img_tone)
        raw_t = answer({"marks": marks_for(page_t, col_t), "box_2d": to_box_2d(*col_t), "text": "あいうえお"})
        got_t = px(som.resolve_response(raw_t, page_t)[0][0]["box_2d"])
        self.assertLess(got_t[2], col_t[2] + 15, got_t)

    def test_light_text_on_dark_or_colored_ground_tightens_or_falls_back_to_guess(self) -> None:
        # Vertical white text on dark red/grey background with a loose guess
        img = blank()
        draw_column(img, 820, 120, 4)  # anchor dark column so find_columns finds page.ch
        img[260:550, 440:560] = 115    # dark-colored bubble background (median < 155)
        for k in range(4):
            img[300 + k * 34:324 + k * 34, 488:512] = 250  # bright white glyphs
        img[320:330, 495:505] = 20     # tiny dark speck inside bubble
        page = som.find_columns(img)
        loose_guess = to_box_2d(440, 260, 560, 550)
        raw = answer({"marks": [], "box_2d": loose_guess, "text": "あいうえ"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, (488, 300, 512, 426)), got)
        self.assertLess(got[2] - got[0], 70, got)  # tightened around white glyphs, not full loose bubble

        # Horizontal white English text on black background
        img_en = blank()
        draw_column(img_en, 820, 120, 4)
        img_en[600:700, 200:520] = 20
        for k in range(6):
            img_en[636:660, 250 + k * 32:274 + k * 32] = 250
        page_en = som.find_columns(img_en)
        guess_en = to_box_2d(200, 600, 520, 700)
        raw_en = answer({"marks": [], "box_2d": guess_en, "text": "HELLO!"})
        got_en = px(som.resolve_response(raw_en, page_en)[0][0]["box_2d"])
        self.assertTrue(covers(got_en, (250, 636, 434, 660)), got_en)

        # Solid dark background without separable bright glyphs falls back to guess
        img_solid = blank()
        draw_column(img_solid, 820, 120, 4)
        img_solid[600:740, 200:340] = 40
        page_s = som.find_columns(img_solid)
        guess_s = to_box_2d(200, 600, 340, 740)
        raw_s = answer({"marks": [], "box_2d": guess_s, "text": "あいうえお"})
        got_s = px(som.resolve_response(raw_s, page_s)[0][0]["box_2d"])
        self.assertGreaterEqual(got_s[2] - got_s[0], 130, got_s)

    def test_bottom_punctuation_and_longer_column_tail_are_absorbed(self) -> None:
        # >6-char multi-column vertical sentence ending in ... below leftmost column
        img = blank()
        cols = [draw_column(img, 700 - i * 40, 200, 5) for i in range(2)]
        left_col = cols[1]
        for k in range(3):
            img[left_col[3] + 10 + k * 9:left_col[3] + 14 + k * 9, left_col[0] + 10:left_col[0] + 14] = 0
        page = som.find_columns(img)
        marks = [self.number(page, c) for c in cols]
        raw = answer({"marks": marks, "box_2d": to_box_2d(660, 200, 724, 385), "text": "あいうえおかきくけこ…"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertGreaterEqual(got[3], left_col[3] + 32, got)

        # Multi-column vertical bubble ending in ! below leftmost column
        img_b = blank()
        cols_b = [draw_column(img_b, 700 - i * 40, 200, 4) for i in range(2)]
        left_b = cols_b[1]
        img_b[left_b[3] + 6:left_b[3] + 22, left_b[0] + 10:left_b[0] + 15] = 0
        img_b[left_b[3] + 26:left_b[3] + 31, left_b[0] + 10:left_b[0] + 15] = 0
        page_b = som.find_columns(img_b)
        marks_b = [self.number(page_b, c) for c in cols_b]
        raw_b = answer({"marks": marks_b, "box_2d": to_box_2d(660, 200, 724, 355), "text": "あいうえおかきく！"})
        got_b = px(som.resolve_response(raw_b, page_b)[0][0]["box_2d"])
        self.assertGreaterEqual(got_b[3], left_b[3] + 31, got_b)

        # Single column > 8 chars ending in closing bracket absorbs tail glyph
        img_c = blank()
        col_c = draw_column(img_c, 700, 200, 9)
        img_c[col_c[3] + 10:col_c[3] + 22, col_c[0] + 6:col_c[0] + 18] = 0
        page_c = som.find_columns(img_c)
        c_marks = [
            n for n, r in enumerate(page_c.rects, 1)
            if r[0] >= col_c[0] - 2 and r[2] <= col_c[2] + 2 and r[3] <= col_c[3] + 2
        ]
        raw_c = answer({"marks": c_marks, "box_2d": to_box_2d(700, 200, 724, col_c[3] + 26), "text": "あいうえおかきくけ」"})
        got_c = px(som.resolve_response(raw_c, page_c)[0][0]["box_2d"])
        self.assertGreaterEqual(got_c[3], col_c[3] + 22, got_c)

    def test_capacity_supplementation_and_horizontal_line_merge(self) -> None:
        # Selected only inner column when text needs 2 columns -> pulls outer column inside guess
        img = blank()
        cols = [draw_column(img, 700 - i * 44, 200, 5) for i in range(2)]
        page = som.find_columns(img)
        inner_mark = self.number(page, cols[0])
        guess = to_box_2d(cols[1][0] - 4, 196, cols[0][2] + 4, cols[0][3] + 4)
        raw = answer({"marks": [inner_mark], "box_2d": guess, "text": "あいうえおかきくけこ"})
        got = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertTrue(covers(got, cols[1]), (got, cols[1]))

        # Stacked horizontal English lines in same bubble merge into one utterance
        img_h = blank()
        draw_column(img_h, 820, 120, 4)  # anchor vertical column so find_columns computes page.ch
        for k in range(5):
            img_h[400:420, 300 + k * 22:318 + k * 22] = 0
            img_h[404:416, 304 + k * 22:314 + k * 22] = 255
            img_h[438:458, 300 + k * 22:318 + k * 22] = 0
            img_h[442:454, 304 + k * 22:314 + k * 22] = 255
        page_h = som.find_columns(img_h)
        m1 = next(n for n, r in enumerate(page_h.rects, 1) if r[0] < 500 and r[1] <= 405 and r[3] <= 430)
        m2 = next(n for n, r in enumerate(page_h.rects, 1) if r[0] < 500 and r[1] >= 435 and r[3] >= 455)
        raw_h = answer(
            {"marks": [m1], "box_2d": to_box_2d(296, 396, 412, 424), "text": "HELLO"},
            {"marks": [m2], "box_2d": to_box_2d(296, 434, 412, 462), "text": "WORLD!"},
        )
        items_h, _ = som.resolve_response(raw_h, page_h)
        self.assertEqual([i["text"] for i in items_h], ["HELLO WORLD!"])

        # A horizontal bubble wall between the two English lines blocks the merge
        img_hw = img_h.copy()
        img_hw[428:431, 290:420] = 0
        page_hw = som.find_columns(img_hw)
        mw1 = next(n for n, r in enumerate(page_hw.rects, 1) if r[0] < 500 and r[1] <= 405 and r[3] <= 428)
        mw2 = next(n for n, r in enumerate(page_hw.rects, 1) if r[0] < 500 and r[1] >= 435 and r[3] >= 455)
        raw_hw = answer(
            {"marks": [mw1], "box_2d": to_box_2d(296, 396, 412, 424), "text": "HELLO"},
            {"marks": [mw2], "box_2d": to_box_2d(296, 434, 412, 462), "text": "WORLD!"},
        )
        items_hw, _ = som.resolve_response(raw_hw, page_hw)
        self.assertEqual([i["text"] for i in items_hw], ["HELLO", "WORLD!"])

        # English sentences ending with a single period stay separate even without a wall
        raw_period = answer(
            {"marks": [m1], "box_2d": to_box_2d(296, 396, 412, 424), "text": "HELLO."},
            {"marks": [m2], "box_2d": to_box_2d(296, 434, 412, 462), "text": "WORLD."},
        )
        items_period, _ = som.resolve_response(raw_period, page_h)
        self.assertEqual([i["text"] for i in items_period], ["HELLO.", "WORLD."])


class TestSkipFailingPage(unittest.TestCase):
    def test_page_is_skipped_after_max_retries_and_batch_continues(self) -> None:
        calls: dict[str, int] = {}

        def ocr(path, cfg):
            calls[path.name] = calls.get(path.name, 0) + 1
            if path.name == "1.png":
                raise RuntimeError("503 UNAVAILABLE")
            return [{"id": 1, "text": "ok"}]

        logs: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp) / "1.png", Path(tmp) / "2.png"]
            cp = Path(tmp) / "cp.json"
            done: dict = {}
            runner = OcrBatchRunner(
                files, RuntimeBatchConfig("k", "m", "high", 1), ocr,
                on_log=logs.append, on_complete=done.update, checkpoint_file=cp,
                request_delay=0, max_retry_delay=0.1, sleep_slice=0.005, max_page_retries=2,
            )
            runner.start()
            self.assertTrue(runner.wait(10))
            saved = json.loads(cp.read_text(encoding="utf-8"))["pages"]
        self.assertEqual(calls, {"1.png": 3, "2.png": 1})  # first try + 2 retries
        self.assertTrue(done[0].failed)
        self.assertFalse(done[1].failed)
        self.assertEqual(list(saved), ["2.png"])  # failed page is retried on resume
        self.assertTrue(any("Trang lỗi" in line and "1.png" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
