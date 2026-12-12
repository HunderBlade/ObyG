"""Application entrypoint and ObyGApp shell (Mixin composition)."""

from __future__ import annotations

from pathlib import Path

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from ObyG.core.batch_runner import OcrBatchRunner
from ObyG.core.config import (
    DEFAULT_EDIT_SPLIT_RATIO,
    DEFAULT_EDITOR_TEXT_SIZE,
    DEFAULT_THEME,
    DEFAULT_TRANSLATION_MODE,
    DEFAULT_TRANSLATION_VIEW_MODE,
)
from ObyG.core.gemini_client import DEFAULT_FALLBACK_MODELS, ModelOption
from ObyG.core.updater import cleanup_stale_installers, is_frozen_executable
from ObyG.core.workspace_state import WorkspaceMachine
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.ocr_workflow import OcrWorkflowMixin
from ObyG.ui.page_picker import PagePickerMixin
from ObyG.ui.preview_crop import PreviewCropMixin
from ObyG.ui.ruby_view import RubyViewMixin
from ObyG.ui.settings_panel import SettingsPanelMixin
from ObyG.ui.split_pane import SplitPaneMixin
from ObyG.ui.theme import BG_MAIN
from ObyG.ui.translation_workflow import TranslationWorkflowMixin
from ObyG.ui.updater_ui import UpdaterUiMixin

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class DnDCTk(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.TkdndVersion = TkinterDnD._require(self)
        self.configure(fg_color=BG_MAIN)


class ObyGApp(SettingsPanelMixin, PreviewCropMixin, EditorPanelMixin, OcrWorkflowMixin, TranslationWorkflowMixin, UpdaterUiMixin, PagePickerMixin, RubyViewMixin, SplitPaneMixin, DnDCTk):
    def __init__(self):
        super().__init__()
        self.title("ObyG")
        self.geometry("1250x800")
        self.minsize(1060, 640)

        self.workspace = WorkspaceMachine(on_change=self._sync_dict_flags)
        self._sync_dict_flags(self.workspace)
        self.image_files = []
        self.output_file = None
        self.current_img_index = 0

        # Biến quản lý Tạm dừng/Tiếp tục & đa luồng
        self.batch_runner: OcrBatchRunner | None = None

        self.ocr_results = {}
        self.original_ocr_results = {}

        self.zoom_percent = 50
        self.manual_zoom = False
        self.current_tk_img = None
        self.show_box_overlay: bool = True
        self._preview_base_pil = None
        self._preview_canvas_img_id: int | None = None
        self._overlay_render_key = None
        self._overlay_debounce_id: str | None = None

        self.edit_rows = []
        self.selected_row_index = -1
        self.edit_histories: dict[int, EditPageHistory] = {}
        self._typing_debounce_id: str | None = None
        self._restoring_snapshot: bool = False
        self._drag_state: dict | None = None
        self._drag_indicator = None
        self.reocr_model_override: str | None = None
        self.reocr_thinking_override: str | None = None
        self.translation_view_mode: str = DEFAULT_TRANSLATION_VIEW_MODE
        self.translation_mode: str = DEFAULT_TRANSLATION_MODE
        self.show_vi_in_toggle: bool = False
        self.selected_field: str = "text"
        self._translate_cancel_event = None
        self.translate_model_override: str | None = None
        self.translate_thinking_override: str | None = None
        self.is_crop_mode: bool = False
        self.crop_rect_id: int | None = None
        self.crop_start_xy: tuple[float, float] | None = None
        self.pending_crop_canvas_rect: tuple[float, float, float, float] | None = None
        self.preview_meta: dict = {}
        self.saved_output_path: Path | None = None
        self.folder_output_path: Path | None = None
        self.active_checkpoint_file: Path | None = None
        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.is_loading_models = False
        self.is_checking_update = False
        self.is_downloading_update = False
        self.theme_mode = DEFAULT_THEME
        self.edit_split_ratio = DEFAULT_EDIT_SPLIT_RATIO
        self.ocr_api_keys: list[str] = []
        self.editor_text_size: str = DEFAULT_EDITOR_TEXT_SIZE

        self.grid_columnconfigure(0, weight=54, minsize=520, uniform="panels")
        self.grid_columnconfigure(1, weight=0, minsize=16)
        self.grid_columnconfigure(2, weight=46, minsize=520, uniform="panels")
        self.grid_rowconfigure(0, weight=1)

        self.drop_target_register(DND_FILES)
        self.dnd_bind("<<Drop>>", self.handle_drop)

        self.setup_left_panel()
        self.setup_split_divider()
        self.setup_right_panel()
        self.setup_edit_panel()
        self._setup_edit_shortcuts()
        self.load_settings()
        if is_frozen_executable():
            def _deferred_maintenance() -> None:
                cleanup_stale_installers()
                self.check_updates_async(manual=False)

            self.after(1500, _deferred_maintenance)

    def _sync_dict_flags(self, ws: WorkspaceMachine) -> None:
        self.__dict__["is_running"] = ws.is_running
        self.__dict__["is_paused"] = ws.is_paused
        self.__dict__["is_edit_mode"] = ws.is_edit_mode
        self.__dict__["is_reocr_running"] = ws.is_reocr_running
        self.__dict__["is_translating"] = ws.is_translating

    def _ensure_workspace(self) -> WorkspaceMachine:
        ws = self.__dict__.get("workspace")
        if ws is None:
            ws = WorkspaceMachine(on_change=self._sync_dict_flags)
            self.__dict__["workspace"] = ws
            self._sync_dict_flags(ws)
        return ws

    @property
    def is_running(self) -> bool:
        return self._ensure_workspace().is_running

    @is_running.setter
    def is_running(self, value: bool) -> None:
        self._ensure_workspace().sync_legacy_flag("is_running", value)

    @property
    def is_paused(self) -> bool:
        return self._ensure_workspace().is_paused

    @is_paused.setter
    def is_paused(self, value: bool) -> None:
        self._ensure_workspace().sync_legacy_flag("is_paused", value)

    @property
    def is_edit_mode(self) -> bool:
        return self._ensure_workspace().is_edit_mode

    @is_edit_mode.setter
    def is_edit_mode(self, value: bool) -> None:
        self._ensure_workspace().sync_legacy_flag("is_edit_mode", value)

    @property
    def is_reocr_running(self) -> bool:
        return self._ensure_workspace().is_reocr_running

    @is_reocr_running.setter
    def is_reocr_running(self, value: bool) -> None:
        self._ensure_workspace().sync_legacy_flag("is_reocr_running", value)

    @property
    def is_translating(self) -> bool:
        return self._ensure_workspace().is_translating

    @is_translating.setter
    def is_translating(self, value: bool) -> None:
        self._ensure_workspace().sync_legacy_flag("is_translating", value)


def main():
    app = ObyGApp()
    app.mainloop()


if __name__ == "__main__":
    main()
