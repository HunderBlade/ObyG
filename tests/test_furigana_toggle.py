"""Lines are edited as plain text; furigana comes back only while the furigana view is on."""

import unittest

from ObyG.core.furigana import PageRuby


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


if __name__ == "__main__":
    unittest.main()
