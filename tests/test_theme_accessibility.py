"""Accessibility contrast and design-token checks for ObyG UI theme."""

from pathlib import Path
import unittest

from ObyG.ui import ruby_view, theme


def _relative_luminance(hex_color: str) -> float:
    r, g, b = (int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = sorted((_relative_luminance(fg), _relative_luminance(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


class TestThemeAccessibility(unittest.TestCase):
    def test_text_contrast_meets_wcag_aa(self):
        for bg in (theme.BG_MAIN, theme.BG_PANEL, theme.BG_INPUT, theme.BTN_IDLE, theme.BTN_HOVER, theme.ROW_SELECTED, ruby_view.SELECTION_FILL):
            with self.subTest(fg="TEXT_MAIN", bg=bg):
                self.assertGreaterEqual(_contrast_ratio(theme.TEXT_MAIN, bg), 4.5)
        for bg in (theme.BG_MAIN, theme.BG_PANEL, theme.BG_INPUT, theme.BTN_IDLE):
            with self.subTest(fg="TEXT_MUTED", bg=bg):
                self.assertGreaterEqual(_contrast_ratio(theme.TEXT_MUTED, bg), 4.5)
        for bg in (theme.BTN_PRIMARY, theme.BTN_PR_HOVER):
            with self.subTest(fg="TEXT_ON_ACCENT", bg=bg):
                self.assertGreaterEqual(_contrast_ratio(theme.TEXT_ON_ACCENT, bg), 4.5)

    def test_palette_tokens_match_requested_scheme(self):
        self.assertEqual(theme.BG_MAIN, "#0B132B")
        self.assertEqual(theme.BG_PANEL, "#1C2541")
        self.assertEqual(theme.BORDER, "#3A506B")
        self.assertEqual(theme.BTN_PRIMARY, "#5BC0BE")
        self.assertEqual(theme.TEXT_ON_ACCENT, "#0B132B")

    def test_concentric_corner_radii(self):
        self.assertGreater(theme.CORNER_PANEL, theme.CORNER)
        self.assertGreater(theme.CORNER, theme.CORNER_SM)
        self.assertGreater(theme.CORNER_SM, 0)

    def test_no_hardcoded_yellow_in_settings_panel(self):
        settings_path = Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui" / "settings_panel.py"
        content = settings_path.read_text(encoding="utf-8")
        self.assertNotIn("#ffcc00", content.lower())


if __name__ == "__main__":
    unittest.main()
