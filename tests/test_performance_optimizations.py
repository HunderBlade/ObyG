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
