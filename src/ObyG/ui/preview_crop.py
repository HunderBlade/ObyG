"""Image preview, zoom controls, page navigation, and Region OCR crop selection mixin."""

from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageOps, ImageTk

from ObyG.core.image_utils import (
    box_2d_to_display_rect,
    hit_test_box_2d,
    map_canvas_rect_to_image_box,
    render_boxes_overlay,
)
from ObyG.ui.theme import BG_PANEL, BTN_IDLE, BTN_PRIMARY, TEXT_MUTED

OVERLAY_REFRESH_DEBOUNCE_MS = 35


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
        self._cancel_overlay_debounce()
        self._overlay_render_key = None
        img_path = self.image_files[index]
        self.lbl_page.configure(text=f"{index + 1} / {len(self.image_files)}")

        try:
            with Image.open(img_path) as img:
                img = ImageOps.exif_transpose(img)
                orig_w, orig_h = img.size

                self.img_canvas.update_idletasks()
                canvas_h = self.img_canvas.winfo_height()

                if not self.manual_zoom and canvas_h > 10 and orig_h > 0:
                    self.zoom_percent = max(10, int((canvas_h - 20) / orig_h * 100))
                    self.update_zoom_buttons()

                new_w = max(10, int(orig_w * (self.zoom_percent / 100.0)))
                new_h = max(10, int(orig_h * (self.zoom_percent / 100.0)))

                img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                self._preview_base_pil = img_resized.convert("RGB")

            self.current_tk_img = ImageTk.PhotoImage(self._preview_base_pil)
            self.img_canvas.delete("all")
            canvas_w = self.img_canvas.winfo_width()

            x_offset = (canvas_w - new_w) // 2 if canvas_w > new_w else 0
            y_offset = (canvas_h - new_h) // 2 if canvas_h > new_h else 0

            self._preview_canvas_img_id = self.img_canvas.create_image(
                x_offset, y_offset, anchor="nw", image=self.current_tk_img
            )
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
            self._preview_base_pil = None
            self._preview_canvas_img_id = None

        self._clear_pending_crop_ui()

        self.btn_prev.configure(state="normal" if index > 0 else "disabled", fg_color=BTN_IDLE if index > 0 else BG_PANEL)
        self.btn_next.configure(state="normal" if index < len(self.image_files) - 1 else "disabled", fg_color=BTN_IDLE if index < len(self.image_files) - 1 else BG_PANEL)

        if self.is_edit_mode:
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
                btn.configure(state="normal", fg_color=BTN_PRIMARY if is_on else BTN_IDLE)
            else:
                btn.configure(state="disabled", fg_color=BTN_IDLE)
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
        base_pil: Image.Image,
        items: list[dict],
        selected_index: int,
        show_overlay: bool,
    ):
        if not show_overlay or not items:
            return (id(base_pil), False, -1, ())
        box_entries = tuple(
            (idx, item.get("id", idx + 1), tuple(item["box_2d"]))
            for idx, item in enumerate(items)
            if item.get("box_2d") is not None
        )
        active_idx = (
            selected_index
            if 0 <= selected_index < len(items) and items[selected_index].get("box_2d") is not None
            else -1
        )
        return (id(base_pil), True, active_idx, box_entries)

    def _schedule_preview_overlay_refresh(self, scroll_to_selected: bool = False) -> None:
        if (
            self.__dict__.get("_preview_base_pil") is None
            or self.__dict__.get("_preview_canvas_img_id") is None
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

    def refresh_preview_overlay(self, scroll_to_selected: bool = False) -> None:
        self._cancel_overlay_debounce()
        base_pil = self.__dict__.get("_preview_base_pil")
        canvas_img_id = self.__dict__.get("_preview_canvas_img_id")
        if base_pil is None or canvas_img_id is None or "img_canvas" not in self.__dict__:
            return

        items = getattr(self, "ocr_results", {}).get(getattr(self, "current_img_index", 0), [])
        sel_idx = getattr(self, "selected_row_index", -1)
        show_overlay = bool(getattr(self, "is_edit_mode", False)) and bool(getattr(self, "show_box_overlay", True))

        render_key = self._compute_overlay_render_key(base_pil, items, sel_idx, show_overlay)
        if render_key != self.__dict__.get("_overlay_render_key"):
            if show_overlay and items:
                rendered = render_boxes_overlay(base_pil, items, selected_index=sel_idx)
            else:
                rendered = base_pil

            try:
                self.current_tk_img = ImageTk.PhotoImage(rendered)
                self.img_canvas.itemconfigure(canvas_img_id, image=self.current_tk_img)
                self._overlay_render_key = render_key
            except (tk.TclError, AttributeError):
                return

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
            bbox = self.img_canvas.bbox("all")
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
