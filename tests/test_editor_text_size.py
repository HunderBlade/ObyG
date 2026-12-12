"""Unit tests for the 3-preset editor text/row size feature (031-editor-text-size)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core.config import (  # noqa: E402
    DEFAULT_EDITOR_FONT_PX,
    DEFAULT_EDITOR_TEXT_SIZE,
    EDITOR_TEXT_SIZE_LABELS,
    EDITOR_TEXT_SIZE_LARGE,
    EDITOR_TEXT_SIZE_MEDIUM,
    EDITOR_TEXT_SIZE_SMALL,
    MAX_EDITOR_FONT_PX,
    MIN_EDITOR_FONT_PX,
    AppConfig,
    load_config,
    normalize_editor_font_px,
    normalize_editor_text_size,
    save_config,
)
from ObyG.server.state import ServerAppState  # noqa: E402
from ObyG.ui.editor_panel import EditorPanelMixin  # noqa: E402
from ObyG.ui.theme import EDITOR_SIZE_METRICS, get_editor_size_metrics  # noqa: E402


class _FakeSegmented:
    def __init__(self, initial: str = "Vừa") -> None:
        self.value = initial

    def set(self, value: str) -> None:
        self.value = value


class TestEditorTextSizeConfigAndMetrics(unittest.TestCase):
    def test_normalize_editor_text_size_accepts_keys_and_labels(self) -> None:
        self.assertEqual(DEFAULT_EDITOR_TEXT_SIZE, EDITOR_TEXT_SIZE_MEDIUM)
        self.assertEqual(normalize_editor_text_size("small"), EDITOR_TEXT_SIZE_SMALL)
        self.assertEqual(normalize_editor_text_size("MEDIUM"), EDITOR_TEXT_SIZE_MEDIUM)
        self.assertEqual(normalize_editor_text_size("Large"), EDITOR_TEXT_SIZE_LARGE)
        self.assertEqual(normalize_editor_text_size("Nhỏ"), EDITOR_TEXT_SIZE_SMALL)
        self.assertEqual(normalize_editor_text_size("Vừa"), EDITOR_TEXT_SIZE_MEDIUM)
        self.assertEqual(normalize_editor_text_size("Lớn"), EDITOR_TEXT_SIZE_LARGE)
        for bad in (None, 123, True, "", "huge"):
            self.assertEqual(normalize_editor_text_size(bad), EDITOR_TEXT_SIZE_MEDIUM)

    def test_save_and_load_config_round_trip_and_legacy_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            self.assertTrue(save_config(cfg_path, AppConfig(editor_text_size=EDITOR_TEXT_SIZE_SMALL)))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.editor_text_size, EDITOR_TEXT_SIZE_SMALL)

            cfg_path.write_text(json.dumps({"api_key": "AIzaOld"}), encoding="utf-8")
            legacy = load_config(cfg_path)
            self.assertEqual(legacy.editor_text_size, EDITOR_TEXT_SIZE_MEDIUM)
            self.assertEqual(legacy.editor_font_px, DEFAULT_EDITOR_FONT_PX)

    def test_editor_font_px_normalization_and_legacy_migration(self) -> None:
        self.assertEqual(normalize_editor_font_px(5), MIN_EDITOR_FONT_PX)
        self.assertEqual(normalize_editor_font_px(99), MAX_EDITOR_FONT_PX)
        self.assertEqual(normalize_editor_font_px("18.4"), 18)
        self.assertEqual(normalize_editor_font_px(True), DEFAULT_EDITOR_FONT_PX)
        self.assertEqual(normalize_editor_font_px(None, fallback_text_size="small"), 12)
        self.assertEqual(normalize_editor_font_px(None, fallback_text_size="medium"), 14)
        self.assertEqual(normalize_editor_font_px(None, fallback_text_size="large"), 16)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.json"
            cfg_path.write_text(json.dumps({"editor_text_size": "large"}), encoding="utf-8")
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.editor_font_px, 16)

            state = ServerAppState(config_file=cfg_path, checkpoints_dir=tmp_dir / "cps")
            updated = state.update_config({"editor_font_px": 21})
            self.assertEqual(updated["editor_font_px"], 21)
            self.assertEqual(load_config(cfg_path).editor_font_px, 21)

    def test_editor_size_metrics_match_agreed_presets(self) -> None:
        small = get_editor_size_metrics("small")
        medium = get_editor_size_metrics("medium")
        large = get_editor_size_metrics("large")

        self.assertEqual(small["main_font"][1], 12)
        self.assertEqual(small["vi_font"][1], 10)
        self.assertEqual(small["num_font"][1], 10)
        self.assertEqual(small["ruby_strip"], 7)

        self.assertEqual(medium["main_font"][1], 14)
        self.assertEqual(medium["vi_font"][1], 11)
        self.assertEqual(medium["num_font"][1], 11)
        self.assertEqual(medium["ruby_strip"], 9)

        self.assertEqual(large["main_font"][1], 17)
        self.assertEqual(large["vi_font"][1], 12)
        self.assertEqual(large["num_font"][1], 12)
        self.assertEqual(large["ruby_strip"], 11)

        # Fallback on unknown key returns medium
        self.assertEqual(get_editor_size_metrics("unknown"), EDITOR_SIZE_METRICS["medium"])


class TestEditorTextSizeSwitching(unittest.TestCase):
    def test_on_editor_text_size_selected_preserves_state_and_persists(self) -> None:
        class _Host(EditorPanelMixin):
            def __init__(self) -> None:
                self.is_edit_mode = True
                self.current_img_index = 2
                self.selected_row_index = 1
                self.editor_text_size = EDITOR_TEXT_SIZE_MEDIUM
                self.seg_text_size = _FakeSegmented(EDITOR_TEXT_SIZE_LABELS[EDITOR_TEXT_SIZE_MEDIUM])
                self.edit_rows = [{}, {}, {}]
                self.ruby_view_visible = True
                self.calls: list[tuple] = []

            def _flush_typing_snapshot(self) -> None:
                self.calls.append(("flush",))

            def save_current_edit_text(self) -> None:
                self.calls.append(("save_text",))

            def populate_edit_table(self, page_idx: int, select_default: bool = True) -> None:
                self.calls.append(("populate", page_idx, select_default))

            def select_row(self, idx: int, cursor_to_start: bool = True) -> None:
                self.calls.append(("select_row", idx, cursor_to_start))

            def refresh_ruby_view(self) -> None:
                self.calls.append(("refresh_ruby",))

            def save_settings(self) -> None:
                self.calls.append(("save_settings", self.editor_text_size))

        host = _Host()

        # Selecting the already-active preset is a no-op
        host.on_editor_text_size_selected("Vừa")
        self.assertEqual(host.calls, [])

        # Selecting Nhỏ flushes, saves text, repopulates, restores row, refreshes ruby, and persists
        host.on_editor_text_size_selected("Nhỏ")
        self.assertEqual(host.editor_text_size, EDITOR_TEXT_SIZE_SMALL)
        self.assertEqual(host.seg_text_size.value, "Nhỏ")
        self.assertEqual(
            host.calls,
            [
                ("flush",),
                ("save_text",),
                ("populate", 2, False),
                ("select_row", 1, False),
                ("refresh_ruby",),
                ("save_settings", "small"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
