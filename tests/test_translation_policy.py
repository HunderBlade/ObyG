import unittest

from ObyG.workspace.config import (
    AppConfig,
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    PROMPT_MODE_MANGA_VI,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
    apply_config_patch,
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

    def test_source_language_vi_disables_translation_even_with_legacy_prompt(self) -> None:
        p = resolve_translation_policy(TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_JP_EN, source_language="vi")
        self.assertFalse(p.enabled)
        self.assertFalse(p.auto_after_ocr)

        for lang in ("jp", "en", "zh", "ko", "auto"):
            p_ok = resolve_translation_policy(TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_VI, source_language=lang)
            self.assertTrue(p_ok.enabled)
            self.assertTrue(p_ok.auto_after_ocr)

    def test_apply_config_patch_syncs_three_axes_and_legacy_prompt_mode(self) -> None:
        cfg = AppConfig()
        ko_cfg = apply_config_patch(cfg, {"source_language": "ko", "include_sfx": True})
        self.assertEqual(ko_cfg.source_language, "ko")
        self.assertEqual(ko_cfg.reading_direction, "ltr")
        self.assertTrue(ko_cfg.include_sfx)
        self.assertEqual(ko_cfg.prompt_mode, PROMPT_MODE_MANGA_JP_SFX)

        vi_cfg = apply_config_patch(ko_cfg, {"source_language": "vi"})
        self.assertEqual(vi_cfg.source_language, "vi")
        self.assertEqual(vi_cfg.reading_direction, "rtl")
        self.assertEqual(vi_cfg.prompt_mode, PROMPT_MODE_MANGA_VI)

        legacy_cfg = apply_config_patch(AppConfig(), {"prompt_mode": PROMPT_MODE_MANGA_JP_SFX})
        self.assertEqual(legacy_cfg.source_language, "jp")
        self.assertTrue(legacy_cfg.include_sfx)

        auto_cfg = apply_config_patch(AppConfig(), {"source_language": "auto"})
        self.assertEqual(auto_cfg.source_language, "auto")
        self.assertEqual(auto_cfg.reading_direction, "ltr")
        self.assertFalse(auto_cfg.include_sfx)
        self.assertEqual(auto_cfg.prompt_mode, "manga_jp_en")

    def test_target_language_policy_en_vs_vi(self) -> None:
        p_en_en = resolve_translation_policy(
            TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_JP_EN, source_language="en", target_language="en"
        )
        self.assertFalse(p_en_en.enabled)
        self.assertFalse(p_en_en.auto_after_ocr)

        p_vi_en = resolve_translation_policy(
            TRANSLATION_MODE_BEFORE, PROMPT_MODE_MANGA_VI, source_language="vi", target_language="en"
        )
        self.assertTrue(p_vi_en.enabled)
        self.assertTrue(p_vi_en.auto_after_ocr)

        p_jp_en = resolve_translation_policy(
            TRANSLATION_MODE_AFTER, PROMPT_MODE_MANGA_JP_EN, source_language="jp", target_language="en"
        )
        self.assertTrue(p_jp_en.enabled)
        self.assertFalse(p_jp_en.auto_after_ocr)


if __name__ == "__main__":
    unittest.main()
