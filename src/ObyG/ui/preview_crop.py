"""Image preview, zoom controls, page navigation, and Region OCR crop selection mixin."""

from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageTk

from ObyG.core.image_utils import map_canvas_rect_to_image_box
from ObyG.ui.theme import BG_PANEL, BTN_IDLE, BTN_PRIMARY, TEXT_MUTED


class PreviewCropMixin:
    """Mixin for image preview canvas, zoom/page controls, and Region OCR crop selection."""

    # ================================
    # XỬ LÝ ẢNH & ZOOM TỰ ĐỘNG KHỚP
    # ================================
    def zoom_in(self):
        self.manual_zoom = True
        if self.zoom_percent < 200:
            self.zoom_percent += 10
            self.update_zoom_buttons()
            self.load_preview_image(self.current_img_index)

    def zoom_out(self):
        self.manual_zoom = True
        if self.zoom_percent > 10:
            self.zoom_percent -= 10
            self.update_zoom_buttons()
            self.load_preview_image(self.current_img_index)

    def update_zoom_buttons(self):
        self.lbl_zoom.configure(text=f"{self.zoom_percent}%")
        self.btn_zoom_in.configure(state="normal" if self.zoom_percent < 200 else "disabled")
        self.btn_zoom_out.configure(state="normal" if self.zoom_percent > 10 else "disabled")

    def load_preview_image(self, index):
        if not self.image_files:
            return
        img_path = self.image_files[index]
        self.lbl_page.configure(text=f"{index + 1} / {len(self.image_files)}")

        try:
            with Image.open(img_path) as img:
                orig_w, orig_h = img.size

                self.img_canvas.update_idletasks()
                canvas_h = self.img_canvas.winfo_height()

                if not self.manual_zoom and canvas_h > 10 and orig_h > 0:
                    self.zoom_percent = max(10, int((canvas_h - 20) / orig_h * 100))
                    self.update_zoom_buttons()

                new_w = max(10, int(orig_w * (self.zoom_percent / 100.0)))
                new_h = max(10, int(orig_h * (self.zoom_percent / 100.0)))

                img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            self.current_tk_img = ImageTk.PhotoImage(img_resized)
            self.img_canvas.delete("all")
            canvas_w = self.img_canvas.winfo_width()

            x_offset = (canvas_w - new_w) // 2 if canvas_w > new_w else 0
            y_offset = (canvas_h - new_h) // 2 if canvas_h > new_h else 0

            self.img_canvas.create_image(x_offset, y_offset, anchor="nw", image=self.current_tk_img)
            self.img_canvas.configure(scrollregion=self.img_canvas.bbox("all"))
            self.preview_meta = {
                "orig_size": (orig_w, orig_h),
                "displayed_size": (new_w, new_h),
                "offset": (x_offset, y_offset),
            }

        except Exception:
            self.img_canvas.delete("all")
            self.img_canvas.create_text(220, 250, text="Error loading image", fill=TEXT_MUTED, font=("Segoe UI", 12))
            self.preview_meta = {}

        self._clear_pending_crop_ui()

        self.btn_prev.configure(state="normal" if index > 0 else "disabled", fg_color=BTN_IDLE if index > 0 else BG_PANEL)
        self.btn_next.configure(state="normal" if index < len(self.image_files) - 1 else "disabled", fg_color=BTN_IDLE if index < len(self.image_files) - 1 else BG_PANEL)

        if self.is_edit_mode and not self.edit_rows:
            self.populate_edit_table(index)

    def prev_image(self):
        if getattr(self, "is_reocr_running", False):
            return
        if self.current_img_index > 0:
            if self.is_edit_mode:
                self._flush_typing_snapshot()
                self.save_current_edit_text()
            self.current_img_index -= 1
            self.manual_zoom = False
            self.load_preview_image(self.current_img_index)
            if self.is_edit_mode:
                self.populate_edit_table(self.current_img_index)

    def next_image(self):
        if getattr(self, "is_reocr_running", False):
            return
        if self.current_img_index < len(self.image_files) - 1:
            if self.is_edit_mode:
                self._flush_typing_snapshot()
                self.save_current_edit_text()
            self.current_img_index += 1
            self.manual_zoom = False
            self.load_preview_image(self.current_img_index)
            if self.is_edit_mode:
                self.populate_edit_table(self.current_img_index)

    # ================================
    # KHOANH VÙNG REGION CROP OCR
    # ================================
    def _clear_pending_crop_ui(self) -> None:
        if getattr(self, "crop_rect_id", None) is not None and hasattr(self, "img_canvas"):
            try:
                self.img_canvas.delete(self.crop_rect_id)
            except (tk.TclError, AttributeError):
                pass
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
        except (tk.TclError, AttributeError):
            pass

    def _unbind_crop_confirm_keys(self) -> None:
        try:
            self.unbind("<Return>")
            self.unbind("<Escape>")
        except (tk.TclError, AttributeError):
            pass

    def _on_crop_confirm_return(self, event=None):
        if getattr(self, "pending_crop_canvas_rect", None) is not None and self.is_edit_mode:
            self.confirm_crop_ocr()
            return "break"
        return None

    def _on_crop_cancel_escape(self, event=None):
        if getattr(self, "pending_crop_canvas_rect", None) is not None or getattr(self, "is_crop_mode", False):
            self.cancel_crop_selection()
            return "break"
        return None

    def toggle_crop_mode(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if self.is_crop_mode:
            self._exit_crop_mode()
        else:
            self.is_crop_mode = True
            self._clear_pending_crop_ui()
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY)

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
                self.btn_crop_ocr.configure(fg_color=BTN_IDLE)
            except (tk.TclError, AttributeError):
                pass

    def _on_canvas_shift_press(self, event) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if not self.is_crop_mode:
            self.is_crop_mode = True
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY)
        self._on_canvas_crop_press(event)

    def _on_canvas_crop_press(self, event) -> None:
        if not self.is_edit_mode or not self.is_crop_mode or self.is_reocr_running or not self.image_files:
            return
        self._clear_pending_crop_ui()
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.crop_start_xy = (cx, cy)
        self.crop_rect_id = self.img_canvas.create_rectangle(
            cx, cy, cx, cy, outline=BTN_PRIMARY, width=2, dash=(4, 2)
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
        self.crop_start_xy = None
        rect = (x0, y0, cx, cy)
        meta = getattr(self, "preview_meta", {}) or {}
        crop_box = map_canvas_rect_to_image_box(
            rect,
            meta.get("offset", (0, 0)),
            meta.get("displayed_size", (0, 0)),
            meta.get("orig_size", (0, 0)),
        )
        if crop_box is None:
            self._clear_pending_crop_ui()
            return
        self.pending_crop_canvas_rect = rect
        self.frame_crop_confirm.pack(fill="x", padx=15, pady=(0, 12), after=self.canvas_frame)
        self._bind_crop_confirm_keys()

    def cancel_crop_selection(self) -> None:
        self._exit_crop_mode()

    def confirm_crop_ocr(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or self.pending_crop_canvas_rect is None:
            return
        meta = getattr(self, "preview_meta", {}) or {}
        crop_box = map_canvas_rect_to_image_box(
            self.pending_crop_canvas_rect,
            meta.get("offset", (0, 0)),
            meta.get("displayed_size", (0, 0)),
            meta.get("orig_size", (0, 0)),
        )
        if crop_box is None:
            self._exit_crop_mode()
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=crop_box)
