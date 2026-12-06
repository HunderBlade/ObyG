"""Furigana: every printed reading stays with its own characters, and only the checkbox decides the file."""

import unittest

from ObyG.core import furigana, prompts
from ObyG.core import som_grouping
from ObyG.core.som_types import _Block, _Page
from ObyG.ui.ruby_view import RubyViewMixin


class _Host(RubyViewMixin):
    def __init__(self, checkbox: bool, view: bool) -> None:
        self._checkbox = checkbox
        self.ruby_view_visible = view
        self.ocr_results = {0: [{"id": 1, "text": "学校に行く"}]}
        self.page_ruby = {}
        self._take_furigana(0, [{"id": 1, "text": "学校《がっこう》に行く"}])

    def _export_furigana_selected(self) -> bool:
        return self._checkbox


class TestSplitBlocksKeepTheirOwnReadings(unittest.TestCase):
    def test_a_word_printed_in_both_halves_keeps_a_reading_in_both(self) -> None:
        page = _Page(None, [], None, 20.0, [], {})
        ruby = [("勉強", "べんきょう"), ("寂", "さび"), ("勉強", "べんきょう")]
        block = _Block("", None, [], [], ruby=ruby)
        parts = [("勉強すれば", [(300, 0, 320, 100)]), ("寂しくも勉強も", [(100, 0, 120, 100)])]

        first, second = som_grouping._with_loose_dots(block, parts, page)

        self.assertEqual(first.ruby, [("勉強", "べんきょう")])
        self.assertEqual(second.ruby, [("寂", "さび"), ("勉強", "べんきょう")])

    def test_a_word_twice_in_one_half_takes_both_readings(self) -> None:
        page = _Page(None, [], None, 20.0, [], {})
        block = _Block("", None, [], [], ruby=[("人", "ひと"), ("人", "びと")])
        parts = [("人人", [(300, 0, 320, 100)]), ("と言う", [(100, 0, 120, 100)])]

        first, second = som_grouping._with_loose_dots(block, parts, page)

        self.assertEqual(first.ruby, [("人", "ひと"), ("人", "びと")])
        self.assertEqual(second.ruby, [])


class TestPrintedReadingsAreNotJudged(unittest.TestCase):
    def test_a_reading_that_repeats_its_kana_base_is_kept(self) -> None:
        pairs = furigana.clean_pairs([{"base": "リリ", "reading": "リリ"}])
        self.assertEqual(pairs, [("リリ", "リリ")])

    def test_both_prompts_forbid_invented_readings_and_ask_for_exact_placement(self) -> None:
        for prompt in (prompts.RUBY_PROMPT, prompts.REGION_RUBY_PROMPT):
            self.assertIn("only when small characters are actually printed", prompt)
            self.assertIn("one entry per character", prompt)


class TestOnlyTheCheckboxDecidesTheFile(unittest.TestCase):
    def test_looking_at_furigana_does_not_change_what_is_saved(self) -> None:
        self.assertEqual(_Host(checkbox=False, view=True)._export_results()[0][0]["text"], "学校に行く")
        self.assertEqual(_Host(checkbox=True, view=False)._export_results()[0][0]["text"], "学校《がっこう》に行く")



class TestReadingsNeverMoveTheText(unittest.TestCase):
    def test_characters_sit_where_the_plain_line_puts_them(self) -> None:
        from ObyG.ui.ruby_view import place_units

        measure = lambda s: 10 * len(s)
        annotated = place_units("私《わたくし》の成績《せいせき》は", measure)
        plain = place_units("私の成績は", measure)
        self.assertEqual([u[:3] for u in annotated], [(0, 10, "私"), (10, 10, "の"), (20, 20, "成績"), (40, 10, "は")])
        self.assertEqual([u[0] for u in plain], [0, 10, 20, 30, 40])
        self.assertEqual(annotated[2][3], "せいせき")


if __name__ == "__main__":
    unittest.main()
