"""A column the model read must not vanish from the box, and a number far off to the corner is wrong."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from test_reading_layout import draw_column, number  # noqa: E402
from test_set_of_mark import answer  # noqa: E402
from test_text_boxes import blank, px, to_box_2d  # noqa: E402


def glyph(img, x, y, size):
    """A large hollow character, many times the size of body lettering."""
    img[y:y + size, x:x + size] = 0
    inner = size // 4
    img[y + inner:y + size - inner, x + inner:x + size - inner] = 255
    return (x, y, x + size, y + size)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestLargeShortWord(unittest.TestCase):
    def test_a_big_first_character_with_its_own_column_stays_in_the_box(self) -> None:
        img = blank()
        for x in (150, 190, 230):  # body text that sets the page's usual character size
            draw_column(img, x, 100, 12)
        top, low = glyph(img, 600, 300, 96), glyph(img, 608, 440, 70)
        page = som.find_columns(img)
        marks = [number(page, top), number(page, low)]
        guess = (590, 322, 690, 515)  # the model's box starts a little below the first character
        raw = answer({"marks": marks, "box_2d": to_box_2d(*guess), "text": "テノ。",
                      "columns": [{"marks": [marks[0]], "text": "テ"}, {"marks": [marks[1]], "text": "ノ。"}]})
        box = px(som.resolve_response(raw, page)[0][0]["box_2d"])
        self.assertLessEqual(box[1], 308)

    def test_a_mark_diagonally_away_from_a_filled_box_is_a_wrong_number(self) -> None:
        img = blank()
        body = draw_column(img, 600, 700, 6)
        stray = draw_column(img, 520, 570, 3)  # up and to the left: neither beside nor above the block
        page = som.find_columns(img)
        mine, away = number(page, body) - 1, number(page, stray) - 1
        columns = [("あいう", [mine]), ("えおか", [away]), ("きくけ", [mine])]
        kept = som._drop_outliers([mine, away], "あいうえおかきくけ", (590, 700, 634, 960), page, columns)
        self.assertEqual(kept, [mine])


class TestLatinLinesKeepTheirSpace(unittest.TestCase):
    def test_wrapped_latin_lines_are_joined_with_a_space_and_japanese_without(self) -> None:
        latin = [([], "NEW HORAIZON"), ([], "English Course 1")]
        self.assertEqual(som._choose_text("NEW HORAIZON English Course 1", latin), "NEW HORAIZON English Course 1")
        self.assertEqual(som._choose_text("勉強 すれば", [([], "勉強"), ([], "すれば")]), "勉強すれば")

if __name__ == "__main__":
    unittest.main()
