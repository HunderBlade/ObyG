"""Unit tests for the resizable Edit-mode split pane feature (029-resizable-edit-split)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core.config import (  # noqa: E402
    AppConfig,
    DEFAULT_EDIT_SPLIT_RATIO,
    MAX_EDIT_SPLIT_RATIO,
    MIN_EDIT_PANE_WIDTH_PX,
    MIN_EDIT_SPLIT_RATIO,
    SETUP_LEFT_WEIGHT,
    SETUP_MIN_PANE_WIDTH_PX,
    SETUP_RIGHT_WEIGHT,
    SPLIT_DIVIDER_WIDTH_PX,
    load_config,
    normalize_edit_split_ratio,
    save_config,
)
from ObyG.ui.editor_panel import EditorPanelMixin  # noqa: E402
from ObyG.ui.split_pane import (  # noqa: E402
    SplitPaneMixin,
    compute_clamped_split_ratio,
    ratio_to_grid_weights,
)
from ObyG.ui.theme import BORDER, BTN_PRIMARY  # noqa: E402
from ObyG.ui.wrap_text import AutoWrapTextEntry  # noqa: E402


class _DummyWidget:
    def __init__(self, rootx: int = 0, width: int = 0, x: int = 0, y: int = 0, height: int = 600):
        self.cfg: dict = {}
        self.placed: dict | None = None
        self.geom: str | None = None
        self.visible: bool = False
        self._rootx = rootx
        self._width = width
        self._x = x
        self._y = y
        self._height = height

    def configure(self, **kwargs) -> None:
        self.cfg.update(kwargs)

    def place(self, **kwargs) -> None:
        self.placed = dict(kwargs)

    def place_forget(self) -> None:
        self.placed = None

    def geometry(self, spec: str) -> None:
        self.geom = spec

    def deiconify(self) -> None:
        self.visible = True

    def withdraw(self) -> None:
        self.visible = False

    def winfo_rootx(self) -> int:
        return self._rootx

    def winfo_rooty(self) -> int:
        return self._y

    def winfo_width(self) -> int:
        return self._width

    def winfo_x(self) -> int:
        return self._x

    def winfo_y(self) -> int:
        return self._y

    def winfo_height(self) -> int:
        return self._height


class _DummySplitHost(SplitPaneMixin, EditorPanelMixin):
    def __init__(self, total_available: int = 1200):
        self.is_edit_mode = False
        self.edit_split_ratio = DEFAULT_EDIT_SPLIT_RATIO
        self._split_drag_active = False
        self._split_drag_start_ratio = DEFAULT_EDIT_SPLIT_RATIO
        self._split_drag_pending_ratio = None
        self._split_drag_geom = None
        self._split_hovered = False

        self.col_configs: dict[int, dict] = {}
        self.split_divider = _DummyWidget(rootx=0, width=SPLIT_DIVIDER_WIDTH_PX)
        self.split_grip = _DummyWidget()
        self.split_ghost_line = _DummyWidget()
        self.panel_left = _DummyWidget(rootx=16, width=600, x=16, y=16, height=600)
        self.panel_right = _DummyWidget(
            rootx=16 + total_available + SPLIT_DIVIDER_WIDTH_PX - 600,
            width=600,
            x=16 + total_available + SPLIT_DIVIDER_WIDTH_PX - 600,
            y=16,
            height=600,
        )
        self.save_calls = 0

        # Minimal attributes for EditorPanelMixin._apply_translation_view_layout
        self.translation_mode = "after"
        self.translation_view_mode = "split3"
        self.show_vi_in_toggle = False
        self.ocr_results = {}

    def grid_columnconfigure(self, col: int, **kwargs) -> None:
        self.col_configs[col] = dict(kwargs)

    def save_settings(self) -> None:
        self.save_calls += 1

    def _sync_translation_view_controls(self) -> None:
        pass


class _DummyEvent:
    def __init__(self, x_root: float):
        self.x_root = x_root


class TestSplitConfigNormalization(unittest.TestCase):
    def test_normalize_edit_split_ratio_valid_and_clamping(self) -> None:
        self.assertEqual(normalize_edit_split_ratio(0.54), 0.54)
        self.assertEqual(normalize_edit_split_ratio(0.25), MIN_EDIT_SPLIT_RATIO)
        self.assertEqual(normalize_edit_split_ratio(0.75), MAX_EDIT_SPLIT_RATIO)
        self.assertEqual(normalize_edit_split_ratio(0.10), MIN_EDIT_SPLIT_RATIO)
        self.assertEqual(normalize_edit_split_ratio(0.95), MAX_EDIT_SPLIT_RATIO)
        self.assertEqual(normalize_edit_split_ratio("0.42"), 0.42)

    def test_normalize_edit_split_ratio_rejects_invalid_values(self) -> None:
        for bad in (None, True, False, "abc", "", math.nan, math.inf, -math.inf, {}, []):
            self.assertEqual(normalize_edit_split_ratio(bad), DEFAULT_EDIT_SPLIT_RATIO)

    def test_save_and_load_config_round_trip_and_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, AppConfig(api_key="AIzaTest", edit_split_ratio=0.38)))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.edit_split_ratio, 0.38)

            # Legacy config without edit_split_ratio falls back to 0.54
            cfg_path.write_text(json.dumps({"api_key": "AIzaOld"}), encoding="utf-8")
            legacy = load_config(cfg_path)
            self.assertEqual(legacy.edit_split_ratio, DEFAULT_EDIT_SPLIT_RATIO)

            # Out-of-range stored value clamps safely
            cfg_path.write_text(json.dumps({"edit_split_ratio": 0.99}), encoding="utf-8")
            clamped = load_config(cfg_path)
            self.assertEqual(clamped.edit_split_ratio, MAX_EDIT_SPLIT_RATIO)


class TestSplitMathHelpers(unittest.TestCase):
    def test_compute_clamped_split_ratio_bounds(self) -> None:
        # Wide window (2000px): 25% = 500px > 320px, so 25%..75% applies
        self.assertEqual(compute_clamped_split_ratio(1000, 2000), 0.5)
        self.assertEqual(compute_clamped_split_ratio(100, 2000), 0.25)
        self.assertEqual(compute_clamped_split_ratio(1900, 2000), 0.75)

        # Narrow window (1000px): 320px = 0.32 > 0.25, so 0.32..0.68 applies
        self.assertEqual(compute_clamped_split_ratio(100, 1000), 0.32)
        self.assertEqual(compute_clamped_split_ratio(900, 1000), 0.68)

        # Too-narrow or zero available width falls back safely
        self.assertEqual(compute_clamped_split_ratio(300, 600), 0.5)
        self.assertEqual(compute_clamped_split_ratio(100, 0, fallback_ratio=0.4), 0.4)

    def test_ratio_to_grid_weights_sums_to_1000(self) -> None:
        left, right = ratio_to_grid_weights(0.375)
        self.assertEqual(left, 375)
        self.assertEqual(right, 625)
        self.assertEqual(left + right, 1000)


class TestSplitPaneMixin(unittest.TestCase):
    def test_setup_mode_is_fixed_54_46_with_hidden_grip(self) -> None:
        host = _DummySplitHost()
        host.edit_split_ratio = 0.35
        host._apply_panel_split_layout()

        self.assertEqual(host.col_configs[0]["weight"], SETUP_LEFT_WEIGHT)
        self.assertEqual(host.col_configs[0]["minsize"], SETUP_MIN_PANE_WIDTH_PX)
        self.assertEqual(host.col_configs[1]["weight"], 0)
        self.assertEqual(host.col_configs[1]["minsize"], SPLIT_DIVIDER_WIDTH_PX)
        self.assertEqual(host.col_configs[2]["weight"], SETUP_RIGHT_WEIGHT)
        self.assertEqual(host.col_configs[2]["minsize"], SETUP_MIN_PANE_WIDTH_PX)
        self.assertIsNone(host.split_grip.placed)
        self.assertEqual(host.split_divider.cfg.get("cursor"), "")

        # Hover/drag in Setup mode are ignored
        host._on_split_enter()
        host._on_split_press()
        host._on_split_motion(_DummyEvent(400))
        host._on_split_release()
        self.assertFalse(host._split_hovered)
        self.assertFalse(host._split_drag_active)
        self.assertEqual(host.edit_split_ratio, 0.35)
        self.assertEqual(host.save_calls, 0)

    def test_edit_mode_hover_drag_save_and_exit_restore(self) -> None:
        host = _DummySplitHost(total_available=1200)
        host.edit_split_ratio = 0.40
        host.is_edit_mode = True
        host._apply_panel_split_layout()

        # Rest state in Edit Mode: grip visible, cursor set, ratio applied
        self.assertIsNotNone(host.split_grip.placed)
        self.assertEqual(host.split_grip.cfg.get("fg_color"), BORDER)
        self.assertEqual(host.split_divider.cfg.get("cursor"), "sb_h_double_arrow")
        self.assertEqual(host.col_configs[0]["weight"], 400)
        self.assertEqual(host.col_configs[0]["minsize"], MIN_EDIT_PANE_WIDTH_PX)
        self.assertEqual(host.col_configs[2]["weight"], 600)
        self.assertEqual(host.col_configs[2]["minsize"], MIN_EDIT_PANE_WIDTH_PX)

        # Hover highlights grip; leave while dragging preserves highlight
        host._on_split_enter()
        self.assertEqual(host.split_grip.cfg.get("fg_color"), BTN_PRIMARY)
        host._on_split_press()
        self.assertTrue(host.split_ghost_line.visible)
        self.assertIsNotNone(host.split_ghost_line.geom)
        host._on_split_leave()
        self.assertEqual(host.split_grip.cfg.get("fg_color"), BTN_PRIMARY)

        # Drag to 75% (clamped): ghost line moves, but NO live grid reflow happens yet
        host._on_split_motion(_DummyEvent(2000))
        self.assertEqual(host.edit_split_ratio, 0.40)
        self.assertEqual(host.col_configs[0]["weight"], 400)
        self.assertEqual(host._split_drag_pending_ratio, 0.7333)
        self.assertTrue(host.split_ghost_line.visible)
        ghost_x = int(host.split_ghost_line.geom.split("+")[1])
        self.assertGreater(ghost_x, 800)

        # Release hides ghost line, applies new ratio once, and saves
        host._on_split_release()
        self.assertFalse(host._split_drag_active)
        self.assertFalse(host._split_hovered)
        self.assertFalse(host.split_ghost_line.visible)
        self.assertEqual(host.edit_split_ratio, 0.7333)  # 1 - 320/1200 = 0.7333
        self.assertEqual(host.col_configs[0]["weight"], 733)
        self.assertEqual(host.col_configs[2]["weight"], 267)
        self.assertEqual(host.save_calls, 1)

        # Press & release without movement does NOT save again
        host._on_split_press()
        host._on_split_release()
        self.assertEqual(host.save_calls, 1)

        # Switching translation view (split3) preserves user's custom ratio
        host._apply_translation_view_layout(repopulate=False)
        self.assertEqual(host.edit_split_ratio, 0.7333)
        self.assertEqual(host.col_configs[0]["weight"], 733)
        self.assertEqual(host.col_configs[2]["weight"], 267)

        # Exit Edit Mode restores 54/46 and hides grip, while preserving edit_split_ratio
        host.is_edit_mode = False
        host._apply_panel_split_layout()
        self.assertEqual(host.col_configs[0]["weight"], SETUP_LEFT_WEIGHT)
        self.assertEqual(host.col_configs[2]["weight"], SETUP_RIGHT_WEIGHT)
        self.assertIsNone(host.split_grip.placed)
        self.assertEqual(host.edit_split_ratio, 0.7333)


class TestAutoWrapTextConfigureOptimization(unittest.TestCase):
    def test_sync_height_skips_redundant_configure_when_lines_unchanged(self) -> None:
        class _FakeText:
            def __init__(self) -> None:
                self.lines = 2
                self.configure_calls: list[dict] = []

            def count(self, _start, _end, _option):
                return (self.lines,)

            def configure(self, **kwargs) -> None:
                self.configure_calls.append(kwargs)

        entry = AutoWrapTextEntry.__new__(AutoWrapTextEntry)
        entry._text = _FakeText()
        entry._last_display_lines = None

        entry._sync_height()
        entry._sync_height()
        self.assertEqual(entry._text.configure_calls, [{"height": 2}])

        entry._text.lines = 3
        entry._sync_height()
        self.assertEqual(entry._text.configure_calls, [{"height": 2}, {"height": 3}])

    def test_on_text_configure_ignores_unchanged_width(self) -> None:
        class _FakeEvent:
            def __init__(self, width: int):
                self.width = width

        entry = AutoWrapTextEntry.__new__(AutoWrapTextEntry)
        entry._last_configure_width = 240
        scheduled: list[str] = []
        entry._schedule_sync_height = lambda: scheduled.append("sync")

        entry._on_text_configure(_FakeEvent(240))
        self.assertEqual(scheduled, [])

        entry._on_text_configure(_FakeEvent(300))
        self.assertEqual(entry._last_configure_width, 300)
        self.assertEqual(scheduled, ["sync"])


if __name__ == "__main__":
    unittest.main()
