"""Settings panel, model discovery, configuration persistence, logging, and input loading mixin."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ObyG.core.api_errors import PER_KEY_FATAL_KINDS, RATE_LIMIT_KINDS, classify_api_error
from ObyG.core.config import (
    API_MODE_OPTIONS,
    API_PROVIDER_AI_STUDIO,
    AppConfig,
    CHECKPOINTS_DIR,
    CONFIG_FILE,
    DEFAULT_API_MODE,
    DEFAULT_MODEL,
    DEFAULT_EDIT_SPLIT_RATIO,
    DEFAULT_EDITOR_TEXT_SIZE,
    DEFAULT_HONORIFICS_MODE,
    DEFAULT_PROMPT_MODE,
    DEFAULT_THEME,
    DEFAULT_THINKING,
    DEFAULT_THREADS,
    DEFAULT_TRANSLATION_MODE,
    DEFAULT_TRANSLATION_VIEW_MODE,
    EDITOR_TEXT_SIZE_LABELS,
    HONORIFICS_LABELS,
    MAX_LOG_LINES,
    PROMPT_MODE_LABELS,
    PROMPT_MODE_MANGA_VI,
    RuntimeBatchConfig,
    THEME_DARK,
    THEME_LIGHT,
    THINKING_OPTIONS,
    THINKING_UNSUPPORTED_LABEL,
    THREAD_OPTIONS,
    TRANSLATION_MODES,
    TRANSLATION_MODE_LABELS,
    TRANSLATION_VIEW_LABELS,
    build_checkpoint_path,
    build_ocr_key_pool,
    clear_all_checkpoints,
    clear_checkpoint,
    list_saved_checkpoints,
    load_checkpoint,
    load_checkpoint_summary,
    load_config,
    mask_api_key,
    normalize_api_mode,
    normalize_editor_text_size,
    normalize_honorifics_mode,
    normalize_num_threads,
    normalize_ocr_api_keys,
    normalize_prompt_mode,
    normalize_theme,
    normalize_translation_mode,
    normalize_translation_view_mode,
    save_config,
)
from ObyG.core.export import build_default_export_path, folder_export_path
from ObyG.core.gemini_client import (
    DEFAULT_FALLBACK_MODELS,
    ModelOption,
    _sanitize_error_message,
    fetch_available_models,
)
from ObyG.core.image_utils import build_image_filedialog_pattern, collect_image_files, common_image_root
from ObyG.core.key_pool import promote_healthy_primary
from ObyG.ui.dialogs import HoverTip, choose_saved_chapter_dialog, edit_ocr_api_keys_dialog
from ObyG.ui.dropdown import ModernOptionMenu
from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    CORNER_PANEL,
    CORNER_SM,
    EXPORT_CHOICES,
    FONT_BODY,
    FONT_BUTTON,
    FONT_CAPTION,
    FONT_FAMILY_UI,
    FONT_MONO,
    FONT_TITLE,
    LOG_COLOR_ERROR,
    LOG_COLOR_MUTED,
    LOG_COLOR_SUCCESS,
    LOG_COLOR_WARN,
    STATUS_WARN,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    resolve_color,
)


def classify_log_level(message: str) -> str:
    """Classify a log line into 'error', 'warn', 'success', 'muted', or 'info'."""
    text = str(message or "")
    if "FATAL" in text or "❌" in text:
        return "error"
    if "⚠️" in text:
        return "warn"
    if "✓" in text or "✅" in text:
        return "success"
    if "⏳" in text:
        return "muted"
    return "info"


_LOG_INIT_LOCK = threading.Lock()


class SettingsPanelMixin:
    """Mixin for main setup UI, API/model/prompt settings, logging, and file/folder loading."""

    # ---------------------------------------------------------
    # PANEL BÊN PHẢI: CẤU HÌNH & LOG
    # ---------------------------------------------------------
    def setup_right_panel(self):
        self.panel_right = ctk.CTkFrame(self, fg_color="transparent")
        self.panel_right.grid(row=0, column=2, padx=(0, 16), pady=16, sticky="nsew")

        self.frame_setup = ctk.CTkFrame(self.panel_right, fg_color="transparent")
        self.frame_setup.pack(expand=True, fill="both")

        self.frame_setup_header = ctk.CTkFrame(self.frame_setup, fg_color="transparent")
        self.frame_setup_header.pack(fill="x", pady=(0, 12))
        self.lbl_title_right = ctk.CTkLabel(self.frame_setup_header, text="CÀI ĐẶT & XỬ LÝ", font=FONT_TITLE, text_color=TEXT_MAIN)
        self.lbl_title_right.pack(side="left")
        self.btn_check_update = ctk.CTkButton(
            self.frame_setup_header,
            text="↻ Cập nhật",
            width=100,
            height=28,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=lambda: self.check_updates_async(manual=True),
        )
        self.btn_check_update.pack(side="right")
        self.btn_theme = ctk.CTkButton(
            self.frame_setup_header,
            text="☀ Sáng",
            width=84,
            height=28,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.toggle_theme,
        )
        self.btn_theme.pack(side="right", padx=(0, 6))
        HoverTip(self.btn_theme, "Chuyển giao diện Sáng / Tối")

        self.frame_api = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        self.frame_api.pack(fill="x", pady=(0, 12))
        self.frame_api_header = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_header.pack(fill="x", padx=16, pady=(12, 6))
        self.lbl_api = ctk.CTkLabel(self.frame_api_header, text="Google Gemini API Key:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_api.pack(side="left")
        self.combo_api_mode = ModernOptionMenu(
            self.frame_api_header,
            values=list(API_MODE_OPTIONS),
            width=164,
            height=28,
            font=FONT_CAPTION,
        )
        self.combo_api_mode.pack(side="right")
        self.combo_api_mode.set(DEFAULT_API_MODE)
        self.btn_manage_keys = ctk.CTkButton(
            self.frame_api_header,
            text="🔑 Quản lý Key (0)",
            width=128,
            height=28,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.open_manage_keys_dialog,
        )
        self.btn_manage_keys.pack(side="right", padx=(0, 8))
        HoverTip(
            self.btn_manage_keys,
            "Thêm/xóa nhiều API Key phụ để chia tải OCR (hỗ trợ dán nhiều dòng).\n"
            "Dịch và Tải Model luôn dùng Key chính #1.",
        )
        self.frame_api_row = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_row.pack(fill="x", padx=16, pady=(0, 16))
        self.entry_api = ctk.CTkEntry(self.frame_api_row, height=32, corner_radius=CORNER, placeholder_text="Nhập API Key (AIza... hoặc AQ....)...", show="•", border_width=1, border_color=BORDER, fg_color=BG_INPUT, text_color=TEXT_MAIN, font=FONT_BODY)
        self.entry_api.pack(side="left", expand=True, fill="x", padx=(0, 8))
        self.entry_api.bind("<FocusOut>", lambda _e: self._refresh_api_key_badge())
        self.entry_api.bind("<KeyRelease>", lambda _e: self._refresh_api_key_badge())
        self.btn_refresh_models = ctk.CTkButton(
            self.frame_api_row,
            text="↻ Tải Model",
            width=108,
            height=32,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_BUTTON,
            command=lambda: self.refresh_models_async(manual=True),
        )
        self.btn_refresh_models.pack(side="right")

        self.frame_options = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        self.frame_options.pack(fill="x", pady=(0, 12))
        self.frame_options.grid_columnconfigure(0, weight=2)
        self.frame_options.grid_columnconfigure(1, weight=2)
        self.frame_options.grid_columnconfigure(2, weight=1)

        self.lbl_model = ctk.CTkLabel(self.frame_options, text="Model:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_model.grid(row=0, column=0, padx=(16, 6), pady=(12, 4), sticky="w")
        self.combo_model = ModernOptionMenu(
            self.frame_options,
            values=[m.name for m in DEFAULT_FALLBACK_MODELS],
            height=32,
            font=FONT_BODY,
            command=self.on_model_selected,
        )
        self.combo_model.grid(row=1, column=0, padx=(16, 6), pady=(0, 8), sticky="ew")
        self.combo_model.set(DEFAULT_MODEL)

        self.lbl_thinking = ctk.CTkLabel(self.frame_options, text="Thinking Level:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_thinking.grid(row=0, column=1, padx=6, pady=(12, 4), sticky="w")
        self.combo_thinking = ModernOptionMenu(
            self.frame_options,
            values=list(THINKING_OPTIONS),
            height=32,
            font=FONT_BODY,
        )
        self.combo_thinking.grid(row=1, column=1, padx=6, pady=(0, 8), sticky="ew")
        self.combo_thinking.set(DEFAULT_THINKING)

        self.lbl_threads = ctk.CTkLabel(self.frame_options, text="Threads:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_threads.grid(row=0, column=2, padx=(6, 16), pady=(12, 4), sticky="w")
        self.combo_threads = ModernOptionMenu(
            self.frame_options,
            values=list(THREAD_OPTIONS),
            height=32,
            font=FONT_BODY,
        )
        self.combo_threads.grid(row=1, column=2, padx=(6, 16), pady=(0, 8), sticky="ew")
        self.combo_threads.set(str(DEFAULT_THREADS))

        self.lbl_prompt_mode = ctk.CTkLabel(self.frame_options, text="Prompt Mode:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_prompt_mode.grid(row=2, column=0, columnspan=3, padx=16, pady=(4, 4), sticky="w")
        self.combo_prompt_mode = ModernOptionMenu(
            self.frame_options,
            values=list(PROMPT_MODE_LABELS.values()),
            height=32,
            font=FONT_BODY,
            command=self.on_prompt_mode_selected,
        )
        self.combo_prompt_mode.grid(row=3, column=0, columnspan=3, padx=16, pady=(0, 8), sticky="ew")
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[DEFAULT_PROMPT_MODE])

        self.lbl_translation_mode = ctk.CTkLabel(self.frame_options, text="Chế độ dịch:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_translation_mode.grid(row=4, column=0, columnspan=3, padx=16, pady=(4, 4), sticky="w")
        self.combo_translation_mode = ModernOptionMenu(
            self.frame_options,
            values=[TRANSLATION_MODE_LABELS[m] for m in TRANSLATION_MODES],
            height=32,
            font=FONT_BODY,
            command=self.on_translation_mode_selected,
        )
        self.combo_translation_mode.grid(row=5, column=0, columnspan=3, padx=16, pady=(0, 8), sticky="ew")
        self.combo_translation_mode.set(TRANSLATION_MODE_LABELS[DEFAULT_TRANSLATION_MODE])
        HoverTip(
            self.combo_translation_mode,
            "Chọn thời điểm dịch sang tiếng Việt:\n"
            "• Không dịch: chỉ OCR, ẩn công cụ dịch trong Edit Mode\n"
            "• Dịch sau: OCR xong vào Edit Mode sửa thoại rồi bấm 'Dịch toàn bộ'\n"
            "• Dịch trước: tự động dịch ngay khi OCR xong",
        )

        self.lbl_honorifics = ctk.CTkLabel(self.frame_options, text="Hậu tố tiếng Nhật:", font=FONT_CAPTION, text_color=TEXT_MUTED)
        self.lbl_honorifics.grid(row=6, column=0, columnspan=3, padx=16, pady=(2, 4), sticky="w")
        self.combo_honorifics = ModernOptionMenu(
            self.frame_options,
            values=list(HONORIFICS_LABELS.values()),
            height=32,
            font=FONT_BODY,
            command=self.on_honorifics_selected,
        )
        self.combo_honorifics.grid(row=7, column=0, columnspan=2, padx=(16, 6), pady=(0, 14), sticky="ew")
        self.combo_honorifics.set(HONORIFICS_LABELS[DEFAULT_HONORIFICS_MODE])
        self.translation_honorifics = DEFAULT_HONORIFICS_MODE
        self.translation_context_enabled = False
        self.translation_context_text = ""

        self.btn_translation_context = ctk.CTkButton(
            self.frame_options,
            text="Context dịch...",
            height=32,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_BODY,
            command=self.open_translation_context_dialog,
        )
        self.btn_translation_context.grid(row=7, column=2, padx=(6, 16), pady=(0, 14), sticky="ew")
        HoverTip(
            self.btn_translation_context,
            "Nhập hoặc nạp file .txt/.md chứa danh sách nhân vật, xưng hô, thuật ngữ để AI dịch sát hơn",
        )

        self.frame_control = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        self.frame_control.pack(fill="x", pady=(0, 12))

        self.frame_action = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_action.pack(fill="x", padx=16, pady=(16, 10))

        self.btn_start = ctk.CTkButton(self.frame_action, text="Bắt đầu OCR", height=38, width=128, corner_radius=CORNER,
                                       fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT, font=FONT_TITLE, command=self.start_ocr_thread)
        self.btn_start.pack(side="left")

        # NÚT TẠM DỪNG / TIẾP TỤC
        self.btn_pause = ctk.CTkButton(self.frame_action, text="Tạm dừng", height=38, width=104, corner_radius=CORNER,
                                       fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER,
                                       text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="left", padx=(8, 0))

        self.btn_stop = ctk.CTkButton(self.frame_action, text="Dừng", height=38, width=84, corner_radius=CORNER,
                                      fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER,
                                      text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.stop_and_review, state="disabled")
        self.btn_stop.pack(side="left", padx=(8, 0))

        self.lbl_file_count = ctk.CTkLabel(self.frame_action, text="Số ảnh: 0", text_color=TEXT_MUTED, font=FONT_BODY)
        self.lbl_file_count.pack(side="right")

        self.frame_reopen = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_reopen.pack(fill="x", padx=16, pady=(0, 10))

        self.btn_reopen_edit = ctk.CTkButton(
            self.frame_reopen,
            text="✎ Mở lại Edit Mode",
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.reopen_from_current_folder,
            state="disabled",
        )
        self.btn_reopen_edit.pack(side="left", expand=True, fill="x", padx=(0, 6))
        HoverTip(self.btn_reopen_edit, "Mở thẳng vào màn hình Chỉnh sửa từ checkpoint local của thư mục ảnh đang chọn")

        self.btn_saved_chapters = ctk.CTkButton(
            self.frame_reopen,
            text="📂 Mở chương đã lưu",
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.open_saved_chapters_dialog,
        )
        self.btn_saved_chapters.pack(side="right", expand=True, fill="x", padx=(6, 0))
        HoverTip(self.btn_saved_chapters, "Xem lịch sử các chương đã lưu checkpoint local hoặc chọn file .txt đã xuất")

        self.frame_progress = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_progress.pack(fill="x", padx=16, pady=(0, 16))

        self.lbl_status_main = ctk.CTkLabel(self.frame_progress, text="Sẵn sàng", text_color=TEXT_MUTED, font=FONT_CAPTION)
        self.lbl_status_main.pack(anchor="w", pady=(0, 4))

        self.progress_bar = ctk.CTkProgressBar(self.frame_progress, height=6, corner_radius=CORNER_SM, progress_color=BTN_PRIMARY, fg_color=BG_INPUT)
        self.progress_bar.pack(fill="x")
        self.progress_bar.set(0)

        self.frame_log_header = ctk.CTkFrame(self.frame_setup, fg_color="transparent")
        self.frame_log_header.pack(fill="x", pady=(0, 6))
        self.lbl_log_title = ctk.CTkLabel(self.frame_log_header, text="NHẬT KÝ XỬ LÝ", font=(FONT_FAMILY_UI, 11, "bold"), text_color=TEXT_MUTED)
        self.lbl_log_title.pack(side="left")
        self.btn_clear_log = ctk.CTkButton(
            self.frame_log_header,
            text="Xóa",
            width=54,
            height=26,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.clear_log,
        )
        self.btn_clear_log.pack(side="right")
        self.btn_copy_log = ctk.CTkButton(
            self.frame_log_header,
            text="Sao chép log",
            width=92,
            height=26,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.copy_log_to_clipboard,
        )
        self.btn_copy_log.pack(side="right", padx=(0, 6))

        self.textbox = ctk.CTkTextbox(self.frame_setup, font=FONT_MONO, fg_color=BG_INPUT, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, state="disabled")
        self.textbox.pack(expand=True, fill="both")
        self._configure_log_tags()

    # ================================
    # XỬ LÝ TẠM DỪNG / TIẾP TỤC
    # ================================
    def set_config_controls_state(self, state):
        self.entry_api.configure(state=state)
        btn_keys = self.__dict__.get("btn_manage_keys")
        if btn_keys is not None:
            btn_keys.configure(state=state)
        self.combo_api_mode.configure(state=state)
        self.btn_refresh_models.configure(state="disabled" if (state == "disabled" or self.is_loading_models) else "normal")
        self.combo_model.configure(state=state)
        if state == "disabled" or not self._current_model_supports_thinking():
            self.combo_thinking.configure(state="disabled")
        else:
            self.combo_thinking.configure(state="normal")
        self.combo_threads.configure(state=state)
        self.combo_prompt_mode.configure(state=state)
        self._sync_translation_mode_control_state(state)
        self._sync_reopen_button(state)

    def _sync_reopen_button(self, base_state: str = "normal") -> None:
        btn_reopen = self.__dict__.get("btn_reopen_edit")
        if btn_reopen is not None:
            has_cp = False
            if base_state != "disabled" and getattr(self, "image_files", None):
                cp_file = build_checkpoint_path(CHECKPOINTS_DIR, common_image_root(self.image_files))
                if cp_file.exists():
                    summary = load_checkpoint_summary(cp_file)
                    has_cp = summary is not None and summary.page_count > 0
            try:
                btn_reopen.configure(state="normal" if has_cp else "disabled")
            except (tk.TclError, AttributeError):
                pass
        btn_saved = self.__dict__.get("btn_saved_chapters")
        if btn_saved is not None:
            try:
                btn_saved.configure(state=base_state)
            except (tk.TclError, AttributeError):
                pass

    def open_saved_chapters_dialog(self) -> None:
        if getattr(self, "is_running", False) or getattr(self, "is_edit_mode", False):
            return
        on_err = self.log if hasattr(self, "log") else None
        choice = choose_saved_chapter_dialog(
            self,
            load_summaries_fn=lambda: list_saved_checkpoints(CHECKPOINTS_DIR),
            delete_one_fn=lambda s: clear_checkpoint(s.checkpoint_file, on_error=on_err),
            delete_all_fn=lambda: clear_all_checkpoints(CHECKPOINTS_DIR, on_error=on_err),
        )
        self._sync_reopen_button()
        if choice is None:
            return
        action, payload = choice
        if action == "open_cp":
            self.reopen_from_checkpoint_file(payload)
        elif action == "open_txt":
            self.reopen_from_exported_txt()

    def _get_selected_translation_mode(self) -> str:
        combo = self.__dict__.get("combo_translation_mode")
        if combo is not None:
            return normalize_translation_mode(combo.get())
        return normalize_translation_mode(getattr(self, "translation_mode", DEFAULT_TRANSLATION_MODE))

    def _sync_translation_mode_control_state(self, base_state: str = "normal") -> None:
        combo = self.__dict__.get("combo_translation_mode")
        if combo is None:
            return
        prompt_combo = self.__dict__.get("combo_prompt_mode")
        is_vi_prompt = (
            prompt_combo is not None
            and normalize_prompt_mode(prompt_combo.get()) == PROMPT_MODE_MANGA_VI
        )
        ctrl_state = "disabled" if (base_state == "disabled" or is_vi_prompt) else "normal"
        combo.configure(state=ctrl_state)
        for attr in ("combo_honorifics", "btn_translation_context"):
            w = self.__dict__.get(attr)
            if w is not None:
                try:
                    w.configure(state=ctrl_state)
                except (tk.TclError, AttributeError):
                    pass

    def on_prompt_mode_selected(self, _value=None) -> None:
        self._sync_translation_mode_control_state("normal")
        self.save_settings()

    def on_translation_mode_selected(self, value=None) -> None:
        self.translation_mode = normalize_translation_mode(value)
        self.save_settings()

    def on_honorifics_selected(self, value=None) -> None:
        self.translation_honorifics = normalize_honorifics_mode(value)
        self.save_settings()

    def _export_furigana_selected(self) -> bool:
        choice = self.__dict__.get("seg_export")
        return False if choice is None else choice.get() == EXPORT_CHOICES[1]

    def _set_entry_api_text(self, value: str) -> None:
        entry = self.__dict__.get("entry_api")
        if entry is None:
            return
        try:
            prev_state = entry.cget("state")
        except (tk.TclError, AttributeError):
            prev_state = None
        try:
            if prev_state == "disabled":
                entry.configure(state="normal")
            entry.delete(0, tk.END)
            if value:
                entry.insert(0, value)
            if prev_state == "disabled":
                entry.configure(state="disabled")
        except (tk.TclError, AttributeError):
            pass

    def _resolve_all_api_keys(self) -> tuple[str, ...]:
        """Return ordered unique API keys, promoting an extra key if primary is empty."""
        entry = self.__dict__.get("entry_api")
        primary = entry.get().strip() if entry is not None else ""
        extras = list(getattr(self, "ocr_api_keys", []) or [])
        if not primary and extras:
            new_primary, new_extras = promote_healthy_primary("", extras, "")
            if new_primary:
                self._set_entry_api_text(new_primary)
                self.ocr_api_keys = list(new_extras)
                self._refresh_api_key_badge()
                if hasattr(self, "log"):
                    self.log(f"🔑 API Key chính đang trống — tự động dùng {mask_api_key(new_primary)} làm Key chính.")
                if hasattr(self, "save_settings"):
                    self.save_settings()
                primary = new_primary
                extras = list(new_extras)
        return build_ocr_key_pool(primary, extras)

    def _promote_primary_key_on_failure(
        self,
        failed_key: str,
        replacement_key: str | None = None,
        reason: str = "",
    ) -> str | None:
        """Promote a healthy key to primary when primary failed, pushing failed key to extras."""
        entry = self.__dict__.get("entry_api")
        current_primary = entry.get().strip() if entry is not None else ""
        extras = list(getattr(self, "ocr_api_keys", []) or [])
        new_primary, new_extras = promote_healthy_primary(
            current_primary,
            extras,
            failed_key,
            replacement_key=replacement_key,
        )
        if not new_primary or new_primary == current_primary:
            return None
        self._set_entry_api_text(new_primary)
        self.ocr_api_keys = list(new_extras)
        self._refresh_api_key_badge()
        if hasattr(self, "save_settings"):
            self.save_settings()
        if hasattr(self, "log"):
            reason_suffix = f" ({reason})" if reason else ""
            self.log(
                f"🔄 API Key chính {mask_api_key(failed_key)} gặp lỗi{reason_suffix} — "
                f"đã tự động đổi {mask_api_key(new_primary)} lên làm Key chính và đẩy key cũ xuống cuối danh sách phụ."
            )
        return new_primary

    def _validate_api_key(self, api_key: str, action_label: str) -> bool:
        if not api_key:
            pool_keys = self._resolve_all_api_keys()
            if pool_keys:
                return True
            messagebox.showerror("Error", f"Please enter API Key before {action_label}.")
            return False
        return True

    def _refresh_api_key_badge(self) -> None:
        btn = self.__dict__.get("btn_manage_keys")
        if btn is None:
            return
        primary = self.entry_api.get().strip() if hasattr(self, "entry_api") else ""
        total = len(build_ocr_key_pool(primary, getattr(self, "ocr_api_keys", [])))
        try:
            btn.configure(text=f"🔑 Quản lý Key ({total})")
        except (tk.TclError, AttributeError):
            pass

    def open_manage_keys_dialog(self) -> None:
        primary = self.entry_api.get().strip() if hasattr(self, "entry_api") else ""
        updated = edit_ocr_api_keys_dialog(
            self,
            primary,
            getattr(self, "ocr_api_keys", []),
        )
        if updated is None:
            return
        self.ocr_api_keys = list(normalize_ocr_api_keys(updated, primary_key=primary))
        self._refresh_api_key_badge()
        self.save_settings()

    def _build_runtime_config(self):
        primary = self.entry_api.get().strip()
        extra_keys = normalize_ocr_api_keys(getattr(self, "ocr_api_keys", []), primary_key=primary)
        return RuntimeBatchConfig(
            api_key=primary,
            model=self.combo_model.get().strip() or DEFAULT_MODEL,
            thinking_level=self.combo_thinking.get(),
            num_threads=normalize_num_threads(self.combo_threads.get()),
            supports_thinking=self._current_model_supports_thinking(),
            api_mode=normalize_api_mode(self.combo_api_mode.get()),
            prompt_mode=normalize_prompt_mode(self.combo_prompt_mode.get()),
            ocr_api_keys=extra_keys,
        )

    def toggle_pause(self):
        if not self.is_running or self.batch_runner is None:
            return

        if not self.is_paused:
            self.batch_runner.pause()
            ws = getattr(self, "workspace", None)
            if ws is not None:
                ws.pause_ocr()
            else:
                self.is_paused = True
            self.set_config_controls_state("normal")
            self.btn_pause.configure(text="Tiếp tục", fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT)
            self.lbl_status_main.configure(text="Đang tạm dừng (có thể chỉnh cấu hình)", text_color=STATUS_WARN)
            self.log("⏸️ Tiến trình đã tạm dừng. Có thể chỉnh API Key, API Mode, Model, Thinking Level, Threads hoặc Prompt Mode trước khi Tiếp tục.")
            if hasattr(self, "_sync_page_nav"):
                self._sync_page_nav()
        else:
            api_key = self.entry_api.get().strip()
            if not self._validate_api_key(api_key, "resuming"):
                return
            self.save_settings()
            new_cfg = self._build_runtime_config()
            self.set_config_controls_state("disabled")
            ws = getattr(self, "workspace", None)
            if ws is not None:
                ws.resume_ocr()
            else:
                self.is_paused = False
            self.btn_pause.configure(text="Tạm dừng", fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN)
            self.lbl_status_main.configure(text=f"Đang xử lý ({new_cfg.num_threads} luồng)...", text_color=TEXT_MAIN)
            self.log(f"▶️ Tiến trình tiếp tục ({new_cfg.num_threads} luồng | {new_cfg.api_mode} | prompt={new_cfg.prompt_mode} | model={new_cfg.model} | thinking={new_cfg.thinking_level}).")
            self.batch_runner.resume(new_cfg)
            if hasattr(self, "_sync_page_nav"):
                self._sync_page_nav()

    # ================================
    # QUẢN LÝ CẤU HÌNH & LOG
    # ================================
    def _apply_loaded_models(self, models: list[ModelOption], manual: bool, provider: str = API_PROVIDER_AI_STUDIO):
        self.is_loading_models = False
        btn_state = "disabled" if (self.is_running and not self.is_paused) else "normal"
        self.btn_refresh_models.configure(state=btn_state, text="↻ Tải Model")

        effective_models = list(models) if models else list(DEFAULT_FALLBACK_MODELS)
        current_model = self.combo_model.get().strip() or DEFAULT_MODEL
        self.model_options = {m.name: m for m in effective_models}
        values = [m.name for m in effective_models]
        if current_model and current_model not in self.model_options:
            values.append(current_model)
            self.model_options[current_model] = ModelOption(current_model, True)

        self.combo_model.configure(values=values)
        selected = current_model if current_model in self.model_options else values[0]
        self.combo_model.set(selected)
        self.sync_thinking_menu_for_model(selected)
        if manual and models:
            self.log(f"✓ Đã tải {len(models)} model từ {provider}.")

    def _current_model_supports_thinking(self) -> bool:
        opt = self.model_options.get(self.combo_model.get().strip())
        return opt.supports_thinking if opt is not None else True

    def sync_thinking_menu_for_model(self, model_name: str):
        opt = self.model_options.get(model_name.strip())
        supports = opt.supports_thinking if opt is not None else True
        if supports:
            self.combo_thinking.configure(values=list(THINKING_OPTIONS))
            current = self.combo_thinking.get().strip().lower()
            if current not in THINKING_OPTIONS:
                self.combo_thinking.set(DEFAULT_THINKING)
            target_state = "disabled" if (self.is_running and not self.is_paused) else "normal"
            self.combo_thinking.configure(state=target_state)
        else:
            self.combo_thinking.configure(values=[THINKING_UNSUPPORTED_LABEL], state="disabled")
            self.combo_thinking.set(THINKING_UNSUPPORTED_LABEL)

    def on_model_selected(self, selected_model: str):
        self.sync_thinking_menu_for_model(selected_model)

    def refresh_models_async(self, manual: bool = False):
        if self.is_loading_models:
            return
        all_keys = self._resolve_all_api_keys()
        api_key = all_keys[0] if all_keys else ""
        if manual:
            if not self._validate_api_key(api_key, "tải danh sách model"):
                return
        elif not api_key:
            return

        api_mode = normalize_api_mode(self.combo_api_mode.get())
        self.is_loading_models = True
        self.btn_refresh_models.configure(state="disabled", text="Đang tải...")

        def _worker():
            last_exc: Exception | None = None
            first_err_msg = ""
            for idx, key in enumerate(all_keys):
                try:
                    loaded = fetch_available_models(key, api_mode=api_mode)
                    if idx > 0:
                        self.after(
                            0,
                            lambda fk=all_keys[0], rep=key, rsn=first_err_msg: self._promote_primary_key_on_failure(
                                fk,
                                replacement_key=rep,
                                reason=rsn,
                            ),
                        )
                    if not loaded:
                        self.log(f"⚠️ Không tìm thấy model phù hợp từ {api_mode}, dùng danh sách mặc định.")
                        self.after(0, lambda: self._apply_loaded_models(list(DEFAULT_FALLBACK_MODELS), manual=False, provider=api_mode))
                        return
                    self.after(0, lambda m=loaded: self._apply_loaded_models(m, manual=manual, provider=api_mode))
                    return
                except Exception as exc:
                    last_exc = exc
                    classified = classify_api_error(exc, all_keys)
                    if idx == 0:
                        first_err_msg = classified.message_vi
                    if classified.kind in PER_KEY_FATAL_KINDS or classified.kind in RATE_LIMIT_KINDS:
                        if idx + 1 < len(all_keys):
                            continue
                    break

            msg = _sanitize_error_message(last_exc or "Unknown error", all_keys)
            self.log(f"⚠️ Không thể tải danh sách model từ {api_mode} ({msg}). Dùng danh sách mặc định.")
            self.after(0, lambda: self._apply_loaded_models(list(DEFAULT_FALLBACK_MODELS), manual=False, provider=api_mode))

        threading.Thread(target=_worker, daemon=True).start()

    def load_settings(self):
        cfg = load_config(CONFIG_FILE, on_error=self.log)
        self.entry_api.delete(0, tk.END)
        if cfg.api_key:
            self.entry_api.insert(0, cfg.api_key)
        self.combo_api_mode.set(cfg.api_mode)
        saved_model = cfg.model or DEFAULT_MODEL
        values = list(self.model_options.keys())
        if saved_model not in self.model_options:
            values.append(saved_model)
            self.model_options[saved_model] = ModelOption(saved_model, True)
            self.combo_model.configure(values=values)
        self.combo_model.set(saved_model)
        self.combo_thinking.set(cfg.thinking_level)
        self.sync_thinking_menu_for_model(saved_model)
        self.combo_threads.set(str(cfg.num_threads))
        self.rpm_overrides = dict(cfg.rpm_overrides)
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[normalize_prompt_mode(cfg.prompt_mode)])
        self.translation_mode = normalize_translation_mode(cfg.translation_mode)
        combo_trans = self.__dict__.get("combo_translation_mode")
        if combo_trans is not None:
            combo_trans.set(TRANSLATION_MODE_LABELS[self.translation_mode])
        self.translation_honorifics = normalize_honorifics_mode(cfg.translation_honorifics)
        combo_hon = self.__dict__.get("combo_honorifics")
        if combo_hon is not None:
            combo_hon.set(HONORIFICS_LABELS[self.translation_honorifics])
        self.translation_context_enabled = bool(cfg.translation_context_enabled)
        self.translation_context_text = cfg.translation_context_text or ""
        self.ocr_api_keys = list(normalize_ocr_api_keys(cfg.ocr_api_keys, primary_key=cfg.api_key))
        self._refresh_api_key_badge()
        self.edit_split_ratio = cfg.edit_split_ratio
        self.editor_text_size = normalize_editor_text_size(cfg.editor_text_size)
        seg_size = self.__dict__.get("seg_text_size")
        if seg_size is not None:
            seg_size.set(EDITOR_TEXT_SIZE_LABELS[self.editor_text_size])
        if hasattr(self, "_apply_panel_split_layout"):
            self._apply_panel_split_layout()
        if hasattr(self, "_refresh_translation_context_button"):
            self._refresh_translation_context_button()
        self._sync_translation_mode_control_state("normal")
        choice = self.__dict__.get("seg_export")
        if choice is not None:
            choice.set(EXPORT_CHOICES[1 if cfg.export_furigana else 0])
        self.translation_view_mode = normalize_translation_view_mode(cfg.translation_view_mode)
        seg_view = self.__dict__.get("seg_trans_view")
        if seg_view is not None:
            seg_view.set(TRANSLATION_VIEW_LABELS[self.translation_view_mode])
        self.apply_theme(cfg.theme, persist=False)
        if cfg.api_key:
            self.after(150, lambda: self.refresh_models_async(manual=False))

    def save_settings(self):
        cfg = AppConfig(
            api_key=self.entry_api.get().strip(),
            thinking_level=self.combo_thinking.get(),
            num_threads=normalize_num_threads(self.combo_threads.get()),
            model=self.combo_model.get().strip() or DEFAULT_MODEL,
            api_mode=normalize_api_mode(self.combo_api_mode.get()),
            prompt_mode=normalize_prompt_mode(self.combo_prompt_mode.get()),
            export_furigana=self._export_furigana_selected(),
            theme=normalize_theme(getattr(self, "theme_mode", DEFAULT_THEME)),
            translation_view_mode=normalize_translation_view_mode(
                getattr(self, "translation_view_mode", DEFAULT_TRANSLATION_VIEW_MODE)
            ),
            translation_mode=self._get_selected_translation_mode(),
            translation_honorifics=normalize_honorifics_mode(
                getattr(self, "translation_honorifics", DEFAULT_HONORIFICS_MODE)
            ),
            translation_context_enabled=bool(getattr(self, "translation_context_enabled", False)),
            translation_context_text=str(getattr(self, "translation_context_text", "") or ""),
            rpm_overrides=dict(getattr(self, "rpm_overrides", {})),
            edit_split_ratio=getattr(self, "edit_split_ratio", 0.54),
            ocr_api_keys=normalize_ocr_api_keys(
                getattr(self, "ocr_api_keys", ()),
                primary_key=self.entry_api.get().strip(),
            ),
            editor_text_size=normalize_editor_text_size(
                getattr(self, "editor_text_size", DEFAULT_EDITOR_TEXT_SIZE)
            ),
        )
        save_config(CONFIG_FILE, cfg, on_error=self.log)

    def apply_theme(self, mode: str, persist: bool = False) -> None:
        target = normalize_theme(mode)
        self.theme_mode = target
        ctk.set_appearance_mode("Light" if target == THEME_LIGHT else "Dark")
        if hasattr(self, "btn_theme"):
            self.btn_theme.configure(text="🌙 Tối" if target == THEME_LIGHT else "☀ Sáng")
        img_canvas = getattr(self, "img_canvas", None)
        if img_canvas is not None:
            try:
                img_canvas.configure(bg=resolve_color(BG_INPUT, target))
                img_canvas.itemconfigure("placeholder", fill=resolve_color(TEXT_MUTED, target))
            except (tk.TclError, AttributeError):
                pass
        self._configure_log_tags()
        ruby_canvas = self.__dict__.get("ruby_canvas")
        if ruby_canvas is not None:
            try:
                ruby_canvas.configure(bg=resolve_color(BG_INPUT, target))
                if self.__dict__.get("ruby_view_visible"):
                    self.refresh_ruby_view()
            except (tk.TclError, AttributeError):
                pass
        indicator = getattr(self, "_drag_indicator", None)
        if indicator is not None:
            try:
                if indicator.winfo_exists():
                    indicator.configure(bg=resolve_color(BTN_PRIMARY, target))
            except (tk.TclError, AttributeError):
                pass
        if hasattr(self, "_sync_split_divider_visual"):
            self._sync_split_divider_visual()
        if persist:
            self.save_settings()

    def toggle_theme(self) -> None:
        current = getattr(self, "theme_mode", DEFAULT_THEME)
        next_mode = THEME_LIGHT if current == THEME_DARK else THEME_DARK
        self.apply_theme(next_mode, persist=True)

    def _configure_log_tags(self) -> None:
        inner = getattr(self.textbox, "_textbox", None)
        if inner is None:
            return
        mode = getattr(self, "theme_mode", None)
        try:
            inner.tag_configure("success", foreground=resolve_color(LOG_COLOR_SUCCESS, mode))
            inner.tag_configure("warn", foreground=resolve_color(LOG_COLOR_WARN, mode))
            inner.tag_configure("error", foreground=resolve_color(LOG_COLOR_ERROR, mode))
            inner.tag_configure("muted", foreground=resolve_color(LOG_COLOR_MUTED, mode))
            inner.tag_configure("info", foreground=resolve_color(TEXT_MAIN, mode))
        except (tk.TclError, AttributeError):
            pass

    def copy_log_to_clipboard(self) -> None:
        try:
            content = self.textbox.get("1.0", "end-1c").strip()
            self.clipboard_clear()
            if content:
                self.clipboard_append(content)
            if hasattr(self, "btn_copy_log"):
                self.btn_copy_log.configure(text="Đã copy ✓")
                self.after(1500, lambda: self.btn_copy_log.configure(text="Copy log") if hasattr(self, "btn_copy_log") else None)
        except (tk.TclError, AttributeError):
            pass

    def _get_log_buffer(self) -> tuple[threading.Lock, list[tuple[str, bool]]]:
        lock = self.__dict__.get("_log_buffer_lock")
        buf = self.__dict__.get("_log_buffer")
        if lock is None or buf is None:
            with _LOG_INIT_LOCK:
                lock = self.__dict__.get("_log_buffer_lock")
                buf = self.__dict__.get("_log_buffer")
                if lock is None or buf is None:
                    lock = threading.Lock()
                    buf = []
                    self._log_buffer_lock = lock
                    self._log_buffer = buf
        return lock, buf

    def _discard_pending_logs(self) -> None:
        job = self.__dict__.get("_log_flush_job")
        if job is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError, RuntimeError):
                pass
        self._log_flush_job = None
        lock = self.__dict__.get("_log_buffer_lock")
        buf = self.__dict__.get("_log_buffer")
        if lock is not None and buf is not None:
            with lock:
                buf.clear()

    def clear_log(self) -> None:
        self._discard_pending_logs()
        try:
            self.textbox.configure(state="normal")
            self.textbox.delete("1.0", tk.END)
            self.textbox.configure(state="disabled")
        except (tk.TclError, AttributeError):
            pass

    def _append_log_batch(self, entries: list[tuple[str, bool]]) -> None:
        if not entries:
            return
        try:
            self.textbox.configure(state="normal")
            inner = getattr(self.textbox, "_textbox", None)
            for message, clear in entries:
                if clear:
                    self.textbox.delete("1.0", tk.END)
                tag = classify_log_level(message)
                if inner is not None:
                    inner.insert(tk.END, message + "\n", (tag,))
                else:
                    self.textbox.insert(tk.END, message + "\n")
            total_lines = int(self.textbox.index("end-1c").split(".")[0])
            if total_lines > MAX_LOG_LINES:
                excess = total_lines - MAX_LOG_LINES
                self.textbox.delete("1.0", f"{excess + 1}.0")
            self.textbox.see(tk.END)
            self.textbox.configure(state="disabled")
        except (tk.TclError, AttributeError, RuntimeError):
            pass

    def _append_log(self, message, clear=False):
        self._append_log_batch([(message, clear)])

    def _flush_log_buffer(self) -> None:
        self._log_flush_job = None
        lock = self.__dict__.get("_log_buffer_lock")
        buf = self.__dict__.get("_log_buffer")
        if lock is None or buf is None:
            return
        with lock:
            if not buf:
                return
            entries = list(buf)
            buf.clear()
        self._append_log_batch(entries)

    def log(self, message, clear=False):
        if threading.current_thread() is threading.main_thread() and (clear or not hasattr(self, "after")):
            if clear:
                self._discard_pending_logs()
            self._append_log(message, clear=clear)
            return
        if not hasattr(self, "after"):
            self._append_log(message, clear=clear)
            return
        lock, buf = self._get_log_buffer()
        with lock:
            if clear:
                buf.clear()
            buf.append((message, clear))
        if threading.current_thread() is threading.main_thread():
            if self.__dict__.get("_log_flush_job") is None:
                try:
                    self._log_flush_job = self.after(30, self._flush_log_buffer)
                except (tk.TclError, RuntimeError):
                    pass
        else:
            def _ensure_flush() -> None:
                if self.__dict__.get("_log_flush_job") is None:
                    try:
                        self._log_flush_job = self.after(30, self._flush_log_buffer)
                    except (tk.TclError, RuntimeError):
                        pass

            try:
                self.after(0, _ensure_flush)
            except (tk.TclError, RuntimeError):
                pass

    # ================================
    # XỬ LÝ DỮ LIỆU ĐẦU VÀO
    # ================================
    def handle_drop(self, event):
        if self.is_running or self.is_edit_mode:
            return
        paths = self.tk.splitlist(event.data)
        self.process_input_paths(paths)

    def select_folder(self):
        if self.is_running or self.is_edit_mode:
            return
        folder_path = filedialog.askdirectory(title="Chọn thư mục")
        if folder_path:
            self.process_input_paths([folder_path])

    def select_images(self):
        if self.is_running or self.is_edit_mode:
            return
        file_paths = filedialog.askopenfilenames(
            title="Chọn ảnh",
            filetypes=[("Images", build_image_filedialog_pattern())],
        )
        if file_paths:
            self.process_input_paths(file_paths)

    def process_input_paths(self, paths):
        extracted_files = collect_image_files(paths)
        if not extracted_files:
            return

        self.image_files = extracted_files
        ws = getattr(self, "workspace", None)
        if ws is not None and not ws.has_active_job:
            ws.on_files_loaded(True)
        self.current_img_index = 0
        if hasattr(self, "_clear_preview_src_cache"):
            self._clear_preview_src_cache()
        if hasattr(self, "_clear_thumb_cache"):
            self._clear_thumb_cache()
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.output_file = build_default_export_path(self.image_files)
        self.folder_output_path = folder_export_path(paths, self.image_files)
        self.saved_output_path = None
        self.active_checkpoint_file = None
        self.manual_zoom = False

        self.lbl_file_count.configure(text=f"Số ảnh: {len(self.image_files)}", text_color=TEXT_MAIN)
        self.progress_bar.set(0)
        self.lbl_status_main.configure(text="Sẵn sàng xử lý", text_color=TEXT_MUTED)

        self.log(f"📁 Loaded {len(self.image_files)} files.", clear=True)
        self.load_preview_image(0)
        self._sync_reopen_button()
