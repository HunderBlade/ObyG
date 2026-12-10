"""Unit tests for retaining local checkpoints and reopening exported chapters into Edit Mode (032)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.core.config import (  # noqa: E402
    build_checkpoint_path,
    clear_all_checkpoints,
    find_checkpoint_by_exported_path,
    list_saved_checkpoints,
    load_checkpoint,
    save_checkpoint,
)
from ObyG.ui.ocr_workflow import OcrWorkflowMixin  # noqa: E402


class _ReopenHost(OcrWorkflowMixin):
    def __init__(self, image_files: list[Path] | None = None, checkpoint_file: Path | None = None) -> None:
        self.image_files = list(image_files or [])
        self.current_img_index = 0
        self.is_running = False
        self.is_edit_mode = False
        self.is_reocr_running = False
        self.is_translating = False
        self.ocr_results = {}
        self.original_ocr_results = {}
        self.output_file = None
        self.folder_output_path = None
        self.saved_output_path = None
        self.active_checkpoint_file = checkpoint_file
        self.manual_zoom = False
        self.logs: list[str] = []
        self.entered_edit_mode = 0
        self.exited_calls: list[bool] = []

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def _flush_typing_snapshot(self) -> None:
        return None

    def save_current_edit_text(self) -> None:
        return None

    def _with_furigana(self, _idx: int, items: list[dict]) -> list[dict]:
        return items

    def enter_edit_mode(self, just_translated: bool = False) -> None:
        self.is_edit_mode = True
        self.saved_output_path = None
        self.entered_edit_mode += 1

    def exit_edit_mode(self, cancelled: bool = False) -> None:
        self.is_edit_mode = False
        self.exited_calls.append(cancelled)


class TestCheckpointMetadataAndCatalog(unittest.TestCase):
    def test_save_load_preserves_metadata_across_incremental_saves_and_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_file = Path(tmp) / "chap1.json"
            pages = {"001.png": [{"id": 1, "text": "漢字《かんじ》", "vi_text": "Chữ Hán", "box_2d": [10, 20, 30, 40]}]}
            self.assertTrue(
                save_checkpoint(
                    cp_file,
                    pages,
                    source_dir="D:/Manga/Chap1",
                    chapter_name="Chap1",
                    exported_paths=["D:/Manga/Chap1.txt", "D:/Manga/Chap1_VI.txt"],
                    updated_at="2026-12-11T05:30:00",
                )
            )
            loaded = load_checkpoint(cp_file)
            self.assertEqual(loaded.source_dir, "D:/Manga/Chap1")
            self.assertEqual(loaded.chapter_name, "Chap1")
            self.assertEqual(loaded.exported_paths, ("D:/Manga/Chap1.txt", "D:/Manga/Chap1_VI.txt"))
            self.assertTrue(loaded.has_translation)
            self.assertEqual(loaded.pages["001.png"][0]["text"], "漢字《かんじ》")

            # Incremental save without metadata kwargs keeps source_dir & exported_paths
            self.assertTrue(save_checkpoint(cp_file, {"001.png": [{"id": 1, "text": "Edited"}]}))
            reloaded = load_checkpoint(cp_file)
            self.assertEqual(reloaded.source_dir, "D:/Manga/Chap1")
            self.assertEqual(reloaded.exported_paths, ("D:/Manga/Chap1.txt", "D:/Manga/Chap1_VI.txt"))
            self.assertEqual(reloaded.pages["001.png"][0]["text"], "Edited")

            # Legacy v1 checkpoint without meta still loads cleanly
            legacy_file = Path(tmp) / "legacy.json"
            legacy_file.write_text(json.dumps({"version": 1, "pages": {"p1.png": [{"id": 1, "text": "A"}]}}), encoding="utf-8")
            legacy = load_checkpoint(legacy_file)
            self.assertEqual(legacy.source_dir, "")
            self.assertEqual(legacy.exported_paths, ())
            self.assertEqual(legacy.pages["p1.png"][0]["text"], "A")

    def test_list_lookup_and_clear_all_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_dir = Path(tmp) / "checkpoints"
            cp_dir.mkdir()
            cp_old = cp_dir / "old.json"
            cp_new = cp_dir / "new.json"
            save_checkpoint(
                cp_old,
                {"01.png": [{"id": 1, "text": "Old"}]},
                source_dir=str(Path(tmp) / "OldChap"),
                exported_paths=[str(Path(tmp) / "OldChap.txt")],
                updated_at="2026-12-10T10:00:00",
            )
            save_checkpoint(
                cp_new,
                {"01.png": [{"id": 1, "text": "New", "vi_text": "Mới"}]},
                source_dir=str(Path(tmp) / "NewChap"),
                exported_paths=[str(Path(tmp) / "NewChap.txt"), str(Path(tmp) / "NewChap_VI.txt")],
                updated_at="2026-12-11T05:00:00",
            )

            summaries = list_saved_checkpoints(cp_dir)
            self.assertEqual([s.chapter_name for s in summaries], ["NewChap", "OldChap"])
            self.assertTrue(summaries[0].has_translation)

            found_vi = find_checkpoint_by_exported_path(cp_dir, Path(tmp) / "newchap_vi.txt")
            self.assertEqual(found_vi, cp_new)
            self.assertIsNone(find_checkpoint_by_exported_path(cp_dir, Path(tmp) / "external.txt"))

            removed = clear_all_checkpoints(cp_dir)
            self.assertEqual(removed, 2)
            self.assertEqual(list_saved_checkpoints(cp_dir), [])


class TestReopenFlows(unittest.TestCase):
    def test_export_updates_checkpoint_and_cancel_preserves_prior_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 1"
            root.mkdir()
            img = root / "001.png"
            img.write_bytes(b"img")
            cp_dir = Path(tmp) / "checkpoints"
            cp_file = build_checkpoint_path(cp_dir, root)
            out_txt = Path(tmp) / "Chap 1.txt"

            host = _ReopenHost([img], checkpoint_file=cp_file)
            host.is_edit_mode = True
            host.ocr_results = {0: [{"id": 1, "text": "Updated《あ》", "vi_text": "Đã sửa", "box_2d": [1, 2, 3, 4]}]}
            with (
                patch("ObyG.ui.ocr_workflow.CHECKPOINTS_DIR", cp_dir),
                patch("ObyG.ui.ocr_workflow.filedialog.asksaveasfilename", return_value=str(out_txt)),
                patch("ObyG.ui.ocr_workflow.messagebox.showinfo"),
                patch("ObyG.ui.ocr_workflow.os.startfile", create=True),
            ):
                host.finish_editing()

            self.assertTrue(cp_file.exists())
            saved = load_checkpoint(cp_file)
            self.assertEqual(saved.pages["001.png"][0]["text"], "Updated《あ》")
            self.assertEqual(saved.pages["001.png"][0]["vi_text"], "Đã sửa")
            self.assertEqual(len(saved.exported_paths), 2)

            # Cancel discard must not overwrite saved checkpoint
            host.is_edit_mode = True
            host.ocr_results[0][0]["text"] = "Discarded edit"
            with patch("ObyG.ui.ocr_workflow.ask_choice", return_value="discard"):
                host.cancel_editing()
            self.assertEqual(host.exited_calls, [False, True])
            self.assertEqual(load_checkpoint(cp_file).pages["001.png"][0]["text"], "Updated《あ》")

    def test_reopen_from_folder_txt_and_relocated_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_dir = Path(tmp) / "checkpoints"
            orig_dir = Path(tmp) / "OrigChap"
            orig_dir.mkdir()
            img1 = orig_dir / "001.png"
            img1.write_bytes(b"img1")
            out_txt = Path(tmp) / "OrigChap.txt"
            out_txt.write_text("exported", encoding="utf-8")

            cp_file = build_checkpoint_path(cp_dir, orig_dir)
            save_checkpoint(
                cp_file,
                {"001.png": [{"id": 1, "text": "Restored text", "box_2d": [10, 10, 50, 50]}]},
                source_dir=str(orig_dir),
                chapter_name="OrigChap",
                exported_paths=[str(out_txt)],
            )

            # 1) Reopen from current folder
            host1 = _ReopenHost([img1])
            with patch("ObyG.ui.ocr_workflow.CHECKPOINTS_DIR", cp_dir):
                self.assertTrue(host1.reopen_from_current_folder())
            self.assertEqual(host1.entered_edit_mode, 1)
            self.assertEqual(host1.ocr_results[0][0]["text"], "Restored text")
            self.assertEqual(host1.saved_output_path, out_txt)

            # 2) Reopen from exported .txt (and unknown .txt returns False with info message)
            host2 = _ReopenHost()
            with (
                patch("ObyG.ui.ocr_workflow.CHECKPOINTS_DIR", cp_dir),
                patch("ObyG.ui.ocr_workflow.messagebox.showinfo") as info_mock,
            ):
                self.assertFalse(host2.reopen_from_exported_txt(Path(tmp) / "unknown.txt"))
                info_mock.assert_called_once()
                self.assertTrue(host2.reopen_from_exported_txt(out_txt))
            self.assertEqual(host2.ocr_results[0][0]["text"], "Restored text")

            # 3) Relocated folder: delete orig_dir, move image to moved_dir, prompt picks moved_dir
            moved_dir = Path(tmp) / "MovedChap"
            moved_dir.mkdir()
            moved_img = moved_dir / "001.png"
            moved_img.write_bytes(b"img1")
            img1.unlink()
            orig_dir.rmdir()

            host3 = _ReopenHost()
            with (
                patch("ObyG.ui.ocr_workflow.CHECKPOINTS_DIR", cp_dir),
                patch("ObyG.ui.ocr_workflow.messagebox.askyesno", return_value=True),
                patch("ObyG.ui.ocr_workflow.filedialog.askdirectory", return_value=str(moved_dir)),
            ):
                self.assertTrue(host3.reopen_from_checkpoint_file(cp_file))
            self.assertEqual(host3.image_files, [moved_img])
            self.assertEqual(host3.ocr_results[0][0]["text"], "Restored text")


if __name__ == "__main__":
    unittest.main()
