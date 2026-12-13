import unittest

from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_VI,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
)
from ObyG.translation.policy import resolve_translation_policy


class TranslationPolicyTests(unittest.TestCase):
    def test_after_mode_enables_tools_without_auto_translate(self) -> None:
        p = resolve_translation_policy(TRANSLATION_MODE_AFTER, PROMPT_MODE_MANGA_JP_EN)
        self.assertTrue(p.enabled)
        self.assertFalse(p.auto_after_ocr)

    def test_before_mode_auto_translates_when_text_exists(self) -> None:
        p = resolve_translation_policy(TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_JP_EN, has_source_text=True)
        self.assertTrue(p.enabled)
        self.assertTrue(p.auto_after_ocr)

    def test_before_mode_without_text_does_not_auto_translate(self) -> None:
        p = resolve_translation_policy(TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_JP_EN, has_source_text=False)
        self.assertTrue(p.enabled)
        self.assertFalse(p.auto_after_ocr)

    def test_manga_vi_prompt_disables_translation_in_every_mode(self) -> None:
        for mode in (TRANSLATION_MODE_AFTER, TRANSLATION_MODE_BEFORE):
            with self.subTest(mode=mode):
                p = resolve_translation_policy(mode, PROMPT_MODE_MANGA_VI)
                self.assertFalse(p.enabled)
                self.assertFalse(p.auto_after_ocr)

    def test_legacy_none_mode_falls_back_to_after(self) -> None:
        p = resolve_translation_policy("none", PROMPT_MODE_MANGA_JP_EN)
        self.assertTrue(p.enabled)
        self.assertFalse(p.auto_after_ocr)

    def test_accepts_display_labels(self) -> None:
        p = resolve_translation_policy("Dịch trước", "Manga Tiếng Việt (VI)")
        self.assertFalse(p.enabled)


if __name__ == "__main__":
    unittest.main()
