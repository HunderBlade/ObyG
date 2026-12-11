"""Unified modern dropdowns and drill-down popup menus for ObyG."""

from __future__ import annotations

from dataclasses import dataclass, field
import tkinter as tk
from typing import Any, Callable, Sequence, Union

import customtkinter as ctk

from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    CORNER,
    CORNER_SM,
    FONT_BODY,
    FONT_CAPTION,
    FONT_FAMILY_UI,
    ROW_SELECTED,
    TEXT_MAIN,
    TEXT_MUTED,
    resolve_color,
)

MAX_VISIBLE_ITEMS = 8
ITEM_HEIGHT = 30
POPUP_GAP = 4
SCREEN_MARGIN = 8


def compute_popup_geometry(
    anchor_x: int,
    anchor_y: int,
    anchor_w: int,
    anchor_h: int,
    popup_w: int,
    popup_h: int,
    screen_w: int,
    screen_h: int,
    *,
    gap: int = POPUP_GAP,
    margin: int = SCREEN_MARGIN,
    align_right: bool = False,
) -> tuple[int, int]:
    """Compute screen (x, y) for a popup anchored to a widget or cursor rect, staying inside screen bounds."""
    x = (anchor_x + anchor_w - popup_w) if align_right else anchor_x
    max_x = max(margin, screen_w - popup_w - margin)
    x = max(margin, min(x, max_x))

    below_y = anchor_y + anchor_h + gap
    above_y = anchor_y - popup_h - gap
    space_below = screen_h - margin - below_y
    space_above = anchor_y - gap - margin

    if below_y + popup_h <= screen_h - margin:
        y = below_y
    elif above_y >= margin or space_above > space_below:
        y = max(margin, above_y)
    else:
        y = max(margin, screen_h - popup_h - margin)

    return int(x), int(y)


@dataclass(frozen=True)
class MenuAction:
    """Clickable menu item with optional checkmark and shortcut hint."""

    label: str
    command: Callable[[], Any] | None = None
    checked: bool = False
    shortcut: str = ""
    disabled: bool = False


@dataclass(frozen=True)
class MenuSeparator:
    """Horizontal divider between menu groups."""


@dataclass(frozen=True)
class MenuSection:
    """Muted section header inside a popup menu."""

    title: str


@dataclass(frozen=True)
class MenuDrilldown:
    """Sub-view trigger that navigates inside the same popup with a Back header."""

    label: str
    value_hint: str = ""
    items: Sequence[MenuEntry] = field(default_factory=tuple)
    title: str = ""
    back_label: str = "← Quay lại"


MenuEntry = Union[MenuAction, MenuSeparator, MenuSection, MenuDrilldown]

_ACTIVE_POPUP: ModernPopupMenu | None = None


def close_active_popup() -> None:
    """Close whichever ModernPopupMenu is currently open, if any."""
    global _ACTIVE_POPUP
    popup = _ACTIVE_POPUP
    _ACTIVE_POPUP = None
    if popup is not None:
        popup.close()


def _is_descendant(widget, ancestor) -> bool:
    cur = widget
    while cur is not None:
        if cur is ancestor:
            return True
        cur = getattr(cur, "master", None)
    return False


class ModernPopupMenu:
    """Bordered, theme-aware popup menu supporting scrolling and drill-down sub-views."""

    def __init__(
        self,
        master,
        items: Sequence[MenuEntry],
        *,
        min_width: int = 160,
        max_visible: int = MAX_VISIBLE_ITEMS,
        on_close: Callable[[], None] | None = None,
        trigger_widget=None,
    ) -> None:
        self.master = master
        self.min_width = max(80, int(min_width))
        self.max_visible = max(1, int(max_visible))
        self.on_close = on_close
        self.trigger_widget = trigger_widget
        self._stack: list[tuple[str | None, Sequence[MenuEntry]]] = [(None, list(items))]
        self._win: tk.Toplevel | None = None
        self._outer: ctk.CTkFrame | None = None
        self._body_container: ctk.CTkFrame | None = None
        self._action_rows: list[tuple[ctk.CTkFrame, MenuAction | MenuDrilldown]] = []
        self._highlight_idx: int = -1
        self._closed: bool = False
        self._anchor_mode: str = "at"
        self._anchor_widget = None
        self._align_right: bool = False
        self._anchor_xy: tuple[int, int] = (0, 0)
        self._toplevel = None
        self._bind_b1: str | None = None
        self._bind_b3: str | None = None

    def show_below(self, anchor_widget, align_right: bool = False) -> None:
        self._anchor_mode = "below"
        self._anchor_widget = anchor_widget
        self._align_right = align_right
        self._open()

    def show_at(self, x_root: int, y_root: int) -> None:
        self._anchor_mode = "at"
        self._anchor_xy = (int(x_root), int(y_root))
        self._open()

    def _open(self) -> None:
        global _ACTIVE_POPUP
        close_active_popup()
        _ACTIVE_POPUP = self

        win = tk.Toplevel(self.master)
        self._win = win
        win.withdraw()
        win.overrideredirect(True)
        try:
            top = self.master.winfo_toplevel()
            self._toplevel = top
            win.transient(top)
        except (tk.TclError, AttributeError):
            self._toplevel = None
        try:
            win.configure(bg=resolve_color(BORDER))
        except tk.TclError:
            pass

        outer = ctk.CTkFrame(
            win,
            fg_color=BG_PANEL,
            border_width=1,
            border_color=BORDER,
            corner_radius=CORNER,
        )
        outer.pack(fill="both", expand=True)
        self._outer = outer

        body = ctk.CTkFrame(outer, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=4, pady=4)
        self._body_container = body

        self._render_current_level()
        self._reposition()
        win.deiconify()
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.bind("<Escape>", self._on_escape)
        win.bind("<Up>", lambda _e: self._move_highlight(-1))
        win.bind("<Down>", lambda _e: self._move_highlight(1))
        win.bind("<Return>", self._on_return)
        win.bind("<KP_Enter>", self._on_return)
        try:
            win.focus_set()
        except tk.TclError:
            pass

        win.after_idle(self._install_outside_click_bindings)

    def _install_outside_click_bindings(self) -> None:
        if self._closed or self._win is None or not self._win.winfo_exists():
            return
        if self._toplevel is None:
            return
        try:
            self._bind_b1 = self._toplevel.bind("<ButtonPress-1>", self._on_outside_click, add="+")
            self._bind_b3 = self._toplevel.bind("<ButtonPress-3>", self._on_outside_click, add="+")
        except tk.TclError:
            pass

    def _render_current_level(self) -> None:
        if self._body_container is None:
            return
        for child in self._body_container.winfo_children():
            child.destroy()
        self._action_rows = []
        self._highlight_idx = -1

        title, entries = self._stack[-1]
        if len(self._stack) > 1:
            header = ctk.CTkFrame(self._body_container, fg_color="transparent", corner_radius=CORNER_SM, cursor="hand2")
            header.pack(fill="x", pady=(0, 4))
            lbl_back = ctk.CTkLabel(
                header,
                text=f"← {title or 'Quay lại'}",
                font=(FONT_FAMILY_UI, 11, "bold"),
                text_color=TEXT_MAIN,
                anchor="w",
                padx=8,
                pady=4,
            )
            lbl_back.pack(fill="x")
            for w in (header, lbl_back):
                w.bind("<Enter>", lambda _e, h=header: h.configure(fg_color=BTN_HOVER))
                w.bind("<Leave>", lambda _e, h=header: h.configure(fg_color="transparent"))
                w.bind("<Button-1>", lambda _e: self._pop_level())
            sep = ctk.CTkFrame(self._body_container, height=1, fg_color=BORDER, corner_radius=0)
            sep.pack(fill="x", padx=4, pady=(0, 4))

        row_count = sum(1 for e in entries if not isinstance(e, MenuSeparator))
        use_scroll = row_count > self.max_visible
        if use_scroll:
            list_height = self.max_visible * ITEM_HEIGHT + 6
            try:
                scaling = max(0.5, float(ctk.ScalingTracker.get_widget_scaling(self.master)))
            except Exception:
                scaling = 1.0
            scroll_width = max(int(round(self.min_width / scaling)) - 12, 148)
            container = ctk.CTkScrollableFrame(
                self._body_container,
                fg_color="transparent",
                corner_radius=0,
                height=list_height,
                width=scroll_width,
                scrollbar_button_color=BORDER,
                scrollbar_button_hover_color=BTN_HOVER,
            )
            container.pack(fill="both", expand=True)
        else:
            container = ctk.CTkFrame(self._body_container, fg_color="transparent")
            container.pack(fill="both", expand=True)

        for entry in entries:
            if isinstance(entry, MenuSeparator):
                sep = ctk.CTkFrame(container, height=1, fg_color=BORDER, corner_radius=0)
                sep.pack(fill="x", padx=6, pady=4)
                continue

            if isinstance(entry, MenuSection):
                sec = ctk.CTkLabel(
                    container,
                    text=entry.title,
                    font=(FONT_FAMILY_UI, 10, "bold"),
                    text_color=TEXT_MUTED,
                    anchor="w",
                    padx=8,
                    pady=2,
                )
                sec.pack(fill="x", pady=(2, 1))
                continue

            is_disabled = isinstance(entry, MenuAction) and entry.disabled
            is_checked = isinstance(entry, MenuAction) and entry.checked
            base_bg = ROW_SELECTED if is_checked else "transparent"
            row = ctk.CTkFrame(
                container,
                fg_color=base_bg,
                corner_radius=CORNER_SM,
                height=ITEM_HEIGHT,
                cursor="" if is_disabled else "hand2",
            )
            row.pack(fill="x", pady=1)
            row.pack_propagate(False)

            if isinstance(entry, MenuAction):
                prefix = "✓ " if entry.checked else "   "
                text_color = TEXT_MUTED if is_disabled else TEXT_MAIN
                lbl = ctk.CTkLabel(
                    row,
                    text=f"{prefix}{entry.label}",
                    font=FONT_BODY,
                    text_color=text_color,
                    anchor="w",
                    padx=8,
                )
                lbl.pack(side="left", fill="both", expand=True)
                bind_widgets = [row, lbl]
                if entry.shortcut:
                    lbl_sc = ctk.CTkLabel(
                        row,
                        text=entry.shortcut,
                        font=FONT_CAPTION,
                        text_color=TEXT_MUTED,
                        anchor="e",
                        padx=8,
                    )
                    lbl_sc.pack(side="right", fill="y")
                    bind_widgets.append(lbl_sc)
            else:
                lbl = ctk.CTkLabel(
                    row,
                    text=f"   {entry.label}",
                    font=FONT_BODY,
                    text_color=TEXT_MAIN,
                    anchor="w",
                    padx=8,
                )
                lbl.pack(side="left", fill="both", expand=True)
                hint = f"{entry.value_hint}  ▸" if entry.value_hint else "▸"
                lbl_hint = ctk.CTkLabel(
                    row,
                    text=hint,
                    font=FONT_CAPTION,
                    text_color=TEXT_MUTED,
                    anchor="e",
                    padx=8,
                )
                lbl_hint.pack(side="right", fill="y")
                bind_widgets = [row, lbl, lbl_hint]

            if not is_disabled:
                idx = len(self._action_rows)
                self._action_rows.append((row, entry))
                for w in bind_widgets:
                    w.bind("<Enter>", lambda _e, i=idx: self._set_highlight(i))
                    w.bind("<Leave>", lambda _e, i=idx: self._clear_highlight(i))
                    w.bind("<Button-1>", lambda _e, ent=entry: self._activate_entry(ent))

    def _row_base_color(self, entry: MenuAction | MenuDrilldown) -> Any:
        if isinstance(entry, MenuAction) and entry.checked:
            return ROW_SELECTED
        return "transparent"

    def _set_highlight(self, idx: int) -> None:
        if 0 <= self._highlight_idx < len(self._action_rows) and self._highlight_idx != idx:
            prev_row, prev_ent = self._action_rows[self._highlight_idx]
            try:
                prev_row.configure(fg_color=self._row_base_color(prev_ent))
            except tk.TclError:
                pass
        self._highlight_idx = idx
        if 0 <= idx < len(self._action_rows):
            row, _ = self._action_rows[idx]
            try:
                row.configure(fg_color=BTN_HOVER)
            except tk.TclError:
                pass

    def _clear_highlight(self, idx: int) -> None:
        if idx == self._highlight_idx and 0 <= idx < len(self._action_rows):
            row, ent = self._action_rows[idx]
            try:
                row.configure(fg_color=self._row_base_color(ent))
            except tk.TclError:
                pass
            self._highlight_idx = -1

    def _move_highlight(self, delta: int) -> str:
        if not self._action_rows:
            return "break"
        if self._highlight_idx < 0:
            nxt = 0 if delta > 0 else len(self._action_rows) - 1
        else:
            nxt = (self._highlight_idx + delta) % len(self._action_rows)
        self._set_highlight(nxt)
        return "break"

    def _on_return(self, _event=None) -> str:
        if 0 <= self._highlight_idx < len(self._action_rows):
            _, entry = self._action_rows[self._highlight_idx]
            self._activate_entry(entry)
        return "break"

    def _on_escape(self, _event=None) -> str:
        if len(self._stack) > 1:
            self._pop_level()
        else:
            self.close()
        return "break"

    def _pop_level(self) -> None:
        if len(self._stack) > 1:
            self._stack.pop()
            self._render_current_level()
            self._reposition()

    def _activate_entry(self, entry: MenuAction | MenuDrilldown) -> None:
        if isinstance(entry, MenuDrilldown):
            self._stack.append((entry.title or entry.label, entry.items))
            self._render_current_level()
            self._reposition()
            return
        cb = entry.command
        self.close()
        if cb is not None:
            cb()

    def _reposition(self) -> None:
        if self._win is None or not self._win.winfo_exists():
            return
        self._win.update_idletasks()
        popup_w = max(self.min_width, self._win.winfo_reqwidth())
        popup_h = self._win.winfo_reqheight()
        screen_w = self._win.winfo_screenwidth()
        screen_h = self._win.winfo_screenheight()

        if self._anchor_mode == "below" and self._anchor_widget is not None:
            try:
                ax = self._anchor_widget.winfo_rootx()
                ay = self._anchor_widget.winfo_rooty()
                aw = self._anchor_widget.winfo_width()
                ah = self._anchor_widget.winfo_height()
            except tk.TclError:
                ax, ay, aw, ah = 0, 0, 0, 0
            x, y = compute_popup_geometry(
                ax, ay, aw, ah, popup_w, popup_h, screen_w, screen_h, align_right=self._align_right,
            )
        else:
            cx, cy = self._anchor_xy
            x, y = compute_popup_geometry(cx, cy, 0, 0, popup_w, popup_h, screen_w, screen_h, gap=2)

        self._win.geometry(f"{popup_w}x{popup_h}+{x}+{y}")

    def _on_outside_click(self, event) -> None:
        if self._closed or self._win is None:
            return
        widget = getattr(event, "widget", None)
        if widget is not None:
            if _is_descendant(widget, self._win):
                return
            if self.trigger_widget is not None and _is_descendant(widget, self.trigger_widget):
                return
        self.close()

    def close(self) -> None:
        global _ACTIVE_POPUP
        if self._closed:
            return
        self._closed = True
        if _ACTIVE_POPUP is self:
            _ACTIVE_POPUP = None
        if self._toplevel is not None:
            for seq, bind_id in (("<ButtonPress-1>", self._bind_b1), ("<ButtonPress-3>", self._bind_b3)):
                if bind_id:
                    try:
                        self._toplevel.unbind(seq, bind_id)
                    except tk.TclError:
                        pass
            self._toplevel = None
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
        if self.on_close is not None:
            cb, self.on_close = self.on_close, None
            cb()


class ModernOptionMenu(ctk.CTkFrame):
    """Custom-styled dropdown selector replacing CTkOptionMenu without native Win32 tk.Menu."""

    def __init__(
        self,
        master,
        values: Sequence[str] | None = None,
        command: Callable[[str], Any] | None = None,
        width: int = 140,
        height: int = 32,
        font=FONT_BODY,
        dropdown_font=None,
        state: str = "normal",
        **_ignored,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            fg_color=BG_INPUT,
            border_width=1,
            border_color=BORDER,
            corner_radius=CORNER,
        )
        self.grid_propagate(False)
        self.pack_propagate(False)

        self._values: list[str] = list(values or ())
        self._command = command
        self._font = font
        self._state = state
        self._current_value: str = self._values[0] if self._values else ""
        self._popup: ModernPopupMenu | None = None

        self._lbl_value = ctk.CTkLabel(
            self,
            text=self._current_value,
            font=self._font,
            text_color=TEXT_MAIN,
            anchor="w",
        )
        self._lbl_value.pack(side="left", fill="both", expand=True, padx=(10, 4))

        self._lbl_arrow = ctk.CTkLabel(
            self,
            text="▾",
            font=FONT_CAPTION,
            text_color=TEXT_MUTED,
            width=18,
            anchor="center",
        )
        self._lbl_arrow.pack(side="right", padx=(0, 6))

        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<Button-1>", self._on_click, add="+")

        self._sync_visual_state()

    def get(self) -> str:
        return self._current_value

    def set(self, value: str) -> None:
        self._current_value = str(value)
        try:
            self._lbl_value.configure(text=self._current_value)
        except tk.TclError:
            pass

    def configure(self, require_redraw: bool = False, **kwargs) -> None:
        if "values" in kwargs:
            self._values = list(kwargs.pop("values") or ())
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "state" in kwargs:
            self._state = str(kwargs.pop("state"))
        if "font" in kwargs:
            self._font = kwargs.pop("font")
            self._lbl_value.configure(font=self._font)
        if "text_color" in kwargs:
            self._lbl_value.configure(text_color=kwargs.pop("text_color"))
        kwargs.pop("dropdown_font", None)
        kwargs.pop("button_color", None)
        kwargs.pop("button_hover_color", None)
        kwargs.pop("dropdown_fg_color", None)
        kwargs.pop("dropdown_hover_color", None)
        kwargs.pop("dropdown_text_color", None)
        if kwargs:
            super().configure(require_redraw=require_redraw, **kwargs)
        self._sync_visual_state()

    def cget(self, attribute_name: str):
        if attribute_name == "state":
            return self._state
        if attribute_name == "values":
            return list(self._values)
        return super().cget(attribute_name)

    def bind(self, sequence=None, command=None, add=None):
        super().bind(sequence, command, add=add)
        for child in (self._lbl_value, self._lbl_arrow):
            try:
                child.bind(sequence, command, add=add)
            except (tk.TclError, NotImplementedError):
                pass

    def _sync_visual_state(self) -> None:
        disabled = self._state == "disabled"
        try:
            super().configure(
                cursor="" if disabled else "hand2",
                border_color=BTN_PRIMARY if self._popup is not None else BORDER,
                fg_color=BTN_IDLE if disabled else BG_INPUT,
            )
            self._lbl_value.configure(
                cursor="" if disabled else "hand2",
                text_color=TEXT_MUTED if disabled else TEXT_MAIN,
            )
            self._lbl_arrow.configure(
                cursor="" if disabled else "hand2",
                text="▴" if self._popup is not None else "▾",
            )
        except tk.TclError:
            pass

    def _on_enter(self, _event=None) -> None:
        if self._state == "disabled" or self._popup is not None:
            return
        try:
            super().configure(border_color=BTN_PRIMARY)
        except tk.TclError:
            pass

    def _on_leave(self, _event=None) -> None:
        if self._popup is not None:
            return
        try:
            super().configure(border_color=BORDER)
        except tk.TclError:
            pass

    def _on_click(self, _event=None) -> str:
        if self._state == "disabled" or not self._values:
            return "break"
        if self._popup is not None:
            self._popup.close()
            return "break"
        entries = [
            MenuAction(
                label=val,
                checked=(val == self._current_value),
                command=lambda v=val: self._select_value(v),
            )
            for val in self._values
        ]
        popup = ModernPopupMenu(
            self,
            entries,
            min_width=max(140, self.winfo_width()),
            on_close=self._on_popup_closed,
            trigger_widget=self,
        )
        self._popup = popup
        self._sync_visual_state()
        popup.show_below(self)
        return "break"

    def _on_popup_closed(self) -> None:
        self._popup = None
        self._sync_visual_state()

    def _select_value(self, value: str) -> None:
        self.set(value)
        if self._command is not None:
            self._command(value)
