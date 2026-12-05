"""Settings panel, model discovery, configuration persistence, logging, and input loading mixin."""

from __future__ import annotations

from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ObyG.core.batch_runner import format_duration
from ObyG.core.config import (
    API_MODE_OPTIONS,
    API_PROVIDER_AI_STUDIO,
    AppConfig,
    CONFIG_FILE,
    DEFAULT_API_MODE,
    DEFAULT_MODEL,
    DEFAULT_PROMPT_MODE,
    DEFAULT_THINKING,
    DEFAULT_THREADS,
    MAX_LOG_LINES,
    PROMPT_MODE_LABELS,
    RuntimeBatchConfig,
    THINKING_OPTIONS,
    THINKING_UNSUPPORTED_LABEL,
    THREAD_OPTIONS,
    load_config,
    normalize_api_mode,
    normalize_num_threads,
    normalize_prompt_mode,
    save_config,
)
from ObyG.core.editor_state import MOVE_DOWN_ICON, MOVE_UP_ICON, REDO_ICON, UNDO_ICON
from ObyG.core.export import build_default_export_path
from ObyG.core.gemini_client import (
    DEFAULT_FALLBACK_MODELS,
    ModelOption,
    _sanitize_error_message,
    fetch_available_models,
)
from ObyG.core.image_utils import EXTENSIONS, natural_sort_key
from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    FONT_FAMILY_UI,
    menu_style,
    TEXT_MAIN,
    TEXT_MUTED,
)


LOG_COLOR_SUCCESS = "#4ade80"
LOG_COLOR_WARN = "#facc15"
LOG_COLOR_ERROR = "#f87171"
LOG_COLOR_MUTED = "#94a3b8"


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


class SettingsPanelMixin:
    """Mixin for main setup UI, API/model/prompt settings, logging, and file/folder loading."""

    def get_elapsed_time(self):
        if self.batch_start_time > 0:
            return format_duration(time.time() - self.batch_start_time)
        return "00m00s"

    # ---------------------------------------------------------
    # PANEL BÊN TRÁI: DỮ LIỆU & XEM TRƯỚC ẢNH
    # ---------------------------------------------------------
    def setup_left_panel(self):
        self.panel_left = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.panel_left.grid(row=0, column=0, padx=(15, 10), pady=15, sticky="nsew")

        self.frame_top_loader = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_top_loader.pack(fill="x", padx=15, pady=(12, 0))

        self.frame_file_btns = ctk.CTkFrame(self.frame_top_loader, fg_color="transparent")
        self.frame_file_btns.pack(fill="x", pady=(0, 5))

        self.btn_select_folder = ctk.CTkButton(self.frame_file_btns, text="Chọn Thư Mục", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.select_folder)
        self.btn_select_folder.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.btn_select_images = ctk.CTkButton(self.frame_file_btns, text="Chọn File Ảnh", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.select_images)
        self.btn_select_images.pack(side="right", expand=True, fill="x", padx=(5, 0))

        self.lbl_drag_drop = ctk.CTkLabel(self.frame_top_loader, text="Hoặc kéo thả trực tiếp vào giao diện", text_color=TEXT_MUTED, font=("Segoe UI", 11, "italic"))
        self.lbl_drag_drop.pack(pady=(0, 5))

        self.frame_controls = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_controls.pack(pady=(6, 6))

        self.btn_zoom_out = ctk.CTkButton(self.frame_controls, text="−", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.zoom_out)
        self.btn_zoom_out.pack(side="left", padx=(0, 4))

        self.lbl_zoom = ctk.CTkLabel(self.frame_controls, text=f"{self.zoom_percent}%", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN, width=40)
        self.lbl_zoom.pack(side="left")
        self.lbl_zoom.configure(cursor="hand2")
        self.lbl_zoom.bind("<Button-1>", self.zoom_fit)  # click the % to fit the page again

        self.btn_zoom_in = ctk.CTkButton(self.frame_controls, text="+", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.zoom_in)
        self.btn_zoom_in.pack(side="left", padx=(4, 15))

        self.btn_prev = ctk.CTkButton(self.frame_controls, text="<", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.prev_image, state="disabled")
        self.btn_prev.pack(side="left", padx=(0, 4))

        self.lbl_page = ctk.CTkLabel(self.frame_controls, text="0 / 0  ▾", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN, width=78, height=24, fg_color=BTN_IDLE, corner_radius=CORNER)
        self.lbl_page.pack(side="left")
        self.lbl_page.configure(cursor="hand2")
        self.lbl_page.bind("<Button-1>", self.open_page_menu)  # "3 / 19 ▾" drops down the list of pages
        self.bind("<Control-g>", self.open_page_picker)

        self.btn_next = ctk.CTkButton(self.frame_controls, text=">", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.next_image, state="disabled")
        self.btn_next.pack(side="left", padx=(4, 10))

        self.btn_crop_ocr = ctk.CTkButton(self.frame_controls, text="✂", width=30, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.toggle_crop_mode, state="disabled")
        self.btn_crop_ocr.pack(side="left", padx=(0, 6))

        self.btn_toggle_overlay = ctk.CTkButton(self.frame_controls, text="Box", width=46, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11, "bold"), command=self.toggle_box_overlay, state="disabled")
        self.btn_toggle_overlay.pack(side="left", padx=(0, 0))

        self.canvas_frame = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.canvas_frame.pack(expand=True, fill="both", padx=15, pady=(0, 15))
        self.canvas_frame.grid_rowconfigure(0, weight=1)
        self.canvas_frame.grid_columnconfigure(0, weight=1)

        self.img_canvas = tk.Canvas(self.canvas_frame, bg=BG_INPUT, highlightthickness=0)
        self.img_canvas.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)

        self.vbar = ctk.CTkScrollbar(self.canvas_frame, orientation="vertical", command=self.img_canvas.yview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.vbar.grid(row=0, column=1, sticky="ns", padx=(0, 2), pady=2)
        self.hbar = ctk.CTkScrollbar(self.canvas_frame, orientation="horizontal", command=self.img_canvas.xview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.hbar.grid(row=1, column=0, sticky="ew", padx=2, pady=(0, 2))

        self.img_canvas.configure(
            yscrollcommand=lambda *view: (self.vbar.set(*view), self._on_view_changed()),
            xscrollcommand=lambda *view: (self.hbar.set(*view), self._on_view_changed()),
        )
        self.img_canvas.create_text(250, 300, text="Drop Images Here", fill=TEXT_MUTED, font=("Segoe UI", 13), tags="placeholder")
        self.img_canvas.bind("<Configure>", self._on_canvas_resize)
        self.img_canvas.bind("<ButtonPress-1>", self._on_canvas_primary_press)
        self.img_canvas.bind("<Shift-ButtonPress-1>", self._on_canvas_shift_press)
        self.img_canvas.bind("<B1-Motion>", self._on_canvas_primary_motion)
        self.img_canvas.bind("<ButtonRelease-1>", self._on_canvas_primary_release)
        # Wheel zooms at the cursor, touchpad pinch (Ctrl+wheel) zooms, two-finger scroll and middle-drag pan.
        self.img_canvas.bind("<MouseWheel>", self._on_canvas_wheel)
        self.img_canvas.bind("<ButtonPress-2>", self._on_canvas_pan_start)
        self.img_canvas.bind("<B2-Motion>", self._on_canvas_pan_move)

        self.frame_crop_confirm = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BTN_PRIMARY)
        self.lbl_crop_confirm = ctk.CTkLabel(self.frame_crop_confirm, text="Vùng đã chọn", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN)
        self.lbl_crop_confirm.pack(side="left", padx=(10, 8), pady=6)
        self.btn_confirm_crop = ctk.CTkButton(self.frame_crop_confirm, text="OCR vùng này", width=105, height=26, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11, "bold"), command=self.confirm_crop_ocr)
        self.btn_confirm_crop.pack(side="left", padx=(0, 6), pady=6)
        self.btn_cancel_crop = ctk.CTkButton(self.frame_crop_confirm, text="Hủy", width=60, height=26, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11), command=self.cancel_crop_selection)
        self.btn_cancel_crop.pack(side="left", padx=(0, 10), pady=6)

    # ---------------------------------------------------------
    # PANEL BÊN PHẢI: CẤU HÌNH, LOG & CHỈNH SỬA
    # ---------------------------------------------------------
    def setup_right_panel(self):
        self.panel_right = ctk.CTkFrame(self, fg_color="transparent")
        self.panel_right.grid(row=0, column=1, padx=(5, 15), pady=15, sticky="nsew")

        self.frame_setup = ctk.CTkFrame(self.panel_right, fg_color="transparent")
        self.frame_setup.pack(expand=True, fill="both")

        self.frame_setup_header = ctk.CTkFrame(self.frame_setup, fg_color="transparent")
        self.frame_setup_header.pack(fill="x", pady=(0, 10))
        self.lbl_title_right = ctk.CTkLabel(self.frame_setup_header, text="CÀI ĐẶT & XỬ LÝ", font=("Segoe UI", 13, "bold"), text_color=TEXT_MAIN)
        self.lbl_title_right.pack(side="left")
        self.btn_check_update = ctk.CTkButton(
            self.frame_setup_header,
            text="↻ Cập nhật",
            width=95,
            height=26,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=(FONT_FAMILY_UI, 11),
            command=lambda: self.check_updates_async(manual=True),
        )
        self.btn_check_update.pack(side="right")

        self.frame_api = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_api.pack(fill="x", pady=(0, 15))
        self.frame_api_header = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_header.pack(fill="x", padx=15, pady=(10, 4))
        self.lbl_api = ctk.CTkLabel(self.frame_api_header, text="Google Gemini API Key:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_api.pack(side="left")
        self.combo_api_mode = ctk.CTkOptionMenu(
            self.frame_api_header,
            values=list(API_MODE_OPTIONS),
            width=155,
            height=24,
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
            font=(FONT_FAMILY_UI, 11),
            dropdown_font=(FONT_FAMILY_UI, 11),
        )
        self.combo_api_mode.pack(side="right")
        self.combo_api_mode.set(DEFAULT_API_MODE)
        self.frame_api_row = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_row.pack(fill="x", padx=15, pady=(0, 15))
        self.entry_api = ctk.CTkEntry(self.frame_api_row, height=32, corner_radius=CORNER, placeholder_text="Nhập API Key (AIza... hoặc AQ....)...", show="•", border_width=1, border_color=BORDER, fg_color=BG_INPUT, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 12))
        self.entry_api.pack(side="left", expand=True, fill="x", padx=(0, 8))
        self.btn_refresh_models = ctk.CTkButton(
            self.frame_api_row,
            text="↻ Tải Model",
            width=105,
            height=32,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=("Segoe UI", 12),
            command=lambda: self.refresh_models_async(manual=True),
        )
        self.btn_refresh_models.pack(side="right")

        self.frame_options = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_options.pack(fill="x", pady=(0, 15))
        self.frame_options.grid_columnconfigure(0, weight=2)
        self.frame_options.grid_columnconfigure(1, weight=2)
        self.frame_options.grid_columnconfigure(2, weight=1)

        self.lbl_model = ctk.CTkLabel(self.frame_options, text="Model:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_model.grid(row=0, column=0, padx=(15, 5), pady=(10, 2), sticky="w")
        self.combo_model = ctk.CTkOptionMenu(
            self.frame_options,
            values=[m.name for m in DEFAULT_FALLBACK_MODELS],
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
            font=(FONT_FAMILY_UI, 12),
            dropdown_font=(FONT_FAMILY_UI, 12),
            command=self.on_model_selected,
        )
        self.combo_model.grid(row=1, column=0, padx=(15, 5), pady=(0, 8), sticky="ew")
        self.combo_model.set(DEFAULT_MODEL)

        self.lbl_thinking = ctk.CTkLabel(self.frame_options, text="Thinking Level:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_thinking.grid(row=0, column=1, padx=5, pady=(10, 2), sticky="w")
        self.combo_thinking = ctk.CTkOptionMenu(self.frame_options, values=list(THINKING_OPTIONS),
                                                fg_color=BG_INPUT, button_color=BTN_IDLE, button_hover_color=BTN_HOVER, corner_radius=CORNER,
                                                font=(FONT_FAMILY_UI, 12), dropdown_font=(FONT_FAMILY_UI, 12))
        self.combo_thinking.grid(row=1, column=1, padx=5, pady=(0, 8), sticky="ew")
        self.combo_thinking.set(DEFAULT_THINKING)

        self.lbl_threads = ctk.CTkLabel(self.frame_options, text="Threads:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_threads.grid(row=0, column=2, padx=(5, 15), pady=(10, 2), sticky="w")
        self.combo_threads = ctk.CTkOptionMenu(self.frame_options, values=list(THREAD_OPTIONS),
                                               fg_color=BG_INPUT, button_color=BTN_IDLE, button_hover_color=BTN_HOVER, corner_radius=CORNER,
                                               font=(FONT_FAMILY_UI, 12), dropdown_font=(FONT_FAMILY_UI, 12))
        self.combo_threads.grid(row=1, column=2, padx=(5, 15), pady=(0, 8), sticky="ew")
        self.combo_threads.set(str(DEFAULT_THREADS))

        self.lbl_prompt_mode = ctk.CTkLabel(self.frame_options, text="Prompt Mode:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_prompt_mode.grid(row=2, column=0, columnspan=3, padx=15, pady=(2, 2), sticky="w")
        self.combo_prompt_mode = ctk.CTkOptionMenu(
            self.frame_options,
            values=list(PROMPT_MODE_LABELS.values()),
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
            font=(FONT_FAMILY_UI, 12),
            dropdown_font=(FONT_FAMILY_UI, 12),
        )
        self.combo_prompt_mode.grid(row=3, column=0, columnspan=3, padx=15, pady=(0, 10), sticky="ew")
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[DEFAULT_PROMPT_MODE])

        self.check_use_marks = ctk.CTkCheckBox(
            self.frame_options,
            text="Đánh số khung (khung chữ chính xác hơn, kèm furigana; chỉ cho Manga JP / EN)",
            font=(FONT_FAMILY_UI, 12),
            text_color=TEXT_MAIN,
            fg_color=BTN_PRIMARY,
            hover_color=BTN_HOVER,
            border_color=BORDER,
            corner_radius=CORNER,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.check_use_marks.grid(row=4, column=0, columnspan=3, padx=15, pady=(0, 6), sticky="w")
        self.check_use_marks.select()

        self.check_export_furigana = ctk.CTkCheckBox(
            self.frame_options,
            text="Xuất file .txt kèm furigana (漢字《かんじ》)",
            font=(FONT_FAMILY_UI, 12),
            text_color=TEXT_MAIN,
            fg_color=BTN_PRIMARY,
            hover_color=BTN_HOVER,
            border_color=BORDER,
            corner_radius=CORNER,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.check_export_furigana.grid(row=5, column=0, columnspan=3, padx=15, pady=(0, 12), sticky="w")


        self.frame_control = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_control.pack(fill="x", pady=(0, 15))

        self.frame_action = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_action.pack(fill="x", padx=15, pady=(15, 10))

        self.btn_start = ctk.CTkButton(self.frame_action, text="Start OCR", height=38, width=120, corner_radius=CORNER,
                                       fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, font=("Segoe UI", 13, "bold"), command=self.start_ocr_thread)
        self.btn_start.pack(side="left")

        # NÚT TẠM DỪNG / TIẾP TỤC
        self.btn_pause = ctk.CTkButton(self.frame_action, text="Pause", height=38, width=100, corner_radius=CORNER,
                                       fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER,
                                       font=("Segoe UI", 12), command=self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="left", padx=(10, 0))

        self.btn_stop = ctk.CTkButton(self.frame_action, text="Stop", height=38, width=90, corner_radius=CORNER,
                                      fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER,
                                      font=("Segoe UI", 12), command=self.stop_and_review, state="disabled")
        self.btn_stop.pack(side="left", padx=(10, 0))

        self.lbl_file_count = ctk.CTkLabel(self.frame_action, text="Files: 0", text_color=TEXT_MUTED, font=("Segoe UI", 12))
        self.lbl_file_count.pack(side="right")

        self.frame_progress = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_progress.pack(fill="x", padx=15, pady=(0, 15))

        self.lbl_status_main = ctk.CTkLabel(self.frame_progress, text="Ready", text_color=TEXT_MUTED, font=("Segoe UI", 11))
        self.lbl_status_main.pack(anchor="w", pady=(0, 2))

        self.progress_bar = ctk.CTkProgressBar(self.frame_progress, height=4, corner_radius=0, progress_color=BTN_PRIMARY, fg_color=BG_INPUT)
        self.progress_bar.pack(fill="x")
        self.progress_bar.set(0)

        self.frame_log_header = ctk.CTkFrame(self.frame_setup, fg_color="transparent")
        self.frame_log_header.pack(fill="x", pady=(0, 4))
        self.lbl_log_title = ctk.CTkLabel(self.frame_log_header, text="NHẬT KÝ XỬ LÝ", font=(FONT_FAMILY_UI, 11, "bold"), text_color=TEXT_MUTED)
        self.lbl_log_title.pack(side="left")
        self.btn_clear_log = ctk.CTkButton(
            self.frame_log_header,
            text="Xóa",
            width=48,
            height=22,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=(FONT_FAMILY_UI, 11),
            command=self.clear_log,
        )
        self.btn_clear_log.pack(side="right")
        self.btn_copy_log = ctk.CTkButton(
            self.frame_log_header,
            text="Copy log",
            width=72,
            height=22,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=(FONT_FAMILY_UI, 11),
            command=self.copy_log_to_clipboard,
        )
        self.btn_copy_log.pack(side="right", padx=(0, 6))

        self.textbox = ctk.CTkTextbox(self.frame_setup, font=("Consolas", 12), fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, state="disabled")
        self.textbox.pack(expand=True, fill="both")
        self._configure_log_tags()

        # === KHUNG 2: CHỈNH SỬA DẠNG DANH SÁCH ===
        self.frame_edit = ctk.CTkFrame(self.panel_right, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)

        self.frame_toolbar = ctk.CTkFrame(self.frame_edit, fg_color="transparent", height=45)
        self.frame_toolbar.pack(fill="x", padx=10, pady=(10, 5))

        # Save / cancel get their own row so the narrower editor never clips them. It sits at the top:
        # on a scaled laptop screen the bottom of the window can fall behind the taskbar.
        self.frame_actions = ctk.CTkFrame(self.frame_edit, fg_color="transparent")
        self.frame_actions.pack(fill="x", padx=10, pady=(0, 6))

        self.btn_move_up = ctk.CTkButton(self.frame_toolbar, text=MOVE_UP_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.move_box_up)
        self.btn_move_up.pack(side="left", padx=(0, 5))

        self.btn_move_down = ctk.CTkButton(self.frame_toolbar, text=MOVE_DOWN_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.move_box_down)
        self.btn_move_down.pack(side="left", padx=(0, 8))

        self.btn_undo = ctk.CTkButton(self.frame_toolbar, text=UNDO_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.undo_edit, state="disabled")
        self.btn_undo.pack(side="left", padx=(0, 5))

        self.btn_redo = ctk.CTkButton(self.frame_toolbar, text=REDO_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.redo_edit, state="disabled")
        self.btn_redo.pack(side="left", padx=(0, 8))

        self.btn_add_box = ctk.CTkButton(self.frame_toolbar, text="+", width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14), command=self.add_box)
        self.btn_add_box.pack(side="left", padx=(0, 5))

        self.btn_del_box = ctk.CTkButton(self.frame_toolbar, text="🗑", width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14), command=self.delete_box)
        self.btn_del_box.pack(side="left", padx=(0, 8))

        self.btn_reset = ctk.CTkButton(self.frame_toolbar, text="↺ Reset All", width=80, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 12), command=self.reset_page_text)
        self.btn_reset.pack(side="left", padx=(0, 8))

        self.btn_reocr = ctk.CTkButton(self.frame_toolbar, text="Re-OCR", width=70, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.trigger_reocr_current_page)
        self.btn_reocr.pack(side="left", padx=(0, 2))
        self.btn_reocr.bind("<Button-3>", self.show_reocr_options_menu)

        self.btn_reocr_menu = ctk.CTkButton(self.frame_toolbar, text="▾", width=24, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11), command=self.show_reocr_options_menu)
        self.btn_reocr_menu.pack(side="left", padx=(0, 8))

        self.btn_ruby = ctk.CTkButton(self.frame_toolbar, text="ふりがな", width=70, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Yu Gothic UI", 12), command=self.toggle_ruby_view)
        self.btn_ruby.pack(side="left", padx=(0, 8))

        self.lbl_reocr_status = ctk.CTkLabel(self.frame_toolbar, text="", font=("Segoe UI", 11, "italic"), text_color=TEXT_MUTED)
        self.lbl_reocr_status.pack(side="left", padx=(0, 6))

        self.btn_done = ctk.CTkButton(self.frame_actions, text="Done", width=70, height=30, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12, "bold"), command=self.finish_editing)
        self.btn_done.pack(side="right")

        self.btn_save_draft = ctk.CTkButton(self.frame_actions, text="Save", width=65, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.save_draft_export)
        self.btn_save_draft.pack(side="right", padx=(0, 6))

        self.btn_cancel_edit = ctk.CTkButton(self.frame_actions, text="Hủy", width=55, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.cancel_editing)
        self.btn_cancel_edit.pack(side="right", padx=(0, 6))

        self.frame_header = ctk.CTkFrame(self.frame_edit, fg_color=BTN_IDLE, corner_radius=0, height=30)
        self.frame_header.pack(fill="x")
        self.frame_header.grid_columnconfigure(1, weight=1)

        self.lbl_col_box = ctk.CTkLabel(self.frame_header, text="No.", font=("Segoe UI", 12, "bold"), text_color=TEXT_MAIN, width=50)
        self.lbl_col_box.grid(row=0, column=0, padx=5, pady=3, sticky="w")

        self.lbl_col_text = ctk.CTkLabel(self.frame_header, text="Text", font=("Segoe UI", 12, "bold"), text_color=TEXT_MAIN)
        self.lbl_col_text.grid(row=0, column=1, padx=5, pady=3, sticky="w")

        self.scroll_list = ctk.CTkScrollableFrame(self.frame_edit, fg_color=BG_INPUT, corner_radius=0, scrollbar_button_color=BORDER, scrollbar_button_hover_color=BTN_HOVER)
        self.scroll_list.pack(expand=True, fill="both", pady=(0, 0))

    # ================================
    # XỬ LÝ TẠM DỪNG / TIẾP TỤC
    # ================================
    def set_config_controls_state(self, state):
        self.entry_api.configure(state=state)
        self.combo_api_mode.configure(state=state)
        self.btn_refresh_models.configure(state="disabled" if (state == "disabled" or self.is_loading_models) else "normal")
        self.combo_model.configure(state=state)
        if state == "disabled" or not self._current_model_supports_thinking():
            self.combo_thinking.configure(state="disabled")
        else:
            self.combo_thinking.configure(state="normal")
        self.combo_threads.configure(state=state)
        self.combo_prompt_mode.configure(state=state)
        for name in ("check_use_marks", "check_export_furigana"):
            check = self.__dict__.get(name)
            if check is not None:
                check.configure(state=state)

    def _use_marks_selected(self) -> bool:
        check = self.__dict__.get("check_use_marks")
        return True if check is None else bool(check.get())

    def _use_furigana_selected(self) -> bool:
        return True  # readings are always asked for; the ふりがな button decides whether they are shown and saved

    def _export_furigana_selected(self) -> bool:
        check = self.__dict__.get("check_export_furigana")
        return False if check is None else bool(check.get())

    def _validate_api_key(self, api_key: str, action_label: str) -> bool:
        if not api_key:
            messagebox.showerror("Error", f"Please enter API Key before {action_label}.")
            return False
        return True

    def _build_runtime_config(self):
        return RuntimeBatchConfig(
            api_key=self.entry_api.get().strip(),
            model=self.combo_model.get().strip() or DEFAULT_MODEL,
            thinking_level=self.combo_thinking.get(),
            num_threads=normalize_num_threads(self.combo_threads.get()),
            supports_thinking=self._current_model_supports_thinking(),
            api_mode=normalize_api_mode(self.combo_api_mode.get()),
            prompt_mode=normalize_prompt_mode(self.combo_prompt_mode.get()),
            use_marks=self._use_marks_selected(),
            use_furigana=self._use_furigana_selected(),
            export_furigana=self._export_furigana_selected(),
        )

    def toggle_pause(self):
        if not self.is_running or self.batch_runner is None:
            return

        if not self.is_paused:
            self.batch_runner.pause()
            self.is_paused = True
            self.set_config_controls_state("normal")
            self.btn_pause.configure(text="Resume", fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER)
            self.lbl_status_main.configure(text="Paused (có thể chỉnh cấu hình)", text_color="#ffcc00")
            self.log("⏸️ Tiến trình đã tạm dừng. Có thể chỉnh API Key, API Mode, Model, Thinking Level, Threads hoặc Prompt Mode trước khi Resume.")
            if hasattr(self, "_sync_page_nav"):
                self._sync_page_nav()
        else:
            api_key = self.entry_api.get().strip()
            if not self._validate_api_key(api_key, "resuming"):
                return
            self.save_settings()
            new_cfg = self._build_runtime_config()
            self.set_config_controls_state("disabled")
            self.is_paused = False
            self.btn_pause.configure(text="Pause", fg_color=BTN_IDLE, hover_color=BTN_HOVER)
            self.lbl_status_main.configure(text=f"Running ({new_cfg.num_threads} luồng)...", text_color=TEXT_MAIN)
            self.log(f"▶️ Tiến trình tiếp tục ({new_cfg.num_threads} luồng | {new_cfg.api_mode} | prompt={new_cfg.prompt_mode} | model={new_cfg.model} | thinking={new_cfg.thinking_level}).")
            self.batch_runner.resume(new_cfg)
            if hasattr(self, "_sync_page_nav"):
                self._sync_page_nav()

    def show_context_menu(self, event, entry):
        menu = tk.Menu(self, **menu_style(self))
        menu.add_command(label="Copy", command=lambda: entry._entry.event_generate("<<Copy>>"))
        menu.add_command(label="Cut", command=lambda: entry._entry.event_generate("<<Cut>>"))
        menu.tk_popup(event.x_root, event.y_root)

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
        api_key = self.entry_api.get().strip()
        if manual:
            if not self._validate_api_key(api_key, "tải danh sách model"):
                return
        elif not api_key:
            return

        api_mode = normalize_api_mode(self.combo_api_mode.get())
        self.is_loading_models = True
        self.btn_refresh_models.configure(state="disabled", text="Đang tải...")

        def _worker():
            try:
                loaded = fetch_available_models(api_key, api_mode=api_mode)
                if not loaded:
                    self.log(f"⚠️ Không tìm thấy model phù hợp từ {api_mode}, dùng danh sách mặc định.")
                    self.after(0, lambda: self._apply_loaded_models(list(DEFAULT_FALLBACK_MODELS), manual=False, provider=api_mode))
                    return
                self.after(0, lambda m=loaded: self._apply_loaded_models(m, manual=manual, provider=api_mode))
            except Exception as exc:
                msg = _sanitize_error_message(exc, api_key)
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
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[normalize_prompt_mode(cfg.prompt_mode)])
        check = self.__dict__.get("check_use_marks")
        if check is not None:
            check.select() if cfg.use_marks else check.deselect()
        export_check = self.__dict__.get("check_export_furigana")
        if export_check is not None:
            export_check.select() if cfg.export_furigana else export_check.deselect()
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
            use_marks=self._use_marks_selected(),
            use_furigana=self._use_furigana_selected(),
            export_furigana=self._export_furigana_selected(),
        )
        save_config(CONFIG_FILE, cfg, on_error=self.log)

    def _configure_log_tags(self) -> None:
        inner = getattr(self.textbox, "_textbox", None)
        if inner is None:
            return
        try:
            inner.tag_configure("success", foreground=LOG_COLOR_SUCCESS)
            inner.tag_configure("warn", foreground=LOG_COLOR_WARN)
            inner.tag_configure("error", foreground=LOG_COLOR_ERROR)
            inner.tag_configure("muted", foreground=LOG_COLOR_MUTED)
            inner.tag_configure("info", foreground=TEXT_MAIN)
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

    def clear_log(self) -> None:
        self.textbox.configure(state="normal")
        self.textbox.delete("1.0", tk.END)
        self.textbox.configure(state="disabled")

    def _append_log(self, message, clear=False):
        self.textbox.configure(state="normal")
        if clear:
            self.textbox.delete("1.0", tk.END)
        tag = classify_log_level(message)
        inner = getattr(self.textbox, "_textbox", None)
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

    def log(self, message, clear=False):
        if threading.current_thread() is threading.main_thread():
            self._append_log(message, clear=clear)
        else:
            self.after(0, lambda m=message, c=clear: self._append_log(m, clear=c))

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
        file_paths = filedialog.askopenfilenames(title="Chọn ảnh", filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.webp")])
        if file_paths:
            self.process_input_paths(file_paths)

    def process_input_paths(self, paths):
        extracted_files = []
        for p in paths:
            path = Path(p)
            if path.is_dir():
                for ext in EXTENSIONS:
                    extracted_files.extend(path.rglob(f"*{ext}"))
                    extracted_files.extend(path.rglob(f"*{ext.upper()}"))
            elif path.is_file() and path.suffix.lower() in EXTENSIONS:
                extracted_files.append(path)

        extracted_files = sorted(list(set(extracted_files)), key=natural_sort_key)
        if not extracted_files:
            return

        self.image_files = extracted_files
        self.current_img_index = 0
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.output_file = build_default_export_path(self.image_files)
        self.saved_output_path = None
        self.active_checkpoint_file = None
        self.manual_zoom = False

        self.lbl_file_count.configure(text=f"Files: {len(self.image_files)}", text_color=TEXT_MAIN)
        self.progress_bar.set(0)
        self.lbl_status_main.configure(text="Ready to Process", text_color=TEXT_MUTED)

        self.log(f"📁 Loaded {len(self.image_files)} files.", clear=True)
        self.load_preview_image(0)
