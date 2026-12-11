"""Image preview, zoom controls, page navigation, and Region OCR crop selection mixin."""

from __future__ import annotations

from collections import OrderedDict
import threading
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageOps, ImageTk

from ObyG.core.image_utils import (
    box_2d_to_display_rect,
    hit_test_box_2d,
    map_canvas_rect_to_image_box,
)
from ObyG.ui.dialogs import HoverTip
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
    FONT_BUTTON,
    FONT_CAPTION,
    FONT_FAMILY_UI,
    FONT_SECTION,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    resolve_color,
)

OVERLAY_REFRESH_DEBOUNCE_MS = 35
PREVIEW_SRC_CACHE_MAX = 5
OVERLAY_TAG = "box_overlay"
OVERLAY_NORMAL_COLOR = "#22C55E"
OVERLAY_NORMAL_BADGE = "#16A34A"
OVERLAY_SELECTED_COLOR = "#3B82F6"
OVERLAY_SELECTED_BADGE = "#2563EB"
ZOOM_MIN, ZOOM_MAX = 10, 500
TILE_PIXELS = 12_000_000      # a page shown larger than this is drawn only around the visible area
TILE_MARGIN = 0.5             # extra screen widths/heights drawn around the view, so panning stays smooth
TILE_REFRESH_MS = 30
WHEEL_ZOOM_STEP = 1.15        # zoom factor per mouse-wheel notch
SMOOTH_RERENDER_MS = 140      # after the wheel stops, redraw with high-quality resampling
PAN_DRAG_THRESHOLD = 4        # pixels a left-button press must move before it becomes a pan


class PreviewCropMixin:
    """Mixin for image preview canvas, zoom/page controls, and Region OCR crop selection."""

    def setup_left_panel(self):
        self.panel_left = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        self.panel_left.grid(row=0, column=0, padx=(16, 0), pady=16, sticky="nsew")

        self.frame_top_loader = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_top_loader.pack(fill="x", padx=16, pady=(16, 0))

        self.frame_file_btns = ctk.CTkFrame(self.frame_top_loader, fg_color="transparent")
        self.frame_file_btns.pack(fill="x", pady=(0, 6))

        self.btn_select_folder = ctk.CTkButton(self.frame_file_btns, text="Chọn Thư Mục", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.select_folder)
        self.btn_select_folder.pack(side="left", expand=True, fill="x", padx=(0, 6))

        self.btn_select_images = ctk.CTkButton(self.frame_file_btns, text="Chọn File Ảnh", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.select_images)
        self.btn_select_images.pack(side="right", expand=True, fill="x", padx=(6, 0))

        self.lbl_drag_drop = ctk.CTkLabel(self.frame_top_loader, text="Hoặc kéo thả trực tiếp vào giao diện", text_color=TEXT_MUTED, font=(FONT_FAMILY_UI, 11, "italic"))
        self.lbl_drag_drop.pack(pady=(0, 6))

        self.frame_controls = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_controls.pack(pady=(8, 8))

        self.btn_zoom_out = ctk.CTkButton(self.frame_controls, text="−", width=30, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.zoom_out)
        self.btn_zoom_out.pack(side="left", padx=(0, 4))
        HoverTip(self.btn_zoom_out, "Thu nhỏ")

        self.lbl_zoom = ctk.CTkLabel(self.frame_controls, text=f"{self.zoom_percent}%", font=(FONT_FAMILY_UI, 11, "bold"), text_color=TEXT_MAIN, width=44)
        self.lbl_zoom.pack(side="left")
        self.lbl_zoom.configure(cursor="hand2")
        self.lbl_zoom.bind("<Button-1>", self.zoom_fit)  # click the % to fit the page again
        HoverTip(self.lbl_zoom, "Bấm để vừa khung")

        self.btn_zoom_in = ctk.CTkButton(self.frame_controls, text="+", width=30, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.zoom_in)
        self.btn_zoom_in.pack(side="left", padx=(4, 16))
        HoverTip(self.btn_zoom_in, "Phóng to")

        self.btn_prev = ctk.CTkButton(self.frame_controls, text="<", width=30, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.prev_image, state="disabled")
        self.btn_prev.pack(side="left", padx=(0, 4))
        HoverTip(self.btn_prev, "Trang trước")

        self.lbl_page = ctk.CTkLabel(self.frame_controls, text="0 / 0  ▾", font=(FONT_FAMILY_UI, 11, "bold"), text_color=TEXT_MAIN, width=82, height=28, fg_color=BTN_IDLE, corner_radius=CORNER)
        self.lbl_page.pack(side="left")
        self.lbl_page.configure(cursor="hand2")
        self.lbl_page.bind("<Button-1>", self.open_page_menu)  # "3 / 19 ▾" drops down the list of pages
        self.bind("<Control-g>", self.open_page_picker)
        HoverTip(self.lbl_page, "Chọn nhanh trang")

        self.btn_next = ctk.CTkButton(self.frame_controls, text=">", width=30, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.next_image, state="disabled")
        self.btn_next.pack(side="left", padx=(4, 4))
        HoverTip(self.btn_next, "Trang sau")

        self.btn_thumbnails = ctk.CTkButton(self.frame_controls, text="▦", width=30, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI Symbol", 13), command=self.open_page_picker)
        self.btn_thumbnails.pack(side="left", padx=(0, 12))
        HoverTip(self.btn_thumbnails, "Xem ảnh thu nhỏ (Ctrl+G)\nXem mọi trang cùng lúc, bấm một trang để nhảy tới.\nĐang OCR thì chỉ xem.")

        self.btn_crop_ocr = ctk.CTkButton(self.frame_controls, text="✂", width=32, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.toggle_crop_mode, state="disabled")
        self.btn_crop_ocr.pack(side="left", padx=(0, 6))
        HoverTip(self.btn_crop_ocr, "Khoanh vùng để OCR lại")

        self.btn_toggle_overlay = ctk.CTkButton(self.frame_controls, text="Box", width=48, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 11, "bold"), command=self.toggle_box_overlay, state="disabled")
        self.btn_toggle_overlay.pack(side="left", padx=(0, 0))
        HoverTip(self.btn_toggle_overlay, "Bật/tắt khung chữ trên ảnh")

        self.canvas_frame = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        self.canvas_frame.pack(expand=True, fill="both", padx=16, pady=(0, 16))
        self.canvas_frame.grid_rowconfigure(0, weight=1)
        self.canvas_frame.grid_columnconfigure(0, weight=1)

        self.img_canvas = tk.Canvas(self.canvas_frame, bg=resolve_color(BG_INPUT), highlightthickness=0)
        self.img_canvas.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)

        self.vbar = ctk.CTkScrollbar(self.canvas_frame, orientation="vertical", command=self.img_canvas.yview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.vbar.grid(row=0, column=1, sticky="ns", padx=(0, 2), pady=2)
        self.hbar = ctk.CTkScrollbar(self.canvas_frame, orientation="horizontal", command=self.img_canvas.xview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.hbar.grid(row=1, column=0, sticky="ew", padx=2, pady=(0, 2))

        self.img_canvas.configure(
            yscrollcommand=lambda *view: (self.vbar.set(*view), self._on_view_changed()),
            xscrollcommand=lambda *view: (self.hbar.set(*view), self._on_view_changed()),
        )
        self.img_canvas.create_text(250, 300, text="Kéo thả ảnh hoặc thư mục vào đây", fill=resolve_color(TEXT_MUTED), font=(FONT_FAMILY_UI, 13), tags="placeholder")
        self.img_canvas.bind("<Configure>", self._on_canvas_resize)
        self.img_canvas.bind("<ButtonPress-1>", self._on_canvas_primary_press)
        self.img_canvas.bind("<Shift-ButtonPress-1>", self._on_canvas_shift_press)
        self.img_canvas.bind("<B1-Motion>", self._on_canvas_primary_motion)
        self.img_canvas.bind("<ButtonRelease-1>", self._on_canvas_primary_release)
        self.img_canvas.bind("<ButtonPress-3>", self._on_canvas_right_press)
        # Wheel zooms at the cursor, touchpad pinch (Ctrl+wheel) zooms, two-finger scroll and middle-drag pan.
        self.img_canvas.bind("<MouseWheel>", self._on_canvas_wheel)
        self.img_canvas.bind("<ButtonPress-2>", self._on_canvas_pan_start)
        self.img_canvas.bind("<B2-Motion>", self._on_canvas_pan_move)

        self.frame_crop_confirm = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER_PANEL, border_width=1, border_color=BTN_PRIMARY)
        self.lbl_crop_confirm = ctk.CTkLabel(self.frame_crop_confirm, text="Vùng đã chọn", font=FONT_SECTION, text_color=TEXT_MAIN)
        self.lbl_crop_confirm.pack(side="left", padx=(12, 8), pady=8)
        self.btn_confirm_crop = ctk.CTkButton(self.frame_crop_confirm, text="OCR vùng này", width=108, height=28, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT, font=(FONT_FAMILY_UI, 11, "bold"), command=self.confirm_crop_ocr)
        self.btn_confirm_crop.pack(side="left", padx=(0, 6), pady=8)
        self.btn_cancel_crop = ctk.CTkButton(self.frame_crop_confirm, text="Hủy", width=64, height=28, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_CAPTION, command=self.cancel_crop_selection)
        self.btn_cancel_crop.pack(side="left", padx=(0, 12), pady=8)

    # ================================
    # XỬ LÝ ẢNH & ZOOM TỰ ĐỘNG KHỚP
    # ================================
    def zoom_in(self):
        self._zoom_to(self.zoom_percent + (10 if self.zoom_percent < 200 else 25))

    def zoom_out(self):
        self._zoom_to(self.zoom_percent - (10 if self.zoom_percent <= 200 else 25))

    def _cancel_wheel_and_smooth_timers(self) -> None:
        for attr in ("_wheel_zoom_timer", "_smooth_rerender_id"):
            timer = self.__dict__.get(attr)
            if timer is not None and hasattr(self, "after_cancel"):
                try:
                    self.after_cancel(timer)
                except (tk.TclError, AttributeError):
                    pass
            self.__dict__[attr] = None
        self._pending_wheel_zoom = None
        self._pending_wheel_anchor = None

    def zoom_fit(self, _event=None):
        """Back to fit-to-height (also what page changes do)."""
        if not self.image_files:
            return
        self._cancel_wheel_and_smooth_timers()
        self.manual_zoom = False
        self.load_preview_image(self.current_img_index)

    def update_zoom_buttons(self):
        self.lbl_zoom.configure(text=f"{self.zoom_percent}%")
        self.btn_zoom_in.configure(state="normal" if self.zoom_percent < ZOOM_MAX else "disabled")
        self.btn_zoom_out.configure(state="normal" if self.zoom_percent > ZOOM_MIN else "disabled")

    def _zoom_to(self, percent: float, anchor_xy: tuple[float, float] | None = None, fast: bool = False) -> None:
        """Zoom to percent, keeping the image point under anchor_xy (widget coords) in place."""
        if not self.image_files:
            return
        new_percent = int(round(max(ZOOM_MIN, min(ZOOM_MAX, percent))))
        if new_percent == self.zoom_percent and not fast:
            return
        canvas = self.img_canvas
        meta = getattr(self, "preview_meta", {}) or {}
        disp_w, disp_h = meta.get("displayed_size", (0, 0))
        off_x, off_y = meta.get("offset", (0, 0))
        if anchor_xy is None:
            anchor_xy = (canvas.winfo_width() / 2.0, canvas.winfo_height() / 2.0)
        ax, ay = anchor_xy
        fx = (canvas.canvasx(ax) - off_x) / disp_w if disp_w else 0.5
        fy = (canvas.canvasy(ay) - off_y) / disp_h if disp_h else 0.5

        self.manual_zoom = True
        self.zoom_percent = new_percent
        self.update_zoom_buttons()
        def keep_anchor() -> None:
            meta = getattr(self, "preview_meta", {}) or {}
            disp_w, disp_h = meta.get("displayed_size", (0, 0))
            off_x, off_y = meta.get("offset", (0, 0))
            try:
                region = self._page_region()
                if not region or not disp_w or not disp_h:
                    return
                total_w, total_h = region[2] - region[0], region[3] - region[1]
                left = off_x + fx * disp_w - ax
                top = off_y + fy * disp_h - ay
                if total_w > canvas.winfo_width():
                    canvas.xview_moveto(max(0.0, min(1.0, (left - region[0]) / total_w)))
                if total_h > canvas.winfo_height():
                    canvas.yview_moveto(max(0.0, min(1.0, (top - region[1]) / total_h)))
            except (tk.TclError, AttributeError):
                pass

        self.load_preview_image(self.current_img_index, fast=fast, place_view=keep_anchor)

        if fast:  # redraw sharply once the wheel/pinch stops
            pending = self.__dict__.get("_smooth_rerender_id")
            if pending is not None:
                try:
                    self.after_cancel(pending)
                except (tk.TclError, AttributeError):
                    pass
            self._smooth_rerender_id = self.after(SMOOTH_RERENDER_MS, self._smooth_rerender)

    def _smooth_rerender(self) -> None:
        self._smooth_rerender_id = None
        if not self.image_files:
            return
        canvas = self.img_canvas
        xv, yv = canvas.xview(), canvas.yview()

        def stay() -> None:
            try:
                canvas.xview_moveto(xv[0])
                canvas.yview_moveto(yv[0])
            except (tk.TclError, AttributeError):
                pass

        self.load_preview_image(self.current_img_index, place_view=stay)

    def _on_canvas_wheel(self, event) -> str:
        """Mouse wheel zooms around the cursor; touchpad pinch (Ctrl+wheel) zooms; touchpad
        two-finger scroll (small, non-notch deltas) pans; Shift+wheel pans sideways."""
        if not self.image_files:
            return "break"
        delta = int(getattr(event, "delta", 0) or 0)
        if delta == 0:
            return "break"
        ctrl = bool(event.state & 0x0004)
        shift = bool(event.state & 0x0001)
        if shift and not ctrl:
            self.img_canvas.xview_scroll(-1 if delta > 0 else 1, "units")
            return "break"
        if not ctrl and delta % 120 != 0:  # precision touchpad scroll, not a mouse notch
            self.img_canvas.yview_scroll(int(-delta / 20) or (-1 if delta > 0 else 1), "units")
            return "break"
        factor = WHEEL_ZOOM_STEP ** (delta / 120.0)
        base_zoom = self.__dict__.get("_pending_wheel_zoom")
        if base_zoom is None:
            base_zoom = self.zoom_percent
        self._pending_wheel_zoom = max(ZOOM_MIN, min(ZOOM_MAX, base_zoom * factor))
        self._pending_wheel_anchor = (event.x, event.y)
        if hasattr(self, "after"):
            if self.__dict__.get("_wheel_zoom_timer") is None:
                self._wheel_zoom_timer = self.after(16, self._flush_wheel_zoom)
        else:
            self._flush_wheel_zoom()
        return "break"

    def _flush_wheel_zoom(self) -> None:
        self._wheel_zoom_timer = None
        target = self.__dict__.get("_pending_wheel_zoom")
        anchor = self.__dict__.get("_pending_wheel_anchor")
        self._pending_wheel_zoom = None
        self._pending_wheel_anchor = None
        if target is not None:
            self._zoom_to(target, anchor_xy=anchor, fast=True)

    def _on_canvas_pan_start(self, event) -> None:
        self.img_canvas.scan_mark(event.x, event.y)

    def _on_canvas_pan_move(self, event) -> None:
        self.img_canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_canvas_resize(self, event) -> None:
        """Keep the placeholder text, or the shown page, centred when the canvas changes size."""
        self.img_canvas.coords("placeholder", event.width // 2, event.height // 2)
        timer = self.__dict__.get("_resize_debounce_id")
        if timer is not None:
            self.after_cancel(timer)
        self._resize_debounce_id = self.after(120, self._rerender_after_resize)

    def _rerender_after_resize(self) -> None:
        self._resize_debounce_id = None
        if self.__dict__.get("_split_drag_active"):
            return
        # a pending crop selection is drawn in canvas coordinates, so leave the page where it is then
        if self.image_files and not self.__dict__.get("is_crop_mode"):
            self.load_preview_image(self.current_img_index)

    def _get_preview_src_cache(self) -> tuple[OrderedDict, threading.Lock]:
        cache = self.__dict__.get("_preview_src_cache")
        lock = self.__dict__.get("_preview_src_lock")
        if cache is None or lock is None:
            cache = OrderedDict()
            lock = threading.Lock()
            self._preview_src_cache = cache
            self._preview_src_lock = lock
        return cache, lock

    def _clear_preview_src_cache(self) -> None:
        self._preview_cache_gen = self.__dict__.get("_preview_cache_gen", 0) + 1
        cache = self.__dict__.get("_preview_src_cache")
        lock = self.__dict__.get("_preview_src_lock")
        if cache is not None and lock is not None:
            with lock:
                cache.clear()
        self._preview_src = None

    def _load_preview_source(self, img_path, *, set_current: bool = True, expected_gen: int | None = None) -> Image.Image:
        """Return the EXIF-rotated RGB page using a bounded 5-page LRU cache."""
        cache, lock = self._get_preview_src_cache()
        with lock:
            hit = cache.get(img_path)
            if hit is not None:
                cache.move_to_end(img_path)
                if set_current:
                    self._preview_src = (img_path, hit)
                return hit
        with Image.open(img_path) as raw:
            src = ImageOps.exif_transpose(raw).convert("RGB")
        with lock:
            if expected_gen is None or expected_gen == self.__dict__.get("_preview_cache_gen", 0):
                cache[img_path] = src
                cache.move_to_end(img_path)
                while len(cache) > PREVIEW_SRC_CACHE_MAX:
                    cache.popitem(last=False)
        if set_current:
            self._preview_src = (img_path, src)
        return src

    def _prefetch_adjacent_page(self, index: int) -> None:
        files = self.__dict__.get("image_files") or []
        next_idx = index + 1
        if not (0 <= next_idx < len(files)):
            return
        next_path = files[next_idx]
        cache, lock = self._get_preview_src_cache()
        with lock:
            if next_path in cache:
                return
        if self.__dict__.get("_prefetch_inflight") == next_path:
            return
        self._prefetch_inflight = next_path
        gen = self.__dict__.get("_preview_cache_gen", 0)

        def _worker() -> None:
            try:
                self._load_preview_source(next_path, set_current=False, expected_gen=gen)
            except OSError:
                pass
            finally:
                if self.__dict__.get("_prefetch_inflight") == next_path:
                    self._prefetch_inflight = None

        threading.Thread(target=_worker, daemon=True).start()

    # ---------------------------------------------------------
    # Very large zoom: only the part around the view is drawn
    # ---------------------------------------------------------
    def _page_region(self):
        """The whole page in canvas coordinates, whether or not all of it is drawn."""
        if self.__dict__.get("_tile") is None:
            return self.img_canvas.bbox("all")
        (x, y), (w, h) = self.preview_meta["offset"], self.preview_meta["displayed_size"]
        return (x, y, x + w, y + h)

    def _cancel_tile_smooth_timer(self) -> None:
        timer = self.__dict__.get("_tile_smooth_timer")
        if timer is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer)
            except (tk.TclError, ValueError):
                pass
        self._tile_smooth_timer = None

    def _render_tile(self, resample=Image.Resampling.BILINEAR) -> None:
        self._tile_timer = None
        self._cancel_tile_smooth_timer()
        meta = self.__dict__.get("preview_meta") or {}
        source = self.__dict__.get("_preview_src")
        if not meta or source is None or self.__dict__.get("_preview_canvas_img_id") is None:
            return
        canvas, (off_x, off_y), (width, height) = self.img_canvas, meta["offset"], meta["displayed_size"]
        view_w, view_h = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        left, top = canvas.canvasx(0) - off_x, canvas.canvasy(0) - off_y
        x1, y1 = int(max(0, left - view_w * TILE_MARGIN)), int(max(0, top - view_h * TILE_MARGIN))
        x2 = int(min(width, left + view_w * (1 + TILE_MARGIN)))
        y2 = int(min(height, top + view_h * (1 + TILE_MARGIN)))
        if x2 <= x1 or y2 <= y1:
            x1, y1, x2, y2 = 0, 0, min(width, view_w), min(height, view_h)
        page = source[1]
        scale_x, scale_y = page.width / width, page.height / height
        self._preview_base_pil = page.resize(
            (x2 - x1, y2 - y1), resample, box=(x1 * scale_x, y1 * scale_y, x2 * scale_x, y2 * scale_y)
        )
        self._tile = (x1, y1, x2, y2)
        self.current_tk_img = ImageTk.PhotoImage(self._preview_base_pil)
        canvas.coords(self._preview_canvas_img_id, off_x + x1, off_y + y1)
        canvas.itemconfigure(self._preview_canvas_img_id, image=self.current_tk_img)
        if self.__dict__.get("is_edit_mode"):
            try:
                canvas.tag_raise(OVERLAY_TAG)
            except (tk.TclError, AttributeError):
                pass
        if resample != Image.Resampling.LANCZOS and hasattr(self, "after"):
            self._tile_smooth_timer = self.after(
                SMOOTH_RERENDER_MS, lambda: self._render_tile(Image.Resampling.LANCZOS)
            )

    def _on_view_changed(self) -> None:
        """After panning or scrolling a very large page, draw the newly visible part."""
        tile = self.__dict__.get("_tile")
        if tile is None or self.__dict__.get("_tile_timer") is not None:
            return
        self._cancel_tile_smooth_timer()
        canvas, (off_x, off_y), (width, height) = self.img_canvas, self.preview_meta["offset"], self.preview_meta["displayed_size"]
        left, top = max(0, canvas.canvasx(0) - off_x), max(0, canvas.canvasy(0) - off_y)
        right = min(width, canvas.canvasx(0) - off_x + canvas.winfo_width())
        bottom = min(height, canvas.canvasy(0) - off_y + canvas.winfo_height())
        if left >= tile[0] - 1 and top >= tile[1] - 1 and right <= tile[2] + 1 and bottom <= tile[3] + 1:
            return
        self._tile_timer = self.after(TILE_REFRESH_MS, self._render_tile)

    # ---------------------------------------------------------
    # While a batch runs, the preview follows the page being read
    # ---------------------------------------------------------
    def _pages_locked(self) -> bool:
        return self.__dict__.get("is_running") is True and not self.__dict__.get("is_paused")

    def _sync_page_nav(self, index: int | None = None) -> None:
        if "btn_prev" not in self.__dict__ or not self.__dict__.get("image_files"):
            return
        index = self.current_img_index if index is None else index
        locked = self._pages_locked()
        for button, possible in ((self.btn_prev, index > 0), (self.btn_next, index < len(self.image_files) - 1)):
            usable = possible and not locked
            button.configure(state="normal" if usable else "disabled", fg_color=BTN_IDLE if usable else BG_PANEL)
        self.lbl_page.configure(
            text_color=TEXT_MUTED if locked else TEXT_MAIN, fg_color=BG_PANEL if locked else BTN_IDLE,
            cursor="" if locked else "hand2")

    def _follow_processing(self, index: int) -> None:
        if not self._pages_locked() or not (0 <= index < len(self.image_files)):
            return
        self._pending_follow_index = index
        if self.__dict__.get("_follow_timer") is None and hasattr(self, "after"):
            self._follow_timer = self.after(80, self._flush_follow_processing)
        elif not hasattr(self, "after"):
            self._flush_follow_processing()

    def _flush_follow_processing(self) -> None:
        self._follow_timer = None
        if not self._pages_locked():
            return
        index = self.__dict__.get("_pending_follow_index")
        if index is None or not (0 <= index < len(self.image_files)):
            return
        self.current_img_index = index
        self.load_preview_image(index)

    def load_preview_image(self, index, fast: bool = False, place_view=None):
        """Show page index. place_view() scrolls to the part wanted once the page has its size; a very large
        page is drawn only after that, so the screen is never painted with the wrong part (a blank flash)."""
        skip_table_sync = bool(self.__dict__.pop("_skip_next_table_sync", False))
        if not self.image_files:
            return
        self._cancel_overlay_debounce()
        self._cancel_tile_smooth_timer()
        self._overlay_render_key = None
        self._overlay_boxes_key = None
        self._overlay_active_idx = -1
        self._overlay_canvas_items = {}
        img_path = self.image_files[index]
        self.lbl_page.configure(text=f"{index + 1} / {len(self.image_files)}  ▾")

        try:
            img = self._load_preview_source(img_path)
            orig_w, orig_h = img.size

            self.img_canvas.update_idletasks()
            canvas_h = self.img_canvas.winfo_height()

            if not self.manual_zoom and canvas_h > 10 and orig_h > 0:
                self.zoom_percent = max(ZOOM_MIN, min(ZOOM_MAX, int((canvas_h - 20) / orig_h * 100)))
                self.update_zoom_buttons()

            new_w = max(10, int(orig_w * (self.zoom_percent / 100.0)))
            new_h = max(10, int(orig_h * (self.zoom_percent / 100.0)))

            resample = Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
            tiled = new_w * new_h > TILE_PIXELS
            self._tile = None
            if tiled:
                self._preview_base_pil, self.current_tk_img = None, ""
            else:
                self._preview_base_pil = img.resize((new_w, new_h), resample)
                self.current_tk_img = ImageTk.PhotoImage(self._preview_base_pil)
            self.img_canvas.delete("all")
            canvas_w = self.img_canvas.winfo_width()

            x_offset = (canvas_w - new_w) // 2 if canvas_w > new_w else 0
            y_offset = (canvas_h - new_h) // 2 if canvas_h > new_h else 0

            self._preview_canvas_img_id = self.img_canvas.create_image(
                x_offset, y_offset, anchor="nw", image=self.current_tk_img
            )
            self.preview_meta = {
                "orig_size": (orig_w, orig_h),
                "displayed_size": (new_w, new_h),
                "offset": (x_offset, y_offset),
            }
            if tiled:
                self.img_canvas.configure(scrollregion=(x_offset, y_offset, x_offset + new_w, y_offset + new_h))
            else:
                self.img_canvas.configure(scrollregion=self.img_canvas.bbox("all"))
            if place_view is not None:
                place_view()
            if tiled:
                self._render_tile(resample)

        except Exception:
            self.img_canvas.delete("all")
            self.img_canvas.create_text(
                max(220, self.img_canvas.winfo_width() // 2), max(250, self.img_canvas.winfo_height() // 2),
                text="Error loading image", fill=resolve_color(TEXT_MUTED), font=("Segoe UI", 12), tags="placeholder",
            )
            self.preview_meta = {}
            self._preview_base_pil = None
            self._preview_canvas_img_id = None

        self._clear_pending_crop_ui()

        self._sync_page_nav(index)
        if not fast:
            self._prefetch_adjacent_page(index)

        if self.is_edit_mode and not skip_table_sync:
            if not self.edit_rows:
                self.populate_edit_table(index)
            else:
                self.refresh_preview_overlay(scroll_to_selected=False)

    def _sync_overlay_toggle_button(self) -> None:
        btn = getattr(self, "btn_toggle_overlay", None)
        if btn is None:
            return
        try:
            is_on = bool(getattr(self, "show_box_overlay", True))
            if self.is_edit_mode and not getattr(self, "is_reocr_running", False):
                btn.configure(
                    state="normal",
                    fg_color=BTN_PRIMARY if is_on else BTN_IDLE,
                    hover_color=BTN_PR_HOVER if is_on else BTN_HOVER,
                    text_color=TEXT_ON_ACCENT if is_on else TEXT_MAIN,
                )
            else:
                btn.configure(state="disabled", fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MUTED)
        except (tk.TclError, AttributeError):
            pass

    def toggle_box_overlay(self) -> None:
        if not self.is_edit_mode or getattr(self, "is_reocr_running", False):
            return
        self.show_box_overlay = not bool(getattr(self, "show_box_overlay", True))
        self._sync_overlay_toggle_button()
        self.refresh_preview_overlay(scroll_to_selected=False)

    def _cancel_overlay_debounce(self) -> None:
        timer_id = self.__dict__.get("_overlay_debounce_id")
        if timer_id is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer_id)
            except (tk.TclError, AttributeError):
                pass
        self._overlay_debounce_id = None

    def _compute_overlay_render_key(
        self,
        displayed_size: tuple[int, int] | None,
        offset: tuple[float, float],
        items: list[dict],
        show_overlay: bool,
    ):
        if not show_overlay or not items or not displayed_size:
            return (False, None, (0.0, 0.0), ())
        box_entries = tuple(
            (idx, item.get("id", idx + 1), tuple(item["box_2d"]))
            for idx, item in enumerate(items)
            if item.get("box_2d") is not None
        )
        return (True, tuple(displayed_size), tuple(offset), box_entries)

    def _schedule_preview_overlay_refresh(self, scroll_to_selected: bool = False) -> None:
        if (
            self.__dict__.get("_preview_canvas_img_id") is None
            or "img_canvas" not in self.__dict__
        ):
            return
        self._cancel_overlay_debounce()
        if hasattr(self, "after"):
            self._overlay_debounce_id = self.after(
                OVERLAY_REFRESH_DEBOUNCE_MS,
                lambda: self.refresh_preview_overlay(scroll_to_selected=scroll_to_selected),
            )
        else:
            self.refresh_preview_overlay(scroll_to_selected=scroll_to_selected)

    def _apply_overlay_item_style(self, item_ids: tuple[int, int, int], selected: bool) -> None:
        canvas = self.img_canvas
        rect_id, badge_bg_id, badge_txt_id = item_ids
        outline = OVERLAY_SELECTED_COLOR if selected else OVERLAY_NORMAL_COLOR
        badge = OVERLAY_SELECTED_BADGE if selected else OVERLAY_NORMAL_BADGE
        width = 3 if selected else 2
        canvas.itemconfigure(rect_id, outline=outline, width=width)
        canvas.itemconfigure(badge_bg_id, fill=badge, outline=badge)
        if selected:
            canvas.tag_raise(rect_id)
            canvas.tag_raise(badge_bg_id)
            canvas.tag_raise(badge_txt_id)

    def refresh_preview_overlay(self, scroll_to_selected: bool = False) -> None:
        self._cancel_overlay_debounce()
        canvas = self.__dict__.get("img_canvas")
        canvas_img_id = self.__dict__.get("_preview_canvas_img_id")
        if canvas is None or canvas_img_id is None:
            return

        meta = getattr(self, "preview_meta", {}) or {}
        displayed_size = meta.get("displayed_size")
        offset = meta.get("offset", (0.0, 0.0))
        items = getattr(self, "ocr_results", {}).get(getattr(self, "current_img_index", 0), [])
        sel_idx = getattr(self, "selected_row_index", -1)
        show_overlay = bool(getattr(self, "is_edit_mode", False)) and bool(getattr(self, "show_box_overlay", True))
        active_idx = (
            sel_idx
            if show_overlay and 0 <= sel_idx < len(items) and items[sel_idx].get("box_2d") is not None
            else -1
        )

        boxes_key = self._compute_overlay_render_key(displayed_size, offset, items, show_overlay)
        prev_key = self.__dict__.get("_overlay_boxes_key")
        prev_active = self.__dict__.get("_overlay_active_idx", -1)
        canvas_items: dict[int, tuple[int, int, int]] = self.__dict__.get("_overlay_canvas_items") or {}

        if boxes_key != prev_key:
            try:
                canvas.delete(OVERLAY_TAG)
            except (tk.TclError, AttributeError):
                return
            canvas_items = {}
            if boxes_key[0] and displayed_size:
                off_x, off_y = offset
                disp_w, disp_h = displayed_size
                for idx, item in enumerate(items):
                    box_2d = item.get("box_2d")
                    if box_2d is None:
                        continue
                    rect = box_2d_to_display_rect(box_2d, (disp_w, disp_h), offset=(off_x, off_y))
                    if rect is None:
                        continue
                    x1, y1, x2, y2 = rect
                    selected = idx == active_idx
                    outline = OVERLAY_SELECTED_COLOR if selected else OVERLAY_NORMAL_COLOR
                    badge = OVERLAY_SELECTED_BADGE if selected else OVERLAY_NORMAL_BADGE
                    width = 3 if selected else 2
                    rect_id = canvas.create_rectangle(
                        x1, y1, x2, y2,
                        outline=outline,
                        width=width,
                        tags=(OVERLAY_TAG, f"box_rect_{idx}"),
                    )
                    label_text = str(item.get("id", idx + 1))
                    badge_w = max(16, len(label_text) * 7 + 8)
                    badge_h = 16
                    bx1 = max(off_x, min(off_x + disp_w - badge_w, x1))
                    by1 = y1 - badge_h if (y1 - badge_h) >= off_y else y1
                    badge_bg_id = canvas.create_rectangle(
                        bx1, by1, bx1 + badge_w, by1 + badge_h,
                        fill=badge,
                        outline=badge,
                        tags=(OVERLAY_TAG, f"box_badge_{idx}"),
                    )
                    badge_txt_id = canvas.create_text(
                        bx1 + badge_w / 2.0, by1 + badge_h / 2.0,
                        text=label_text,
                        fill="#FFFFFF",
                        font=(FONT_FAMILY_UI, 9, "bold"),
                        tags=(OVERLAY_TAG, f"box_label_{idx}"),
                    )
                    canvas_items[idx] = (rect_id, badge_bg_id, badge_txt_id)
                if active_idx in canvas_items:
                    self._apply_overlay_item_style(canvas_items[active_idx], selected=True)
            self._overlay_canvas_items = canvas_items
            self._overlay_boxes_key = boxes_key
            self._overlay_active_idx = active_idx
        elif active_idx != prev_active:
            try:
                if prev_active in canvas_items:
                    self._apply_overlay_item_style(canvas_items[prev_active], selected=False)
                if active_idx in canvas_items:
                    self._apply_overlay_item_style(canvas_items[active_idx], selected=True)
            except (tk.TclError, AttributeError):
                return
            self._overlay_active_idx = active_idx

        if scroll_to_selected and show_overlay and 0 <= sel_idx < len(items):
            self._scroll_preview_to_box(items[sel_idx].get("box_2d"))

    def _scroll_preview_to_box(self, box_2d) -> None:
        if box_2d is None or not hasattr(self, "img_canvas"):
            return
        meta = getattr(self, "preview_meta", {}) or {}
        rect = box_2d_to_display_rect(
            box_2d,
            meta.get("displayed_size", (0, 0)),
            meta.get("offset", (0, 0)),
        )
        if rect is None:
            return
        try:
            bbox = self._page_region()
            if not bbox:
                return
            total_w = bbox[2] - bbox[0]
            total_h = bbox[3] - bbox[1]
            view_w = self.img_canvas.winfo_width()
            view_h = self.img_canvas.winfo_height()
            x1, y1, x2, y2 = rect
            pad = 20.0

            if total_w > view_w and view_w > 0:
                vx0, vx1 = self.img_canvas.xview()
                vis_left = bbox[0] + vx0 * total_w
                vis_right = bbox[0] + vx1 * total_w
                if x1 < vis_left or x2 > vis_right:
                    target_x = max(0.0, (x1 + x2) / 2.0 - view_w / 2.0 - bbox[0])
                    self.img_canvas.xview_moveto(min(1.0, max(0.0, target_x / total_w)))

            if total_h > view_h and view_h > 0:
                vy0, vy1 = self.img_canvas.yview()
                vis_top = bbox[1] + vy0 * total_h
                vis_bottom = bbox[1] + vy1 * total_h
                if y1 < vis_top:
                    self.img_canvas.yview_moveto(min(1.0, max(0.0, (y1 - pad - bbox[1]) / total_h)))
                elif y2 > vis_bottom:
                    self.img_canvas.yview_moveto(min(1.0, max(0.0, (y2 + pad - view_h - bbox[1]) / total_h)))
        except (tk.TclError, AttributeError):
            pass

    def _on_canvas_primary_press(self, event) -> None:
        if getattr(self, "is_crop_mode", False):
            self._on_canvas_crop_press(event)
            return
        # Left button: a drag pans the image, a plain click selects the box under the cursor.
        self._pan_press_xy = (event.x, event.y)
        self._pan_dragging = False
        self.img_canvas.scan_mark(event.x, event.y)

    def _on_canvas_primary_motion(self, event) -> None:
        if getattr(self, "is_crop_mode", False):
            self._on_canvas_crop_motion(event)
            return
        start = self.__dict__.get("_pan_press_xy")
        if start is None:
            return
        if not self.__dict__.get("_pan_dragging"):
            if abs(event.x - start[0]) < PAN_DRAG_THRESHOLD and abs(event.y - start[1]) < PAN_DRAG_THRESHOLD:
                return
            self._pan_dragging = True
            try:
                self.img_canvas.configure(cursor="fleur")
            except (tk.TclError, AttributeError):
                pass
        self.img_canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_canvas_primary_release(self, event) -> None:
        if getattr(self, "is_crop_mode", False):
            self._on_canvas_crop_release(event)
            return
        dragged = bool(self.__dict__.get("_pan_dragging"))
        self._pan_press_xy = None
        self._pan_dragging = False
        if dragged:
            try:
                self.img_canvas.configure(cursor="")
            except (tk.TclError, AttributeError):
                pass
            return
        self._select_box_at(event)

    def _select_box_at(self, event) -> None:
        if (
            not getattr(self, "is_edit_mode", False)
            or not getattr(self, "show_box_overlay", True)
            or getattr(self, "is_reocr_running", False)
            or not self.image_files
        ):
            return
        meta = getattr(self, "preview_meta", {}) or {}
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        items = getattr(self, "ocr_results", {}).get(getattr(self, "current_img_index", 0), [])
        hit_idx = hit_test_box_2d(
            items,
            (cx, cy),
            meta.get("displayed_size", (0, 0)),
            meta.get("offset", (0, 0)),
        )
        if hit_idx >= 0 and hasattr(self, "select_row"):
            self.select_row(hit_idx, cursor_to_start=True)

    def go_to_page(self, index: int) -> None:
        """Show another page, saving the lines being edited first."""
        if getattr(self, "is_reocr_running", False) or self._pages_locked():
            return
        if not (0 <= index < len(self.image_files)) or index == self.current_img_index:
            return
        if self.is_edit_mode:
            self._flush_typing_snapshot()
            self.save_current_edit_text()
        self._cancel_wheel_and_smooth_timers()
        self.current_img_index = index
        self.manual_zoom = False
        if self.is_edit_mode:
            self._skip_next_table_sync = True
        try:
            self.load_preview_image(self.current_img_index)
        finally:
            self.__dict__.pop("_skip_next_table_sync", None)
        if self.is_edit_mode:
            self.populate_edit_table(self.current_img_index)

    def prev_image(self):
        self.go_to_page(self.current_img_index - 1)

    def next_image(self):
        self.go_to_page(self.current_img_index + 1)

    # ================================
    # KHOANH VÙNG REGION CROP OCR
    # ================================
    def _clear_pending_crop_ui(self) -> None:
        if getattr(self, "crop_rect_id", None) is not None and hasattr(self, "img_canvas"):
            try:
                self.img_canvas.delete(self.crop_rect_id)
            except (tk.TclError, AttributeError):
                pass
        for item in self.__dict__.get("pending_crop_items", []) or []:
            if hasattr(self, "img_canvas"):
                for key in ("rect_id", "badge_bg_id", "badge_text_id"):
                    cid = item.get(key)
                    if cid is not None:
                        try:
                            self.img_canvas.delete(cid)
                        except (tk.TclError, AttributeError):
                            pass
        self.pending_crop_items = []
        self.crop_rect_id = None
        self.crop_start_xy = None
        self.pending_crop_canvas_rect = None
        if hasattr(self, "frame_crop_confirm"):
            try:
                self.frame_crop_confirm.pack_forget()
            except (tk.TclError, AttributeError):
                pass
        self._unbind_crop_confirm_keys()

    def _bind_crop_confirm_keys(self) -> None:
        try:
            self.bind("<Return>", self._on_crop_confirm_return)
            self.bind("<Escape>", self._on_crop_cancel_escape)
            self.bind("<BackSpace>", self._on_crop_remove_last)
        except (tk.TclError, AttributeError):
            pass

    def _unbind_crop_confirm_keys(self) -> None:
        try:
            self.unbind("<Return>")
            self.unbind("<Escape>")
            self.unbind("<BackSpace>")
        except (tk.TclError, AttributeError):
            pass

    def _on_crop_confirm_return(self, event=None):
        items = self.__dict__.get("pending_crop_items") or []
        if (items or getattr(self, "pending_crop_canvas_rect", None) is not None) and self.is_edit_mode:
            self.confirm_crop_ocr()
            return "break"
        return None

    def _on_crop_cancel_escape(self, event=None):
        items = self.__dict__.get("pending_crop_items") or []
        if items or getattr(self, "pending_crop_canvas_rect", None) is not None or getattr(self, "is_crop_mode", False):
            self.cancel_crop_selection()
            return "break"
        return None

    def _on_crop_remove_last(self, event=None):
        items = self.__dict__.get("pending_crop_items") or []
        if not items or not getattr(self, "is_crop_mode", False):
            return None
        self.remove_pending_crop_at(len(items) - 1)
        return "break"

    def _on_canvas_right_press(self, event) -> None:
        if not getattr(self, "is_edit_mode", False) or not getattr(self, "is_crop_mode", False):
            return
        items = self.__dict__.get("pending_crop_items") or []
        if not items or not hasattr(self, "img_canvas"):
            return
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        for idx in range(len(items) - 1, -1, -1):
            x0, y0, x1, y1 = items[idx]["canvas_rect"]
            left, right = min(x0, x1), max(x0, x1)
            top, bottom = min(y0, y1), max(y0, y1)
            if left <= cx <= right and top <= cy <= bottom:
                self.remove_pending_crop_at(idx)
                return

    def remove_pending_crop_at(self, index: int) -> None:
        items = self.__dict__.get("pending_crop_items")
        if not items or not (0 <= index < len(items)):
            return
        removed = items.pop(index)
        if hasattr(self, "img_canvas"):
            for key in ("rect_id", "badge_bg_id", "badge_text_id"):
                cid = removed.get(key)
                if cid is not None:
                    try:
                        self.img_canvas.delete(cid)
                    except (tk.TclError, AttributeError):
                        pass
        self._renumber_pending_crops()
        self._sync_crop_confirm_bar()

    def _draw_crop_badge(self, rect: tuple[float, float, float, float], number: int) -> tuple[int, int]:
        x0, y0, x1, y1 = rect
        left = min(x0, x1)
        top = min(y0, y1)
        bg = self.img_canvas.create_rectangle(
            left,
            max(0.0, top - 20),
            left + 22,
            top,
            fill=resolve_color(BTN_PRIMARY),
            outline="",
        )
        txt = self.img_canvas.create_text(
            left + 11,
            max(10.0, top - 10),
            text=str(number),
            fill=resolve_color(TEXT_ON_ACCENT),
            font=(FONT_FAMILY_UI, 10, "bold"),
        )
        return bg, txt

    def _renumber_pending_crops(self) -> None:
        items = self.__dict__.get("pending_crop_items") or []
        for idx, item in enumerate(items, start=1):
            txt_id = item.get("badge_text_id")
            if txt_id is not None and hasattr(self, "img_canvas"):
                try:
                    self.img_canvas.itemconfigure(txt_id, text=str(idx))
                except (tk.TclError, AttributeError):
                    pass

    def _sync_crop_confirm_bar(self) -> None:
        items = self.__dict__.get("pending_crop_items") or []
        self.pending_crop_canvas_rect = items[-1]["canvas_rect"] if items else None
        count = len(items)
        if count <= 0:
            if hasattr(self, "frame_crop_confirm"):
                try:
                    self.frame_crop_confirm.pack_forget()
                except (tk.TclError, AttributeError):
                    pass
            self._unbind_crop_confirm_keys()
            return
        if hasattr(self, "lbl_crop_confirm"):
            self.lbl_crop_confirm.configure(
                text=f"Đã chọn {count} vùng" if count > 1 else "Vùng đã chọn"
            )
        if hasattr(self, "btn_confirm_crop"):
            self.btn_confirm_crop.configure(
                text=f"OCR {count} vùng" if count > 1 else "OCR vùng này"
            )
        if hasattr(self, "frame_crop_confirm") and hasattr(self, "canvas_frame"):
            try:
                self.frame_crop_confirm.pack(fill="x", padx=15, pady=(0, 12), after=self.canvas_frame)
            except (tk.TclError, AttributeError):
                pass
        self._bind_crop_confirm_keys()

    def toggle_crop_mode(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if self.is_crop_mode:
            self._exit_crop_mode()
        else:
            self.is_crop_mode = True
            self._clear_pending_crop_ui()
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT)

    def _exit_crop_mode(self) -> None:
        self.is_crop_mode = False
        self._clear_pending_crop_ui()
        if hasattr(self, "img_canvas"):
            try:
                self.img_canvas.configure(cursor="")
            except (tk.TclError, AttributeError):
                pass
        if hasattr(self, "btn_crop_ocr"):
            try:
                self.btn_crop_ocr.configure(fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN)
            except (tk.TclError, AttributeError):
                pass

    def _on_canvas_shift_press(self, event) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if not self.is_crop_mode:
            self.is_crop_mode = True
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT)
        self._on_canvas_crop_press(event)

    def _on_canvas_crop_press(self, event) -> None:
        if not self.is_edit_mode or not self.is_crop_mode or self.is_reocr_running or not self.image_files:
            return
        if getattr(self, "crop_rect_id", None) is not None and hasattr(self, "img_canvas"):
            try:
                self.img_canvas.delete(self.crop_rect_id)
            except (tk.TclError, AttributeError):
                pass
        self.crop_rect_id = None
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.crop_start_xy = (cx, cy)
        self.crop_rect_id = self.img_canvas.create_rectangle(
            cx, cy, cx, cy, outline=resolve_color(BTN_PRIMARY), width=2, dash=(4, 2)
        )

    def _on_canvas_crop_motion(self, event) -> None:
        if not self.is_crop_mode or self.crop_start_xy is None or self.crop_rect_id is None:
            return
        x0, y0 = self.crop_start_xy
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.img_canvas.coords(self.crop_rect_id, x0, y0, cx, cy)

    def _on_canvas_crop_release(self, event) -> None:
        if not self.is_crop_mode or self.crop_start_xy is None or self.crop_rect_id is None:
            return
        x0, y0 = self.crop_start_xy
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        rect_id = self.crop_rect_id
        self.crop_start_xy = None
        self.crop_rect_id = None
        rect = (x0, y0, cx, cy)
        meta = getattr(self, "preview_meta", {}) or {}
        crop_box = map_canvas_rect_to_image_box(
            rect,
            meta.get("offset", (0, 0)),
            meta.get("displayed_size", (0, 0)),
            meta.get("orig_size", (0, 0)),
        )
        if crop_box is None:
            try:
                self.img_canvas.delete(rect_id)
            except (tk.TclError, AttributeError):
                pass
            return
        if "pending_crop_items" not in self.__dict__ or self.pending_crop_items is None:
            self.pending_crop_items = []
        number = len(self.pending_crop_items) + 1
        badge_bg_id, badge_text_id = self._draw_crop_badge(rect, number)
        self.pending_crop_items.append(
            {
                "canvas_rect": rect,
                "rect_id": rect_id,
                "badge_bg_id": badge_bg_id,
                "badge_text_id": badge_text_id,
            }
        )
        self._sync_crop_confirm_bar()

    def cancel_crop_selection(self) -> None:
        self._exit_crop_mode()

    def confirm_crop_ocr(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running:
            return
        items = self.__dict__.get("pending_crop_items") or []
        rects = [it["canvas_rect"] for it in items] if items else (
            [self.pending_crop_canvas_rect] if getattr(self, "pending_crop_canvas_rect", None) is not None else []
        )
        if not rects:
            return
        meta = getattr(self, "preview_meta", {}) or {}
        crop_boxes: list[tuple[int, int, int, int]] = []
        for rect in rects:
            crop_box = map_canvas_rect_to_image_box(
                rect,
                meta.get("offset", (0, 0)),
                meta.get("displayed_size", (0, 0)),
                meta.get("orig_size", (0, 0)),
            )
            if crop_box is not None:
                crop_boxes.append(crop_box)
        if not crop_boxes:
            self._exit_crop_mode()
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=crop_boxes[0], crop_boxes=crop_boxes)
