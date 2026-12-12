"""Unit tests for dual-file _jap / _vi export and single-file fallback."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ObyG.core.export import (
    derive_bilingual_export_paths,
    derive_interleaved_export_path,
    format_chapter_export_text,
    format_chapter_interleaved_export_text,
    has_any_translation,
)
from ObyG.server.state import ServerAppState
from ObyG.ui.ocr_workflow import OcrWorkflowMixin


class _DummyExportHost(OcrWorkflowMixin):
    def __init__(self, image_files: list[Path], ocr_results: dict[int, list[dict]], export_furigana: bool = False) -> None:
        self.image_files = image_files
        self.ocr_results = ocr_results
        self.is_edit_mode = True
        self.is_reocr_running = False
        self.is_translating = False
        self.saved_output_path = None
        self.folder_output_path = image_files[0].parent / f"{image_files[0].parent.name}.txt"
        self.output_file = self.folder_output_path
        self.logs: list[str] = []
        self._export_furi = export_furigana

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def _flush_typing_snapshot(self) -> None:
        pass

    def save_current_edit_text(self) -> None:
        pass

    def _export_furigana_selected(self) -> bool:
        return self._export_furi

    def _export_results(self) -> dict:
        if self._export_furi:
            return self.ocr_results
        return {
            p: [{**it, "text": str(it.get("text", "")).replace("《かんじ》", "")} for it in items]
            for p, items in self.ocr_results.items()
        }


class TestBilingualExport(unittest.TestCase):
    def test_derive_bilingual_export_paths_normalizes_suffixes(self) -> None:
        jap, vi = derive_bilingual_export_paths(Path("C:/manga/Chapter_01.txt"))
        self.assertEqual(jap.name, "Chapter_01_jap.txt")
        self.assertEqual(vi.name, "Chapter_01_vi.txt")

        jap2, vi2 = derive_bilingual_export_paths(Path("C:/manga/Chapter_01_vi.txt"))
        self.assertEqual(jap2.name, "Chapter_01_jap.txt")
        self.assertEqual(vi2.name, "Chapter_01_vi.txt")

    def test_has_any_translation_and_dual_export_with_empty_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap01"
            root.mkdir()
            imgs = [root / "001.png", root / "002.png"]
            ocr_results = {
                0: [{"id": 1, "text": "漢字《かんじ》", "vi_text": "Chữ Hán"}],
                1: [],
            }
            self.assertTrue(has_any_translation(ocr_results))
            host = _DummyExportHost(imgs, ocr_results, export_furigana=True)
            self.assertTrue(host._write_export_file(root / "Chap01.txt"))

            jap_file = root / "Chap01_jap.txt"
            vi_file = root / "Chap01_vi.txt"
            self.assertTrue(jap_file.exists())
            self.assertTrue(vi_file.exists())
            self.assertEqual(jap_file.read_text(encoding="utf-8"), "/001.png\n漢字《かんじ》\n\n\n/002.png\n")
            self.assertEqual(vi_file.read_text(encoding="utf-8"), "/001.png\nChữ Hán\n\n\n/002.png\n")

    def test_single_file_fallback_when_no_translation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap02"
            root.mkdir()
            imgs = [root / "001.png"]
            ocr_results = {0: [{"id": 1, "text": "テスト"}]}
            self.assertFalse(has_any_translation(ocr_results))
            host = _DummyExportHost(imgs, ocr_results)
            self.assertTrue(host._write_export_file(root / "Chap02.txt"))

            self.assertTrue((root / "Chap02.txt").exists())
            self.assertFalse((root / "Chap02_jap.txt").exists())
            self.assertFalse((root / "Chap02_vi.txt").exists())

    def test_folder_target_checks_existing_bilingual_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap03"
            root.mkdir()
            imgs = [root / "001.png"]
            (root / "Chap03_vi.txt").write_text("old", encoding="utf-8")
            host = _DummyExportHost(imgs, {0: [{"id": 1, "text": "A", "vi_text": "B"}]})
            with patch("ObyG.ui.ocr_workflow.ask_choice", return_value="replace") as mocked:
                chosen = host._folder_target()
                mocked.assert_called_once()
                self.assertEqual(chosen, root / "Chap03.txt")

    def test_interleaved_export_formatting_and_modes(self) -> None:
        from PIL import Image

        self.assertEqual(derive_interleaved_export_path(Path("C:/m/Ch1_jap.txt")).name, "Ch1_bilingual.txt")
        self.assertEqual(derive_interleaved_export_path(Path("C:/m/Ch1_bilingual.txt")).name, "Ch1_bilingual.txt")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ChapInter"
            root.mkdir()
            img = root / "001.png"
            Image.new("RGB", (32, 32)).save(img)
            ocr_results = {
                0: [
                    {"id": 1, "text": "こんにちは", "vi_text": "Xin chào"},
                    {"id": 2, "text": "さようなら", "vi_text": "Tạm biệt"},
                ]
            }
            text = format_chapter_interleaved_export_text(
                [img],
                ocr_results,
                jp_prefix="// ",
                vi_prefix="-> ",
                pair_separator="---",
                include_line_numbers=True,
            )
            self.assertEqual(
                text,
                "/001.png\n1. // こんにちは\n-> Xin chào\n---\n2. // さようなら\n-> Tạm biệt\n",
            )

            state = ServerAppState(config_file=root / "cfg.json", checkpoints_dir=root / "cps")
            state.load_paths([str(img)])
            state.ocr_results[0] = ocr_results[0]

            # Default mode: 'all' -> 3 files
            res_all = state.export_chapter(str(root / "out.txt"))
            self.assertEqual(len(res_all["paths"]), 3)
            self.assertTrue((root / "out_jap.txt").exists())
            self.assertTrue((root / "out_vi.txt").exists())
            self.assertTrue((root / "out_bilingual.txt").exists())

            # Interleaved only
            state.update_config({"bilingual_export_mode": "interleaved"})
            res_int = state.export_chapter(str(root / "only_int.txt"))
            self.assertEqual(len(res_int["paths"]), 1)
            self.assertTrue((root / "only_int_bilingual.txt").exists())
            self.assertFalse((root / "only_int_jap.txt").exists())

            # Separate only
            state.update_config({"bilingual_export_mode": "separate"})
            res_sep = state.export_chapter(str(root / "only_sep.txt"))
            self.assertEqual(len(res_sep["paths"]), 2)
            self.assertTrue((root / "only_sep_jap.txt").exists())
            self.assertTrue((root / "only_sep_vi.txt").exists())
            self.assertFalse((root / "only_sep_bilingual.txt").exists())


if __name__ == "__main__":
    unittest.main()
