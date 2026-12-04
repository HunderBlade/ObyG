"""Lines are edited as plain text; furigana comes back only while the furigana view is on."""

import unittest

from PIL import Image

from ObyG.core.furigana import PageRuby
from ObyG.ui.page_picker import draw_boxes_on_thumbnail
from ObyG.ui.ruby_view import selected_text


class TestPageRuby(unittest.TestCase):
    def test_plain_while_editing_and_annotated_again_on_request(self) -> None:
        store = PageRuby()
        original = [{"id": 1, "text": "成績《せいせき》が"}, {"id": 2, "text": "｜お前《おまえ》も"}]
        plain = store.take(original)
        self.assertEqual([i["text"] for i in plain], ["成績が", "お前も"])
        self.assertEqual([i["text"] for i in store.restore(plain)], [i["text"] for i in original])

    def test_an_edited_line_keeps_the_readings_of_the_words_still_in_it(self) -> None:
        store = PageRuby()
        store.take([{"id": 1, "text": "成績《せいせき》が"}])
        self.assertEqual(store.restore([{"id": 1, "text": "私の成績は"}])[0]["text"], "私の成績《せいせき》は")


class TestSelectionAndThumbnails(unittest.TestCase):
    def test_copied_text_keeps_or_drops_the_readings(self) -> None:
        units = [(0, None, "成績", "せいせき"), (0, None, "が", None), (1, None, "魔王", "まおう")]
        self.assertEqual(selected_text(units, 2, 0), "成績《せいせき》が\n魔王《まおう》")
        self.assertEqual(selected_text(units, 0, 2, furigana=False), "成績が\n魔王")

    def test_boxes_are_outlined_on_the_thumbnail(self) -> None:
        thumb = draw_boxes_on_thumbnail(Image.new("RGB", (100, 100), "white"), [{"box_2d": [100, 200, 500, 600]}])
        self.assertNotEqual(thumb.getpixel((20, 30)), (255, 255, 255))
        self.assertEqual(thumb.getpixel((40, 30)), (255, 255, 255))


if __name__ == "__main__":
    unittest.main()
