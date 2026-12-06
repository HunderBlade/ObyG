from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import furigana, text_boxes  # noqa: E402
from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core.config import AppConfig, load_config, save_config  # noqa: E402
from ObyG.ui.page_picker import page_caption  # noqa: E402
from ObyG.ui.preview_crop import PreviewCropMixin  # noqa: E402
from test_set_of_mark import TestDotsAndGroups, answer  # noqa: E402
from test_text_boxes import blank, draw_column, to_box_2d  # noqa: E402


class TestFuriganaText(unittest.TestCase):
    def test_annotate_uses_bar_only_when_the_base_is_not_a_plain_kanji_run(self) -> None:
        pairs = [("成績", "せいせき"), ("女", "リリ")]
        out = furigana.annotate("成績が少女", pairs)
        self.assertEqual(out, "成績《せいせき》が少｜女《リリ》")
        self.assertEqual(pairs, [])
        self.assertEqual(furigana.strip_ruby(out), "成績が少女")

    def test_parse_segments_and_unused_pairs(self) -> None:
        self.assertEqual(furigana.parse_segments("あ本分《ほんぶん》は"), [("あ", None), ("本分", "ほんぶん"), ("は", None)])
        pairs = [("勉強", "べんきょう")]
        self.assertEqual(furigana.annotate("本分", pairs), "本分")
        self.assertEqual(len(pairs), 1)

    def test_each_occurrence_gets_one_reading(self) -> None:
        pairs = [("今", "いま"), ("今", "こん")]
        self.assertEqual(furigana.annotate("今と今", pairs), "今《いま》と今《こん》")

    def test_clean_pairs_rejects_garbage(self) -> None:
        raw = [{"base": "本", "reading": "ほん"}, {"base": "", "reading": "x"}, {"base": "a《", "reading": "b"}, "z"]
        self.assertEqual(furigana.clean_pairs(raw), [("本", "ほん")])

class TestFuriganaInOcr(unittest.TestCase):
    def test_readings_are_added_to_the_final_text_without_moving_boxes(self) -> None:
        img = blank()
        col = draw_column(img, 700, 300, 5)
        page = som.find_columns(img)
        entry = {"marks": [TestDotsAndGroups.number(page, col)], "box_2d": to_box_2d(*col), "text": "成績がやば"}
        plain = som.resolve_response(answer(entry), page)[0]
        annotated = som.resolve_response(answer({**entry, "ruby": [{"base": "成績", "reading": "せいせき"}]}), page)[0]
        self.assertEqual(annotated[0]["text"], "成績《せいせき》がやば")
        self.assertEqual(annotated[0]["box_2d"], plain[0]["box_2d"])

    def test_request_asks_for_furigana_only_when_enabled(self) -> None:
        from PIL import Image

        img = blank()
        draw_column(img, 500, 300, 5)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.png"
            Image.fromarray(img).save(path)
            off, on = som.build_request(path, 900), som.build_request(path, 900, furigana=True)
        self.assertNotIn("FURIGANA:", off.contents[-1])
        self.assertIn("FURIGANA:", on.contents[-1])
        self.assertNotEqual(off.schema, on.schema)


class TestFuriganaConfig(unittest.TestCase):
    def test_defaults_persists_and_ignores_legacy_use_furigana_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"api_key": "k", "use_furigana": False}), encoding="utf-8")
            loaded = load_config(path)
            self.assertFalse(hasattr(loaded, "use_furigana"))
            self.assertFalse(loaded.export_furigana)
            save_config(path, AppConfig(api_key="k", export_furigana=True))
            raw_saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("use_furigana", raw_saved)
            reloaded = load_config(path)
            self.assertTrue(reloaded.export_furigana)


class _Pages(PreviewCropMixin):
    def __init__(self) -> None:
        self.image_files = [Path(f"{n}.png") for n in range(5)]
        self.current_img_index = 0
        self.is_edit_mode = True
        self.calls: list[str] = []

    def _flush_typing_snapshot(self):
        self.calls.append("flush")

    def save_current_edit_text(self):
        self.calls.append(f"save {self.current_img_index}")

    def load_preview_image(self, index):
        self.calls.append(f"load {index}")

    def populate_edit_table(self, index):
        self.calls.append(f"fill {index}")


class TestPageJump(unittest.TestCase):
    def test_jump_saves_the_current_page_first_and_ignores_bad_targets(self) -> None:
        pages = _Pages()
        pages.go_to_page(3)
        self.assertEqual(pages.calls, ["flush", "save 0", "load 3", "fill 3"])
        pages.calls.clear()
        for target in (3, -1, 5):
            pages.go_to_page(target)
        self.assertEqual(pages.calls, [])

    def test_caption_shows_line_count_or_warning(self) -> None:
        self.assertEqual(page_caption(0, "1.png", [{}, {}], True), "1 · 1.png\n2 dòng")
        self.assertIn("chưa có chữ", page_caption(1, "2.png", [], True))
        self.assertEqual(page_caption(1, "2.png", None, False), "2 · 2.png")


class TestColumnListQuirks(unittest.TestCase):
    def test_columns_listed_back_to_front_follow_the_block_text(self) -> None:
        columns = [([3], "だからな。"), ([2], "期末で")]
        ordered = som._columns_in_text_order(columns, "期末でだからな。")
        self.assertEqual([t for _, t in ordered], ["期末で", "だからな。"])
        self.assertEqual(som._choose_text("期末でだからな。", columns), "期末でだからな。")

    def test_columns_that_do_not_add_up_to_the_text_are_left_alone(self) -> None:
        columns = [([1], "するべき"), ([2], "なのでは？")]
        self.assertIs(som._columns_in_text_order(columns, "するべきなのはでは？"), columns)


class TestResetAllPreservesOriginalFurigana(unittest.TestCase):
    def test_reset_after_reocr_restores_original_or_clears_new_furigana(self) -> None:
        from ObyG.ui.editor_panel import EditorPanelMixin
        from ObyG.ui.ruby_view import RubyViewMixin

        class _ResetHost(EditorPanelMixin, RubyViewMixin):
            def __init__(self, orig_items: list[dict]) -> None:
                self.current_img_index = 0
                self.is_edit_mode = True
                self.original_ocr_results = {0: [dict(it) for it in orig_items]}
                self.ocr_results = {0: self._take_furigana(0, orig_items)}
                self.edit_rows = []
                self.selected_row_index = -1
                self.populated: list[int] = []

            def _flush_typing_snapshot(self) -> None:
                pass

            def populate_edit_table(self, index: int, select_default: bool = True) -> None:
                self.populated.append(index)

            def _record_structural_snapshot(self) -> None:
                pass

        host = _ResetHost([{"id": 1, "text": "学校《がっこう》に行く"}])
        host.ocr_results[0] = host._take_furigana(0, [{"id": 1, "text": "先生《せんせい》"}], replace=True)
        host.reset_page_text()
        self.assertEqual(host.ocr_results[0][0]["text"], "学校に行く")
        self.assertEqual(host._with_furigana(0, host.ocr_results[0])[0]["text"], "学校《がっこう》に行く")

        plain_host = _ResetHost([{"id": 1, "text": "ただの文"}])
        plain_host.ocr_results[0] = plain_host._take_furigana(0, [{"id": 1, "text": "漢字《かんじ》"}], replace=True)
        plain_host.reset_page_text()
        self.assertEqual(plain_host.ocr_results[0][0]["text"], "ただの文")
        self.assertEqual(plain_host._with_furigana(0, plain_host.ocr_results[0])[0]["text"], "ただの文")


if __name__ == "__main__":
    unittest.main()
