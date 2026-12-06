"""Where Save and Done write: an opened folder has its own file, loose images ask."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ObyG.core.export import folder_export_path
from ObyG.ui.settings_panel import SettingsPanelMixin
from test_ocr_workflow_behavior import _DummyWorkflowHost

DIALOG = "ObyG.ui.ocr_workflow.filedialog.asksaveasfilename"
CONFIRM = "ObyG.ui.ocr_workflow.ask_choice"


class TestWhichInputsGetAFileOfTheirOwn(unittest.TestCase):
    def test_only_a_single_opened_folder_does(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Chap 1"
            root.mkdir()
            img = root / "001.png"
            img.write_bytes(b"img")
            self.assertEqual(folder_export_path([str(root)], [img]), root / "Chap 1.txt")
            self.assertIsNone(folder_export_path([str(img)], [img]))
            self.assertIsNone(folder_export_path([str(root), str(root)], [img]))


class TestFuriganaIsChosenWhenSaving(unittest.TestCase):
    def test_the_choice_beside_the_save_buttons_decides(self) -> None:
        host = SettingsPanelMixin()
        for choice, wanted in (("Xuất chữ thuần", False), ("Xuất kèm furigana", True)):
            host.seg_export = SimpleNamespace(get=lambda c=choice: c)
            self.assertEqual(host._export_furigana_selected(), wanted)

    def test_nothing_is_asked_before_ocr_and_the_buttons_speak_vietnamese(self) -> None:
        ui = Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui"
        self.assertNotIn("check_export_furigana", (ui / "settings_panel.py").read_text(encoding="utf-8"))
        editor = (ui / "editor_panel.py").read_text(encoding="utf-8")
        for label in ('text="Lưu"', 'text="Lưu & Đóng"', 'text="Hủy"', "HoverTip(\n            self.seg_export"):
            self.assertIn(label, editor)


class TestSaveTarget(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Chap 1"
        self.root.mkdir()
        img = self.root / "001.png"
        img.write_bytes(b"img")
        self.out = self.root / "Chap 1.txt"
        self.host = _DummyWorkflowHost([img], checkpoint_file=None)
        self.host.folder_output_path = self.out

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_writes_into_the_opened_folder_without_asking(self) -> None:
        with patch(DIALOG) as dialog, patch(CONFIRM) as confirm:
            self.assertTrue(self.host.save_draft_export())
        dialog.assert_not_called()
        confirm.assert_not_called()
        self.assertEqual(self.out.read_text(encoding="utf-8"), "/001.png\nLine 1\n")

    def test_a_file_from_an_earlier_session_is_not_overwritten_unasked(self) -> None:
        self.out.write_text("HAND EDITED", encoding="utf-8")
        with patch(CONFIRM, return_value="rename"), patch(DIALOG, return_value="") as dialog:
            self.assertFalse(self.host.save_draft_export())
        dialog.assert_called_once()
        self.assertEqual(self.out.read_text(encoding="utf-8"), "HAND EDITED")

        with patch(CONFIRM, return_value="replace") as confirm:
            self.assertTrue(self.host.save_draft_export())
            self.assertTrue(self.host.save_draft_export())          # the same session saves on without asking
        confirm.assert_called_once()
        self.assertEqual(self.out.read_text(encoding="utf-8"), "/001.png\nLine 1\n")

    def test_save_as_still_asks(self) -> None:
        with patch(DIALOG, return_value="") as dialog:
            self.host.save_draft_export(force_save_as=True)
        dialog.assert_called_once()

    def test_done_writes_into_the_folder_without_asking(self) -> None:
        with patch(DIALOG) as dialog, patch("ObyG.ui.ocr_workflow.messagebox.showinfo"), \
                patch("ObyG.ui.ocr_workflow.os.startfile", create=True):
            self.host.finish_editing()
        dialog.assert_not_called()
        self.assertTrue(self.out.exists())
        self.assertEqual(self.host.exit_calls, [False])

    def test_write_error_in_save_and_done_keeps_edit_mode_and_checkpoint(self) -> None:
        cp = self.root / "cp.json"
        cp.write_text("{}", encoding="utf-8")
        self.host.active_checkpoint_file = cp

        with patch("ObyG.ui.ocr_workflow.Path.write_text", side_effect=OSError("disk full")), \
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as err:
            self.assertFalse(self.host.save_draft_export())
        err.assert_called_once_with("Lỗi lưu file", "disk full")
        self.assertIsNone(self.host.saved_output_path)

        self.host.saved_output_path = self.out
        with patch("ObyG.ui.ocr_workflow.Path.write_text", side_effect=OSError("permission denied")), \
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as err:
            self.host.finish_editing()
        err.assert_called_once_with("Lỗi lưu file", "permission denied")
        self.assertTrue(cp.exists())
        self.assertEqual(self.host.exit_calls, [])

    def test_write_export_file_overwriting_existing_preserves_old_file_on_replace_failure(self) -> None:
        self.out.write_text("OLD CONTENT", encoding="utf-8")
        with patch("ObyG.core.config.os.replace", side_effect=OSError("io error")), \
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as err:
            self.assertFalse(self.host._write_export_file(self.out))
        err.assert_called_once_with("Lỗi lưu file", "io error")
        self.assertEqual(self.out.read_text(encoding="utf-8"), "OLD CONTENT")
        self.assertFalse(self.out.with_name(f"{self.out.name}.tmp").exists())


if __name__ == "__main__":
    unittest.main()
