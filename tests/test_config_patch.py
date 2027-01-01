import dataclasses
import unittest

from ObyG.workspace.config import (
    API_PROVIDER_AI_STUDIO,
    API_PROVIDER_VERTEX_EXPRESS,
    CONFIG_PATCH_ALIASES,
    DEFAULT_REQUEST_DELAY_SEC,
    DEFAULT_VERTEX_REQUEST_DELAY_SEC,
    MAX_THREADS,
    AppConfig,
    apply_config_patch,
    clean_rpm_overrides,
    load_config,
    normalize_num_threads,
    normalize_request_delay_sec,
    resolve_request_delay_sec,
    save_config,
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
    "translation_provider": "agy_cli",
    "translation_model": "gemini-2.5-pro",
    "agy_translation_model": "gemini-4-carbon-high",
    "translation_thinking_level": "high",
    "api_mode": c_api_other,
    "prompt_mode": "manga_jp_sfx",
    "source_language": "ko",
    "reading_direction": "ltr",
    "include_sfx": True,
    "export_furigana": True,
    "theme": "light",
    "ui_language": "en",
    "target_language": "en",
    "translation_view_mode": "interleaved",
    "translation_mode": "before",
    "translation_honorifics": "keep",
    "translation_context_enabled": True,
    "translation_context_text": "A gọi B là tiền bối",
    "rpm_overrides": {"gemini-sample-model": 5},
    "request_delay_sec": 1.25,
    "edit_split_ratio": 0.6,
    "ocr_api_keys": ("AIzaSampleKey1234567890", "AIzaSecondKey0987654321"),
    "editor_text_size": "large",
    "editor_font_px": 20,
    "bilingual_export_mode": "interleaved",
    "export_include_source": False,
    "export_include_vi": False,
    "export_include_bilingual": False,
    "export_jp_prefix": "JP: ",
    "export_vi_prefix": "VI: ",
    "export_pair_separator": "---",
    "export_include_line_numbers": True,
    "open_folder_on_close": True,
    "check_update": False,
    "checkpoint_storage_mode": "ocr_folder",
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
        self.assertEqual(result.ocr_api_keys, ("AIzaTwoKey123456789",))
        again = apply_config_patch(result, {"api_key": "AIzaTwoKey123456789"})
        self.assertEqual(again.api_key, "AIzaTwoKey123456789")
        self.assertEqual(again.ocr_api_keys, ())
        promoted = apply_config_patch(
            AppConfig(),
            {"api_key": "", "ocr_api_keys": ["AIzaBackup1", "AIzaBackup2"]},
        )
        self.assertEqual(promoted.api_key, "AIzaBackup1")
        self.assertEqual(promoted.ocr_api_keys, ("AIzaBackup2",))

    def test_thinking_level_patch_normalizes_legacy_off_and_supports_xhigh(self) -> None:
        self.assertEqual(apply_config_patch(AppConfig(), {"thinking_level": "off"}).thinking_level, "minimal")
        self.assertEqual(apply_config_patch(AppConfig(), {"thinking_level": "none"}).thinking_level, "minimal")
        self.assertEqual(apply_config_patch(AppConfig(), {"thinking_level": "xhigh"}).thinking_level, "xhigh")
        self.assertEqual(apply_config_patch(AppConfig(), {"thinking_level": "invalid"}).thinking_level, "high")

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

    def test_max_threads_raised_to_16(self) -> None:
        self.assertEqual(MAX_THREADS, 16)
        self.assertEqual(normalize_num_threads(16), 16)
        self.assertEqual(normalize_num_threads(17), 2)

    def test_clean_rpm_overrides_allows_zero_and_wildcard(self) -> None:
        cleaned = clean_rpm_overrides(
            {
                " * ": 20,
                "gemini-3.5-flash-lite": 0,
                "neg": -1,
                "flag": True,
                "flag_false": False,
                "flt": 2.5,
                "   ": 10,
            }
        )
        self.assertEqual(cleaned, {"*": 20, "gemini-3.5-flash-lite": 0})

    def test_request_delay_sec_normalize_and_resolve(self) -> None:
        self.assertEqual(DEFAULT_REQUEST_DELAY_SEC, 0.5)
        self.assertEqual(DEFAULT_VERTEX_REQUEST_DELAY_SEC, 0.0)
        self.assertIsNone(normalize_request_delay_sec(None))
        self.assertEqual(normalize_request_delay_sec(0), 0.0)
        self.assertEqual(normalize_request_delay_sec(0.5), 0.5)
        self.assertIsNone(normalize_request_delay_sec(-0.1))
        self.assertIsNone(normalize_request_delay_sec(True))
        self.assertIsNone(normalize_request_delay_sec(float("nan")))
        self.assertIsNone(normalize_request_delay_sec(float("inf")))

        self.assertEqual(resolve_request_delay_sec(API_PROVIDER_AI_STUDIO, None), 0.5)
        self.assertEqual(resolve_request_delay_sec(API_PROVIDER_VERTEX_EXPRESS, None), 0.0)
        self.assertEqual(resolve_request_delay_sec(API_PROVIDER_AI_STUDIO, 0.0), 0.0)
        self.assertEqual(resolve_request_delay_sec(API_PROVIDER_VERTEX_EXPRESS, 2.0), 2.0)

    def test_request_delay_and_rpm_overrides_round_trip(self) -> None:
        from pathlib import Path
        import tempfile

        cfg = AppConfig(
            api_key="k",
            rpm_overrides={"*": 0, "gemini-3.5-flash-lite": 30},
            request_delay_sec=0.25,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, cfg))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.rpm_overrides, {"*": 0, "gemini-3.5-flash-lite": 30})
            self.assertEqual(loaded.request_delay_sec, 0.25)

            cleared = apply_config_patch(loaded, {"request_delay_sec": None})
            self.assertIsNone(cleared.request_delay_sec)

    def test_api_keys_are_encrypted_on_disk_and_legacy_plaintext_still_loads(self) -> None:
        import json
        from pathlib import Path
        import sys
        import tempfile

        primary = "AIzaSyTestPrimarySecret1234567890"
        secondary = "AIzaSyTestSecondarySecret09876543"
        cfg = AppConfig(api_key=primary, ocr_api_keys=(primary, secondary))
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, cfg))

            raw_text = cfg_path.read_text(encoding="utf-8")
            self.assertNotIn(primary, raw_text)
            self.assertNotIn(secondary, raw_text)
            raw_json = json.loads(raw_text)
            expected_prefix = "dpapi:" if sys.platform == "win32" else "enc1:"
            self.assertTrue(raw_json["api_key"].startswith(expected_prefix))
            self.assertTrue(all(v.startswith(expected_prefix) for v in raw_json["ocr_api_keys"]))

            loaded = load_config(cfg_path)
            self.assertEqual(loaded.api_key, primary)
            self.assertEqual(loaded.ocr_api_keys, (secondary,))

            # Backward compatibility with legacy v0.5.3 plaintext config.json
            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(
                json.dumps({"api_key": primary, "ocr_api_keys": [primary, secondary]}),
                encoding="utf-8",
            )
            legacy_loaded = load_config(legacy_path)
            self.assertEqual(legacy_loaded.api_key, primary)
            self.assertEqual(legacy_loaded.ocr_api_keys, (secondary,))

    def test_enc1_fallback_round_trip(self) -> None:
        from unittest.mock import patch
        from ObyG.workspace.config import _decrypt_secret, _encrypt_secret

        secret = "AIzaSyFallbackSecret1234567890"
        with patch("ObyG.workspace.config._dpapi_protect", return_value=None):
            token = _encrypt_secret(secret)
        self.assertTrue(token.startswith("enc1:"))
        self.assertNotIn(secret, token)
        self.assertEqual(_decrypt_secret(token), secret)

    def test_export_flags_legacy_migration_and_at_least_one_guard(self) -> None:
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "legacy_sep.json"
            cfg_path.write_text(json.dumps({"bilingual_export_mode": "separate"}), encoding="utf-8")
            sep = load_config(cfg_path)
            self.assertEqual((sep.export_include_source, sep.export_include_vi, sep.export_include_bilingual), (True, True, False))

            cfg_int = Path(tmp) / "legacy_int.json"
            cfg_int.write_text(json.dumps({"bilingual_export_mode": "interleaved"}), encoding="utf-8")
            inter = load_config(cfg_int)
            self.assertEqual((inter.export_include_source, inter.export_include_vi, inter.export_include_bilingual), (False, False, True))

            cfg_zero = Path(tmp) / "zero.json"
            cfg_zero.write_text(
                json.dumps({
                    "export_include_source": False,
                    "export_include_vi": False,
                    "export_include_bilingual": False,
                }),
                encoding="utf-8",
            )
            zero_loaded = load_config(cfg_zero)
            self.assertEqual((zero_loaded.export_include_source, zero_loaded.export_include_vi, zero_loaded.export_include_bilingual), (True, True, True))

        patched = apply_config_patch(
            AppConfig(),
            {"export_include_source": False, "export_include_vi": False, "export_include_bilingual": False},
        )
        self.assertTrue(patched.export_include_source or patched.export_include_vi or patched.export_include_bilingual)

    def test_en_source_language_defaults_to_rtl_reading_direction(self) -> None:
        cfg = apply_config_patch(AppConfig(reading_direction="ltr"), {"source_language": "en"})
        self.assertEqual(cfg.source_language, "en")
        self.assertEqual(cfg.reading_direction, "rtl")


if __name__ == "__main__":
    unittest.main()
