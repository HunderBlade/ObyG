import dataclasses
import unittest

from ObyG.workspace.config import (
    CONFIG_PATCH_ALIASES,
    AppConfig,
    apply_config_patch,
)

from ObyG.workspace.config import API_MODE_OPTIONS, DEFAULT_API_MODE

c_api_other = next((m for m in API_MODE_OPTIONS if m != DEFAULT_API_MODE), DEFAULT_API_MODE)

# One valid, non-default value per AppConfig field. Adding a field to AppConfig
# without extending this table (and the patch coercers) fails the coverage test.
SAMPLE_VALUES = {
    "api_key": "AIzaSampleKey1234567890",
    "thinking_level": "low",
    "num_threads": 7,
    "model": "gemini-sample-model",
    "translation_model": "gemini-2.5-pro",
    "translation_thinking_level": "high",
    "api_mode": c_api_other,
    "prompt_mode": "manga_jp_sfx",
    "source_language": "ko",
    "reading_direction": "ltr",
    "include_sfx": True,
    "export_furigana": True,
    "theme": "light",
    "translation_view_mode": "interleaved",
    "translation_mode": "before",
    "translation_honorifics": "keep",
    "translation_context_enabled": True,
    "translation_context_text": "A gọi B là tiền bối",
    "rpm_overrides": {"gemini-sample-model": 5},
    "edit_split_ratio": 0.6,
    "ocr_api_keys": ("AIzaSampleKey1234567890", "AIzaSecondKey0987654321"),
    "editor_text_size": "large",
    "editor_font_px": 20,
    "bilingual_export_mode": "interleaved",
    "export_jp_prefix": "JP: ",
    "export_vi_prefix": "VI: ",
    "export_pair_separator": "---",
    "export_include_line_numbers": True,
    "check_update": False,
}


class ConfigPatchTests(unittest.TestCase):
    def test_every_config_field_is_patchable(self) -> None:
        field_names = {f.name for f in dataclasses.fields(AppConfig)}
        self.assertEqual(set(SAMPLE_VALUES), field_names, "update SAMPLE_VALUES for new AppConfig fields")
        for name, value in SAMPLE_VALUES.items():
            if name in ("api_key", "ocr_api_keys"):
                continue
            with self.subTest(field=name):
                result = apply_config_patch(AppConfig(), {name: value})
                self.assertEqual(getattr(result, name), value)

    def test_absent_keys_preserve_other_fields(self) -> None:
        base = apply_config_patch(AppConfig(), {k: v for k, v in SAMPLE_VALUES.items()})
        result = apply_config_patch(base, {"model": "other-model"})
        self.assertEqual(result.model, "other-model")
        for name in SAMPLE_VALUES:
            if name != "model":
                self.assertEqual(getattr(result, name), getattr(base, name), name)

    def test_honorifics_alias(self) -> None:
        self.assertEqual(CONFIG_PATCH_ALIASES["honorifics_mode"], "translation_honorifics")
        result = apply_config_patch(AppConfig(), {"honorifics_mode": "keep"})
        self.assertEqual(result.translation_honorifics, "keep")

    def test_api_key_and_key_pool_coupling(self) -> None:
        result = apply_config_patch(AppConfig(), {"ocr_api_keys": ["AIzaOneKey123456789", "AIzaTwoKey123456789"]})
        self.assertEqual(result.api_key, "AIzaOneKey123456789")
        self.assertEqual(result.ocr_api_keys[0], "AIzaOneKey123456789")
        again = apply_config_patch(result, {"api_key": "AIzaTwoKey123456789"})
        self.assertEqual(again.api_key, "AIzaTwoKey123456789")

    def test_invalid_values_fall_back_without_error(self) -> None:
        base = AppConfig()
        result = apply_config_patch(base, {"num_threads": "abc", "translation_mode": "none", "theme": 5})
        self.assertEqual(result.num_threads, base.num_threads)
        self.assertEqual(result.translation_mode, base.translation_mode)
        self.assertEqual(result.theme, base.theme)

    def test_unknown_keys_ignored(self) -> None:
        base = AppConfig()
        self.assertEqual(apply_config_patch(base, {"not_a_field": 1}), base)

    def test_optional_translation_model_and_thinking_round_trip(self) -> None:
        import json
        from pathlib import Path
        import tempfile
        from ObyG.workspace.config import load_config, save_config

        cfg = apply_config_patch(
            AppConfig(),
            {"translation_model": "  gemini-2.5-pro ", "translation_thinking_level": "high"},
        )
        self.assertEqual(cfg.translation_model, "gemini-2.5-pro")
        self.assertEqual(cfg.translation_thinking_level, "high")

        cleared = apply_config_patch(cfg, {"translation_model": "", "translation_thinking_level": ""})
        self.assertEqual(cleared.translation_model, "")
        self.assertEqual(cleared.translation_thinking_level, "")

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, cfg))
            reloaded = load_config(cfg_path)
            self.assertEqual(reloaded.translation_model, "gemini-2.5-pro")
            self.assertEqual(reloaded.translation_thinking_level, "high")

            # Legacy config without translation_model/translation_thinking_level falls back to ''
            cfg_path.write_text(json.dumps({"api_key": "k", "model": "gemini-3.5-flash-lite"}), encoding="utf-8")
            legacy = load_config(cfg_path)
            self.assertEqual(legacy.translation_model, "")
            self.assertEqual(legacy.translation_thinking_level, "")


if __name__ == "__main__":
    unittest.main()
