import unittest
from pathlib import Path

from ObyG.core.config import TRANSLATION_VIEW_SPLIT3, TRANSLATION_VIEW_TOGGLE
from ObyG.core.editor_session import EditorSession
from ObyG.core.workspace_state import JobKind, WorkspaceMachine, WorkspacePhase


class EditorSessionTests(unittest.TestCase):
    def test_enter_from_ocr_transitions_workspace_and_sets_page_zero(self) -> None:
        ws = WorkspaceMachine()
        ws.phase = WorkspacePhase.READY
        ws.start_ocr()
        session = EditorSession(ws)
        session.current_page = 1
        session.saved_output_path = Path("out.txt")

        ocr = {0: [{"id": 1, "text": "JP", "vi_text": "VI"}]}
        page = session.enter(ocr, image_count=2, just_translated=False, translation_enabled=True, from_ocr=True)

        self.assertEqual(page, 0)
        self.assertEqual(ws.phase, WorkspacePhase.EDITING)
        self.assertEqual(ws.job, JobKind.IDLE)
        self.assertTrue(session.show_vi_in_toggle)
        self.assertIsNone(session.saved_output_path)
        self.assertIn(0, session.histories)

    def test_enter_disables_vi_toggle_when_translation_disabled(self) -> None:
        ws = WorkspaceMachine()
        ws.phase = WorkspacePhase.READY
        session = EditorSession(ws)

        ocr = {0: [{"id": 1, "text": "JP", "vi_text": "VI"}]}
        session.enter(ocr, image_count=1, just_translated=True, translation_enabled=False, from_ocr=True)

        self.assertFalse(session.show_vi_in_toggle)

    def test_exit_returns_to_ready_and_optionally_clears_histories(self) -> None:
        ws = WorkspaceMachine()
        ws.phase = WorkspacePhase.READY
        session = EditorSession(ws)
        session.enter({0: [{"id": 1, "text": "JP"}]}, image_count=1, from_ocr=False)
        session.saved_output_path = Path("out.txt")

        session.exit(clear_histories=True)

        self.assertEqual(ws.phase, WorkspacePhase.READY)
        self.assertIsNone(session.saved_output_path)
        self.assertEqual(session.histories, {})

    def test_effective_view_mode_and_toggle_language(self) -> None:
        session = EditorSession()
        session.view_mode = TRANSLATION_VIEW_SPLIT3

        no_trans = {0: [{"id": 1, "text": "JP", "vi_text": ""}]}
        with_trans = {0: [{"id": 1, "text": "JP", "vi_text": "VI"}]}

        self.assertEqual(session.effective_view_mode(no_trans, translation_enabled=True), TRANSLATION_VIEW_TOGGLE)
        self.assertEqual(session.effective_view_mode(with_trans, translation_enabled=False), TRANSLATION_VIEW_TOGGLE)
        self.assertEqual(session.effective_view_mode(with_trans, translation_enabled=True), TRANSLATION_VIEW_SPLIT3)

        self.assertFalse(session.toggle_language(translation_enabled=False))
        self.assertTrue(session.toggle_language(translation_enabled=True))
        self.assertFalse(session.toggle_language(translation_enabled=True))


if __name__ == "__main__":
    unittest.main()
