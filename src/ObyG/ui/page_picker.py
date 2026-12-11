"""Popup grid of page thumbnails for jumping to any page."""

from __future__ import annotations

from collections import OrderedDict
import queue
import threading
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageOps

from ObyG.ui.theme import (
    BG_MAIN,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    CORNER_PANEL,
    FONT_BODY,
    FONT_FAMILY_UI,
    TEXT_MAIN,
    TEXT_ON_ACCENT,
    resolve_color,
)

PICKER_COLUMNS = 5
THUMB_SIZE = (140, 198)
THUMBS_PER_TICK = 4
THUMB_CACHE_MAX = 250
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
        popup.configure(bg=resolve_color(BORDER))
        self._page_menu = popup
        body = ctk.CTkFrame(popup, fg_color=BG_PANEL, corner_radius=CORNER_PANEL)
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
                fg_color=BTN_PRIMARY if current else BTN_IDLE, hover_color=BTN_PR_HOVER if current else BTN_HOVER,
                text_color=TEXT_ON_ACCENT if current else TEXT_MAIN,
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
        grid = ctk.CTkScrollableFrame(window, fg_color=BG_PANEL, corner_radius=CORNER_PANEL)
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
                hover_color=BTN_PR_HOVER if current else BTN_HOVER,
                text_color=TEXT_ON_ACCENT if current else TEXT_MAIN,
                font=FONT_BODY,
                command=lambda i=index: self._pick_page(i),
            )
            button.grid(row=index // PICKER_COLUMNS, column=index % PICKER_COLUMNS, padx=4, pady=4, sticky="nsew")
            buttons.append(button)

        window.bind("<Escape>", lambda e: window.destroy())
        window.after(200, window.focus_set)
        self._load_thumbnails(window, buttons, list(self.image_files), 0)
        return "break"

    def _get_thumb_cache(self) -> tuple[OrderedDict, threading.Lock]:
        cache = self.__dict__.get("_thumb_cache")
        lock = self.__dict__.get("_thumb_cache_lock")
        if cache is None or lock is None:
            cache = OrderedDict()
            lock = threading.Lock()
            self._thumb_cache = cache
            self._thumb_cache_lock = lock
        return cache, lock

    def _clear_thumb_cache(self) -> None:
        cache = self.__dict__.get("_thumb_cache")
        lock = self.__dict__.get("_thumb_cache_lock")
        if cache is not None and lock is not None:
            with lock:
                cache.clear()

    def _load_thumbnails(self, window, buttons: list, files: list, start: int = 0) -> None:
        """Decode and resize thumbnails on a background thread with an in-RAM LRU cache."""
        if not window.winfo_exists():
            return
        gen = self.__dict__.get("_thumb_gen", 0) + 1
        self._thumb_gen = gen
        stop_event = threading.Event()
        result_q: queue.Queue = queue.Queue()

        show_overlay = bool(getattr(self, "is_edit_mode", False)) and bool(getattr(self, "show_box_overlay", True))
        ocr_results = getattr(self, "ocr_results", {}) or {}
        page_boxes: list[list | None] = []
        page_sigs: list[tuple] = []
        for idx in range(start, len(files)):
            items = ocr_results.get(idx) if show_overlay else None
            page_boxes.append(items)
            if items:
                page_sigs.append(tuple(
                    (it.get("id", i + 1), tuple(it["box_2d"]))
                    for i, it in enumerate(items)
                    if isinstance(it, dict) and it.get("box_2d") is not None
                ))
            else:
                page_sigs.append(())

        def _on_destroy(_event=None) -> None:
            if getattr(_event, "widget", None) is window:
                stop_event.set()

        window.bind("<Destroy>", _on_destroy, add="+")
        cache, lock = self._get_thumb_cache()

        def _worker() -> None:
            try:
                for offset, path in enumerate(files[start:]):
                    if stop_event.is_set() or self.__dict__.get("_thumb_gen") != gen:
                        break
                    idx = start + offset
                    sig = page_sigs[offset]
                    try:
                        mtime_ns = path.stat().st_mtime_ns if hasattr(path, "stat") else 0
                    except OSError:
                        mtime_ns = 0
                    cache_key = (path, mtime_ns, show_overlay, sig)
                    with lock:
                        thumb = cache.get(cache_key)
                        if thumb is not None:
                            cache.move_to_end(cache_key)
                    if thumb is None:
                        try:
                            with Image.open(path) as raw:
                                raw.draft("RGB", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
                                thumb = ImageOps.exif_transpose(raw).convert("RGB")
                            thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
                            if show_overlay and page_boxes[offset]:
                                draw_boxes_on_thumbnail(thumb, page_boxes[offset])
                            with lock:
                                cache[cache_key] = thumb
                                cache.move_to_end(cache_key)
                                while len(cache) > THUMB_CACHE_MAX:
                                    cache.popitem(last=False)
                        except (OSError, ValueError):
                            continue
                    result_q.put((idx, thumb))
            finally:
                result_q.put(None)

        threading.Thread(target=_worker, daemon=True).start()
        self._drain_thumbnail_queue(window, buttons, result_q, gen, stop_event)

    def _drain_thumbnail_queue(self, window, buttons: list, result_q: queue.Queue, gen: int, stop_event: threading.Event) -> None:
        if stop_event.is_set() or self.__dict__.get("_thumb_gen") != gen or not window.winfo_exists():
            stop_event.set()
            return
        done = False
        applied = 0
        while applied < THUMBS_PER_TICK * 2:
            try:
                item = result_q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                done = True
                break
            idx, thumb = item
            try:
                buttons[idx].configure(image=ctk.CTkImage(light_image=thumb, dark_image=thumb, size=thumb.size))
            except tk.TclError:
                pass
            applied += 1
        if not done:
            window.after(20, lambda: self._drain_thumbnail_queue(window, buttons, result_q, gen, stop_event))

    def _pick_page(self, index: int) -> None:
        if self.__dict__.get("is_running") is True and not self.__dict__.get("is_paused"):
            return  # look, but do not leave the page being read
        window = self.__dict__.get("_page_picker")
        if window is not None and window.winfo_exists():
            window.destroy()
        self._page_picker = None
        self.go_to_page(index)
