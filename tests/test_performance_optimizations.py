"""Unit tests for app-wide smoothness optimizations (LRU cache, checkpoint summary, wrap_text, lazy imports)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core.config import load_checkpoint_summary, save_checkpoint  # noqa: E402
from ObyG.ui.preview_crop import PREVIEW_SRC_CACHE_MAX, PreviewCropMixin  # noqa: E402
from ObyG.ui.wrap_text import AutoWrapTextEntry  # noqa: E402


class TestPreviewSourceLruCache(unittest.TestCase):
    def test_lru_cache_hits_and_evicts_beyond_max(self) -> None:
        host = PreviewCropMixin()
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i in range(PREVIEW_SRC_CACHE_MAX + 2):
                p = Path(tmp) / f"page_{i:02d}.png"
                Image.new("RGB", (20, 20), (i * 20, 10, 10)).save(p)
                paths.append(p)

            open_count = 0
            orig_open = Image.open

            def counting_open(fp, *args, **kwargs):
                nonlocal open_count
                open_count += 1
                return orig_open(fp, *args, **kwargs)

            with patch("ObyG.ui.preview_crop.Image.open", side_effect=counting_open):
                for p in paths:
                    host._load_preview_source(p)
                self.assertEqual(open_count, PREVIEW_SRC_CACHE_MAX + 2)

                cache, _ = host._get_preview_src_cache()
                self.assertEqual(len(cache), PREVIEW_SRC_CACHE_MAX)
                self.assertNotIn(paths[0], cache)
                self.assertNotIn(paths[1], cache)
                self.assertIn(paths[-1], cache)

                # Cache hit does not re-open file from disk
                host._load_preview_source(paths[-1])
                self.assertEqual(open_count, PREVIEW_SRC_CACHE_MAX + 2)


class TestCheckpointSummaryAndMetaCache(unittest.TestCase):
    def test_save_checkpoint_reuses_cached_meta_without_rereading_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp) / "chap.json"
            self.assertTrue(
                save_checkpoint(
                    cp,
                    {"001.png": [{"id": 1, "text": "Hello"}]},
                    source_dir=tmp,
                    chapter_name="Chap1",
                    exported_paths=["out.txt"],
                )
            )
            orig_read_text = Path.read_text
            read_calls = 0

            def spy_read_text(self_path, *args, **kwargs):
                nonlocal read_calls
                if self_path == cp:
                    read_calls += 1
                return orig_read_text(self_path, *args, **kwargs)

            with patch.object(Path, "read_text", spy_read_text):
                self.assertTrue(
                    save_checkpoint(
                        cp,
                        {
                            "001.png": [{"id": 1, "text": "Hello"}],
                            "002.png": [{"id": 1, "text": "World", "vi_text": "Thế giới"}],
                        },
                    )
                )
            self.assertEqual(read_calls, 0)

            summary = load_checkpoint_summary(cp)
            self.assertIsNotNone(summary)
            self.assertEqual(summary.chapter_name, "Chap1")
            self.assertEqual(summary.page_count, 2)
            self.assertTrue(summary.has_translation)
            self.assertEqual(summary.exported_paths, ["out.txt"])

    def test_load_checkpoint_summary_returns_none_for_empty_or_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            self.assertIsNone(load_checkpoint_summary(missing))

            empty_cp = Path(tmp) / "empty.json"
            empty_cp.write_text(json.dumps({"version": 1, "pages": {}, "meta": {}}), encoding="utf-8")
            self.assertIsNone(load_checkpoint_summary(empty_cp))


class TestLightweightAutoWrapTextEntry(unittest.TestCase):
    def test_inherits_tk_frame_and_set_text_replaces_in_one_pass(self) -> None:
        self.assertTrue(issubclass(AutoWrapTextEntry, tk.Frame))
        root = tk.Tk()
        root.withdraw()
        try:
            cell = AutoWrapTextEntry(root, placeholder_text="Placeholder...")
            self.assertEqual(cell.get(), "")
            cell.set_text("Line 1\nLine 2")
            self.assertEqual(cell.get(), "Line 1 Line 2")
            cell.set_text("")
            self.assertEqual(cell.get(), "")
        finally:
            root.destroy()


class TestColdImportHygiene(unittest.TestCase):
    def test_importing_obyg_app_defers_cv2_genai_and_pydantic(self) -> None:
        repo_src = str(Path(__file__).resolve().parents[1] / "src")
        code = (
            "import sys; "
            f"sys.path.insert(0, {repo_src!r}); "
            "import ObyG.app; "
            "assert 'cv2' not in sys.modules, 'cv2 loaded eagerly'; "
            "assert 'google.genai' not in sys.modules, 'google.genai loaded eagerly'; "
            "assert 'pydantic' not in sys.modules, 'pydantic loaded eagerly'; "
            "print('OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()


class TestAdversarialRegressionFixes(unittest.TestCase):
    def test_populate_edit_table_reuse_updates_id_and_box_2d(self) -> None:
        from ObyG.ui.editor_panel import EditorPanelMixin

        root = tk.Tk()
        root.withdraw()
        try:
            class _Host(EditorPanelMixin):
                def __init__(self) -> None:
                    self.scroll_list = tk.Frame(root)
                    self.scroll_list._parent_canvas = type("_C", (), {"yview_moveto": lambda *_a: None})()
                    self.edit_rows = []
                    self.edit_histories = {}
                    self.selected_row_index = -1
                    self.selected_row_indices = set()
                    self._selection_anchor_index = None
                    self.is_edit_mode = False
                    self.translation_mode = "none"
                    self.translation_view_mode = "toggle"
                    self.show_vi_in_toggle = False
                    self.editor_text_size = "medium"
                    self.ocr_results = {
                        0: [{"id": 1, "text": "P0", "box_2d": [10, 20, 30, 40]}],
                        1: [{"id": 1, "text": "P1", "box_2d": [500, 600, 700, 800]}],
                    }

                def _bind_edit_shortcuts_to_widget(self, _w) -> None:
                    pass

                def _on_drag_start(self, *_a) -> None:
                    pass

                def _on_drag_motion(self, *_a) -> None:
                    pass

                def _on_drag_release(self, *_a) -> None:
                    pass

                def _on_row_number_click(self, *_a) -> None:
                    pass

                def show_context_menu(self, *_a) -> None:
                    pass

                def _sync_ruby_view(self) -> None:
                    pass

                def _update_undo_redo_buttons(self) -> None:
                    pass

            host = _Host()
            host.populate_edit_table(0, select_default=False)
            self.assertEqual(host.edit_rows[0]["box_2d"], [10, 20, 30, 40])
            host.populate_edit_table(1, select_default=False)
            self.assertEqual(host.edit_rows[0]["box_2d"], [500, 600, 700, 800])
            self.assertEqual(host._get_live_edit_items()[0]["box_2d"], [500, 600, 700, 800])
        finally:
            root.destroy()

    def test_ruby_view_culled_rows_preserve_real_indices_and_select_all_copy(self) -> None:
        from ObyG.ui.ruby_view import RubyViewMixin

        class _FakeCanvas:
            def __init__(self) -> None:
                self.deleted: list[str] = []

            def canvasy(self, y: float) -> float:
                return y

            def delete(self, tag: str) -> None:
                self.deleted.append(tag)

            def create_rectangle(self, *_a, **_kw) -> int:
                return 1

            def tag_raise(self, *_a) -> None:
                pass

            def configure(self, **_kw) -> None:
                pass

            def winfo_width(self) -> int:
                return 400

        class _RubyHost(RubyViewMixin):
            def __init__(self) -> None:
                self.ruby_canvas = _FakeCanvas()
                self.current_img_index = 0
                self.selected_row_index = 0
                self.edit_rows = [{}, {}, {}, {}]
                self._ruby_rows = {2: (10.0, 50.0), 3: (50.0, 90.0)}
                self._ruby_numbers = {2: (0.0, 10.0, 40.0, 50.0), 3: (0.0, 50.0, 40.0, 90.0)}
                self._ruby_units = [(2, (50.0, 10.0, 80.0, 40.0), "あ", None)]
                self.ocr_results = {
                    0: [
                        {"id": 1, "text": "漢字《かんじ》1"},
                        {"id": 2, "text": "行2"},
                        {"id": 3, "text": "行3"},
                        {"id": 4, "text": "行4"},
                    ]
                }
                self.copied = ""

            def clipboard_clear(self) -> None:
                self.copied = ""

            def clipboard_append(self, text: str) -> None:
                self.copied = text

        host = _RubyHost()
        ev_row2 = type("_E", (), {"x": 15, "y": 25})()
        ev_row3 = type("_E", (), {"x": 15, "y": 65})()
        self.assertEqual(host._ruby_row_at(ev_row2), 2)
        self.assertEqual(host._ruby_row_at(ev_row3), 3)
        self.assertEqual(host._ruby_number_at(ev_row2), 2)
        host._hover_ruby_number(3)
        self.assertEqual(host._ruby_hover, 3)

        # Ctrl+A + Ctrl+C copies ALL 4 rows including off-screen rows 0 and 1
        host.select_all_ruby()
        host.copy_ruby_selection(furigana=True)
        self.assertEqual(host.copied, "漢字《かんじ》1\n行2\n行3\n行4")

        # Ctrl+C without drag selection copies off-screen selected_row_index=0
        host._ruby_select_all = False
        host._ruby_selection = None
        host.selected_row_index = 0
        host.copy_ruby_selection(furigana=False)
        self.assertEqual(host.copied, "漢字1")

    def test_prefetch_does_not_overwrite_preview_src_and_respects_cache_gen(self) -> None:
        host = PreviewCropMixin()
        with tempfile.TemporaryDirectory() as tmp:
            p0 = Path(tmp) / "00.png"
            p1 = Path(tmp) / "01.png"
            Image.new("RGB", (20, 20), (10, 20, 30)).save(p0)
            Image.new("RGB", (20, 20), (40, 50, 60)).save(p1)

            host._load_preview_source(p0, set_current=True)
            self.assertEqual(host._preview_src[0], p0)

            host._load_preview_source(p1, set_current=False)
            self.assertEqual(host._preview_src[0], p0)

            gen_before = host.__dict__.get("_preview_cache_gen", 0)
            host._clear_preview_src_cache()
            host._load_preview_source(p1, set_current=False, expected_gen=gen_before)
            cache, _ = host._get_preview_src_cache()
            self.assertNotIn(p1, cache)

    def test_clear_checkpoint_invalidates_meta_cache_and_summary_checks_version(self) -> None:
        from ObyG.core.config import clear_checkpoint

        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp) / "chap.json"
            self.assertTrue(
                save_checkpoint(
                    cp,
                    {"001.png": [{"id": 1, "text": "Old"}]},
                    source_dir=tmp,
                    chapter_name="OldChap",
                    exported_paths=["old.txt"],
                )
            )
            self.assertTrue(clear_checkpoint(cp))
            self.assertTrue(save_checkpoint(cp, {"001.png": [{"id": 1, "text": "New"}]}))
            summary = load_checkpoint_summary(cp)
            self.assertIsNotNone(summary)
            self.assertEqual(summary.exported_paths, [])

            # Mismatched version is rejected just like load_checkpoint()
            cp.write_text(json.dumps({"version": 999, "pages": {"001.png": [{"id": 1, "text": "X"}]}}), encoding="utf-8")
            self.assertIsNone(load_checkpoint_summary(cp))

    def test_settings_clear_log_discards_pending_buffered_messages(self) -> None:
        from ObyG.ui.settings_panel import SettingsPanelMixin

        class _FakeTextbox:
            def __init__(self) -> None:
                self.content = ""

            def configure(self, **_kw) -> None:
                pass

            def insert(self, _idx, text: str) -> None:
                self.content += text

            def delete(self, _start, _end=None) -> None:
                self.content = ""

            def index(self, _idx) -> str:
                return f"{self.content.count(chr(10)) + 1}.0"

            def see(self, _idx) -> None:
                pass

        class _LogHost(SettingsPanelMixin):
            def __init__(self) -> None:
                self.textbox = _FakeTextbox()
                self.after_calls: list[tuple[int, object]] = []
                self.cancelled: list[str] = []

            def after(self, ms: int, fn) -> str:
                tid = f"job_{len(self.after_calls)}"
                self.after_calls.append((ms, fn))
                return tid

            def after_cancel(self, tid: str) -> None:
                self.cancelled.append(tid)

        host = _LogHost()
        host.log("buffered line")
        self.assertEqual(len(host.after_calls), 1)
        host.clear_log()
        self.assertEqual(host.cancelled, ["job_0"])
        host._flush_log_buffer()
        self.assertEqual(host.textbox.content, "")

        host.log("stale line")
        host.log("fresh line", clear=True)
        host._flush_log_buffer()
        self.assertEqual(host.textbox.content, "fresh line\n")

    def test_concurrent_lazy_prompts_and_text_boxes_init(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        from ObyG.core import prompts, text_boxes

        with ThreadPoolExecutor(max_workers=6) as pool:
            res_prompts = list(pool.map(lambda _: prompts.__getattr__("OcrBoxItem"), range(12)))
            res_cv = list(pool.map(lambda _: text_boxes._ensure_cv2_np(), range(12)))
        self.assertEqual(len({id(cls) for cls in res_prompts}), 1)
        self.assertEqual(len({(id(c), id(n)) for c, n in res_cv}), 1)
