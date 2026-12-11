"""Auto-wrapping single-line-data editor cell built on tk.Text for CustomTkinter."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from ObyG.ui.theme import BG_INPUT, TEXT_MAIN, TEXT_MUTED, resolve_color


class _TextEntryAdapter:
    """Expose tk.Entry-like methods on top of a single-paragraph tk.Text widget."""

    def __init__(self, owner: AutoWrapTextEntry) -> None:
        self._owner = owner

    @property
    def _t(self) -> tk.Text:
        return self._owner._text

    def _to_text_index(self, idx: Any) -> str:
        if idx in (tk.END, "end"):
            return "end-1c"
        if idx in (tk.INSERT, "insert"):
            return "insert"
        if idx == tk.SEL_FIRST:
            return "sel.first"
        if idx == tk.SEL_LAST:
            return "sel.last"
        if isinstance(idx, int):
            return f"1.{max(0, idx)}"
        if isinstance(idx, str) and idx.startswith("@"):
            return "1.0"
        return str(idx)

    def get(self) -> str:
        return self._owner.get()

    def index(self, idx: Any) -> int:
        if self._owner._showing_placeholder:
            return 0
        if idx in (tk.END, "end"):
            return len(self._owner.get())
        if isinstance(idx, str) and idx.startswith("@"):
            return 0
        t_idx = self._to_text_index(idx)
        try:
            pos = self._t.index(t_idx)
            _, col = pos.split(".")
            return int(col)
        except (tk.TclError, ValueError):
            return 0

    def icursor(self, pos: int) -> None:
        if self._owner._showing_placeholder:
            return
        clamped = max(0, min(int(pos), len(self._owner.get())))
        try:
            self._t.mark_set(tk.INSERT, f"1.{clamped}")
            self._t.see(tk.INSERT)
        except tk.TclError:
            pass

    def selection_present(self) -> bool:
        if self._owner._showing_placeholder:
            return False
        try:
            return bool(self._t.tag_ranges(tk.SEL))
        except tk.TclError:
            return False

    def selection_clear(self) -> None:
        try:
            self._t.tag_remove(tk.SEL, "1.0", tk.END)
        except tk.TclError:
            pass

    def select_range(self, start: Any, end: Any) -> None:
        if self._owner._showing_placeholder:
            return
        self.selection_clear()
        try:
            self._t.tag_add(tk.SEL, self._to_text_index(start), self._to_text_index(end))
        except tk.TclError:
            pass

    def xview_moveto(self, _fraction: float) -> None:
        return None

    def insert(self, idx: Any, text: str) -> None:
        self._owner.insert(idx, text)

    def delete(self, first: Any, last: Any = None) -> None:
        self._owner.delete(first, last)

    def cget(self, option: str) -> Any:
        if option == "fg":
            return resolve_color(self._owner._text_color)
        return self._t.cget(option)

    def configure(self, **kwargs) -> None:
        self._owner.configure(**kwargs)

    def winfo_x(self) -> int:
        return self._t.winfo_x()

    def winfo_y(self) -> int:
        return self._t.winfo_y()

    def winfo_width(self) -> int:
        return self._t.winfo_width()

    def winfo_height(self) -> int:
        return self._t.winfo_height()


class AutoWrapTextEntry(tk.Frame):
    """Word-wrapping text cell whose stored value is always single-line (no embedded newlines)."""

    def __init__(
        self,
        master: Any,
        font: tuple | None = None,
        fg_color: Any = "transparent",
        border_width: int = 0,
        corner_radius: int = 0,
        text_color: Any = TEXT_MAIN,
        height: int = 34,
        placeholder_text: str = "",
        placeholder_text_color: Any = TEXT_MUTED,
        **kwargs,
    ) -> None:
        tk_kwargs = {k: v for k, v in kwargs.items() if k not in ("fg_color", "border_width", "corner_radius")}
        super().__init__(master, bd=0, highlightthickness=0, **tk_kwargs)
        self._fg_color = fg_color
        self._font = font
        self._text_color = text_color
        self._placeholder_text = placeholder_text or ""
        self._placeholder_text_color = placeholder_text_color
        self._min_height = max(20, int(height))
        self._showing_placeholder = False
        self._state = "normal"
        self._bg_token: Any = BG_INPUT
        self._last_display_lines: int | None = None
        self._last_configure_width: int | None = None
        self._sync_height_job: str | None = None
        self._appearance_registered = False
        if hasattr(ctk, "AppearanceModeTracker"):
            try:
                ctk.AppearanceModeTracker.add(self._set_appearance_mode, self)
                self._appearance_registered = True
            except Exception:
                pass

        resolved_fg = resolve_color(text_color)
        self._text = tk.Text(
            self,
            wrap="word",
            undo=False,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            height=1,
            width=10,
            font=font,
            fg=resolved_fg,
            insertbackground=resolved_fg,
            insertwidth=2,
            exportselection=True,
            padx=2,
            pady=5,
        )
        self._sync_bg_from_parent()
        self._text.pack(fill="both", expand=True)
        self._entry = _TextEntryAdapter(self)

        self._text.bind("<FocusIn>", self._on_focus_in, add="+")
        self._text.bind("<FocusOut>", self._on_focus_out, add="+")
        self._text.bind("<KeyRelease>", lambda _e: self._schedule_sync_height(), add="+")
        self._text.bind("<Configure>", self._on_text_configure, add="+")
        # Prevent tk.Text from inserting literal newlines via Return/KP_Enter.
        self._text.bind("<Return>", lambda _e: "break")
        self._text.bind("<KP_Enter>", lambda _e: "break")

        if self._placeholder_text:
            self._show_placeholder()
        self._schedule_sync_height()

    def destroy(self) -> None:
        if getattr(self, "_appearance_registered", False) and hasattr(ctk, "AppearanceModeTracker"):
            try:
                ctk.AppearanceModeTracker.remove(self._set_appearance_mode)
            except Exception:
                pass
            self._appearance_registered = False
        super().destroy()

    def _sync_bg_from_parent(self) -> None:
        bg = None
        parent = getattr(self, "master", None)
        while parent is not None:
            try:
                candidate = parent.cget("fg_color")
                if candidate and candidate != "transparent":
                    bg = candidate
                    break
            except (tk.TclError, AttributeError):
                pass
            parent = getattr(parent, "master", None)
        self._bg_token = bg if (bg and bg != "transparent") else BG_INPUT
        resolved = resolve_color(self._bg_token)
        try:
            super().configure(bg=resolved)
            self._text.configure(bg=resolved)
        except tk.TclError:
            pass

    def set_row_bg(self, bg_color: Any) -> None:
        """Match textbox background with the enclosing edit row (BG_INPUT or ROW_SELECTED)."""
        self._bg_token = BG_INPUT if (not bg_color or bg_color == "transparent") else bg_color
        resolved = resolve_color(self._bg_token)
        try:
            super().configure(bg=resolved)
            self._text.configure(bg=resolved)
        except tk.TclError:
            pass

    def _set_appearance_mode(self, mode_string: str) -> None:
        color = resolve_color(self._placeholder_text_color if self._showing_placeholder else self._text_color)
        bg_resolved = resolve_color(self._bg_token)
        try:
            super().configure(bg=bg_resolved)
            self._text.configure(
                bg=bg_resolved,
                fg=color,
                insertbackground=resolve_color(self._text_color),
            )
        except tk.TclError:
            pass

    def _show_placeholder(self) -> None:
        if not self._placeholder_text:
            return
        self._showing_placeholder = True
        prev_state = self._state
        try:
            if prev_state == "disabled":
                self._text.configure(state="normal")
            self._text.delete("1.0", tk.END)
            self._text.insert("1.0", self._placeholder_text)
            self._text.configure(fg=resolve_color(self._placeholder_text_color))
            if prev_state == "disabled":
                self._text.configure(state="disabled")
        except tk.TclError:
            pass

    def _hide_placeholder(self) -> None:
        if not self._showing_placeholder:
            return
        self._showing_placeholder = False
        prev_state = self._state
        try:
            if prev_state == "disabled":
                self._text.configure(state="normal")
            self._text.delete("1.0", tk.END)
            self._text.configure(fg=resolve_color(self._text_color))
            if prev_state == "disabled":
                self._text.configure(state="disabled")
        except tk.TclError:
            pass

    def _on_focus_in(self, _event=None) -> None:
        if self._showing_placeholder:
            self._hide_placeholder()
            self._sync_height()

    def _on_focus_out(self, _event=None) -> None:
        if self._placeholder_text and not self.get():
            self._show_placeholder()
            self._sync_height()

    def _on_text_configure(self, event) -> None:
        width = getattr(event, "width", None)
        if width is not None and width == self._last_configure_width:
            return
        self._last_configure_width = width
        self._schedule_sync_height()

    def _schedule_sync_height(self) -> None:
        job = getattr(self, "_sync_height_job", None)
        if job is not None:
            try:
                self._text.after_cancel(job)
            except tk.TclError:
                pass
            self._sync_height_job = None
        try:
            self._sync_height_job = self._text.after_idle(self._run_scheduled_sync_height)
        except tk.TclError:
            self._sync_height_job = None

    def _run_scheduled_sync_height(self) -> None:
        self._sync_height_job = None
        self._sync_height()

    def _sync_height(self) -> None:
        try:
            lines_info = self._text.count("1.0", "end", "displaylines")
            display_lines = max(1, int(lines_info[0])) if lines_info else 1
        except (tk.TclError, TypeError, ValueError, IndexError):
            display_lines = 1
        if display_lines == getattr(self, "_last_display_lines", None):
            return
        self._last_display_lines = display_lines
        try:
            self._text.configure(height=display_lines)
        except tk.TclError:
            pass

    def get(self) -> str:
        if self._showing_placeholder:
            return ""
        try:
            raw = self._text.get("1.0", "end-1c")
        except tk.TclError:
            return ""
        return raw.replace("\r", "").replace("\n", "")

    def insert(self, index: Any, text: str) -> None:
        cleaned = str(text or "").replace("\r", "").replace("\n", " ")
        if self._showing_placeholder:
            if not cleaned:
                return
            self._hide_placeholder()
        t_idx = self._entry._to_text_index(index)
        prev_state = self._state
        try:
            if prev_state == "disabled":
                self._text.configure(state="normal")
            self._text.insert(t_idx, cleaned)
            if prev_state == "disabled":
                self._text.configure(state="disabled")
        except tk.TclError:
            pass
        self._schedule_sync_height()

    def set_text(self, text: str) -> None:
        """Replace full text in a single pass with one coalesced height sync."""
        cleaned = str(text or "").replace("\r", "").replace("\n", " ")
        prev_state = self._state
        try:
            if prev_state == "disabled":
                self._text.configure(state="normal")
            if not cleaned:
                if not self._showing_placeholder:
                    self._text.delete("1.0", tk.END)
                if self._placeholder_text:
                    try:
                        has_focus = self.focus_get() == self._text
                    except tk.TclError:
                        has_focus = False
                    if has_focus:
                        self._showing_placeholder = False
                        self._text.configure(fg=resolve_color(self._text_color))
                    else:
                        self._show_placeholder()
            else:
                if self._showing_placeholder:
                    self._showing_placeholder = False
                    self._text.configure(fg=resolve_color(self._text_color))
                self._text.delete("1.0", tk.END)
                self._text.insert("1.0", cleaned)
            if prev_state == "disabled":
                self._text.configure(state="disabled")
        except tk.TclError:
            pass
        self._schedule_sync_height()

    def delete(self, first: Any, last: Any = None) -> None:
        if self._showing_placeholder:
            return
        t_first = self._entry._to_text_index(first)
        t_last = self._entry._to_text_index(last) if last is not None else None
        prev_state = self._state
        try:
            if prev_state == "disabled":
                self._text.configure(state="normal")
            if t_last is None:
                self._text.delete(t_first)
            else:
                self._text.delete(t_first, t_last)
            if prev_state == "disabled":
                self._text.configure(state="disabled")
        except tk.TclError:
            pass
        if self._placeholder_text and not self.get():
            try:
                if self.focus_get() != self._text:
                    self._show_placeholder()
            except tk.TclError:
                pass
        self._schedule_sync_height()

    def index(self, idx: Any) -> int:
        return self._entry.index(idx)

    def focus_set(self) -> None:
        try:
            self._text.focus_set()
        except tk.TclError:
            pass

    def bind(self, sequence=None, command=None, add=None):
        return self._text.bind(sequence, command, add=add)

    def configure(self, **kwargs) -> None:
        text_kwargs: dict[str, Any] = {}
        frame_kwargs: dict[str, Any] = {}
        if "state" in kwargs:
            self._state = kwargs["state"]
            text_kwargs["state"] = self._state
        if "text_color" in kwargs:
            self._text_color = kwargs["text_color"]
            if not self._showing_placeholder:
                resolved = resolve_color(self._text_color)
                text_kwargs["fg"] = resolved
                text_kwargs["insertbackground"] = resolved
        if "font" in kwargs:
            self._font = kwargs["font"]
            text_kwargs["font"] = self._font
        if "fg_color" in kwargs:
            self._fg_color = kwargs["fg_color"]
            if self._fg_color and self._fg_color != "transparent":
                frame_kwargs["bg"] = resolve_color(self._fg_color)
        for k, v in kwargs.items():
            if k not in ("state", "text_color", "font", "fg_color", "border_width", "corner_radius"):
                frame_kwargs[k] = v
        if frame_kwargs:
            super().configure(**frame_kwargs)
        if text_kwargs:
            try:
                self._text.configure(**text_kwargs)
            except tk.TclError:
                pass
        if "fg_color" in kwargs:
            if self._fg_color in (None, "", "transparent"):
                self._sync_bg_from_parent()
            else:
                self.set_row_bg(self._fg_color)
        if "font" in kwargs:
            self._last_display_lines = None
            self._schedule_sync_height()

    def cget(self, attribute_name: str) -> Any:
        if attribute_name == "fg_color":
            return self._fg_color
        if attribute_name == "text_color":
            return self._text_color
        if attribute_name == "state":
            return self._state
        if attribute_name == "font":
            return self._font
        return super().cget(attribute_name)
