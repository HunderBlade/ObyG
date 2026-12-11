"""Shared modal dialogs and hover tooltips."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable, Sequence

import customtkinter as ctk

from ObyG.core.config import CheckpointSummary, mask_api_key, normalize_ocr_api_keys
from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    CORNER_SM,
    FONT_BODY,
    FONT_BUTTON,
    FONT_BUTTON_BOLD,
    FONT_CAPTION,
    FONT_MONO,
    FONT_SECTION,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    resolve_color,
)


def ask_choice(parent, title: str, message: str, choices: Sequence[tuple[str, Any]]) -> Any:
    """Show message with one button per (label, value); the first is the suggested one. Return the value of
    the button pressed, or None when the window is closed or Esc is pressed."""
    window = ctk.CTkToplevel(parent)
    window.title(title)
    window.configure(fg_color=BG_PANEL)
    window.resizable(False, False)
    window.transient(parent)
    picked: list = [None]

    def choose(value: Any) -> None:
        picked[0] = value
        window.destroy()

    ctk.CTkLabel(window, text=message, justify="left", wraplength=420, text_color=TEXT_MAIN,
                 font=FONT_BODY).pack(padx=20, pady=(20, 16), anchor="w")
    row = ctk.CTkFrame(window, fg_color="transparent")
    row.pack(padx=20, pady=(0, 16), anchor="e")
    for position, (label, value) in enumerate(choices):
        first = position == 0
        ctk.CTkButton(
            row, text=label, height=32, corner_radius=CORNER,
            text_color=TEXT_ON_ACCENT if first else TEXT_MAIN,
            font=FONT_BUTTON_BOLD if first else FONT_BODY,
            fg_color=BTN_PRIMARY if first else BTN_IDLE, hover_color=BTN_PR_HOVER if first else BTN_HOVER,
            command=lambda v=value: choose(v),
        ).pack(side="left", padx=(0 if first else 8, 0))
    window.bind("<Escape>", lambda e: window.destroy())
    window.bind("<Return>", lambda e: choose(choices[0][1]))
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.after(100, lambda: window.winfo_exists() and (window.grab_set(), window.focus_force()))
    parent.wait_window(window)
    return picked[0]


class HoverTip:
    """A short explanation shown under a widget while the pointer rests on it."""

    DELAY_MS = 400

    def __init__(self, widget, text: str) -> None:
        self.widget, self.text = widget, text
        self._timer = self._window = None
        try:
            targets = [widget]
            widget.bind("<Enter>", self._schedule, add="+")
        except NotImplementedError:
            buttons = getattr(widget, "_buttons_dict", None)
            targets = list(buttons.values()) if isinstance(buttons, dict) else list(widget.winfo_children())
        for target in targets:
            if target is not widget:
                target.bind("<Enter>", self._schedule, add="+")
            target.bind("<Leave>", self.hide, add="+")
            target.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _event=None) -> None:
        self.hide()
        self._timer = self.widget.after(self.DELAY_MS, self.show)

    def show(self) -> None:
        self._timer = None
        try:
            if not self.widget.winfo_exists():
                return
            window = self._window = tk.Toplevel(self.widget)
            window.withdraw()
            window.overrideredirect(True)
            window.configure(bg=resolve_color(BORDER))
            ctk.CTkLabel(
                window, text=self.text, justify="left", fg_color=BG_PANEL, text_color=TEXT_MAIN, corner_radius=CORNER_SM,
                font=FONT_CAPTION, padx=10, pady=6,
            ).pack(padx=1, pady=1)
            window.update_idletasks()
            req_w, req_h = window.winfo_reqwidth(), window.winfo_reqheight()
            screen_w, screen_h = self.widget.winfo_screenwidth(), self.widget.winfo_screenheight()
            x = self.widget.winfo_rootx() + (self.widget.winfo_width() - req_w) // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            x = max(8, min(x, max(8, screen_w - req_w - 8)))
            if y + req_h > screen_h - 8:
                y = max(8, self.widget.winfo_rooty() - req_h - 4)
            window.geometry(f"+{x}+{y}")
            window.deiconify()
            window.attributes("-topmost", True)
        except tk.TclError:
            self.hide()

    def hide(self, _event=None) -> None:
        if self._timer is not None:
            try:
                self.widget.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        if self._window is not None:
            try:
                if self._window.winfo_exists():
                    self._window.destroy()
            except tk.TclError:
                pass
            self._window = None


def edit_ocr_api_keys_dialog(
    parent,
    primary_key: str,
    extra_keys: Sequence[str],
) -> list[str] | None:
    """Modal dialog to add/remove/paste extra OCR API keys (one per line). Returns None on cancel."""
    window = ctk.CTkToplevel(parent)
    window.title("Quản lý danh sách API Key")
    window.configure(fg_color=BG_PANEL)
    window.resizable(True, True)
    window.minsize(460, 320)
    window.transient(parent)
    result: list[list[str] | None] = [None]

    primary_clean = primary_key.strip() if isinstance(primary_key, str) else ""
    primary_note = (
        f"API Key chính #1: {mask_api_key(primary_clean)} (dùng chung cho OCR, Re-OCR, Dịch & Tải Model)"
        if primary_clean
        else "Chưa nhập API Key chính #1 — hệ thống sẽ tự lấy key đầu tiên bên dưới nếu có."
    )
    ctk.CTkLabel(
        window,
        text=primary_note,
        justify="left",
        text_color=TEXT_MUTED,
        font=FONT_CAPTION,
    ).pack(padx=18, pady=(16, 4), anchor="w")

    ctk.CTkLabel(
        window,
        text="Các API Key dự phòng / chia tải (mỗi dòng 1 key — tự thay thế Key #1 khi lỗi):",
        justify="left",
        text_color=TEXT_MAIN,
        font=FONT_BODY,
    ).pack(padx=18, pady=(4, 6), anchor="w")

    textbox = ctk.CTkTextbox(
        window,
        height=170,
        corner_radius=CORNER,
        fg_color=BG_INPUT,
        border_width=1,
        border_color=BORDER,
        text_color=TEXT_MAIN,
        font=FONT_MONO,
    )
    textbox.pack(expand=True, fill="both", padx=18, pady=(0, 12))
    if extra_keys:
        textbox.insert("1.0", "\n".join(extra_keys))

    btn_row = ctk.CTkFrame(window, fg_color="transparent")
    btn_row.pack(fill="x", padx=18, pady=(0, 16))

    def _clear_all() -> None:
        textbox.delete("1.0", "end")

    def _save() -> None:
        raw_text = textbox.get("1.0", "end-1c")
        result[0] = list(normalize_ocr_api_keys(raw_text, primary_key=primary_clean))
        window.destroy()

    ctk.CTkButton(
        btn_row,
        text="Xóa hết",
        width=84,
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_IDLE,
        hover_color=BTN_HOVER,
        text_color=TEXT_MAIN,
        font=FONT_BUTTON,
        command=_clear_all,
    ).pack(side="left")

    ctk.CTkButton(
        btn_row,
        text="Lưu",
        width=88,
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_PRIMARY,
        hover_color=BTN_PR_HOVER,
        text_color=TEXT_ON_ACCENT,
        font=FONT_BUTTON_BOLD,
        command=_save,
    ).pack(side="right")

    ctk.CTkButton(
        btn_row,
        text="Hủy",
        width=76,
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_IDLE,
        hover_color=BTN_HOVER,
        text_color=TEXT_MAIN,
        font=FONT_BUTTON,
        command=window.destroy,
    ).pack(side="right", padx=(0, 8))

    window.bind("<Escape>", lambda _e: window.destroy())
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.after(100, lambda: window.winfo_exists() and (window.grab_set(), textbox.focus_set()))
    parent.wait_window(window)
    return result[0]


def choose_saved_chapter_dialog(
    parent,
    load_summaries_fn: Callable[[], list[CheckpointSummary]],
    delete_one_fn: Callable[[CheckpointSummary], bool],
    delete_all_fn: Callable[[], int],
) -> tuple[str, Any] | None:
    """Modal dialog listing saved local chapter checkpoints with Open, Delete, Clear All, and .txt lookup.

    Returns ("open_cp", Path), ("open_txt", None), or None on close.
    """
    window = ctk.CTkToplevel(parent)
    window.title("Mở chương đã lưu (Checkpoint Local)")
    window.configure(fg_color=BG_PANEL)
    window.resizable(True, True)
    window.minsize(600, 400)
    window.transient(parent)
    result: list[tuple[str, Any] | None] = [None]

    header = ctk.CTkFrame(window, fg_color="transparent")
    header.pack(fill="x", padx=18, pady=(16, 8))
    ctk.CTkLabel(
        header,
        text="Các chương đã lưu trên máy (mới nhất ở trên):",
        text_color=TEXT_MAIN,
        font=FONT_SECTION,
    ).pack(side="left")

    scroll = ctk.CTkScrollableFrame(
        window,
        fg_color=BG_INPUT,
        corner_radius=CORNER,
        border_width=1,
        border_color=BORDER,
        height=260,
    )
    scroll.pack(expand=True, fill="both", padx=18, pady=(0, 12))

    def _pick_open(cp_file) -> None:
        result[0] = ("open_cp", cp_file)
        window.destroy()

    def _pick_txt() -> None:
        result[0] = ("open_txt", None)
        window.destroy()

    def _render_rows() -> None:
        for child in scroll.winfo_children():
            child.destroy()
        items = load_summaries_fn()
        if not items:
            ctk.CTkLabel(
                scroll,
                text="Chưa có chương nào được lưu checkpoint local.",
                text_color=TEXT_MUTED,
                font=FONT_BODY,
            ).pack(pady=40)
            return
        row_widgets: list[ctk.CTkFrame] = []
        for summary in items:
            row = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=CORNER_SM)
            row.pack(fill="x", padx=6, pady=4)
            row_widgets.append(row)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", expand=True, fill="x", padx=10, pady=6)
            ctk.CTkLabel(
                info,
                text=summary.chapter_name,
                text_color=TEXT_MAIN,
                font=FONT_BUTTON_BOLD,
                anchor="w",
            ).pack(fill="x")

            tags = [f"{summary.page_count} trang"]
            if summary.has_translation:
                tags.append("Đã dịch")
            if summary.exported_paths:
                tags.append("Đã xuất .txt")
            if summary.updated_at:
                tags.append(summary.updated_at.replace("T", " "))
            ctk.CTkLabel(
                info,
                text=" • ".join(tags),
                text_color=TEXT_MUTED,
                font=FONT_CAPTION,
                anchor="w",
            ).pack(fill="x")

            def _do_delete(s=summary, r=row) -> None:
                if delete_one_fn(s):
                    if r in row_widgets:
                        row_widgets.remove(r)
                    r.destroy()
                    if not row_widgets:
                        ctk.CTkLabel(
                            scroll,
                            text="Chưa có chương nào được lưu checkpoint local.",
                            text_color=TEXT_MUTED,
                            font=FONT_BODY,
                        ).pack(pady=40)

            ctk.CTkButton(
                row,
                text="Xóa",
                width=54,
                height=28,
                corner_radius=CORNER_SM,
                fg_color=BTN_IDLE,
                hover_color=BTN_HOVER,
                text_color=TEXT_MAIN,
                font=FONT_CAPTION,
                command=_do_delete,
            ).pack(side="right", padx=(4, 10), pady=8)

            ctk.CTkButton(
                row,
                text="Mở",
                width=62,
                height=28,
                corner_radius=CORNER_SM,
                fg_color=BTN_PRIMARY,
                hover_color=BTN_PR_HOVER,
                text_color=TEXT_ON_ACCENT,
                font=FONT_BUTTON_BOLD,
                command=lambda p=summary.checkpoint_file: _pick_open(p),
            ).pack(side="right", padx=(8, 0), pady=8)

    def _clear_all() -> None:
        if not load_summaries_fn():
            return
        if not messagebox.askyesno(
            "Xóa tất cả checkpoint",
            "Bạn có chắc muốn xóa toàn bộ checkpoint local đã lưu?",
            parent=window,
        ):
            return
        delete_all_fn()
        _render_rows()

    _render_rows()

    footer = ctk.CTkFrame(window, fg_color="transparent")
    footer.pack(fill="x", padx=18, pady=(0, 16))
    ctk.CTkButton(
        footer,
        text="Chọn file .txt đã xuất...",
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_IDLE,
        hover_color=BTN_HOVER,
        text_color=TEXT_MAIN,
        font=FONT_BUTTON,
        command=_pick_txt,
    ).pack(side="left")

    ctk.CTkButton(
        footer,
        text="Xóa tất cả",
        width=92,
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_IDLE,
        hover_color=BTN_HOVER,
        text_color=TEXT_MAIN,
        font=FONT_BUTTON,
        command=_clear_all,
    ).pack(side="left", padx=(8, 0))

    ctk.CTkButton(
        footer,
        text="Đóng",
        width=76,
        height=32,
        corner_radius=CORNER,
        fg_color=BTN_IDLE,
        hover_color=BTN_HOVER,
        text_color=TEXT_MAIN,
        font=FONT_BUTTON,
        command=window.destroy,
    ).pack(side="right")

    window.bind("<Escape>", lambda _e: window.destroy())
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.after(100, lambda: window.winfo_exists() and (window.grab_set(), window.focus_force()))
    parent.wait_window(window)
    return result[0]
