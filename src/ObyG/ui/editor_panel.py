"""Post-OCR editor panel mixin: rows, Undo/Redo, typing debounce, drag-drop, merge/split, and shortcuts."""

from __future__ import annotations

import copy
import tkinter as tk
from typing import Iterable

import customtkinter as ctk

from ObyG.core.config import (
    DEFAULT_EDITOR_TEXT_SIZE,
    DEFAULT_TRANSLATION_VIEW_MODE,
    EDITOR_TEXT_SIZE_LABELS,
    EDITOR_TEXT_SIZES,
    PROMPT_MODE_MANGA_VI,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_NONE,
    TRANSLATION_VIEW_INTERLEAVED,
    TRANSLATION_VIEW_LABELS,
    TRANSLATION_VIEW_MODES,
    TRANSLATION_VIEW_SPLIT3,
    TRANSLATION_VIEW_TOGGLE,
    normalize_editor_text_size,
    normalize_prompt_mode,
    normalize_translation_mode,
    normalize_translation_view_mode,
)
from ObyG.core.export import has_any_translation
from ObyG.core.editor_state import (
    DRAG_THRESHOLD_PX,
    EDIT_TYPING_DEBOUNCE_MS,
    EditPageHistory,
    EditSnapshot,
    MOVE_DOWN_ICON,
    MOVE_UP_ICON,
    REDO_ICON,
    UNDO_ICON,
    compute_drop_slot_from_y,
    compute_next_selected_row,
    delete_edit_items,
    get_default_selected_row,
    is_multi_drop_noop,
    map_drop_slot_to_target_index,
    merge_edit_items,
    move_edit_item,
    move_edit_items,
    normalize_pasted_single_line,
    renumber_edit_items,
    reorder_edit_item,
    reorder_edit_items,
    split_edit_item_at_cursor,
)
from ObyG.ui.dialogs import HoverTip
from ObyG.ui.dropdown import MenuAction, ModernPopupMenu
from ObyG.ui.wrap_text import AutoWrapTextEntry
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
    EXPORT_CHOICES,
    FONT_BODY,
    FONT_BUTTON,
    FONT_BUTTON_BOLD,
    FONT_CAPTION,
    FONT_EDITOR,
    FONT_FAMILY_UI,
    FONT_SECTION,
    ROW_SELECTED,
    RUBY_STRIP,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    get_editor_size_metrics,
    resolve_color,
)


def _safe_attr(obj, name: str, default=None):
    """Read an attribute without triggering tk.Misc.__getattr__ recursion on uninitialized Tk shells."""
    if isinstance(obj, tk.Misc) and "tk" not in obj.__dict__:
        return obj.__dict__.get(name, default)
    return getattr(obj, name, default)


class EditorPanelMixin:
    """Mixin for Post-OCR line-by-line editing, history, drag-drop reorder, and keyboard navigation."""

    def setup_edit_panel(self):
        self.frame_edit = ctk.CTkFrame(self.panel_right, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)

        self.frame_toolbar = ctk.CTkFrame(self.frame_edit, fg_color="transparent", height=45)
        self.frame_toolbar.pack(fill="x", padx=12, pady=(12, 6))

        # Save / cancel get their own row so the narrower editor never clips them. It sits at the top:
        # on a scaled laptop screen the bottom of the window can fall behind the taskbar.
        self.frame_actions = ctk.CTkFrame(self.frame_edit, fg_color="transparent")
        self.frame_actions.pack(fill="x", padx=12, pady=(0, 8))

        self.btn_move_up = ctk.CTkButton(self.frame_toolbar, text=MOVE_UP_ICON, width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14, "bold"), command=self.move_box_up)
        self.btn_move_up.pack(side="left", padx=(0, 4))

        self.btn_move_down = ctk.CTkButton(self.frame_toolbar, text=MOVE_DOWN_ICON, width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14, "bold"), command=self.move_box_down)
        self.btn_move_down.pack(side="left", padx=(0, 6))

        self.btn_undo = ctk.CTkButton(self.frame_toolbar, text=UNDO_ICON, width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14, "bold"), command=self.undo_edit, state="disabled")
        self.btn_undo.pack(side="left", padx=(0, 4))

        self.btn_redo = ctk.CTkButton(self.frame_toolbar, text=REDO_ICON, width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14, "bold"), command=self.redo_edit, state="disabled")
        self.btn_redo.pack(side="left", padx=(0, 6))

        self.btn_add_box = ctk.CTkButton(self.frame_toolbar, text="+", width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14), command=self.add_box)
        self.btn_add_box.pack(side="left", padx=(0, 4))

        self.btn_del_box = ctk.CTkButton(self.frame_toolbar, text="🗑", width=30, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 14), command=self.delete_box)
        self.btn_del_box.pack(side="left", padx=(0, 6))

        self.btn_reset = ctk.CTkButton(self.frame_toolbar, text="↺ Đặt lại", width=74, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.reset_page_text)
        self.btn_reset.pack(side="left", padx=(0, 6))

        self.btn_reocr = ctk.CTkButton(self.frame_toolbar, text="Re-OCR", width=64, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.trigger_reocr_current_page)
        self.btn_reocr.pack(side="left", padx=(0, 2))
        self.btn_reocr.bind("<Button-3>", self.show_reocr_options_menu)

        self.btn_reocr_menu = ctk.CTkButton(self.frame_toolbar, text="▾", width=24, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_CAPTION, command=self.show_reocr_options_menu)
        self.btn_reocr_menu.pack(side="left", padx=(0, 6))

        self.btn_translate = ctk.CTkButton(self.frame_toolbar, text="Dịch", width=52, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=lambda: self.trigger_translate_in_edit_mode("untranslated"))
        self.btn_translate.pack(side="left", padx=(0, 2))
        self.btn_translate.bind("<Button-3>", self.show_translate_options_menu)

        self.btn_translate_menu = ctk.CTkButton(self.frame_toolbar, text="▾", width=24, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_CAPTION, command=self.show_translate_options_menu)
        self.btn_translate_menu.pack(side="left", padx=(0, 8))

        self.btn_ruby = ctk.CTkButton(self.frame_toolbar, text="ふりがな", width=70, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Yu Gothic UI", 12), command=self.toggle_ruby_view)
        self.btn_ruby.pack(side="left", padx=(0, 8))

        for button, hint in (
            (self.btn_move_up, "Đưa dòng đang chọn lên trên (Ctrl+↑)"),
            (self.btn_move_down, "Đưa dòng đang chọn xuống dưới (Ctrl+↓)"),
            (self.btn_undo, "Hoàn tác thao tác vừa làm (Ctrl+Z)"),
            (self.btn_redo, "Làm lại thao tác vừa hoàn tác (Ctrl+Y)"),
            (self.btn_add_box, "Thêm một dòng mới"),
            (self.btn_del_box, "Xóa dòng đang chọn (bấm số No. rồi nhấn Del)"),
            (self.btn_reset, "Khôi phục toàn bộ chữ gốc của trang này"),
            (self.btn_reocr, "Chạy lại OCR cho trang hiện tại"),
            (self.btn_reocr_menu, "Chọn model / mức suy luận cho Re-OCR"),
            (self.btn_translate, "Dịch các trang chưa dịch sang tiếng Việt"),
            (self.btn_translate_menu, "Tuỳ chọn dịch chương / dịch lại trang / chọn model"),
        ):
            HoverTip(button, hint)
        self._tip_ruby = HoverTip(self.btn_ruby, "Bật/tắt hiển thị furigana")

        self.lbl_reocr_status = ctk.CTkLabel(self.frame_toolbar, text="", font=(FONT_FAMILY_UI, 11, "italic"), text_color=TEXT_MUTED)
        self.lbl_reocr_status.pack(side="left", padx=(0, 6))

        self.btn_done = ctk.CTkButton(self.frame_actions, text="Lưu & Đóng", width=98, height=30, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_ON_ACCENT, font=FONT_BUTTON_BOLD, command=self.finish_editing)
        self.btn_done.pack(side="right")

        self.btn_save_draft = ctk.CTkButton(self.frame_actions, text="Lưu", width=62, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.save_draft_export)
        self.btn_save_draft.pack(side="right", padx=(0, 6))

        self.btn_cancel_edit = ctk.CTkButton(self.frame_actions, text="Hủy", width=58, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=FONT_BUTTON, command=self.cancel_editing)
        self.btn_cancel_edit.pack(side="right", padx=(0, 6))

        self.seg_export = ctk.CTkSegmentedButton(self.frame_actions, values=list(EXPORT_CHOICES), height=30, corner_radius=CORNER, fg_color=BG_INPUT, selected_color=ROW_SELECTED, selected_hover_color=BTN_HOVER, unselected_color=BG_INPUT, unselected_hover_color=BTN_IDLE, text_color=TEXT_MAIN, font=FONT_BODY, command=lambda _choice: self.save_settings())
        self.seg_export.set(EXPORT_CHOICES[0])
        self.seg_export.pack(side="left")
        HoverTip(
            self.seg_export,
            "Chọn định dạng file .txt khi lưu:\n"
            "• Xuất chữ thuần: chỉ lưu chữ gốc\n"
            "• Xuất kèm furigana: lưu dạng 漢字《かんじ》",
        )

        self.frame_trans_bar = ctk.CTkFrame(self.frame_edit, fg_color="transparent")
        self.frame_trans_bar.pack(fill="x", padx=12, pady=(0, 6))

        self.seg_trans_view = ctk.CTkSegmentedButton(
            self.frame_trans_bar,
            values=[TRANSLATION_VIEW_LABELS[m] for m in TRANSLATION_VIEW_MODES],
            height=28,
            corner_radius=CORNER,
            fg_color=BG_INPUT,
            selected_color=ROW_SELECTED,
            selected_hover_color=BTN_HOVER,
            unselected_color=BG_INPUT,
            unselected_hover_color=BTN_IDLE,
            text_color=TEXT_MAIN,
            font=FONT_BODY,
            command=self.on_translation_view_selected,
        )
        self.seg_trans_view.set(TRANSLATION_VIEW_LABELS[DEFAULT_TRANSLATION_VIEW_MODE])
        self.seg_trans_view.pack(side="left")
        HoverTip(self.seg_trans_view, "Chọn giao diện xem bản dịch: Đổi JP/VI, 3 cột, hoặc So le")

        self.btn_toggle_lang = ctk.CTkButton(
            self.frame_trans_bar,
            text="Hiện bản Việt",
            width=116,
            height=28,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_BUTTON,
            command=self.toggle_translation_language,
        )
        self.btn_toggle_lang.pack(side="left", padx=(8, 0))
        HoverTip(self.btn_toggle_lang, "Bật/tắt nhanh giữa bản Nhật và bản Việt (Ctrl+T)")

        self.frame_header = ctk.CTkFrame(self.frame_edit, fg_color=BTN_IDLE, corner_radius=0, height=30)
        self.frame_header.pack(fill="x")
        self.frame_header.grid_columnconfigure(1, weight=1)
        self.frame_header.grid_columnconfigure(3, weight=0)

        self.lbl_col_box = ctk.CTkLabel(self.frame_header, text="No.", font=FONT_SECTION, text_color=TEXT_MAIN, width=50)
        self.lbl_col_box.grid(row=0, column=0, padx=5, pady=3, sticky="w")

        self.lbl_col_text = ctk.CTkLabel(self.frame_header, text="Text", font=FONT_SECTION, text_color=TEXT_MAIN)
        self.lbl_col_text.grid(row=0, column=1, padx=5, pady=3, sticky="w")

        self.lbl_col_vi = ctk.CTkLabel(self.frame_header, text="Tiếng Việt", font=FONT_SECTION, text_color=TEXT_MAIN)

        self.seg_text_size = ctk.CTkSegmentedButton(
            self.frame_header,
            values=[EDITOR_TEXT_SIZE_LABELS[s] for s in EDITOR_TEXT_SIZES],
            height=22,
            corner_radius=CORNER,
            fg_color=BG_INPUT,
            selected_color=ROW_SELECTED,
            selected_hover_color=BTN_HOVER,
            unselected_color=BG_INPUT,
            unselected_hover_color=BTN_IDLE,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=self.on_editor_text_size_selected,
        )
        self.seg_text_size.set(EDITOR_TEXT_SIZE_LABELS[DEFAULT_EDITOR_TEXT_SIZE])
        self.seg_text_size.grid(row=0, column=3, padx=(6, 8), pady=3, sticky="e")
        HoverTip(self.seg_text_size, "Chỉnh kích thước chữ & dòng vùng danh sách (Nhỏ / Vừa / Lớn)")

        self.scroll_list = ctk.CTkScrollableFrame(self.frame_edit, fg_color=BG_INPUT, corner_radius=0, scrollbar_button_color=BORDER, scrollbar_button_hover_color=BTN_HOVER)
        self.scroll_list.pack(expand=True, fill="both", pady=(0, 0))

    def _trigger_entry_clipboard_action(self, entry, virtual_event: str) -> None:
        inner = getattr(entry, "_entry", None)
        if inner is None:
            return
        try:
            inner.focus_set()
        except tk.TclError:
            pass
        try:
            inner.event_generate(virtual_event)
        except tk.TclError:
            pass

    def show_context_menu(self, event, entry):
        entries = [
            MenuAction("Copy", shortcut="Ctrl+C", command=lambda: self._trigger_entry_clipboard_action(entry, "<<Copy>>")),
            MenuAction("Cut", shortcut="Ctrl+X", command=lambda: self._trigger_entry_clipboard_action(entry, "<<Cut>>")),
            MenuAction("Paste", shortcut="Ctrl+V", command=lambda: self._trigger_entry_clipboard_action(entry, "<<Paste>>")),
        ]
        ModernPopupMenu(self, entries, min_width=170).show_at(event.x_root, event.y_root)

    # ================================
    # LOGIC LỊCH SỬ UNDO / REDO & PHÍM TẮT EDIT MODE
    # ================================
    def _setup_edit_shortcuts(self) -> None:
        self._bind_edit_shortcuts_to_widget(self)

    def _bind_edit_shortcuts_to_widget(self, widget) -> None:
        # tk.Text handles/swallows Ctrl-Z/Y/Shift-Z/Up/Down internally, so bind those on cells too;
        # all other global shortcuts already bubble up to the root window (`widget is self`).
        widget.bind("<Control-z>", lambda e: self._on_shortcut_undo())
        widget.bind("<Control-Z>", lambda e: self._on_shortcut_undo())
        widget.bind("<Control-y>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Y>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Shift-Z>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Shift-z>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Up>", lambda e: self._on_shortcut_move_up())
        widget.bind("<Control-Down>", lambda e: self._on_shortcut_move_down())
        # tk.Text binds <Control-t> to tk::TextTranspose by default; intercept on cells too.
        widget.bind("<Control-t>", lambda e: self._on_shortcut_toggle_lang())
        widget.bind("<Control-T>", lambda e: self._on_shortcut_toggle_lang())
        if widget is not self:
            return
        widget.bind("<Control-Delete>", lambda e: self._on_shortcut_delete_box(e))
        widget.bind("<Control-KP_Delete>", lambda e: self._on_shortcut_delete_box(e))
        widget.bind("<Control-BackSpace>", lambda e: self._on_shortcut_delete_box(e))
        widget.bind("<Control-Left>", lambda e: self._on_shortcut_prev_page())
        widget.bind("<Control-Right>", lambda e: self._on_shortcut_next_page())
        widget.bind("<Control-s>", lambda e: self._on_shortcut_save_draft())
        widget.bind("<Control-S>", lambda e: self._on_shortcut_save_draft())
        widget.bind("<Control-Shift-S>", lambda e: self._on_shortcut_save_as())
        widget.bind("<Control-Shift-s>", lambda e: self._on_shortcut_save_as())
        widget.bind("<Escape>", lambda e: self._on_shortcut_escape())

    def _on_shortcut_escape(self):
        if not _safe_attr(self, "is_edit_mode", False):
            return None
        if len(EditorPanelMixin._get_selected_indices(self)) > 1:
            EditorPanelMixin._clear_multi_selection(self, keep_row=_safe_attr(self, "selected_row_index", -1))
            return "break"
        return None

    def _on_shortcut_undo(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        if getattr(self, "is_reocr_running", False):
            return "break"
        self.undo_edit()
        return "break"

    def _on_shortcut_redo(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        if getattr(self, "is_reocr_running", False):
            return "break"
        self.redo_edit()
        return "break"

    def _on_shortcut_move_up(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        if getattr(self, "is_reocr_running", False):
            return "break"
        self.move_box_up()
        return "break"

    def _on_shortcut_move_down(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        if getattr(self, "is_reocr_running", False):
            return "break"
        self.move_box_down()
        return "break"

    def _resolve_row_index_from_widget(self, widget) -> int | None:
        if widget is None:
            return None
        for i, row in enumerate(getattr(self, "edit_rows", [])):
            for key in ("entry", "jp_entry", "vi_entry"):
                entry = row.get(key)
                if entry is None:
                    continue
                inner = getattr(entry, "_entry", None)
                if (
                    widget is entry
                    or (inner is not None and widget is inner)
                    or widget == entry
                    or (inner is not None and widget == inner)
                ):
                    return i
        return None

    def _on_shortcut_delete_box(self, event=None, fallback_row=None):
        if not getattr(self, "is_edit_mode", False) or getattr(self, "is_reocr_running", False):
            return None
        resolved_idx = EditorPanelMixin._resolve_row_index_from_widget(self, getattr(event, "widget", None))
        if resolved_idx is None and hasattr(self, "focus_get"):
            try:
                resolved_idx = EditorPanelMixin._resolve_row_index_from_widget(self, self.focus_get())
            except (tk.TclError, AttributeError):
                resolved_idx = None
        if resolved_idx is None and fallback_row is not None:
            try:
                resolved_idx = getattr(self, "edit_rows", []).index(fallback_row)
            except ValueError:
                resolved_idx = None
        if resolved_idx is not None:
            self.selected_row_index = resolved_idx
        self.delete_box()
        return "break"

    def _on_shortcut_prev_page(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.prev_image()
        return "break"

    def _on_shortcut_next_page(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.next_image()
        return "break"

    def _on_shortcut_save_draft(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.save_draft_export(force_save_as=False)
        return "break"

    def _on_shortcut_save_as(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.save_draft_export(force_save_as=True)
        return "break"

    def _on_shortcut_toggle_lang(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        if not self._is_translation_ui_enabled():
            return "break"
        if getattr(self, "is_reocr_running", False) or getattr(self, "is_translating", False):
            return "break"
        self.toggle_translation_language()
        return "break"

    def _is_translation_ui_enabled(self) -> bool:
        if hasattr(self, "_get_effective_translation_mode"):
            return self._get_effective_translation_mode() != TRANSLATION_MODE_NONE
        prompt_combo = self.__dict__.get("combo_prompt_mode")
        if prompt_combo is not None and normalize_prompt_mode(prompt_combo.get()) == PROMPT_MODE_MANGA_VI:
            return False
        trans_combo = self.__dict__.get("combo_translation_mode")
        if trans_combo is not None:
            return normalize_translation_mode(trans_combo.get()) != TRANSLATION_MODE_NONE
        if "translation_mode" in self.__dict__:
            return normalize_translation_mode(self.__dict__["translation_mode"]) != TRANSLATION_MODE_NONE
        return True

    def _effective_translation_view_mode(self) -> str:
        if not self._is_translation_ui_enabled():
            return TRANSLATION_VIEW_TOGGLE
        return normalize_translation_view_mode(_safe_attr(self, "translation_view_mode", DEFAULT_TRANSLATION_VIEW_MODE))

    def _sync_translate_button_and_bar(self) -> None:
        enabled = self._is_translation_ui_enabled()
        bar = self.__dict__.get("frame_trans_bar")
        if bar is not None:
            try:
                if enabled:
                    if not bar.winfo_ismapped():
                        hdr = self.__dict__.get("frame_header")
                        if hdr is not None:
                            bar.pack(fill="x", padx=12, pady=(0, 6), before=hdr)
                        else:
                            bar.pack(fill="x", padx=12, pady=(0, 6))
                else:
                    bar.pack_forget()
            except (tk.TclError, AttributeError):
                pass

        btn_trans = self.__dict__.get("btn_translate")
        btn_menu = self.__dict__.get("btn_translate_menu")
        if not enabled:
            for w in (btn_trans, btn_menu):
                if w is not None:
                    try:
                        w.pack_forget()
                    except (tk.TclError, AttributeError):
                        pass
            return

        anchor = self.__dict__.get("btn_ruby")
        if anchor is None or not anchor.winfo_ismapped():
            anchor = self.__dict__.get("lbl_reocr_status")
        for w, pad in ((btn_trans, (0, 2)), (btn_menu, (0, 8))):
            if w is not None:
                try:
                    if not w.winfo_ismapped():
                        if anchor is not None:
                            w.pack(side="left", padx=pad, before=anchor)
                        else:
                            w.pack(side="left", padx=pad)
                except (tk.TclError, AttributeError):
                    pass

        if btn_trans is not None:
            has_trans = has_any_translation(self.__dict__.get("ocr_results", {}))
            try:
                if has_trans:
                    btn_trans.configure(
                        text="Dịch",
                        width=52,
                        fg_color=BTN_IDLE,
                        hover_color=BTN_HOVER,
                        text_color=TEXT_MAIN,
                        command=lambda: self.trigger_translate_in_edit_mode("untranslated"),
                    )
                else:
                    btn_trans.configure(
                        text="Dịch toàn bộ",
                        width=94,
                        fg_color=BTN_PRIMARY,
                        hover_color=BTN_PR_HOVER,
                        text_color=TEXT_ON_ACCENT,
                        command=lambda: self.trigger_translate_in_edit_mode("all"),
                    )
            except (tk.TclError, AttributeError):
                pass

    def _sync_translation_view_controls(self) -> None:
        self._sync_translate_button_and_bar()
        raw_mode = normalize_translation_view_mode(getattr(self, "translation_view_mode", DEFAULT_TRANSLATION_VIEW_MODE))
        self.translation_view_mode = raw_mode
        mode = self._effective_translation_view_mode()
        show_vi = bool(getattr(self, "show_vi_in_toggle", False)) and self._is_translation_ui_enabled()
        seg = getattr(self, "seg_trans_view", None)
        if seg is not None:
            try:
                seg.set(TRANSLATION_VIEW_LABELS[mode])
            except (tk.TclError, AttributeError):
                pass
        btn_toggle = getattr(self, "btn_toggle_lang", None)
        if btn_toggle is not None:
            try:
                if mode == TRANSLATION_VIEW_TOGGLE:
                    if not btn_toggle.winfo_ismapped():
                        btn_toggle.pack(side="left", padx=(8, 0))
                    btn_toggle.configure(text="Hiện bản Nhật" if show_vi else "Hiện bản Việt")
                else:
                    btn_toggle.pack_forget()
            except (tk.TclError, AttributeError):
                pass
        lbl_text = getattr(self, "lbl_col_text", None)
        lbl_vi = getattr(self, "lbl_col_vi", None)
        frame_hdr = getattr(self, "frame_header", None)
        if lbl_text is not None and frame_hdr is not None:
            try:
                if mode == TRANSLATION_VIEW_SPLIT3:
                    frame_hdr.grid_columnconfigure(1, weight=1)
                    frame_hdr.grid_columnconfigure(2, weight=1)
                    lbl_text.configure(text="Tiếng Nhật")
                    if lbl_vi is not None:
                        lbl_vi.configure(text="Tiếng Việt")
                        lbl_vi.grid(row=0, column=2, padx=5, pady=3, sticky="w")
                elif mode == TRANSLATION_VIEW_INTERLEAVED:
                    frame_hdr.grid_columnconfigure(1, weight=1)
                    frame_hdr.grid_columnconfigure(2, weight=0)
                    lbl_text.configure(text="Nhật / Việt")
                    if lbl_vi is not None:
                        lbl_vi.grid_forget()
                else:
                    frame_hdr.grid_columnconfigure(1, weight=1)
                    frame_hdr.grid_columnconfigure(2, weight=0)
                    lbl_text.configure(text="Tiếng Việt" if show_vi else "Text")
                    if lbl_vi is not None:
                        lbl_vi.grid_forget()
            except (tk.TclError, AttributeError):
                pass

    def _apply_translation_view_layout(self, repopulate: bool = True) -> None:
        raw_mode = normalize_translation_view_mode(getattr(self, "translation_view_mode", DEFAULT_TRANSLATION_VIEW_MODE))
        self.translation_view_mode = raw_mode
        mode = self._effective_translation_view_mode()
        if hasattr(self, "_apply_panel_split_layout"):
            self._apply_panel_split_layout()
        self._sync_translation_view_controls()
        if hasattr(self, "_sync_ruby_view"):
            self._sync_ruby_view()
        if repopulate and getattr(self, "is_edit_mode", False):
            prev_row = getattr(self, "selected_row_index", -1)
            self.populate_edit_table(self.current_img_index, select_default=False)
            if 0 <= prev_row < len(self.edit_rows):
                self.select_row(prev_row, cursor_to_start=False)

    def on_translation_view_selected(self, label: str) -> None:
        new_mode = normalize_translation_view_mode(label)
        if getattr(self, "is_edit_mode", False):
            self._flush_typing_snapshot()
            self.save_current_edit_text()
        self.translation_view_mode = new_mode
        if new_mode != TRANSLATION_VIEW_TOGGLE:
            self.selected_field = "vi_text" if getattr(self, "selected_field", "text") == "vi_text" else "text"
        else:
            self.selected_field = "vi_text" if getattr(self, "show_vi_in_toggle", False) else "text"
        self._apply_translation_view_layout(repopulate=True)
        if hasattr(self, "save_settings"):
            self.save_settings()

    def on_editor_text_size_selected(self, label: str) -> None:
        new_size = normalize_editor_text_size(label)
        current_size = normalize_editor_text_size(getattr(self, "editor_text_size", DEFAULT_EDITOR_TEXT_SIZE))
        if new_size == current_size:
            return
        if getattr(self, "is_edit_mode", False):
            self._flush_typing_snapshot()
            self.save_current_edit_text()
        self.editor_text_size = new_size
        seg_size = self.__dict__.get("seg_text_size")
        if seg_size is not None:
            try:
                seg_size.set(EDITOR_TEXT_SIZE_LABELS[new_size])
            except (tk.TclError, AttributeError):
                pass
        if getattr(self, "is_edit_mode", False):
            prev_row = getattr(self, "selected_row_index", -1)
            self.populate_edit_table(self.current_img_index, select_default=False)
            if 0 <= prev_row < len(getattr(self, "edit_rows", [])):
                self.select_row(prev_row, cursor_to_start=False)
            if self.__dict__.get("ruby_view_visible") and hasattr(self, "refresh_ruby_view"):
                self.refresh_ruby_view()
        if hasattr(self, "save_settings"):
            self.save_settings()

    def toggle_translation_language(self) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if getattr(self, "translation_view_mode", DEFAULT_TRANSLATION_VIEW_MODE) != TRANSLATION_VIEW_TOGGLE:
            self.translation_view_mode = TRANSLATION_VIEW_TOGGLE
            self.show_vi_in_toggle = True
            self.selected_field = "vi_text"
            self._apply_translation_view_layout(repopulate=True)
            if hasattr(self, "save_settings"):
                self.save_settings()
            return
        self.show_vi_in_toggle = not getattr(self, "show_vi_in_toggle", False)
        self.selected_field = "vi_text" if self.show_vi_in_toggle else "text"
        self._sync_translation_view_controls()
        items = self.ocr_results.get(self.current_img_index, [])
        for i, row in enumerate(self.edit_rows):
            if i < len(items):
                jp_txt = str(items[i].get("text", ""))
                vi_txt = str(items[i].get("vi_text", ""))
                self._write_row_texts(row, jp_txt, vi_txt)
                if self.show_vi_in_toggle:
                    row["jp_entry"] = None
                    row["vi_entry"] = row["entry"]
                else:
                    row["jp_entry"] = row["entry"]
                    row["vi_entry"] = None
        if hasattr(self, "_sync_ruby_view"):
            self._sync_ruby_view()
        if 0 <= getattr(self, "selected_row_index", -1) < len(self.edit_rows):
            self.select_row(self.selected_row_index, cursor_to_start=False)

    def _read_row_texts(self, row: dict) -> tuple[str, str]:
        jp_entry = row.get("jp_entry")
        vi_entry = row.get("vi_entry")
        if jp_entry is not None and vi_entry is not None:
            return jp_entry.get(), vi_entry.get()
        if _safe_attr(self, "show_vi_in_toggle", False) and self._effective_translation_view_mode() == TRANSLATION_VIEW_TOGGLE and self._is_translation_ui_enabled():
            return str(row.get("jp_text", "")), row["entry"].get()
        return row["entry"].get(), str(row.get("vi_text", ""))

    def _write_row_texts(self, row: dict, jp_text: str, vi_text: str) -> None:
        row["jp_text"] = jp_text
        row["vi_text"] = vi_text
        jp_entry = row.get("jp_entry")
        vi_entry = row.get("vi_entry")
        if jp_entry is not None and vi_entry is not None:
            if jp_entry.get() != jp_text:
                if hasattr(jp_entry, "set_text"):
                    jp_entry.set_text(jp_text)
                else:
                    jp_entry.delete(0, tk.END)
                    jp_entry.insert(0, jp_text)
            if vi_entry.get() != vi_text:
                if hasattr(vi_entry, "set_text"):
                    vi_entry.set_text(vi_text)
                else:
                    vi_entry.delete(0, tk.END)
                    vi_entry.insert(0, vi_text)
            return
        target_val = vi_text if (
            self._effective_translation_view_mode() == TRANSLATION_VIEW_TOGGLE
            and _safe_attr(self, "show_vi_in_toggle", False)
            and self._is_translation_ui_enabled()
        ) else jp_text
        entry = row["entry"]
        if entry.get() != target_val:
            if hasattr(entry, "set_text"):
                entry.set_text(target_val)
            else:
                entry.delete(0, tk.END)
                entry.insert(0, target_val)

    def _get_active_entry_for_row(self, row: dict, field: str | None = None):
        target_field = field or _safe_attr(self, "selected_field", "text")
        if target_field == "vi_text" and row.get("vi_entry") is not None:
            return row["vi_entry"]
        if row.get("jp_entry") is not None and target_field == "text":
            return row["jp_entry"]
        return row.get("entry")

    def _get_live_edit_items(self) -> list[dict]:
        stored_items = _safe_attr(self, "ocr_results", {}).get(_safe_attr(self, "current_img_index", 0), [])
        live_items: list[dict] = []
        for i, row in enumerate(self.edit_rows):
            raw_id = row.get("id")
            if raw_id is None and i < len(stored_items):
                raw_id = stored_items[i].get("id")
            try:
                item_id = int(raw_id) if raw_id is not None else i + 1
                if item_id <= 0:
                    item_id = i + 1
            except (TypeError, ValueError):
                item_id = i + 1
            jp_text, vi_text = EditorPanelMixin._read_row_texts(self, row)
            item_dict: dict = {"id": item_id, "text": jp_text}
            if vi_text:
                item_dict["vi_text"] = vi_text
            box_2d = row.get("box_2d")
            if box_2d is None and i < len(stored_items):
                box_2d = stored_items[i].get("box_2d")
            if box_2d is not None:
                item_dict["box_2d"] = list(box_2d)
            live_items.append(item_dict)
        return live_items

    def _get_current_cursor_pos(self) -> int:
        idx = self.__dict__.get("selected_row_index", -1)
        if not (0 <= idx < len(self.edit_rows)):
            return 0
        entry = EditorPanelMixin._get_active_entry_for_row(self, self.edit_rows[idx])
        inner = getattr(entry, "_entry", entry)
        try:
            return int(inner.index(tk.INSERT))
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return 0

    def _capture_current_snapshot(self) -> EditSnapshot:
        return EditSnapshot.from_items(
            self._get_live_edit_items(),
            selected_row=self.__dict__.get("selected_row_index", -1),
            cursor_pos=self._get_current_cursor_pos(),
            selected_field=self.__dict__.get("selected_field", "text"),
        )

    def _get_page_history(self, page_index: int) -> EditPageHistory:
        histories = getattr(self, "edit_histories", None)
        if histories is None:
            histories = {}
            self.edit_histories = histories
        history = histories.get(page_index)
        if history is None:
            history = EditPageHistory()
            items = self.ocr_results.get(page_index, [])
            default_row = get_default_selected_row(len(items))
            history.reset(EditSnapshot.from_items(items, selected_row=default_row, cursor_pos=0))
            histories[page_index] = history
        return history

    def _update_undo_redo_buttons(self) -> None:
        histories = getattr(self, "edit_histories", {})
        history = histories.get(getattr(self, "current_img_index", 0))
        can_undo = bool(history and history.can_undo)
        can_redo = bool(history and history.can_redo)
        if hasattr(self, "btn_undo") and self.btn_undo is not None:
            self.btn_undo.configure(state="normal" if can_undo else "disabled")
        if hasattr(self, "btn_redo") and self.btn_redo is not None:
            self.btn_redo.configure(state="normal" if can_redo else "disabled")

    def _cancel_typing_debounce(self) -> None:
        timer_id = getattr(self, "_typing_debounce_id", None)
        if timer_id is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer_id)
            except (tk.TclError, AttributeError):
                pass
        self._typing_debounce_id = None

    def _schedule_typing_snapshot(self, event=None) -> None:
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        keysym = getattr(event, "keysym", "") if event is not None else ""
        if keysym in {
            "Up", "Down", "Left", "Right", "Home", "End", "Prior", "Next",
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
            "Return", "KP_Enter", "Escape", "Tab",
        }:
            return
        self._cancel_typing_debounce()
        if hasattr(self, "after"):
            self._typing_debounce_id = self.after(EDIT_TYPING_DEBOUNCE_MS, self._flush_typing_snapshot)

    def _flush_typing_snapshot(self) -> None:
        self._cancel_typing_debounce()
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        snapshot = self._capture_current_snapshot()
        self.ocr_results[self.current_img_index] = snapshot.to_items()
        history = self._get_page_history(self.current_img_index)
        history.push(snapshot)
        self._update_undo_redo_buttons()

    def _record_structural_snapshot(self) -> None:
        self._renumber_rows()
        self._cancel_typing_debounce()
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        snapshot = self._capture_current_snapshot()
        self.ocr_results[self.current_img_index] = snapshot.to_items()
        history = self._get_page_history(self.current_img_index)
        history.push(snapshot)
        self._sync_ruby_view()  # the change may have brought or removed the page's furigana
        self._update_undo_redo_buttons()

    def _sync_edit_rows_in_place(self, items: list[dict]) -> None:
        """Reconcile existing edit_rows with items in-place without rebuilding unchanged rows."""
        common = min(len(self.edit_rows), len(items))
        for i in range(common):
            row = self.edit_rows[i]
            item = items[i]
            new_id = int(item["id"])
            if row.get("id") != new_id:
                row["id"] = new_id
                row["lbl"].configure(text=str(new_id))
            row["box_2d"] = list(item["box_2d"]) if item.get("box_2d") is not None else None
            self._set_row_bg(row, "transparent")
            self._write_row_texts(row, str(item.get("text", "")), str(item.get("vi_text", "")))

        while len(self.edit_rows) > len(items):
            removed = self.edit_rows.pop()
            removed["frame"].destroy()

        for i in range(common, len(items)):
            self.add_row_ui(i, items[i])

    def _apply_snapshot(self, snapshot: EditSnapshot) -> None:
        self._cancel_typing_debounce()
        self._restoring_snapshot = True
        try:
            new_items = snapshot.to_items()
            self.ocr_results[self.current_img_index] = new_items
            self.selected_row_index = -1
            self.selected_row_indices = set()
            self._selection_anchor_index = None
            self.selected_field = getattr(snapshot, "selected_field", "text")
            self._sync_edit_rows_in_place(new_items)
            self._get_page_history(self.current_img_index)
            if 0 <= snapshot.selected_row < len(self.edit_rows):
                self.select_row(snapshot.selected_row, cursor_pos=snapshot.cursor_pos)
            else:
                default_idx = get_default_selected_row(len(self.edit_rows))
                if default_idx >= 0:
                    self.select_row(default_idx, cursor_to_start=True)
                elif self.__dict__.get("is_edit_mode", False):
                    if hasattr(self, "refresh_preview_overlay"):
                        self.refresh_preview_overlay(scroll_to_selected=False)
                    if hasattr(self, "refresh_ruby_view"):
                        self.refresh_ruby_view()
        finally:
            self._restoring_snapshot = False
        self._sync_ruby_view()
        self._update_undo_redo_buttons()

    def undo_edit(self) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._flush_typing_snapshot()
        history = self._get_page_history(self.current_img_index)
        snapshot = history.undo()
        if snapshot is not None:
            self._apply_snapshot(snapshot)
        else:
            self._update_undo_redo_buttons()

    def redo_edit(self) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._cancel_typing_debounce()
        history = self._get_page_history(self.current_img_index)
        snapshot = history.redo()
        if snapshot is not None:
            self._apply_snapshot(snapshot)
        else:
            self._update_undo_redo_buttons()

    def _clear_edit_histories(self) -> None:
        self._cancel_typing_debounce()
        if hasattr(self, "edit_histories"):
            self.edit_histories.clear()
        else:
            self.edit_histories = {}
        self._drag_state = None
        self._update_undo_redo_buttons()

    # ================================
    # LOGIC BẢNG CHỈNH SỬA TEXT
    # ================================
    def populate_edit_table(self, index, select_default: bool = True):
        self._drag_indicator = None
        data_list = self.ocr_results.get(index, [])
        layout_key = (
            self._effective_translation_view_mode(),
            bool(getattr(self, "show_vi_in_toggle", False)) and self._is_translation_ui_enabled(),
            getattr(self, "editor_text_size", DEFAULT_EDITOR_TEXT_SIZE),
        )
        can_reuse = (
            bool(self.edit_rows)
            and self.__dict__.get("_edit_table_layout_key") == layout_key
            and len(data_list) > 0
        )

        self.selected_row_index = -1
        self.selected_row_indices = set()
        self._selection_anchor_index = None
        self._last_highlighted_indices = set()
        self._drag_state = None

        if can_reuse:
            reuse_count = min(len(self.edit_rows), len(data_list))
            for i in range(reuse_count):
                row = self.edit_rows[i]
                item = data_list[i]
                row["id"] = int(item["id"])
                row["box_2d"] = list(item["box_2d"]) if item.get("box_2d") is not None else None
                lbl = row.get("lbl")
                if lbl is not None:
                    try:
                        lbl.configure(text=str(item["id"]), fg_color="transparent", text_color=TEXT_MAIN)
                    except (tk.TclError, AttributeError):
                        pass
                self._write_row_texts(row, str(item.get("text", "")), str(item.get("vi_text", "")))
                EditorPanelMixin._set_row_bg(row, "transparent")
            if len(data_list) > reuse_count:
                for i in range(reuse_count, len(data_list)):
                    self.add_row_ui(i, data_list[i])
            elif len(self.edit_rows) > len(data_list):
                for row in self.edit_rows[len(data_list):]:
                    try:
                        row["frame"].destroy()
                    except (tk.TclError, AttributeError):
                        pass
                self.edit_rows = self.edit_rows[:len(data_list)]
            try:
                canvas = getattr(self.scroll_list, "_parent_canvas", None)
                if canvas is not None:
                    canvas.yview_moveto(0.0)
            except (tk.TclError, AttributeError):
                pass
        else:
            for widget in self.scroll_list.winfo_children():
                widget.destroy()
            self.edit_rows = []
            for i, item in enumerate(data_list):
                self.add_row_ui(i, item)
            self._edit_table_layout_key = layout_key

        self._get_page_history(index)
        self._sync_ruby_view()
        if select_default:
            default_idx = get_default_selected_row(len(self.edit_rows))
            if default_idx >= 0:
                self.select_row(default_idx, cursor_to_start=True)
            elif self.__dict__.get("is_edit_mode", False) and hasattr(self, "refresh_preview_overlay"):
                self.refresh_preview_overlay(scroll_to_selected=False)
        elif not self.edit_rows and self.__dict__.get("is_edit_mode", False) and hasattr(self, "refresh_preview_overlay"):
            self.refresh_preview_overlay(scroll_to_selected=False)
        self._update_undo_redo_buttons()

    def _handle_vertical_arrow(self, entry, delta: int):
        self.navigate_edit_row(delta)
        return "break"

    def _bind_row_entry_events(self, entry, row_data: dict, field: str) -> None:
        def on_focus(e, r=row_data, f=field):
            try:
                self.selected_field = f
                idx = self.edit_rows.index(r)
                if self.selected_row_index != idx:
                    self.select_row(idx, cursor_to_start=False)
                if entry.get() == "Text mới...":
                    entry.delete(0, tk.END)
            except ValueError:
                pass

        entry.bind("<FocusIn>", on_focus)
        entry.bind("<FocusOut>", lambda e: self._flush_typing_snapshot())
        entry.bind("<KeyRelease>", self._schedule_typing_snapshot)
        entry.bind("<Button-3>", lambda e, ent=entry: self.show_context_menu(e, ent))
        entry.bind(
            "<Button-1>",
            lambda e: (
                setattr(self, "_picked_row", None),
                self._clear_multi_selection(keep_row=None) if len(self._get_selected_indices()) > 1 else None,
            ),
            add="+",
        )
        entry.bind("<Up>", lambda e, ent=entry: self._handle_vertical_arrow(ent, -1))
        entry.bind("<Down>", lambda e, ent=entry: self._handle_vertical_arrow(ent, 1))
        entry.bind("<Return>", lambda e, r=row_data, f=field: self.split_box_at_cursor(r, field=f))
        entry.bind("<KP_Enter>", lambda e, r=row_data, f=field: self.split_box_at_cursor(r, field=f))
        entry.bind("<<Paste>>", lambda e, r=row_data, f=field: self.handle_paste_single_line(r, field=f))
        entry.bind("<BackSpace>", lambda e, r=row_data, f=field: self.handle_smart_merge_backspace(r, e, field=f))
        entry.bind("<Delete>", lambda e, r=row_data, f=field: self._on_delete_key(r, e, field=f))
        self._bind_edit_shortcuts_to_widget(entry)

    def add_row_ui(self, index, item, insert_at: int | None = None):
        row_frame = ctk.CTkFrame(self.scroll_list, fg_color="transparent", corner_radius=0)
        if insert_at is None or insert_at >= len(self.edit_rows):
            row_frame.pack(fill="x", pady=1)
        elif insert_at <= 0:
            row_frame.pack(fill="x", pady=1, before=self.edit_rows[0]["frame"])
        else:
            row_frame.pack(fill="x", pady=1, after=self.edit_rows[insert_at - 1]["frame"])

        mode = self._effective_translation_view_mode()
        show_vi = bool(getattr(self, "show_vi_in_toggle", False)) and self._is_translation_ui_enabled()
        jp_text = str(item.get("text", ""))
        vi_text = str(item.get("vi_text", ""))

        row_frame.grid_columnconfigure(1, weight=1)
        if mode == TRANSLATION_VIEW_SPLIT3:
            row_frame.grid_columnconfigure(2, weight=1)

        metrics = get_editor_size_metrics(getattr(self, "editor_text_size", DEFAULT_EDITOR_TEXT_SIZE))
        main_font = metrics["main_font"]
        vi_font = metrics["vi_font"]
        num_font = metrics["num_font"]
        ruby_strip = metrics["ruby_strip"]
        row_height = metrics["row_height"]
        vi_height = metrics["vi_height"]
        num_width = metrics["num_width"]

        lbl_num = ctk.CTkLabel(row_frame, text=str(item["id"]), font=num_font, text_color=TEXT_MAIN, width=num_width, anchor="center")
        lbl_num.grid(
            row=0,
            column=0,
            rowspan=2 if mode == TRANSLATION_VIEW_INTERLEAVED else 1,
            padx=(5, 5),
            pady=(ruby_strip, 1),
            sticky="ns",
        )

        jp_entry = None
        vi_entry = None
        if mode == TRANSLATION_VIEW_SPLIT3:
            jp_entry = AutoWrapTextEntry(row_frame, font=main_font, fg_color="transparent", border_width=0, text_color=TEXT_MAIN, height=row_height)
            jp_entry.grid(row=0, column=1, padx=(5, 4), pady=(ruby_strip, 1), sticky="ew")
            jp_entry.insert(0, jp_text)

            vi_entry = AutoWrapTextEntry(row_frame, font=main_font, fg_color="transparent", border_width=0, text_color=TEXT_MAIN, height=row_height)
            vi_entry.grid(row=0, column=2, padx=(4, 5), pady=(ruby_strip, 1), sticky="ew")
            vi_entry.insert(0, vi_text)
            primary_entry = jp_entry
        elif mode == TRANSLATION_VIEW_INTERLEAVED:
            jp_entry = AutoWrapTextEntry(row_frame, font=main_font, fg_color="transparent", border_width=0, text_color=TEXT_MAIN, height=max(24, row_height - 2))
            jp_entry.grid(row=0, column=1, padx=5, pady=(ruby_strip, 0), sticky="ew")
            jp_entry.insert(0, jp_text)

            vi_entry = AutoWrapTextEntry(row_frame, font=vi_font, fg_color="transparent", border_width=0, text_color=TEXT_MUTED, height=vi_height, placeholder_text="Bản dịch tiếng Việt...")
            vi_entry.grid(row=1, column=1, padx=5, pady=(0, 2), sticky="ew")
            if vi_text:
                vi_entry.insert(0, vi_text)
            primary_entry = jp_entry
        else:
            primary_entry = AutoWrapTextEntry(row_frame, font=main_font, fg_color="transparent", border_width=0, text_color=TEXT_MAIN, height=row_height)
            primary_entry.grid(row=0, column=1, padx=5, pady=(ruby_strip, 1), sticky="ew")
            primary_entry.insert(0, vi_text if show_vi else jp_text)
            if show_vi:
                vi_entry = primary_entry
            else:
                jp_entry = primary_entry

        row_data = {
            "id": int(item["id"]),
            "frame": row_frame,
            "lbl": lbl_num,
            "entry": primary_entry,
            "jp_entry": jp_entry,
            "vi_entry": vi_entry,
            "jp_text": jp_text,
            "vi_text": vi_text,
            "box_2d": list(item["box_2d"]) if item.get("box_2d") is not None else None,
        }
        if insert_at is None or insert_at >= len(self.edit_rows):
            self.edit_rows.append(row_data)
        else:
            self.edit_rows.insert(max(0, insert_at), row_data)

        def on_lbl_enter(e, lbl=lbl_num, r=row_data):
            if getattr(self, "_drag_state", None) and self._drag_state.get("active"):
                return
            try:
                selected = self._get_selected_indices()
                idx = self.edit_rows.index(r) if r in self.edit_rows else -1
                if len(selected) > 1 and idx in selected:
                    lbl.configure(cursor="hand2")
                else:
                    lbl.configure(cursor="hand2", fg_color=BTN_HOVER)
            except (tk.TclError, AttributeError):
                pass

        def on_lbl_leave(e, lbl=lbl_num, r=row_data):
            if getattr(self, "_drag_state", None) and self._drag_state.get("active"):
                return
            try:
                selected = self._get_selected_indices()
                idx = self.edit_rows.index(r) if r in self.edit_rows else -1
                if len(selected) > 1 and idx in selected:
                    lbl.configure(cursor="", fg_color=BTN_PRIMARY)
                else:
                    lbl.configure(cursor="", fg_color="transparent")
            except (tk.TclError, AttributeError):
                pass

        lbl_num.bind("<Enter>", on_lbl_enter)
        lbl_num.bind("<Leave>", on_lbl_leave)
        lbl_num.bind("<ButtonPress-1>", lambda e, r=row_data: self._on_drag_start(e, r))
        lbl_num.bind("<B1-Motion>", lambda e, r=row_data: self._on_drag_motion(e, r))
        lbl_num.bind("<ButtonRelease-1>", lambda e, r=row_data: self._on_drag_release(e, r))

        if jp_entry is not None and vi_entry is not None:
            self._bind_row_entry_events(jp_entry, row_data, "text")
            self._bind_row_entry_events(vi_entry, row_data, "vi_text")
        else:
            active_field = "vi_text" if (mode == TRANSLATION_VIEW_TOGGLE and show_vi) else "text"
            self._bind_row_entry_events(primary_entry, row_data, active_field)

    def _ensure_drag_indicator(self):
        indicator = getattr(self, "_drag_indicator", None)
        if indicator is not None:
            try:
                if not hasattr(indicator, "winfo_exists") or indicator.winfo_exists():
                    return indicator
            except (tk.TclError, AttributeError):
                pass
        scroll_list = getattr(self, "scroll_list", None)
        if scroll_list is None:
            return None
        try:
            indicator = tk.Frame(scroll_list, bg=resolve_color(BTN_PRIMARY), height=3, bd=0, highlightthickness=0)
            self._drag_indicator = indicator
            return indicator
        except (tk.TclError, AttributeError):
            return None

    def _compute_indicator_y(self, slot_index: int, local_bounds: list[tuple[int, int]]) -> int:
        if not local_bounds:
            return 0
        if slot_index <= 0:
            return max(0, local_bounds[0][0] - 1)
        if slot_index >= len(local_bounds):
            last_y, last_h = local_bounds[-1]
            return max(0, last_y + last_h - 1)
        prev_y, prev_h = local_bounds[slot_index - 1]
        next_y, _ = local_bounds[slot_index]
        return max(0, ((prev_y + prev_h) + next_y) // 2 - 1)

    def _show_drag_indicator(self, slot_index: int, local_bounds: list[tuple[int, int]]) -> None:
        indicator = self._ensure_drag_indicator()
        if indicator is None:
            return
        y_pos = self._compute_indicator_y(slot_index, local_bounds)
        try:
            indicator.place(x=0, y=y_pos, relwidth=1.0, height=3)
            indicator.lift()
        except (tk.TclError, AttributeError):
            pass

    def _hide_drag_indicator(self) -> None:
        indicator = getattr(self, "_drag_indicator", None)
        if indicator is None:
            return
        try:
            indicator.place_forget()
        except (tk.TclError, AttributeError):
            pass

    def _collect_drag_bounds(self) -> tuple[list[tuple[float, float]], list[tuple[int, int]]]:
        root_bounds: list[tuple[float, float]] = []
        local_bounds: list[tuple[int, int]] = []
        for row in self.edit_rows:
            frame = row["frame"]
            try:
                root_bounds.append((float(frame.winfo_rooty()), float(max(1, frame.winfo_height()))))
                local_bounds.append((int(frame.winfo_y()), int(max(1, frame.winfo_height()))))
            except (tk.TclError, AttributeError):
                pass
        return root_bounds, local_bounds

    def _get_selected_indices(self) -> list[int]:
        row_count = len(_safe_attr(self, "edit_rows", []))
        raw = _safe_attr(self, "selected_row_indices", None)
        if not raw:
            idx = _safe_attr(self, "selected_row_index", -1)
            return [idx] if 0 <= idx < row_count else []
        return sorted(i for i in raw if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < row_count)

    def _refresh_row_selection_visuals(self) -> None:
        edit_rows = _safe_attr(self, "edit_rows", [])
        selected = set(EditorPanelMixin._get_selected_indices(self))
        prev = self.__dict__.get("_last_highlighted_indices")
        multi = len(selected) > 1
        if prev is None or multi or len(prev) > 1:
            indices_to_update = range(len(edit_rows))
        else:
            indices_to_update = (prev | selected) & set(range(len(edit_rows)))
        for i in indices_to_update:
            row = edit_rows[i]
            is_sel = i in selected
            EditorPanelMixin._set_row_bg(row, ROW_SELECTED if is_sel else "transparent")
            lbl = row.get("lbl")
            if lbl is not None:
                try:
                    if multi and is_sel:
                        lbl.configure(fg_color=BTN_PRIMARY, text_color=TEXT_ON_ACCENT)
                    else:
                        lbl.configure(fg_color="transparent", text_color=TEXT_MAIN)
                except (tk.TclError, AttributeError):
                    pass
        self._last_highlighted_indices = set(selected)

    def _set_multi_selection(
        self,
        indices: Iterable[int],
        active_idx: int | None = None,
        anchor_idx: int | None = None,
    ) -> None:
        row_count = len(_safe_attr(self, "edit_rows", []))
        clean = sorted({int(i) for i in indices if 0 <= int(i) < row_count})
        self.selected_row_indices = set(clean)
        if active_idx is not None and 0 <= active_idx < row_count:
            self.selected_row_index = active_idx
        elif clean:
            self.selected_row_index = clean[0]
        else:
            self.selected_row_index = -1
        if anchor_idx is not None and 0 <= anchor_idx < row_count:
            self._selection_anchor_index = anchor_idx
        EditorPanelMixin._refresh_row_selection_visuals(self)
        if self.__dict__.get("is_edit_mode", False):
            if hasattr(self, "_schedule_preview_overlay_refresh"):
                self._schedule_preview_overlay_refresh(scroll_to_selected=False)
            elif hasattr(self, "refresh_preview_overlay"):
                self.refresh_preview_overlay(scroll_to_selected=False)

    def _clear_multi_selection(self, keep_row: int | None = None) -> None:
        row_count = len(_safe_attr(self, "edit_rows", []))
        if keep_row is not None and 0 <= keep_row < row_count:
            self.selected_row_indices = {keep_row}
            self.selected_row_index = keep_row
            self._selection_anchor_index = keep_row
        else:
            idx = _safe_attr(self, "selected_row_index", -1)
            self.selected_row_indices = {idx} if 0 <= idx < row_count else set()
        EditorPanelMixin._refresh_row_selection_visuals(self)

    def _on_drag_start(self, event, row_data) -> None:
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            self._drag_state = None
            return
        try:
            event_state = int(getattr(event, "state", 0))
        except (TypeError, ValueError):
            event_state = 0
        ctrl = bool(event_state & 0x0004)
        shift = bool(event_state & 0x0001)
        current_selected = set(EditorPanelMixin._get_selected_indices(self))
        if not ctrl and not shift and idx in current_selected and len(current_selected) > 1:
            drag_indices = sorted(current_selected)
        else:
            drag_indices = [idx]
        root_bounds, local_bounds = self._collect_drag_bounds()
        self._drag_state = {
            "source_idx": idx,
            "drag_indices": drag_indices,
            "ctrl": ctrl,
            "shift": shift,
            "start_y": int(getattr(event, "y_root", 0)),
            "active": False,
            "target_slot": -1,
            "root_bounds": root_bounds,
            "local_bounds": local_bounds,
        }

    def _on_drag_motion(self, event, row_data) -> None:
        state = _safe_attr(self, "_drag_state", None)
        if not state or len(self.edit_rows) < 2:
            return
        cur_y = int(getattr(event, "y_root", state["start_y"]))
        if not state["active"]:
            if abs(cur_y - int(state["start_y"])) < DRAG_THRESHOLD_PX:
                return
            state["active"] = True
        root_bounds = state.get("root_bounds") or []
        local_bounds = state.get("local_bounds") or []
        slot = compute_drop_slot_from_y(cur_y, root_bounds)
        if slot == state["target_slot"]:
            return
        state["target_slot"] = slot
        drag_indices = state.get("drag_indices") or [int(state["source_idx"])]
        if is_multi_drop_noop(drag_indices, slot, len(self.edit_rows)):
            self._hide_drag_indicator()
        else:
            self._show_drag_indicator(slot, local_bounds)

    def _on_drag_release(self, event, row_data) -> None:
        state = _safe_attr(self, "_drag_state", None)
        self._drag_state = None
        self._hide_drag_indicator()
        if not state:
            return
        source_idx = int(state["source_idx"])
        ctrl = bool(state.get("ctrl", False))
        shift = bool(state.get("shift", False))
        if not state["active"]:
            if not (0 <= source_idx < len(self.edit_rows)):
                return
            if ctrl:
                selected = set(EditorPanelMixin._get_selected_indices(self))
                if source_idx in selected:
                    selected.discard(source_idx)
                else:
                    selected.add(source_idx)
                active = source_idx if source_idx in selected else (min(selected) if selected else -1)
                EditorPanelMixin._set_multi_selection(self, selected, active_idx=active, anchor_idx=source_idx)
                self._picked_row = row_data if source_idx in selected else None
                return
            if shift:
                anchor = _safe_attr(self, "_selection_anchor_index", None)
                if anchor is None or not (0 <= anchor < len(self.edit_rows)):
                    cur = _safe_attr(self, "selected_row_index", -1)
                    anchor = cur if 0 <= cur < len(self.edit_rows) else source_idx
                lo, hi = min(anchor, source_idx), max(anchor, source_idx)
                EditorPanelMixin._set_multi_selection(self, range(lo, hi + 1), active_idx=source_idx, anchor_idx=anchor)
                self._picked_row = row_data
                return
            self._pick_row(source_idx)
            return
        target_slot = int(state.get("target_slot", -1))
        drag_indices = list(state.get("drag_indices") or [source_idx])
        if len(drag_indices) > 1:
            EditorPanelMixin.reorder_rows_to_slot(self, drag_indices, target_slot)
            return
        to_index = map_drop_slot_to_target_index(source_idx, target_slot, len(self.edit_rows))
        if 0 <= source_idx < len(self.edit_rows) and to_index != source_idx:
            self.reorder_row_to(source_idx, to_index)
        else:
            self._pick_row(source_idx)

    def _pick_row(self, index: int) -> None:
        """Select a row by its number: the cursor goes after its text, and Delete removes the whole row."""
        if not (0 <= index < len(self.edit_rows)):
            return
        row = self.edit_rows[index]
        self.select_row(index, cursor_pos=len(row["entry"].get()))
        self._picked_row = row

    def _row_is_picked(self, row_data) -> bool:
        if self.__dict__.get("_picked_row") is not row_data:
            return False
        entry = row_data["entry"]
        inner = getattr(entry, "_entry", entry)
        try:  # once the cursor has moved or text is highlighted, Delete edits the text again
            return not inner.selection_present() and inner.index(tk.INSERT) == len(entry.get())
        except (tk.TclError, AttributeError):
            return False

    def _on_delete_key(self, row_data, event=None, field: str | None = None):
        if len(EditorPanelMixin._get_selected_indices(self)) > 1 and not self.__dict__.get("is_reocr_running"):
            self.delete_box()
            return "break"
        if not self._row_is_picked(row_data) or self.__dict__.get("is_reocr_running"):
            if field is None:
                return self.handle_smart_merge_delete(row_data, event)
            return self.handle_smart_merge_delete(row_data, event, field=field)
        self.delete_picked_row()
        return "break"

    def delete_picked_row(self) -> None:
        """Delete the selected row and keep the one that takes its place picked, as the bin button does."""
        self.delete_box()
        self._pick_row(self.selected_row_index)

    def _renumber_rows(self) -> None:
        """No. is the place in the table: renumber after rows were added, removed or moved."""
        changed = False
        for number, item in enumerate(self.__dict__.get("ocr_results", {}).get(self.__dict__.get("current_img_index"), []), 1):
            item["id"] = number
        for number, row in enumerate(self.__dict__.get("edit_rows", []), 1):
            if row.get("id") != number:
                row["id"] = number
                row["lbl"].configure(text=str(number))
                changed = True
        if changed and self.__dict__.get("ruby_view_visible"):
            self.refresh_ruby_view()

    def _apply_reordered_items_to_rows(self, updated: list[dict]) -> None:
        self.ocr_results[self.current_img_index] = updated
        if len(self.edit_rows) == len(updated):
            for i, row in enumerate(self.edit_rows):
                row["id"] = int(updated[i]["id"])
                row["box_2d"] = list(updated[i]["box_2d"]) if updated[i].get("box_2d") is not None else None
                row["lbl"].configure(text=str(updated[i]["id"]))
                self._write_row_texts(row, str(updated[i].get("text", "")), str(updated[i].get("vi_text", "")))
        else:
            self.populate_edit_table(self.current_img_index, select_default=False)

    def reorder_row_to(self, from_index: int, to_index: int) -> None:
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        updated, new_idx = reorder_edit_item(data_list, from_index, to_index)
        if new_idx == from_index:
            return
        self._apply_reordered_items_to_rows(updated)
        self._pick_row(new_idx)
        self._record_structural_snapshot()

    def reorder_rows_to_slot(self, selected_indices: Iterable[int], slot_index: int) -> None:
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        clean_selected = sorted({int(i) for i in selected_indices if 0 <= int(i) < len(data_list)})
        if is_multi_drop_noop(clean_selected, slot_index, len(data_list)):
            return
        updated, new_indices = reorder_edit_items(data_list, clean_selected, slot_index)
        self._apply_reordered_items_to_rows(updated)
        if new_indices:
            self._set_multi_selection(new_indices, active_idx=new_indices[0], anchor_idx=new_indices[0])
            self._picked_row = self.edit_rows[new_indices[0]] if new_indices[0] < len(self.edit_rows) else None
        self._record_structural_snapshot()

    def _perform_smart_merge(self, target_index: int) -> None:
        self._flush_typing_snapshot()
        live_items = self._get_live_edit_items()
        if target_index < 0 or target_index + 1 >= len(live_items):
            return
        updated, merged_idx, cursor_pos = merge_edit_items(live_items, target_index)
        self.ocr_results[self.current_img_index] = updated
        if len(self.edit_rows) == len(live_items):
            target_row = self.edit_rows[target_index]
            target_row["id"] = int(updated[target_index]["id"])
            target_row["box_2d"] = (
                list(updated[target_index]["box_2d"])
                if updated[target_index].get("box_2d") is not None
                else None
            )
            self._write_row_texts(
                target_row,
                str(updated[target_index].get("text", "")),
                str(updated[target_index].get("vi_text", "")),
            )
            removed_row = self.edit_rows.pop(target_index + 1)
            removed_row["frame"].destroy()
            if self.selected_row_index == target_index + 1:
                self.selected_row_index = -1
            elif self.selected_row_index > target_index + 1:
                self.selected_row_index -= 1
        else:
            self.populate_edit_table(self.current_img_index, select_default=False)
        self.select_row(merged_idx, cursor_pos=cursor_pos)
        self._record_structural_snapshot()

    def handle_smart_merge_backspace(self, row_data, event=None, field: str | None = None):
        if event is not None:
            try:
                event_state = int(getattr(event, "state", 0))
            except (TypeError, ValueError):
                event_state = 0
            if event_state & 0x0004:
                return self._on_shortcut_delete_box(event, fallback_row=row_data)
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return None
        if idx <= 0:
            return None
        entry = EditorPanelMixin._get_active_entry_for_row(self, row_data, field=field)
        inner = getattr(entry, "_entry", entry)
        try:
            if inner.selection_present():
                return None
            cursor_pos = int(inner.index(tk.INSERT))
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return None
        if cursor_pos != 0:
            return None
        self._perform_smart_merge(idx - 1)
        return "break"

    def handle_smart_merge_delete(self, row_data, event=None, field: str | None = None):
        if event is not None:
            try:
                event_state = int(getattr(event, "state", 0))
            except (TypeError, ValueError):
                event_state = 0
            if event_state & 0x0004:
                return self._on_shortcut_delete_box(event, fallback_row=row_data)
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return None
        if idx >= len(self.edit_rows) - 1:
            return None
        entry = EditorPanelMixin._get_active_entry_for_row(self, row_data, field=field)
        inner = getattr(entry, "_entry", entry)
        try:
            if inner.selection_present():
                return None
            cursor_pos = int(inner.index(tk.INSERT))
            text_len = len(entry.get())
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return None
        if cursor_pos != text_len:
            return None
        self._perform_smart_merge(idx)
        return "break"

    def split_box_at_cursor(self, row_data, field: str | None = None):
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return "break"

        active_field = field or _safe_attr(self, "selected_field", "text")
        if active_field not in ("text", "vi_text"):
            active_field = "text"
        self.selected_field = active_field
        self._flush_typing_snapshot()
        entry = EditorPanelMixin._get_active_entry_for_row(self, row_data, field=active_field)
        raw_text = entry.get()
        cursor_pos = entry.index(tk.INSERT)
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        if idx >= len(data_list):
            return "break"

        if active_field == "vi_text":
            if raw_text:
                data_list[idx]["vi_text"] = raw_text
            else:
                data_list[idx].pop("vi_text", None)
        else:
            data_list[idx]["text"] = raw_text

        updated, new_idx = split_edit_item_at_cursor(data_list, idx, cursor_pos, field=active_field)
        self.ocr_results[self.current_img_index] = updated
        if len(self.edit_rows) + 1 == len(updated):
            EditorPanelMixin._write_row_texts(
                self,
                row_data,
                str(updated[idx].get("text", "")),
                str(updated[idx].get("vi_text", "")),
            )
            self.add_row_ui(new_idx, updated[new_idx], insert_at=new_idx)
        else:
            self.populate_edit_table(self.current_img_index, select_default=False)
        if 0 <= new_idx < len(self.edit_rows):
            self.select_row(new_idx, cursor_to_start=True)
        self._record_structural_snapshot()
        return "break"

    def handle_paste_single_line(self, row_data, field: str | None = None):
        try:
            pasted = self.clipboard_get()
        except tk.TclError:
            return "break"

        self._flush_typing_snapshot()
        cleaned = normalize_pasted_single_line(pasted)
        entry = EditorPanelMixin._get_active_entry_for_row(self, row_data, field=field)
        inner = getattr(entry, "_entry", entry)
        if inner.selection_present():
            inner.delete(tk.SEL_FIRST, tk.SEL_LAST)
        inner.insert(tk.INSERT, cleaned)
        self._record_structural_snapshot()
        return "break"

    def _focus_row_entry(self, entry, index: int, cursor_to_start: bool, cursor_pos: int | None = None) -> None:
        entry.focus_set()
        if cursor_pos is None and not cursor_to_start:
            return

        def _resolve_target_pos() -> int:
            if cursor_pos is None:
                return 0
            try:
                text_len = len(entry.get()) if hasattr(entry, "get") else cursor_pos
            except (tk.TclError, AttributeError):
                text_len = cursor_pos
            return max(0, min(int(cursor_pos), max(0, text_len)))

        def _apply_cursor_pos() -> None:
            inner = getattr(entry, "_entry", entry)
            target_pos = _resolve_target_pos()
            try:
                inner.selection_clear()
                inner.icursor(target_pos)
                if target_pos == 0:
                    inner.xview_moveto(0.0)
            except (tk.TclError, AttributeError):
                pass

        _apply_cursor_pos()

        def _deferred_apply() -> None:
            if getattr(self, "selected_row_index", -1) != index:
                return
            try:
                if hasattr(entry, "winfo_exists") and not entry.winfo_exists():
                    return
            except (tk.TclError, AttributeError):
                return
            _apply_cursor_pos()

        if hasattr(self, "after_idle"):
            self.after_idle(_deferred_apply)

    def _scroll_row_into_view(self, index: int) -> None:
        if not (0 <= index < len(self.edit_rows)):
            return
        try:
            canvas = getattr(self.scroll_list, "_parent_canvas", None)
            if canvas is None:
                return
            row_frame = self.edit_rows[index]["frame"]
            if row_frame.winfo_height() <= 1:
                self.scroll_list.update_idletasks()
            bbox = canvas.bbox("all")
            if not bbox:
                return
            total_height = bbox[3] - bbox[1]
            viewport_height = canvas.winfo_height()
            if total_height <= 0 or viewport_height <= 0 or total_height <= viewport_height:
                return

            row_top = row_frame.winfo_y()
            row_bottom = row_top + row_frame.winfo_height()
            top_frac, bottom_frac = canvas.yview()
            visible_top = top_frac * total_height
            visible_bottom = bottom_frac * total_height

            if row_top < visible_top:
                canvas.yview_moveto(max(0.0, row_top / total_height))
            elif row_bottom > visible_bottom:
                canvas.yview_moveto(min(1.0, max(0.0, (row_bottom - viewport_height) / total_height)))
        except (tk.TclError, AttributeError):
            pass

    @staticmethod
    def _set_row_bg(row: dict, bg_color) -> None:
        frame = row.get("frame")
        if frame is not None:
            frame.configure(fg_color=bg_color)
        seen: set[int] = set()
        for key in ("entry", "jp_entry", "vi_entry"):
            widget = row.get(key)
            if widget is not None and id(widget) not in seen:
                seen.add(id(widget))
                if hasattr(widget, "set_row_bg"):
                    widget.set_row_bg(bg_color)

    def select_row(self, index: int, cursor_to_start: bool = False, cursor_pos: int | None = None):
        self._picked_row = None
        if not (0 <= index < len(self.edit_rows)):
            self.selected_row_index = -1
            self.selected_row_indices = set()
            self._selection_anchor_index = None
            return

        self.selected_row_index = index
        self.selected_row_indices = {index}
        self._selection_anchor_index = index
        EditorPanelMixin._refresh_row_selection_visuals(self)
        target_entry = EditorPanelMixin._get_active_entry_for_row(self, self.edit_rows[index])

        if target_entry is not None:
            self._focus_row_entry(target_entry, index, cursor_to_start=cursor_to_start, cursor_pos=cursor_pos)
        if cursor_to_start or cursor_pos is not None:
            self._scroll_row_into_view(index)
        if self.__dict__.get("ruby_view_visible"):
            self.refresh_ruby_view()
            if self.__dict__.get("ruby_canvas") is not None:
                self.ruby_canvas.focus_set()  # keys must not edit the row hidden under the furigana view
        if self.__dict__.get("is_edit_mode", False):
            if hasattr(self, "_schedule_preview_overlay_refresh"):
                self._schedule_preview_overlay_refresh(scroll_to_selected=True)
            elif hasattr(self, "refresh_preview_overlay"):
                self.refresh_preview_overlay(scroll_to_selected=True)

    def navigate_edit_row(self, delta: int) -> str:
        next_idx = compute_next_selected_row(self.selected_row_index, len(self.edit_rows), delta)
        if next_idx >= 0 and next_idx != self.selected_row_index:
            self.select_row(next_idx, cursor_to_start=True)
        return "break"

    def save_current_edit_text(self):
        if not self.is_edit_mode:
            return
        data_list = self.ocr_results.get(self.current_img_index, [])
        for i, row in enumerate(self.edit_rows):
            if i < len(data_list):
                jp_text, vi_text = self._read_row_texts(row)
                data_list[i]["text"] = jp_text.strip()
                vi_clean = vi_text.strip()
                if vi_clean:
                    data_list[i]["vi_text"] = vi_clean
                else:
                    data_list[i].pop("vi_text", None)

    def _move_selected_box(self, direction: int):
        selected = EditorPanelMixin._get_selected_indices(self)
        if len(selected) > 1:
            self._flush_typing_snapshot()
            self.save_current_edit_text()
            data_list = self.ocr_results.get(self.current_img_index, [])
            updated, new_indices = move_edit_items(data_list, selected, direction)
            if new_indices == selected:
                return
            EditorPanelMixin._apply_reordered_items_to_rows(self, updated)
            EditorPanelMixin._set_multi_selection(self, new_indices, active_idx=new_indices[0], anchor_idx=new_indices[0])
            self._record_structural_snapshot()
            return

        idx = self.selected_row_index
        if idx < 0:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        updated, new_idx = move_edit_item(data_list, idx, direction)
        self.ocr_results[self.current_img_index] = updated
        if new_idx == idx:
            return

        for pos in (idx, new_idx):
            self.edit_rows[pos]["id"] = int(updated[pos]["id"])
            self.edit_rows[pos]["box_2d"] = list(updated[pos]["box_2d"]) if updated[pos].get("box_2d") is not None else None
            self.edit_rows[pos]["lbl"].configure(text=str(updated[pos]["id"]))
            self._write_row_texts(
                self.edit_rows[pos],
                str(updated[pos].get("text", "")),
                str(updated[pos].get("vi_text", "")),
            )

        self.select_row(new_idx, cursor_to_start=True)
        self._record_structural_snapshot()

    def move_box_up(self):
        self._move_selected_box(-1)

    def move_box_down(self):
        self._move_selected_box(1)

    def add_box(self):
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        new_item = {"id": len(data_list) + 1, "text": "Text mới..."}

        insert_idx = len(data_list)
        if self.selected_row_index >= 0:
            insert_idx = self.selected_row_index + 1

        data_list.insert(insert_idx, new_item)
        self.ocr_results[self.current_img_index] = data_list
        if len(self.edit_rows) + 1 == len(data_list):
            self.add_row_ui(insert_idx, new_item, insert_at=insert_idx)
        else:
            self.populate_edit_table(self.current_img_index, select_default=False)
        self.select_row(insert_idx, cursor_to_start=True)
        self._record_structural_snapshot()

    def delete_box(self):
        selected = EditorPanelMixin._get_selected_indices(self)
        if len(selected) > 1:
            self._flush_typing_snapshot()
            self.save_current_edit_text()
            data_list = self.ocr_results.get(self.current_img_index, [])
            updated, next_idx = delete_edit_items(data_list, selected)
            for idx in reversed(selected):
                if 0 <= idx < len(self.edit_rows):
                    self.edit_rows[idx]["frame"].destroy()
                    self.edit_rows.pop(idx)
            self.ocr_results[self.current_img_index] = updated
            if len(self.edit_rows) == len(updated):
                self._renumber_rows()
            else:
                self.populate_edit_table(self.current_img_index, select_default=False)
            self.selected_row_indices = set()
            self._selection_anchor_index = None
            if 0 <= next_idx < len(self.edit_rows):
                self.select_row(next_idx, cursor_to_start=True)
            else:
                self.selected_row_index = -1
                if self.__dict__.get("is_edit_mode", False):
                    if hasattr(self, "refresh_preview_overlay"):
                        self.refresh_preview_overlay(scroll_to_selected=False)
                    if hasattr(self, "refresh_ruby_view"):
                        self.refresh_ruby_view()
            self._record_structural_snapshot()
            return

        idx = self.selected_row_index
        if 0 <= idx < len(self.edit_rows):
            self._flush_typing_snapshot()
            self.edit_rows[idx]["frame"].destroy()
            self.edit_rows.pop(idx)

            data_list = self.ocr_results[self.current_img_index]
            data_list.pop(idx)
            self.save_current_edit_text()
            self.ocr_results[self.current_img_index] = data_list

            if self.edit_rows:
                new_idx = min(idx, len(self.edit_rows) - 1)
                self.select_row(new_idx, cursor_to_start=True)
            else:
                self.selected_row_index = -1
                if self.__dict__.get("is_edit_mode", False):
                    if hasattr(self, "refresh_preview_overlay"):
                        self.refresh_preview_overlay(scroll_to_selected=False)
                    if hasattr(self, "refresh_ruby_view"):
                        self.refresh_ruby_view()
            self._record_structural_snapshot()

    def reset_page_text(self):
        self._flush_typing_snapshot()
        restored = copy.deepcopy(self.original_ocr_results.get(self.current_img_index, []))
        if hasattr(self, "_take_furigana"):
            restored = self._take_furigana(self.current_img_index, restored, replace=True)
        self.ocr_results[self.current_img_index] = renumber_edit_items(restored)
        self.populate_edit_table(self.current_img_index)
        self._record_structural_snapshot()
