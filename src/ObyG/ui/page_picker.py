"""Popup grid of page thumbnails for jumping to any page."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageOps

from ObyG.ui.theme import BG_MAIN, BG_PANEL, BORDER, BTN_HOVER, BTN_IDLE, BTN_PRIMARY, CORNER, FONT_FAMILY_UI, TEXT_MAIN

PICKER_COLUMNS = 5
THUMB_SIZE = (140, 198)
THUMBS_PER_TICK = 4
PAGE_MENU_ROWS = 10           # pages shown before the drop-down list scrolls
PAGE_MENU_WIDTH = 170
THUMB_BOX_COLOR = (230, 40, 90)


def page_caption(index: int, name: str, items: list | None, in_edit_mode: bool) -> str:
    """Caption under a thumbnail: page number, file name and, in edit mode, how many lines it has."""
    short = name if len(name) <= 16 else name[:13] + "…"
    caption = f"{index + 1} · {short}"
    if in_edit_mode:
        count = len(items or [])
        caption += f"\n{count} dòng" if count else "\n⚠ chưa có chữ"
    return caption


def draw_boxes_on_thumbnail(thumb: Image.Image, items: list | None) -> Image.Image:
    """Outline each line's box (normalized [ymin, xmin, ymax, xmax]) on a page thumbnail."""
    draw = ImageDraw.Draw(thumb)
    for item in items or []:
        box = item.get("box_2d")
        if box and len(box) == 4:
            y1, x1, y2, x2 = box
            draw.rectangle(
                [x1 / 1000 * thumb.width, y1 / 1000 * thumb.height, x2 / 1000 * thumb.width, y2 / 1000 * thumb.height],
                outline=THUMB_BOX_COLOR, width=1,
            )
    return thumb


def _scroll_listing_to(listing, top: float) -> None:
    try:
        if not listing.winfo_exists():
            return
        canvas = getattr(listing, "_parent_canvas", None)
        if canvas is not None:
            canvas.yview_moveto(top)
    except (AttributeError, tk.TclError):
        pass


class HoverTip:
    """A short explanation shown under a widget while the pointer rests on it."""

    DELAY_MS = 400

    def __init__(self, widget, text: str) -> None:
        self.widget, self.text = widget, text
        self._timer = self._window = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _event=None) -> None:
        self.hide()
        self._timer = self.widget.after(self.DELAY_MS, self.show)

    def show(self) -> None:
        self._timer = None
        window = self._window = tk.Toplevel(self.widget)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(bg=BORDER)
        ctk.CTkLabel(
            window, text=self.text, justify="left", fg_color=BG_PANEL, text_color=TEXT_MAIN, corner_radius=0,
            font=(FONT_FAMILY_UI, 11), padx=10, pady=6,
        ).pack(padx=1, pady=1)
        window.update_idletasks()
        x = self.widget.winfo_rootx() + (self.widget.winfo_width() - window.winfo_reqwidth()) // 2
        window.geometry(f"+{max(0, x)}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
        window.deiconify()
        window.attributes("-topmost", True)

    def hide(self, _event=None) -> None:
        if self._timer is not None:
            self.widget.after_cancel(self._timer)
            self._timer = None
        if self._window is not None:
            if self._window.winfo_exists():
                self._window.destroy()
            self._window = None


class PagePickerMixin:
    """Mixin adding the page picker window."""

    def open_page_menu(self, _event=None):
        """Drop the list of pages down from the page counter; a second click closes it."""
        if self.__dict__.get("is_running") is True and not self.__dict__.get("is_paused"):
            return "break"  # the preview is following the batch
        if self._close_page_menu() or not self.image_files or getattr(self, "is_reocr_running", False):
            return "break"
        popup = tk.Toplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.configure(bg=BORDER)
        self._page_menu = popup
        body = ctk.CTkFrame(popup, fg_color=BG_PANEL, corner_radius=0)
        body.pack(padx=1, pady=1)

        count = len(self.image_files)
        scrolls = count > PAGE_MENU_ROWS
        if scrolls:
            listing = ctk.CTkScrollableFrame(body, fg_color="transparent", width=PAGE_MENU_WIDTH, height=PAGE_MENU_ROWS * 32)
        else:
            listing = ctk.CTkFrame(body, fg_color="transparent")
        listing.pack(padx=6, pady=6, fill="x")
        for index in range(count):
            current = index == self.current_img_index
            ctk.CTkButton(
                listing, text=f"Trang {index + 1}", width=PAGE_MENU_WIDTH, height=28, corner_radius=CORNER,
                fg_color=BTN_PRIMARY if current else BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN,
                font=(FONT_FAMILY_UI, 12, "bold" if current else "normal"),
                command=lambda i=index: self._pick_from_menu(i),
            ).pack(fill="x", pady=2)
        if scrolls:  # start with the current page in the middle of the list
            top = max(0, self.current_img_index - PAGE_MENU_ROWS // 2) / count
            popup.after(30, lambda: _scroll_listing_to(listing, top))

        popup.update_idletasks()
        anchor = self.lbl_page
        x = anchor.winfo_rootx() + (anchor.winfo_width() - popup.winfo_reqwidth()) // 2
        popup.geometry(f"+{max(0, x)}+{anchor.winfo_rooty() + anchor.winfo_height() + 4}")
        popup.deiconify()
        popup.attributes("-topmost", True)
        popup.lift()
        popup.focus_force()
        popup.bind("<Escape>", lambda e: self._close_page_menu())
        popup.bind("<FocusOut>", lambda e: self.after(120, self._close_page_menu_if_unfocused))
        return "break"

    def _close_page_menu(self) -> bool:
        popup = self.__dict__.get("_page_menu")
        self._page_menu = None
        if popup is None or not popup.winfo_exists():
            return False
        popup.destroy()
        return True

    def _close_page_menu_if_unfocused(self) -> None:
        popup = self.__dict__.get("_page_menu")
        if popup is None or not popup.winfo_exists():
            return
        try:
            focused = self.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        # a click on the counter itself is left to open_page_menu, which closes the list
        under = self.winfo_containing(*self.winfo_pointerxy())
        if under is not None and str(under).startswith(str(self.lbl_page)):
            return
        if focused is None or not str(focused).startswith(str(popup)):
            self._close_page_menu()

    def _pick_from_menu(self, index: int) -> None:
        self._close_page_menu()
        self.go_to_page(index)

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
        busy = self.__dict__.get("is_running") is True and not self.__dict__.get("is_paused")
        window.title("Chọn trang (đang xử lý: chỉ xem)" if busy else "Chọn trang")
        window.geometry("900x660")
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
                if getattr(self, "is_edit_mode", False) and getattr(self, "show_box_overlay", True):
                    draw_boxes_on_thumbnail(thumb, self.ocr_results.get(index))
                buttons[index].configure(image=ctk.CTkImage(light_image=thumb, dark_image=thumb, size=thumb.size))
            except (OSError, ValueError, tk.TclError):
                continue
        if start + THUMBS_PER_TICK < len(files):
            window.after(10, lambda: self._load_thumbnails(window, buttons, files, start + THUMBS_PER_TICK))

    def _pick_page(self, index: int) -> None:
        if self.__dict__.get("is_running") is True and not self.__dict__.get("is_paused"):
            return  # look, but do not leave the page being read
        window = self.__dict__.get("_page_picker")
        if window is not None and window.winfo_exists():
            window.destroy()
        self._page_picker = None
        self.go_to_page(index)
