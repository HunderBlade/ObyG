import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from ObyG.core.config import (  # noqa: E402
    PROMPT_MODE_LABELS,
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    PROMPT_MODE_MANGA_VI,
    AppConfig,
    RuntimeBatchConfig,
    is_sfx_prompt_mode,
    load_config,
    normalize_prompt_mode,
    save_config,
)
from ObyG.core.prompts import (  # noqa: E402
    PROMPT,
    PROMPT_JP_SFX,
    REGION_OCR_PROMPT,
    REGION_OCR_PROMPT_JP_SFX,
    REGION_RUBY_PROMPT,
    RUBY_PROMPT,
    SOM_PROMPT,
    SOM_PROMPT_SFX,
    dedupe_sfx_prefix,
    format_sfx_text,
    get_ocr_prompt,
    parse_ocr_response_items,
    parse_ocr_response_texts,
)
from ObyG.core.translator import (  # noqa: E402
    MANGA_TRANSLATION_PROMPT,
    reconcile_page_translations,
    translate_chapter,
)
from ObyG.ui.editor_panel import EditorPanelMixin  # noqa: E402
from ObyG.ui.ocr_workflow import OcrWorkflowMixin  # noqa: E402
from test_text_boxes import blank, draw_column, to_box_2d  # noqa: E402


def _answer(*entries) -> str:
    return json.dumps(list(entries), ensure_ascii=False)


class TestMangaJpSfxConfigAndPrompts(unittest.TestCase):
    def test_prompt_mode_labels_and_normalization(self) -> None:
        self.assertEqual(
            list(PROMPT_MODE_LABELS.values()),
            ["Manga (JP / EN)", "Manga (JP + SFX)", "Manga Tiếng Việt (VI)"],
        )
        self.assertEqual(normalize_prompt_mode("manga_jp_sfx"), PROMPT_MODE_MANGA_JP_SFX)
        self.assertEqual(normalize_prompt_mode("Manga (JP + SFX)"), PROMPT_MODE_MANGA_JP_SFX)
        self.assertEqual(normalize_prompt_mode("jp+sfx"), PROMPT_MODE_MANGA_JP_SFX)
        self.assertEqual(normalize_prompt_mode("jp_sfx"), PROMPT_MODE_MANGA_JP_SFX)
        self.assertTrue(is_sfx_prompt_mode("Manga (JP + SFX)"))
        self.assertFalse(is_sfx_prompt_mode(PROMPT_MODE_MANGA_JP_EN))
        self.assertFalse(is_sfx_prompt_mode(PROMPT_MODE_MANGA_VI))

    def test_config_round_trip_persists_manga_jp_sfx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(cfg_path, AppConfig(prompt_mode=PROMPT_MODE_MANGA_JP_SFX))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.prompt_mode, PROMPT_MODE_MANGA_JP_SFX)

    def test_get_ocr_prompt_selects_jp_sfx_prompts(self) -> None:
        self.assertIs(get_ocr_prompt(PROMPT_MODE_MANGA_JP_SFX, is_region=False), PROMPT_JP_SFX)
        self.assertIs(get_ocr_prompt("Manga (JP + SFX)", is_region=True), REGION_OCR_PROMPT_JP_SFX)
        self.assertIs(get_ocr_prompt(PROMPT_MODE_MANGA_JP_EN, is_region=False), PROMPT)
        self.assertIs(get_ocr_prompt(PROMPT_MODE_MANGA_JP_EN, is_region=True), REGION_OCR_PROMPT)

    def test_sfx_prefix_helpers_and_parser_dedupe(self) -> None:
        self.assertEqual(format_sfx_text("ドゴォォン"), "[SFX] ドゴォォン")
        self.assertEqual(format_sfx_text("[SFX] ドゴォォン"), "[SFX] ドゴォォン")
        self.assertEqual(format_sfx_text("[sfx] [SFX] ドゴォォン"), "[SFX] ドゴォォン")
        self.assertEqual(format_sfx_text("   "), "")

        self.assertEqual(dedupe_sfx_prefix("[SFX] [sfx] ザザッ"), "[SFX] ザザッ")
        self.assertEqual(dedupe_sfx_prefix("普通のセリフ"), "普通のセリフ")

        texts = parse_ocr_response_texts('["[SFX] [SFX] ドンッ", "待て！"]')
        self.assertEqual(texts, ["[SFX] ドンッ", "待て！"])

        items, invalid = parse_ocr_response_items('[{"box_2d": [10, 10, 50, 50], "text": "[sfx] [SFX] バッ"}]')
        self.assertFalse(invalid)
        self.assertEqual(items[0]["text"], "[SFX] バッ")


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestSetOfMarkSfx(unittest.TestCase):
    def setUp(self) -> None:
        img = blank()
        self.dialogue_col = draw_column(img, 760, 200, 5)
        self.sfx_col = draw_column(img, 500, 350, 4)
        self.incidental_col = draw_column(img, 200, 700, 4)
        self.page = som.find_columns(img)

    def _mark_of(self, col) -> int:
        for n, r in enumerate(self.page.rects, 1):
            if r[0] <= col[0] + 2 and r[2] >= col[2] - 2 and r[1] <= col[1] + 2:
                return n
        self.fail(f"no mark for {col}: {self.page.rects}")

    def test_marks_supported_and_build_request_for_jp_sfx(self) -> None:
        self.assertTrue(som.marks_supported(PROMPT_MODE_MANGA_JP_SFX))
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "page.png"
            Image.fromarray(self.page.gray).convert("RGB").save(img_path)
            req = som.build_request(img_path, 900, furigana=True, include_sfx=True)
            self.assertIsNotNone(req)
            self.assertTrue(req.include_sfx)
            self.assertIn(SOM_PROMPT_SFX, req.contents[-1])
            self.assertIn(RUBY_PROMPT, req.contents[-1])

            req_plain = som.build_request(img_path, 900, furigana=False, include_sfx=False)
            self.assertIsNotNone(req_plain)
            self.assertFalse(req_plain.include_sfx)
            self.assertEqual(req_plain.contents[-1], SOM_PROMPT)

    def test_resolve_response_include_sfx_keeps_and_prefixes_sfx_in_reading_order(self) -> None:
        m_dlg = self._mark_of(self.dialogue_col)
        m_sfx = self._mark_of(self.sfx_col)
        m_inc = self._mark_of(self.incidental_col)

        raw = _answer(
            {
                "marks": [m_dlg],
                "box_2d": to_box_2d(*self.dialogue_col),
                "text": "待ってくれ",
                "columns": [{"marks": [m_dlg], "text": "待ってくれ"}],
                "ruby": [{"base": "待", "reading": "ま"}],
                "sfx": False,
                "incidental": False,
            },
            {
                "marks": [m_sfx],
                "box_2d": to_box_2d(*self.sfx_col),
                "text": "[SFX] ドゴォォン",
                "columns": [{"marks": [m_sfx], "text": "[SFX] ドゴォォン"}],
                "ruby": [],
                "sfx": True,
                "incidental": False,
            },
            {
                "marks": [m_inc],
                "box_2d": to_box_2d(*self.incidental_col),
                "text": "34点",
                "columns": [{"marks": [m_inc], "text": "34点"}],
                "ruby": [],
                "sfx": False,
                "incidental": True,
            },
        )

        with_sfx, _ = som.resolve_response(raw, self.page, include_sfx=True)
        self.assertEqual([i["text"] for i in with_sfx], ["待《ま》ってくれ", "[SFX] ドゴォォン"])

        without_sfx, _ = som.resolve_response(raw, self.page, include_sfx=False)
        self.assertEqual([i["text"] for i in without_sfx], ["待《ま》ってくれ"])

    def test_resolve_response_does_not_drop_short_kana_sfx_when_include_sfx(self) -> None:
        m_sfx = self._mark_of(self.sfx_col)
        raw = _answer(
            {
                "marks": [m_sfx],
                "box_2d": to_box_2d(*self.sfx_col),
                "text": "ッ",
                "columns": [{"marks": [m_sfx], "text": "ッ"}],
                "ruby": [],
                "sfx": True,
                "incidental": False,
            }
        )
        items, _ = som.resolve_response(raw, self.page, include_sfx=True)
        self.assertEqual([i["text"] for i in items], ["[SFX] ッ"])


class _DummyWorkflowHost(OcrWorkflowMixin):
    def __init__(self, prompt_mode: str) -> None:
        self.logs: list[str] = []
        self._cfg = RuntimeBatchConfig(
            api_key="AIzaDummyKey",
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            num_threads=1,
            prompt_mode=prompt_mode,
        )

    def log(self, msg: str) -> None:
        self.logs.append(msg)


class TestWorkflowAndTranslationSfx(unittest.TestCase):
    @unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
    def test_prepare_page_request_passes_include_sfx_from_prompt_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "p.png"
            Image.new("RGB", (600, 800), (255, 255, 255)).save(img_path)

            host = _DummyWorkflowHost(PROMPT_MODE_MANGA_JP_SFX)
            with patch("ObyG.ui.ocr_workflow.build_request", return_value=None) as mock_build:
                contents, _, _ = host._prepare_page_request(img_path, host._cfg)
            mock_build.assert_called_once()
            self.assertTrue(mock_build.call_args.kwargs["include_sfx"])
            self.assertIn(PROMPT_JP_SFX, contents[-1])
            self.assertIn(REGION_RUBY_PROMPT, contents[-1])

    def test_translation_ui_enabled_for_manga_jp_sfx(self) -> None:
        host = EditorPanelMixin()
        host.combo_prompt_mode = SimpleNamespace(get=lambda: "Manga (JP + SFX)")
        self.assertTrue(host._is_translation_ui_enabled())

    def test_reconcile_and_translate_pages_preserve_sfx_prefix(self) -> None:
        self.assertIn("[SFX]", MANGA_TRANSLATION_PROMPT)

        jp_items = [
            {"id": 1, "text": "おい、待て！"},
            {"id": 2, "text": "[SFX] ドゴォォン"},
            {"id": 3, "text": "[SFX] ザザッ"},
        ]
        aligned, exact = reconcile_page_translations(jp_items, ["Này, đợi đã!", "RẦM", "[SFX] [SFX] XOẠT"])
        self.assertTrue(exact)
        self.assertEqual(aligned, ["Này, đợi đã!", "[SFX] RẦM", "[SFX] XOẠT"])

        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_kwargs: SimpleNamespace(
                    text=json.dumps(
                        {
                            "pages": [
                                {
                                    "page_index": 0,
                                    "lines": ["Này, đợi đã!", "RẦM", "[SFX] XOẠT"],
                                }
                            ]
                        },
                        ensure_ascii=False,
                    )
                )
            ),
            close=lambda: None,
        )
        result = translate_chapter(
            client=fake_client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results={0: jp_items},
        )
        self.assertEqual(result.translations[0], ["Này, đợi đã!", "[SFX] RẦM", "[SFX] XOẠT"])


if __name__ == "__main__":
    unittest.main()
