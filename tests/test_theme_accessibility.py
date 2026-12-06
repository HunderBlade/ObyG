"""Accessibility contrast and design-token checks for ObyG UI theme."""

import json
from pathlib import Path
import tempfile
import unittest

from ObyG.core.config import (
    DEFAULT_THEME,
    THEME_DARK,
    THEME_LIGHT,
    AppConfig,
    load_config,
    normalize_theme,
    save_config,
)
from ObyG.ui import ruby_view, theme


def _relative_luminance(hex_color: str) -> float:
    r, g, b = (int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = sorted((_relative_luminance(fg), _relative_luminance(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


class TestThemeAccessibility(unittest.TestCase):
    def test_text_contrast_meets_wcag_aa_in_both_modes(self):
        for mode in (THEME_DARK, THEME_LIGHT):
            fg_main = theme.resolve_color(theme.TEXT_MAIN, mode)
            fg_muted = theme.resolve_color(theme.TEXT_MUTED, mode)
            fg_accent = theme.resolve_color(theme.TEXT_ON_ACCENT, mode)
            for bg_token in (
                theme.BG_MAIN,
                theme.BG_PANEL,
                theme.BG_INPUT,
                theme.BTN_IDLE,
                theme.BTN_HOVER,
                theme.ROW_SELECTED,
                ruby_view.SELECTION_FILL,
            ):
                bg = theme.resolve_color(bg_token, mode)
                with self.subTest(mode=mode, fg="TEXT_MAIN", bg=bg):
                    self.assertGreaterEqual(_contrast_ratio(fg_main, bg), 4.5)
            for bg_token in (theme.BG_MAIN, theme.BG_PANEL, theme.BG_INPUT, theme.BTN_IDLE):
                bg = theme.resolve_color(bg_token, mode)
                with self.subTest(mode=mode, fg="TEXT_MUTED", bg=bg):
                    self.assertGreaterEqual(_contrast_ratio(fg_muted, bg), 4.5)
            for bg_token in (theme.BTN_PRIMARY, theme.BTN_PR_HOVER):
                bg = theme.resolve_color(bg_token, mode)
                with self.subTest(mode=mode, fg="TEXT_ON_ACCENT", bg=bg):
                    self.assertGreaterEqual(_contrast_ratio(fg_accent, bg), 4.5)

            bg_input = theme.resolve_color(theme.BG_INPUT, mode)
            for name, log_token in (
                ("LOG_COLOR_SUCCESS", theme.LOG_COLOR_SUCCESS),
                ("LOG_COLOR_WARN", theme.LOG_COLOR_WARN),
                ("LOG_COLOR_ERROR", theme.LOG_COLOR_ERROR),
                ("LOG_COLOR_MUTED", theme.LOG_COLOR_MUTED),
            ):
                fg_log = theme.resolve_color(log_token, mode)
                with self.subTest(mode=mode, fg=name, bg=bg_input):
                    self.assertGreaterEqual(_contrast_ratio(fg_log, bg_input), 4.5)

    def test_palette_tokens_match_dark_and_light_schemes(self):
        self.assertEqual(theme.resolve_color(theme.BG_MAIN, THEME_DARK), "#0B132B")
        self.assertEqual(theme.resolve_color(theme.BG_PANEL, THEME_DARK), "#1C2541")
        self.assertEqual(theme.resolve_color(theme.BORDER, THEME_DARK), "#3A506B")
        self.assertEqual(theme.resolve_color(theme.BTN_PRIMARY, THEME_DARK), "#5BC0BE")
        self.assertEqual(theme.resolve_color(theme.TEXT_ON_ACCENT, THEME_DARK), "#0B132B")

        self.assertEqual(theme.resolve_color(theme.BG_MAIN, THEME_LIGHT), "#F9F7F7")
        self.assertEqual(theme.resolve_color(theme.BG_PANEL, THEME_LIGHT), "#DBE2EF")
        self.assertEqual(theme.resolve_color(theme.BG_INPUT, THEME_LIGHT), "#F9F7F7")
        self.assertEqual(theme.resolve_color(theme.BTN_PRIMARY, THEME_LIGHT), "#3F72AF")
        self.assertEqual(theme.resolve_color(theme.BTN_PR_HOVER, THEME_LIGHT), "#112D4E")
        self.assertEqual(theme.resolve_color(theme.TEXT_MAIN, THEME_LIGHT), "#112D4E")
        self.assertEqual(theme.resolve_color(theme.TEXT_ON_ACCENT, THEME_LIGHT), "#F9F7F7")

    def test_concentric_corner_radii(self):
        self.assertGreater(theme.CORNER_PANEL, theme.CORNER)
        self.assertGreater(theme.CORNER, theme.CORNER_SM)
        self.assertGreater(theme.CORNER_SM, 0)

    def test_no_hardcoded_yellow_in_settings_panel(self):
        settings_path = Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui" / "settings_panel.py"
        content = settings_path.read_text(encoding="utf-8")
        self.assertNotIn("#ffcc00", content.lower())

    def test_menu_style_returns_hex_strings(self):
        style = theme.menu_style()
        for key in ("bg", "fg", "activebackground", "activeforeground"):
            self.assertIsInstance(style[key], str)
            self.assertTrue(style[key].startswith("#"))

    def test_theme_config_persistence_and_normalization(self):
        self.assertEqual(normalize_theme("light"), THEME_LIGHT)
        self.assertEqual(normalize_theme("  LIGHT "), THEME_LIGHT)
        self.assertEqual(normalize_theme("dark"), THEME_DARK)
        self.assertEqual(normalize_theme("invalid"), DEFAULT_THEME)
        self.assertEqual(normalize_theme(None), DEFAULT_THEME)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, AppConfig(api_key="k", theme=THEME_LIGHT)))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.theme, THEME_LIGHT)

            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(json.dumps({"api_key": "k"}), encoding="utf-8")
            self.assertEqual(load_config(legacy_path).theme, DEFAULT_THEME)


if __name__ == "__main__":
    unittest.main()
