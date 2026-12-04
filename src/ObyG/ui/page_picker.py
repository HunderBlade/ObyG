"""Popup grid of page thumbnails for jumping to any page."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageOps

from ObyG.ui.theme import BG_MAIN, BG_PANEL, BTN_HOVER, BTN_IDLE, BTN_PRIMARY, CORNER, FONT_FAMILY_UI, TEXT_MAIN, menu_style

PICKER_COLUMNS = 5
THUMB_SIZE = (120, 170)
THUMBS_PER_TICK = 4
PAGE_MENU_ROWS = 20           # pages per column of the drop-down list


def page_caption(index: int, name: str, items: list | None, in_edit_mode: bool) -> str:
    """Caption under a thumbnail: page number, file name and, in edit mode, how many lines it has."""
    short = name if len(name) <= 16 else name[:13] + "…"
    caption = f"{index + 1} · {short}"
    if in_edit_mode:
        count = len(items or [])
        caption += f"\n{count} dòng" if count else "\n⚠ chưa có chữ"
    return caption


class PagePickerMixin:
    """Mixin adding the page picker window."""

    def open_page_menu(self, _event=None):
        """Drop the list of page numbers down from the page counter."""
        if not self.image_files or getattr(self, "is_reocr_running", False):
            return "break"
        menu = tk.Menu(self, **menu_style(self))
        menu.add_command(label="Xem ảnh thu nhỏ…  (Ctrl+G)", command=self.open_page_picker)
        for index in range(len(self.image_files)):
            mark = "●" if index == self.current_img_index else "   "
            menu.add_command(
                label=f"{mark}  Trang {index + 1}",
                columnbreak=index % PAGE_MENU_ROWS == 0,
                command=lambda i=index: self.go_to_page(i),
            )
        try:
            menu.tk_popup(self.lbl_page.winfo_rootx(), self.lbl_page.winfo_rooty() + self.lbl_page.winfo_height())
        finally:
            menu.grab_release()
        return "break"

    def open_page_picker(self, _event=None):
        if not self.image_files or getattr(self, "is_reocr_running", False):
            return "break"
        existing = self.__dict__.get("_page_picker")
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_set()
            return "break"
        if self.is_edit_mode:
            self._flush_typing_snapshot()
            self.save_current_edit_text()

        window = ctk.CTkToplevel(self)
        self._page_picker = window
        window.title("Chọn trang")
        window.geometry("820x620")
        window.configure(fg_color=BG_MAIN)
        window.transient(self)
        grid = ctk.CTkScrollableFrame(window, fg_color=BG_PANEL, corner_radius=CORNER)
        grid.pack(expand=True, fill="both", padx=8, pady=8)
        for column in range(PICKER_COLUMNS):
            grid.grid_columnconfigure(column, weight=1)

        buttons = []
        for index, path in enumerate(self.image_files):
            current = index == self.current_img_index
            button = ctk.CTkButton(
                grid,
                text=page_caption(index, path.name, self.ocr_results.get(index), self.is_edit_mode),
                compound="top",
                width=140,
                height=60,
                corner_radius=CORNER,
                fg_color=BTN_PRIMARY if current else BTN_IDLE,
                hover_color=BTN_HOVER,
                text_color=TEXT_MAIN,
                font=(FONT_FAMILY_UI, 12),
                command=lambda i=index: self._pick_page(i),
            )
            button.grid(row=index // PICKER_COLUMNS, column=index % PICKER_COLUMNS, padx=4, pady=4, sticky="nsew")
            buttons.append(button)

        window.bind("<Escape>", lambda e: window.destroy())
        window.after(200, window.focus_set)
        self._load_thumbnails(window, buttons, list(self.image_files), 0)
        return "break"

    def _load_thumbnails(self, window, buttons: list, files: list, start: int) -> None:
        """Fill thumbnails a few at a time so a 200-page chapter does not freeze the window."""
        if not window.winfo_exists():
            return
        for index in range(start, min(start + THUMBS_PER_TICK, len(files))):
            try:
                with Image.open(files[index]) as raw:
                    raw.draft("RGB", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
                    thumb = ImageOps.exif_transpose(raw).convert("RGB")
                thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
                buttons[index].configure(image=ctk.CTkImage(light_image=thumb, dark_image=thumb, size=thumb.size))
            except (OSError, ValueError, tk.TclError):
                continue
        if start + THUMBS_PER_TICK < len(files):
            window.after(10, lambda: self._load_thumbnails(window, buttons, files, start + THUMBS_PER_TICK))

    def _pick_page(self, index: int) -> None:
        window = self.__dict__.get("_page_picker")
        if window is not None and window.winfo_exists():
            window.destroy()
        self._page_picker = None
        self.go_to_page(index)
