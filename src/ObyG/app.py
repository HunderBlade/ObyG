"""Application entrypoint, ObyGApp shell (Mixin composition), and backward-compatible facade exports."""

from __future__ import annotations

from pathlib import Path

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from ObyG.core.batch_runner import OcrBatchRunner, format_duration
from ObyG.core.config import (
    BASE_DIR,
    CHECKPOINTS_DIR,
    CONFIG_FILE,
    MAX_RETRY_DELAY,
    REQUEST_DELAY,
)
from ObyG.core.editor_state import EditPageHistory
from ObyG.core.gemini_client import DEFAULT_FALLBACK_MODELS, ModelOption
from ObyG.core.image_utils import (
    EXTENSIONS,
    OCR_TARGET_SIZE,
    box_2d_to_display_rect,
    get_mime_type,
    hit_test_box_2d,
    natural_sort_key,
    normalize_crop_box_to_box_2d,
    prepare_image_bytes,
    render_boxes_overlay,
)
from ObyG.core.prompts import (
    OcrBoxItem,
    PROMPT,
    PROMPT_VI,
    REGION_OCR_PROMPT,
    REGION_OCR_PROMPT_VI,
    SAFETY_SETTINGS,
    extract_all_texts,
    get_ocr_prompt,
    normalize_box_2d,
    parse_ocr_response_items,
    parse_ocr_response_texts,
)
from ObyG.core.updater import is_frozen_executable
from ObyG.ui.editor_panel import EditorPanelMixin
from ObyG.ui.ocr_workflow import OcrWorkflowMixin
from ObyG.ui.page_picker import PagePickerMixin
from ObyG.ui.ruby_view import RubyViewMixin
from ObyG.ui.preview_crop import PreviewCropMixin
from ObyG.ui.settings_panel import SettingsPanelMixin
from ObyG.ui.updater_ui import UpdaterUiMixin
from ObyG.ui.theme import (
    BG_INPUT,
    BG_MAIN,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    FONT_EDITOR,
    FONT_FAMILY_UI,
    FONT_JP,
    FONT_VI,
    TEXT_MAIN,
    TEXT_MUTED,
)

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class DnDCTk(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.TkdndVersion = TkinterDnD._require(self)
        self.configure(fg_color=BG_MAIN)


class ObyGApp(SettingsPanelMixin, PreviewCropMixin, EditorPanelMixin, OcrWorkflowMixin, UpdaterUiMixin, PagePickerMixin, RubyViewMixin, DnDCTk):
    def __init__(self):
        super().__init__()
        self.title("ObyG")
        self.geometry("1250x800")

        self.image_files = []
        self.output_file = None
        self.current_img_index = 0
        self.is_running = False
        self.batch_start_time = 0

        # Biến quản lý Tạm dừng/Tiếp tục & đa luồng
        self.batch_runner: OcrBatchRunner | None = None
        self.is_paused = False

        self.is_edit_mode = False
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
        self.is_reocr_running: bool = False
        self.is_crop_mode: bool = False
        self.crop_rect_id: int | None = None
        self.crop_start_xy: tuple[float, float] | None = None
        self.pending_crop_canvas_rect: tuple[float, float, float, float] | None = None
        self.preview_meta: dict = {}
        self.saved_output_path: Path | None = None
        self.active_checkpoint_file: Path | None = None
        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.is_loading_models = False
        self.is_checking_update = False
        self.is_downloading_update = False

        self.grid_columnconfigure(0, weight=54, minsize=520, uniform="panels")
        self.grid_columnconfigure(1, weight=46, minsize=520, uniform="panels")
        self.grid_rowconfigure(0, weight=1)

        self.drop_target_register(DND_FILES)
        self.dnd_bind("<<Drop>>", self.handle_drop)

        self.setup_left_panel()
        self.setup_right_panel()
        self._setup_edit_shortcuts()
        self.load_settings()
        if is_frozen_executable():
            self.after(1500, lambda: self.check_updates_async(manual=False))


def main():
    app = ObyGApp()
    app.mainloop()


if __name__ == "__main__":
    main()
