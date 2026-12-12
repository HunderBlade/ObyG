"""Pure-Python Edit Mode session state shared by the HTTP server and Tk adapters.

Holds the non-widget lifecycle and view state for Edit Mode: entering/exiting
Edit Mode on ``WorkspaceMachine``, current page index, selected row, translation
view mode, ``show_vi_in_toggle``, and per-page ``EditPageHistory``.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from ObyG.core.config import (
    DEFAULT_TRANSLATION_VIEW_MODE,
    TRANSLATION_VIEW_TOGGLE,
    normalize_translation_view_mode,
)
from ObyG.core.editor_state import EditPageHistory, EditSnapshot
from ObyG.core.export import has_any_translation
from ObyG.core.workspace_state import WorkspaceMachine


class EditorSession:
    """Tk-free Edit Mode session state and lifecycle."""

    def __init__(self, workspace: WorkspaceMachine | None = None) -> None:
        self.workspace: WorkspaceMachine = workspace if workspace is not None else WorkspaceMachine()
        self.current_page: int = 0
        self.selected_row: int = 0
        self.view_mode: str = DEFAULT_TRANSLATION_VIEW_MODE
        self.show_vi_in_toggle: bool = False
        self.saved_output_path: Path | None = None
        self.histories: dict[int, EditPageHistory] = {}

    def ensure_page_history(self, index: int, ocr_results: dict[int, list[dict[str, Any]]]) -> EditPageHistory:
        hist = self.histories.get(index)
        if hist is None:
            hist = EditPageHistory()
            items = copy.deepcopy(ocr_results.get(index, []))
            hist.reset(EditSnapshot.from_items(items, selected_row=0 if items else -1, cursor_pos=0))
            self.histories[index] = hist
        return hist

    def enter(
        self,
        ocr_results: dict[int, list[dict[str, Any]]],
        image_count: int,
        index: int | None = None,
        just_translated: bool = False,
        translation_enabled: bool = True,
        from_ocr: bool = False,
    ) -> int:
        """Transition into Edit Mode and return the active page index."""
        if from_ocr:
            self.workspace.finish_ocr(enter_edit=True)
        else:
            self.workspace.enter_edit()

        if index is not None and 0 <= index < image_count:
            self.current_page = index
        elif from_ocr:
            self.current_page = 0

        self.saved_output_path = None
        has_trans = bool(just_translated) or has_any_translation(ocr_results)
        self.show_vi_in_toggle = bool(has_trans) if translation_enabled else False
        if image_count > 0:
            self.ensure_page_history(self.current_page, ocr_results)
        return self.current_page

    def exit(self, clear_histories: bool = False) -> None:
        """Transition out of Edit Mode."""
        self.workspace.exit_edit()
        self.saved_output_path = None
        if clear_histories:
            self.histories.clear()

    def effective_view_mode(
        self,
        ocr_results: dict[int, list[dict[str, Any]]],
        translation_enabled: bool = True,
    ) -> str:
        """Return the active view mode, falling back to toggle when translation is unavailable."""
        if not translation_enabled or not has_any_translation(ocr_results):
            return TRANSLATION_VIEW_TOGGLE
        return normalize_translation_view_mode(self.view_mode)

    def toggle_language(self, translation_enabled: bool = True) -> bool:
        """Flip ``show_vi_in_toggle`` when translation is enabled; return the new value."""
        if not translation_enabled:
            self.show_vi_in_toggle = False
            return False
        self.show_vi_in_toggle = not self.show_vi_in_toggle
        return self.show_vi_in_toggle
