"""Read view of the current page's lines with furigana drawn above the characters."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk

from ObyG.core.config import DEFAULT_EDITOR_TEXT_SIZE
from ObyG.core.furigana import PageRuby, join_segments, parse_segments, strip_ruby
from ObyG.ui.dropdown import MenuAction, MenuSeparator, ModernPopupMenu
from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    ROW_SELECTED,
    RUBY_SELECTION_FILL,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    get_editor_size_metrics,
    resolve_color,
)

RUBY_FAMILY = "Yu Gothic UI"
READING_SIZE = 10
SELECTION_FILL = RUBY_SELECTION_FILL


def wrap_ruby_units(
    units: list[tuple[float, float, str, str]],
    max_width: float,
) -> list[tuple[int, float, float, str, str]]:
    """Wrap placed ruby units (x, width, chunk, ruby) across visual lines within max_width."""
    if max_width <= 0:
        return [(0, x, w, chunk, ruby) for x, w, chunk, ruby in units]
    wrapped: list[tuple[int, float, float, str, str]] = []
    line_idx = 0
    cur_x = 0.0
    for _x, w, chunk, ruby in units:
        if cur_x > 0.0 and cur_x + w > max_width:
            line_idx += 1
            cur_x = 0.0
        wrapped.append((line_idx, cur_x, w, chunk, ruby))
        cur_x += w
    return wrapped


def selected_text(units: list, first: int, last: int, furigana: bool = True) -> str:
    """Text of units first..last (either order); each unit is (row, box, base, reading), one line per row."""
    rows: dict[int, list] = {}
    for row, _, base, reading in units[min(first, last):max(first, last) + 1]:
        rows.setdefault(row, []).append((base, reading if furigana else None))
    return "\n".join(join_segments(pieces) for pieces in rows.values())


def place_units(text: str, measure) -> list[tuple[float, float, str, str | None]]:
    """(x, width, base, reading) of an annotated line. x comes from advancing per-unit widths
    without changing positions for ruby readings; plain stretches are split per character."""
    units: list[tuple[str, str | None]] = []
    for base, reading in parse_segments(text):
        units.extend([(base, reading)] if reading is not None else [(char, None) for char in base])
    placed: list[tuple[float, float, str, str | None]] = []
    width_cache: dict[str, float] = {}
    x = 0.0
    for base, reading in units:
        w = width_cache.get(base)
        if w is None:
            w = float(measure(base))
            width_cache[base] = w
        placed.append((x, w, base, reading))
        x += w
    return placed


def parse_has_ruby(text: str) -> bool:
    """True when the text carries at least one furigana annotation."""
    return any(reading is not None for _, reading in parse_segments(text))


def _clip_text_to_width(text: str, max_width: float, measure) -> str:
    """Return the longest prefix of text whose measured width fits within max_width."""
    if not text or max_width <= 0:
        return ""
    if measure(text) <= max_width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid]) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo]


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
        """What gets saved follows the export checkbox alone: the furigana view only changes what is shown."""
        if hasattr(self, "_export_furigana_selected") and self._export_furigana_selected():
            return {page: self._with_furigana(page, items) for page, items in self.ocr_results.items()}
        return {
            page: [{**item, "text": strip_ruby(str(item.get("text", "")))} for item in items]
            for page, items in self.ocr_results.items()
        }

    def _is_pure_vi_view(self) -> bool:
        if hasattr(self, "_is_translation_ui_enabled") and not self._is_translation_ui_enabled():
            return False
        mode = self.__dict__.get("translation_view_mode", "toggle")
        return mode == "toggle" and bool(self.__dict__.get("show_vi_in_toggle", False))

    def toggle_ruby_view(self) -> None:
        if (
            not self.is_edit_mode
            or getattr(self, "is_reocr_running", False)
            or getattr(self, "is_translating", False)
            or self._is_pure_vi_view()
        ):
            return
        if not self._page_has_ruby():
            status = self.__dict__.get("lbl_reocr_status")
            if status is not None:
                msg = "Trang này không có furigana"
                try:
                    status.configure(text=msg)
                    if hasattr(self, "after"):
                        self.after(
                            3000,
                            lambda s=status, m=msg: s.configure(text="")
                            if s.cget("text") == m
                            else None,
                        )
                except (tk.TclError, AttributeError):
                    pass
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        self.ruby_wanted = not self.__dict__.get("ruby_view_visible")
        self._sync_ruby_view()

    def _page_has_ruby(self) -> bool:
        items = self.__dict__.get("ocr_results", {}).get(self.__dict__.get("current_img_index"), [])
        return any(parse_has_ruby(str(item.get("text", "")))
                   for item in self._with_furigana(self.__dict__.get("current_img_index"), items))

    def _sync_ruby_view(self) -> None:
        """The chosen mode is remembered across pages; a page without furigana is shown in the table and
        its button greyed out, and the next page with furigana comes back in the furigana view."""
        button = self.__dict__.get("btn_ruby")
        if button is None:
            return
        pure_vi = self._is_pure_vi_view()
        if pure_vi:
            self._hide_ruby_view()
            try:
                button.pack_forget()
            except (tk.TclError, AttributeError):
                pass
            return
        try:
            if not button.winfo_ismapped():
                anchor = self.__dict__.get("lbl_reocr_status")
                if anchor is not None:
                    button.pack(side="left", padx=(0, 8), before=anchor)
                else:
                    button.pack(side="left", padx=(0, 8))
        except (tk.TclError, AttributeError):
            pass

        is_translating = bool(getattr(self, "is_translating", False))
        is_reocr = bool(getattr(self, "is_reocr_running", False))
        busy = not bool(self.__dict__.get("is_edit_mode")) or is_translating or is_reocr
        has_ruby = self._page_has_ruby()
        usable = (not busy) and has_ruby
        tip = self.__dict__.get("_tip_ruby")
        if tip is not None:
            if usable:
                tip.text = "Bật/tắt hiển thị furigana"
            elif is_translating:
                tip.text = "Đang dịch, tạm khóa hiển thị furigana"
            elif is_reocr:
                tip.text = "Đang OCR lại, tạm khóa hiển thị furigana"
            elif not has_ruby:
                tip.text = "Trang này không có furigana"
            else:
                tip.text = "Bật/tắt hiển thị furigana"
        wanted = bool(self.__dict__.get("ruby_wanted"))
        if not (usable and wanted):
            self._hide_ruby_view()
        elif self.__dict__.get("ruby_view_visible"):
            self.refresh_ruby_view()
        else:
            self._show_ruby_view()
        if busy:
            button.configure(state="disabled", fg_color=BG_PANEL, hover_color=BTN_HOVER, text_color=TEXT_MUTED)
        elif not has_ruby:
            button.configure(state="normal", fg_color=BG_PANEL, hover_color=BTN_HOVER, text_color=TEXT_MUTED)
        elif wanted:
            button.configure(state="normal", fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT)
        else:
            button.configure(state="normal", fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN)

    # The furigana view is a read-only picture of the edit table laid exactly over it: same header, rows,
    # fonts and scroll position, with the readings drawn into the strip every row keeps free above its text.
    def _show_ruby_view(self) -> None:
        table = self.scroll_list._parent_canvas
        if self.__dict__.get("ruby_canvas") is None:
            self.ruby_canvas = tk.Canvas(self.frame_edit, bg=resolve_color(BG_INPUT), highlightthickness=0, cursor="xterm")
            for sequence, handler in (
                ("<Configure>", self._on_ruby_configure),
                ("<Button-1>", self._on_ruby_click),
                ("<B1-Motion>", self._on_ruby_drag),
                ("<ButtonRelease-1>", self._on_ruby_release),
                ("<Motion>", self._on_ruby_motion),
                ("<Leave>", lambda e: self._hover_ruby_number(-1)),
                ("<Button-3>", self._on_ruby_menu),
                ("<Control-c>", self.copy_ruby_selection),
                ("<Control-C>", self.copy_ruby_selection),
                ("<Control-a>", self.select_all_ruby),
                ("<Control-A>", self.select_all_ruby),
                ("<Double-Button-1>", self._on_ruby_double_click),
                ("<Delete>", lambda e: self.delete_box()),
                ("<Up>", lambda e: self.navigate_edit_row(-1)),
                ("<Down>", lambda e: self.navigate_edit_row(1)),
                ("<MouseWheel>", self._on_ruby_wheel),
            ):
                self.ruby_canvas.bind(sequence, handler)
            table.configure(yscrollcommand=self._on_table_scrolled)
        self.ruby_view_visible = True
        self.ruby_canvas.delete("all")
        self.refresh_ruby_view()  # drawn before it appears, so the first frame is already the new one
        self.ruby_canvas.place(in_=table, x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(self.ruby_canvas)
        self.ruby_canvas.focus_set()

    def _on_ruby_configure(self, _event=None) -> None:
        if not self.__dict__.get("ruby_view_visible"):
            return
        timer = self.__dict__.get("_ruby_resize_timer")
        if timer is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer)
            except (tk.TclError, ValueError):
                pass
        if hasattr(self, "after"):
            self._ruby_resize_timer = self.after(50, self._flush_ruby_resize)

    def _flush_ruby_resize(self) -> None:
        self._ruby_resize_timer = None
        self.refresh_ruby_view()

    def _hide_ruby_view(self) -> None:
        if not self.__dict__.get("ruby_view_visible"):
            return
        timer = self.__dict__.get("_ruby_resize_timer")
        if timer is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer)
            except (tk.TclError, ValueError):
                pass
        self._ruby_resize_timer = None
        self.ruby_view_visible = False
        self.ruby_canvas.place_forget()
        self.ruby_canvas.delete("all")  # nothing old to flash the next time it is shown
        self.update_idletasks()
        self.btn_ruby.configure(fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN)

    def _on_ruby_wheel(self, event) -> str:
        delta = int(getattr(event, "delta", 0) or 0)
        if delta == 0:
            return "break"
        step = int(-delta / 6) or (-1 if delta > 0 else 1)
        self.scroll_list._parent_canvas.yview_scroll(step, "units")
        return "break"

    def _on_table_scrolled(self, first, last) -> None:
        self.scroll_list._scrollbar.set(first, last)
        if self.__dict__.get("ruby_view_visible") and self.__dict__.get("_ruby_scrolled") != (first, last):
            self._ruby_scrolled = (first, last)
            self.after_idle(self.refresh_ruby_view)

    def refresh_ruby_view(self) -> None:
        if not self.__dict__.get("ruby_view_visible") or self.__dict__.get("_ruby_drawing"):
            return
        self._ruby_drawing = True
        try:
            edit_rows = getattr(self, "edit_rows", [])
            if edit_rows and edit_rows[0]["frame"].winfo_height() <= 1:
                self.update_idletasks()  # rows rebuilt a moment ago have no geometry yet
            self._draw_ruby_rows()
        finally:
            self._ruby_drawing = False

    def _draw_ruby_rows(self) -> None:
        canvas = self.ruby_canvas
        scale = float(ctk.ScalingTracker.get_widget_scaling(self))
        reading_size = get_editor_size_metrics(getattr(self, "editor_text_size", DEFAULT_EDITOR_TEXT_SIZE))["reading_size"]
        font_key = (scale, reading_size)
        if self.__dict__.get("_ruby_font_key") != font_key or self.__dict__.get("_ruby_reading_font") is None:
            self._ruby_reading_font = tkfont.Font(family=RUBY_FAMILY, size=-int(round(reading_size * scale)))
            self._ruby_font_key = font_key
        reading_font = self._ruby_reading_font
        canvas.delete("all")
        if self.__dict__.get("_ruby_page") != self.current_img_index:
            self._ruby_page, self._ruby_selection = self.current_img_index, None
            self._ruby_select_all = False
        self._ruby_units = []
        self._ruby_rows: dict[int, tuple[float, float]] = {}
        self._ruby_numbers: dict[int, tuple[float, float, float, float]] = {}
        self._ruby_vi_boxes: list[tuple[int, tuple[float, float, float, float]]] = []
        self._ruby_jp_clips: dict[int, tuple[float, float]] = {}
        scrolled = self.scroll_list._parent_canvas.canvasy(0)
        raw_canvas_h = canvas.winfo_height()
        canvas_h = max(1, raw_canvas_h) if isinstance(raw_canvas_h, (int, float)) else 10_000
        color_row_selected = resolve_color(ROW_SELECTED)
        color_text_main = resolve_color(TEXT_MAIN)
        color_text_muted = resolve_color(TEXT_MUTED)
        ruby_line_h = int(canvas.tk.call("font", "metrics", reading_font, "-linespace"))
        font_metrics_cache: dict[str, int] = {}
        char_width_caches: dict[str, dict[str, float]] = {}
        items = self._with_furigana(self.current_img_index, getattr(self, "ocr_results", {}).get(self.current_img_index, []))
        for index, (item, row) in enumerate(zip(items, getattr(self, "edit_rows", []))):
            frame, label = row["frame"], row["lbl"]
            top = frame.winfo_y() - scrolled
            bottom = top + frame.winfo_height()
            if bottom < -40 or top > canvas_h + 40:
                continue
            jp_entry = row.get("jp_entry") or row["entry"]
            vi_entry = row.get("vi_entry")
            inner = jp_entry._entry
            # the widgets' own font descriptions: a Font object built from them rounds to another size
            base, number = inner.cget("font"), label._label.cget("font")
            fw_cache = char_width_caches.setdefault(str(base), {})

            def measure(text, font=base, cache=fw_cache):
                w = cache.get(text)
                if w is None:
                    w = int(canvas.tk.call("font", "measure", font, text))
                    cache[text] = w
                return w

            selected = index == self.selected_row_index
            if selected:
                canvas.create_rectangle(
                    frame.winfo_x(), top, frame.winfo_x() + frame.winfo_width(), bottom, width=0, fill=color_row_selected)
            canvas.create_text(
                frame.winfo_x() + label.winfo_x() + label.winfo_width() / 2, top + label.winfo_y() + label.winfo_height() / 2,
                text=label.cget("text"), fill=color_text_main, font=number, tags="number")
            x1, y1 = frame.winfo_x() + label.winfo_x(), top + label.winfo_y()
            self._ruby_numbers[index] = (x1, y1, x1 + label.winfo_width(), y1 + label.winfo_height())
            text = str(item.get("text", ""))
            plain = strip_ruby(text)
            jp_clip_left = frame.winfo_x() + jp_entry.winfo_x() + inner.winfo_x()
            jp_clip_right = jp_clip_left + inner.winfo_width()
            self._ruby_jp_clips[index] = (jp_clip_left, jp_clip_right)
            avail_jp_w = max(0.0, jp_clip_right - jp_clip_left - 2)
            base_line_h = font_metrics_cache.get(str(base))
            if base_line_h is None:
                base_line_h = int(canvas.tk.call("font", "metrics", base, "-linespace"))
                font_metrics_cache[str(base)] = base_line_h
            line_step = max(base_line_h + ruby_line_h, int(round(base_line_h * 1.4)))
            half = base_line_h / 2
            first_middle = top + jp_entry.winfo_y() + inner.winfo_y() + half + ruby_line_h * 0.65
            placed = place_units(text, measure)
            ruby_fill = color_text_main if selected else color_text_muted
            for line_idx, local_x, unit_width, chunk, ruby in wrap_ruby_units(placed, avail_jp_w):
                u_left = jp_clip_left + 1 + local_x
                u_right = u_left + unit_width
                middle = first_middle + line_idx * line_step
                u_top = middle - half - ruby_line_h
                u_bottom = middle + half
                canvas.create_text(u_left, middle, text=chunk, anchor="w", fill=color_text_main, font=base, tags="rubytext")
                if ruby:
                    canvas.create_text(
                        u_left + unit_width / 2, middle - half + 3 * scale, text=ruby, anchor="s",
                        fill=ruby_fill, font=reading_font, tags="rubytext")
                self._ruby_units.append((index, (u_left, u_top, u_right, u_bottom), chunk, ruby))

            if vi_entry is not None and vi_entry is not jp_entry:
                vi_inner = vi_entry._entry
                vi_clip_left = frame.winfo_x() + vi_entry.winfo_x() + vi_inner.winfo_x()
                vi_clip_right = vi_clip_left + vi_inner.winfo_width()
                vi_top = top + vi_entry.winfo_y()
                vi_bottom = vi_top + vi_entry.winfo_height()
                self._ruby_vi_boxes.append((index, (vi_clip_left, vi_top, vi_clip_right, vi_bottom)))
                vi_text = str(item.get("vi_text", ""))
                vi_font = vi_inner.cget("font")
                avail_w = max(40.0, vi_clip_right - vi_clip_left - 2)
                if vi_text:
                    vi_display = vi_text
                    try:
                        vi_fill = vi_inner.cget("fg") or resolve_color(TEXT_MAIN)
                    except (tk.TclError, AttributeError):
                        vi_fill = resolve_color(TEXT_MAIN)
                elif self.__dict__.get("translation_view_mode") == "interleaved":
                    vi_display = "Bản dịch tiếng Việt..."
                    vi_fill = resolve_color(TEXT_MUTED)
                else:
                    vi_display = ""
                    vi_fill = resolve_color(TEXT_MAIN)
                if vi_display:
                    canvas.create_text(
                        vi_clip_left + 1, vi_top + vi_inner.winfo_y() + 4, text=vi_display, anchor="nw",
                        width=avail_w, fill=vi_fill, font=vi_font, tags="rubyvi",
                    )

            self._ruby_rows[index] = (top, bottom)
        self._ruby_fonts = [reading_font]  # keep the Tk font alive while the canvas uses it
        self._paint_ruby_selection()
        self._hover_ruby_number(self.__dict__.get("_ruby_hover", -1))

    def _ruby_row_at(self, event) -> int:
        y = self.ruby_canvas.canvasy(event.y)
        rows = self.__dict__.get("_ruby_rows", {})
        it = rows.items() if isinstance(rows, dict) else enumerate(rows)
        for index, (top, bottom) in it:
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

    def _ruby_number_at(self, event) -> int:
        boxes = self.__dict__.get("_ruby_numbers", {})
        it = boxes.items() if isinstance(boxes, dict) else enumerate(boxes)
        for index, (x1, y1, x2, y2) in it:
            if x1 <= event.x < x2 and y1 <= event.y < y2:
                return index
        return -1

    def _ruby_vi_at(self, event) -> int:
        for row_index, (x1, y1, x2, y2) in self.__dict__.get("_ruby_vi_boxes", []):
            if x1 <= event.x < x2 and y1 <= event.y < y2:
                return row_index
        return -1

    def _hover_ruby_number(self, index: int, in_vi: bool = False) -> None:
        boxes = self.__dict__.get("_ruby_numbers", {})
        valid = index in boxes if isinstance(boxes, dict) else (0 <= index < len(boxes))
        self._ruby_hover = index if valid else -1
        canvas = self.ruby_canvas
        canvas.delete("hover")
        if self._ruby_hover >= 0:
            canvas.create_rectangle(*boxes[index], fill=resolve_color(BTN_HOVER), width=0, tags="hover")
            canvas.tag_raise("number")
        cursor = "hand2" if self._ruby_hover >= 0 else ("arrow" if in_vi else "xterm")
        canvas.configure(cursor=cursor)

    def _on_ruby_motion(self, event) -> None:
        index = self._ruby_number_at(event)
        in_vi = self._ruby_vi_at(event) >= 0 if index < 0 else False
        if index != self.__dict__.get("_ruby_hover", -1) or in_vi != self.__dict__.get("_ruby_hover_vi", False):
            self._ruby_hover_vi = in_vi
            self._hover_ruby_number(index, in_vi=in_vi)

    def _on_ruby_click(self, event) -> None:
        self._ruby_select_all = False
        number = self._ruby_number_at(event)
        self._ruby_dragged = self.edit_rows[number] if 0 <= number < len(self.edit_rows) else None
        if self._ruby_dragged is not None:
            self._on_drag_start(event, self._ruby_dragged)
            return
        if self._ruby_vi_at(event) >= 0:
            self._ruby_anchor = (-1, 0, 0)
            self._ruby_selection = None
            index = self._ruby_row_at(event)
            if index >= 0:
                self.select_row(index, cursor_to_start=True)
            self.ruby_canvas.focus_set()
            self._paint_ruby_selection()
            return
        self._ruby_anchor = (self._ruby_unit_at(event), event.x, event.y)
        self._ruby_selection = None
        index = self._ruby_row_at(event)
        if index >= 0:
            self.select_row(index, cursor_to_start=True)
        self.ruby_canvas.focus_set()
        self._paint_ruby_selection()

    def _on_ruby_drag(self, event) -> None:
        if self.__dict__.get("_ruby_dragged") is not None:
            self._on_drag_motion(event, self._ruby_dragged)
            self._paint_ruby_drop_line()
            return
        anchor, x, y = self.__dict__.get("_ruby_anchor", (-1, 0, 0))
        current = self._ruby_unit_at(event)
        if anchor < 0 or current < 0 or (current == anchor and abs(event.x - x) + abs(event.y - y) < 4):
            return
        self._ruby_select_all = False
        self._ruby_selection = (anchor, current)
        self._paint_ruby_selection()

    def _paint_ruby_drop_line(self) -> None:
        canvas, rows = self.ruby_canvas, self.__dict__.get("_ruby_rows", {})
        canvas.delete("drop")
        state = self.__dict__.get("_drag_state") or {}
        slot, source = state.get("target_slot", -1), state.get("source_idx", -1)
        if isinstance(rows, dict):
            total_rows = len(getattr(self, "edit_rows", []))
            if rows and 0 <= slot <= total_rows and slot not in (source, source + 1):
                if slot in rows:
                    y = rows[slot][0]
                elif slot == total_rows and (total_rows - 1) in rows:
                    y = rows[total_rows - 1][1]
                else:
                    return
                canvas.create_line(0, y, canvas.winfo_width(), y, fill=resolve_color(TEXT_MAIN), width=2, tags="drop")
        elif rows and 0 <= slot <= len(rows) and slot not in (source, source + 1):
            y = rows[slot][0] if slot < len(rows) else rows[-1][1]
            canvas.create_line(0, y, canvas.winfo_width(), y, fill=resolve_color(TEXT_MAIN), width=2, tags="drop")

    def _on_ruby_release(self, event) -> None:
        row, self._ruby_dragged = self.__dict__.get("_ruby_dragged"), None
        if row is None:
            return
        self.ruby_canvas.delete("drop")
        self._on_drag_release(event, row)
        self.ruby_canvas.focus_set()

    def _paint_ruby_selection(self) -> None:
        canvas = self.ruby_canvas
        canvas.delete("selection")
        chosen = self.__dict__.get("_ruby_selection")
        if not chosen:
            return
        clips = self.__dict__.get("_ruby_jp_clips", {})
        for row_idx, box, _, _ in self.__dict__.get("_ruby_units", [])[min(chosen):max(chosen) + 1]:
            x1, y1, x2, y2 = box
            clip = clips.get(row_idx)
            if clip is not None:
                c_left, c_right = clip
                x1 = max(x1, c_left)
                x2 = min(x2, c_right)
                if x2 <= x1:
                    continue
            canvas.create_rectangle(x1, y1, x2, y2, fill=resolve_color(SELECTION_FILL), width=0, tags="selection")
        canvas.tag_raise("rubytext")

    def select_all_ruby(self, _event=None) -> str:
        self._ruby_select_all = True
        units = self.__dict__.get("_ruby_units", [])
        if units:
            self._ruby_selection = (0, len(units) - 1)
            self._paint_ruby_selection()
        return "break"

    def copy_ruby_selection(self, _event=None, furigana: bool = True) -> str:
        """Copy the highlighted text; without a highlight, the whole selected line."""
        units = self.__dict__.get("_ruby_units", [])
        chosen = self.__dict__.get("_ruby_selection")
        if self.__dict__.get("_ruby_select_all"):
            items = self._with_furigana(
                self.current_img_index,
                getattr(self, "ocr_results", {}).get(self.current_img_index, []),
            )
            if items:
                full = "\n".join(
                    str(it.get("text", "")) if furigana else strip_ruby(str(it.get("text", "")))
                    for it in items
                )
                self.clipboard_clear()
                self.clipboard_append(full)
            return "break"
        if not chosen:
            line = [i for i, unit in enumerate(units) if unit[0] == self.selected_row_index]
            if line:
                chosen = (line[0], line[-1])
            else:
                items = self._with_furigana(
                    self.current_img_index,
                    getattr(self, "ocr_results", {}).get(self.current_img_index, []),
                )
                sel = getattr(self, "selected_row_index", -1)
                if 0 <= sel < len(items):
                    raw = str(items[sel].get("text", ""))
                    self.clipboard_clear()
                    self.clipboard_append(raw if furigana else strip_ruby(raw))
                return "break"
        if chosen:
            self.clipboard_clear()
            self.clipboard_append(selected_text(units, chosen[0], chosen[1], furigana))
        return "break"

    def _on_ruby_menu(self, event) -> None:
        entries = [
            MenuAction("Copy kèm furigana", shortcut="Ctrl+C", command=self.copy_ruby_selection),
            MenuAction("Copy chữ thuần", command=lambda: self.copy_ruby_selection(furigana=False)),
            MenuSeparator(),
            MenuAction("Chọn tất cả", shortcut="Ctrl+A", command=self.select_all_ruby),
        ]
        ModernPopupMenu(self, entries, min_width=220).show_at(event.x_root, event.y_root)

    def _on_ruby_double_click(self, event) -> None:
        index = self._ruby_row_at(event)
        if index >= 0 and self._ruby_number_at(event) < 0:
            vi_row = self._ruby_vi_at(event)
            self.selected_field = "vi_text" if vi_row == index else "text"
            self.ruby_wanted = False  # back to the table to edit this line
            self._sync_ruby_view()
            self.select_row(index, cursor_to_start=True)
