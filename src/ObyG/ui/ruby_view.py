"""Read view of the current page's lines with furigana drawn above the characters."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk

from ObyG.core.furigana import PageRuby, join_segments, layout_ruby, parse_segments, strip_ruby
from ObyG.ui.theme import BG_INPUT, BTN_HOVER, BTN_IDLE, BTN_PRIMARY, CORNER, TEXT_MAIN, TEXT_MUTED, menu_style

RUBY_FAMILY = "Yu Gothic UI"
BASE_SIZE, READING_SIZE, NUMBER_SIZE = 17, 10, 13
SELECTION_FILL = "#2f5f9e"


def selected_text(units: list, first: int, last: int, furigana: bool = True) -> str:
    """Text of units first..last (either order); each unit is (row, box, base, reading), one line per row."""
    rows: dict[int, list] = {}
    for row, _, base, reading in units[min(first, last):max(first, last) + 1]:
        rows.setdefault(row, []).append((base, reading if furigana else None))
    return "\n".join(join_segments(pieces) for pieces in rows.values())


def parse_has_ruby(text: str) -> bool:
    """True when the text carries at least one furigana annotation."""
    return any(reading is not None for _, reading in parse_segments(text))


class RubyViewMixin:
    """Mixin for the furigana view that can replace the edit table."""

    # Lines are edited as plain text; furigana is kept per page and written back only while this view is on.
    def _take_furigana(self, page: int, items: list, replace: bool = False) -> list:
        pages = self.__dict__.setdefault("page_ruby", {})
        if replace or page not in pages:
            pages[page] = PageRuby()
        return pages[page].take(items)

    def _with_furigana(self, page: int, items: list) -> list:
        store = self.__dict__.get("page_ruby", {}).get(page)
        return store.restore(items) if store else items

    def _export_results(self) -> dict:
        """What gets saved follows the furigana button or export setting: on writes 漢字《かんじ》, off writes plain text."""
        export_ruby = bool(self.__dict__.get("ruby_view_visible")) or (
            hasattr(self, "_export_furigana_selected") and bool(self._export_furigana_selected())
        )
        if export_ruby:
            return {page: self._with_furigana(page, items) for page, items in self.ocr_results.items()}
        return {
            page: [{**item, "text": strip_ruby(str(item.get("text", "")))} for item in items]
            for page, items in self.ocr_results.items()
        }

    def toggle_ruby_view(self) -> None:
        if not self.is_edit_mode or getattr(self, "is_reocr_running", False):
            return
        if self.__dict__.get("ruby_view_visible"):
            self._hide_ruby_view()
        else:
            self._show_ruby_view()

    def _show_ruby_view(self) -> None:
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if self.__dict__.get("ruby_frame") is None:
            self.ruby_frame = ctk.CTkFrame(self.frame_edit, fg_color=BG_INPUT, corner_radius=0)
            self.ruby_canvas = tk.Canvas(self.ruby_frame, bg=BG_INPUT, highlightthickness=0)
            bar = ctk.CTkScrollbar(self.ruby_frame, orientation="vertical", command=self.ruby_canvas.yview)
            self.ruby_canvas.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            self.ruby_canvas.pack(side="left", expand=True, fill="both")
            self.ruby_canvas.bind("<Configure>", lambda e: self.refresh_ruby_view())
            self.ruby_canvas.bind("<Button-1>", self._on_ruby_click)
            self.ruby_canvas.bind("<B1-Motion>", self._on_ruby_drag)
            self.ruby_canvas.bind("<Button-3>", self._on_ruby_menu)
            self.ruby_canvas.bind("<Control-c>", self.copy_ruby_selection)
            self.ruby_canvas.bind("<Control-C>", self.copy_ruby_selection)
            self.ruby_canvas.bind("<Control-a>", self.select_all_ruby)
            self.ruby_canvas.bind("<Control-A>", self.select_all_ruby)
            self.ruby_canvas.configure(cursor="xterm")
            self.ruby_canvas.bind("<Double-Button-1>", self._on_ruby_double_click)
            self.ruby_canvas.bind("<MouseWheel>", lambda e: self.ruby_canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
            self.ruby_canvas.configure(yscrollincrement=30)
        self.frame_header.pack_forget()
        self.scroll_list.pack_forget()
        self.ruby_frame.pack(expand=True, fill="both")
        self.ruby_view_visible = True
        self.btn_ruby.configure(fg_color=BTN_PRIMARY)
        self.ruby_canvas.focus_set()
        self.after(30, self.refresh_ruby_view)

    def _hide_ruby_view(self) -> None:
        if not self.__dict__.get("ruby_view_visible"):
            return
        self.ruby_view_visible = False
        self.ruby_frame.pack_forget()
        self.frame_header.pack(fill="x")
        self.scroll_list.pack(expand=True, fill="both")
        self.btn_ruby.configure(fg_color=BTN_IDLE)

    def refresh_ruby_view(self) -> None:
        if not self.__dict__.get("ruby_view_visible"):
            return
        canvas = self.ruby_canvas
        scale = float(ctk.ScalingTracker.get_widget_scaling(self))
        cached_fonts = self.__dict__.get("_ruby_font_cache")
        if cached_fonts is not None and cached_fonts[0] == scale:
            fonts = cached_fonts[1]
        else:
            fonts = {size: tkfont.Font(family=RUBY_FAMILY, size=-int(round(size * scale))) for size in (BASE_SIZE, READING_SIZE, NUMBER_SIZE)}
            self._ruby_font_cache = (scale, fonts)
        base, reading, number = fonts[BASE_SIZE], fonts[READING_SIZE], fonts[NUMBER_SIZE]
        self._ruby_fonts = fonts  # keep the Tk fonts alive while the canvas uses them
        canvas.delete("all")
        if self.__dict__.get("_ruby_page") != self.current_img_index:
            self._ruby_page, self._ruby_selection = self.current_img_index, None
        self._ruby_units = []
        width = max(200, canvas.winfo_width())
        left = int(56 * scale)
        base_h, reading_h, pad = base.metrics("linespace"), reading.metrics("linespace"), int(7 * scale)
        items = self._with_furigana(self.current_img_index, getattr(self, "ocr_results", {}).get(self.current_img_index, []))
        self._ruby_rows = []
        y = 0
        if items and not any(parse_has_ruby(str(item.get("text", ""))) for item in items):
            y = self._draw_missing_furigana_notice(canvas, width, pad, number, scale)
        for index, item in enumerate(items):
            lines = layout_ruby(str(item.get("text", "")), width - left - pad, base.measure, reading.measure)
            height = pad * 2 + len(lines) * (reading_h + base_h)
            selected = index == self.selected_row_index
            canvas.create_rectangle(0, y, width, y + height, width=0, fill=BTN_PRIMARY if selected else BG_INPUT)
            canvas.create_text(left // 2, y + pad + reading_h + base_h // 2, text=str(item.get("id", index + 1)), fill=TEXT_MAIN, font=number)
            line_y = y + pad
            for line in lines:
                for x, unit_width, chunk, ruby in line:
                    center = left + x + unit_width / 2
                    if ruby:
                        canvas.create_text(center, line_y, text=ruby, anchor="n", fill=TEXT_MUTED if not selected else TEXT_MAIN, font=reading, tags="rubytext")
                    canvas.create_text(center, line_y + reading_h, text=chunk, anchor="n", fill=TEXT_MAIN, font=base, tags="rubytext")
                    self._ruby_units.append((index, (left + x, line_y, left + x + unit_width, line_y + reading_h + base_h), chunk, ruby))
                line_y += reading_h + base_h
            canvas.create_line(0, y + height, width, y + height, fill=BTN_HOVER)
            self._ruby_rows.append((y, y + height))
            y += height
        canvas.configure(scrollregion=(0, 0, width, max(y, canvas.winfo_height())))
        self._paint_ruby_selection()

    def _draw_missing_furigana_notice(self, canvas, width: int, pad: int, font, scale: float) -> int:
        """Say why nothing small is drawn above the text, and offer to read this page again with furigana."""
        text = canvas.create_text(
            pad * 2, pad * 2, anchor="nw", width=width - pad * 4, fill=TEXT_MAIN, font=font,
            text="Trang này không có furigana nào (trang không in furigana, hoặc được OCR khi chưa bật \"Đánh số khung\").",
        )
        bottom = canvas.bbox(text)[3] + pad
        if getattr(self, "_ruby_button", None) is None or not self._ruby_button.winfo_exists():
            self._ruby_button = ctk.CTkButton(
                canvas, text="Re-OCR trang này kèm furigana", height=30, corner_radius=CORNER,
                fg_color=BTN_PRIMARY, hover_color=BTN_HOVER, text_color=TEXT_MAIN, command=self.reocr_with_furigana,
            )
        canvas.create_window(pad * 2, bottom, anchor="nw", window=self._ruby_button)
        return int(bottom + 30 * scale + pad * 2)

    def reocr_with_furigana(self) -> None:
        """Switch on the numbered boxes furigana needs, then read the current page again."""
        check = self.__dict__.get("check_use_marks")
        if check is not None:
            check.select()
        self.trigger_reocr_current_page()

    def _ruby_row_at(self, event) -> int:
        y = self.ruby_canvas.canvasy(event.y)
        for index, (top, bottom) in enumerate(self.__dict__.get("_ruby_rows", [])):
            if top <= y < bottom:
                return index
        return -1

    def _ruby_unit_at(self, event) -> int:
        """Index of the character (or annotated word) nearest to the pointer, -1 when there is none."""
        units = self.__dict__.get("_ruby_units", [])
        if not units:
            return -1
        x, y = self.ruby_canvas.canvasx(event.x), self.ruby_canvas.canvasy(event.y)

        def distance(i: int) -> tuple[float, float]:
            x1, y1, x2, y2 = units[i][1]
            return max(y1 - y, y - y2, 0.0), max(x1 - x, x - x2, 0.0)

        return min(range(len(units)), key=distance)

    def _on_ruby_click(self, event) -> None:
        self._ruby_anchor = (self._ruby_unit_at(event), event.x, event.y)
        self._ruby_selection = None
        index = self._ruby_row_at(event)
        if index >= 0:
            self.select_row(index, cursor_to_start=True)
        self.ruby_canvas.focus_set()
        self._paint_ruby_selection()

    def _on_ruby_drag(self, event) -> None:
        anchor, x, y = self.__dict__.get("_ruby_anchor", (-1, 0, 0))
        current = self._ruby_unit_at(event)
        if anchor < 0 or current < 0 or (current == anchor and abs(event.x - x) + abs(event.y - y) < 4):
            return
        self._ruby_selection = (anchor, current)
        self._paint_ruby_selection()

    def _paint_ruby_selection(self) -> None:
        canvas = self.ruby_canvas
        canvas.delete("selection")
        chosen = self.__dict__.get("_ruby_selection")
        if not chosen:
            return
        for _, box, _, _ in self.__dict__.get("_ruby_units", [])[min(chosen):max(chosen) + 1]:
            canvas.create_rectangle(*box, fill=SELECTION_FILL, width=0, tags="selection")
        canvas.tag_raise("rubytext")

    def select_all_ruby(self, _event=None) -> str:
        units = self.__dict__.get("_ruby_units", [])
        if units:
            self._ruby_selection = (0, len(units) - 1)
            self._paint_ruby_selection()
        return "break"

    def copy_ruby_selection(self, _event=None, furigana: bool = True) -> str:
        """Copy the highlighted text; without a highlight, the whole selected line."""
        units = self.__dict__.get("_ruby_units", [])
        chosen = self.__dict__.get("_ruby_selection")
        if not chosen:
            line = [i for i, unit in enumerate(units) if unit[0] == self.selected_row_index]
            chosen = (line[0], line[-1]) if line else None
        if chosen:
            self.clipboard_clear()
            self.clipboard_append(selected_text(units, chosen[0], chosen[1], furigana))
        return "break"

    def _on_ruby_menu(self, event) -> None:
        menu = tk.Menu(self, **menu_style(self))
        menu.add_command(label="Copy kèm furigana  (Ctrl+C)", command=self.copy_ruby_selection)
        menu.add_command(label="Copy chữ thuần", command=lambda: self.copy_ruby_selection(furigana=False))
        menu.add_separator()
        menu.add_command(label="Chọn tất cả  (Ctrl+A)", command=self.select_all_ruby)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_ruby_double_click(self, event) -> None:
        index = self._ruby_row_at(event)
        if index >= 0:
            self._hide_ruby_view()
            self.select_row(index, cursor_to_start=True)
