"""Shared modal dialogs and hover tooltips."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Sequence

import customtkinter as ctk

from ObyG.ui.theme import (
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    CORNER_SM,
    FONT_BODY,
    FONT_BUTTON_BOLD,
    FONT_CAPTION,
    TEXT_MAIN,
    TEXT_ON_ACCENT,
    resolve_color,
)


def ask_choice(parent, title: str, message: str, choices: Sequence[tuple[str, Any]]) -> Any:
    """Show message with one button per (label, value); the first is the suggested one. Return the value of
    the button pressed, or None when the window is closed or Esc is pressed."""
    window = ctk.CTkToplevel(parent)
    window.title(title)
    window.configure(fg_color=BG_PANEL)
    window.resizable(False, False)
    window.transient(parent)
    picked: list = [None]

    def choose(value: Any) -> None:
        picked[0] = value
        window.destroy()

    ctk.CTkLabel(window, text=message, justify="left", wraplength=420, text_color=TEXT_MAIN,
                 font=FONT_BODY).pack(padx=20, pady=(20, 16), anchor="w")
    row = ctk.CTkFrame(window, fg_color="transparent")
    row.pack(padx=20, pady=(0, 16), anchor="e")
    for position, (label, value) in enumerate(choices):
        first = position == 0
        ctk.CTkButton(
            row, text=label, height=32, corner_radius=CORNER,
            text_color=TEXT_ON_ACCENT if first else TEXT_MAIN,
            font=FONT_BUTTON_BOLD if first else FONT_BODY,
            fg_color=BTN_PRIMARY if first else BTN_IDLE, hover_color=BTN_PR_HOVER if first else BTN_HOVER,
            command=lambda v=value: choose(v),
        ).pack(side="left", padx=(0 if first else 8, 0))
    window.bind("<Escape>", lambda e: window.destroy())
    window.bind("<Return>", lambda e: choose(choices[0][1]))
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.after(100, lambda: window.winfo_exists() and (window.grab_set(), window.focus_force()))
    parent.wait_window(window)
    return picked[0]


class HoverTip:
    """A short explanation shown under a widget while the pointer rests on it."""

    DELAY_MS = 400

    def __init__(self, widget, text: str) -> None:
        self.widget, self.text = widget, text
        self._timer = self._window = None
        try:
            targets = [widget]
            widget.bind("<Enter>", self._schedule, add="+")
        except NotImplementedError:
            buttons = getattr(widget, "_buttons_dict", None)
            targets = list(buttons.values()) if isinstance(buttons, dict) else list(widget.winfo_children())
        for target in targets:
            if target is not widget:
                target.bind("<Enter>", self._schedule, add="+")
            target.bind("<Leave>", self.hide, add="+")
            target.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _event=None) -> None:
        self.hide()
        self._timer = self.widget.after(self.DELAY_MS, self.show)

    def show(self) -> None:
        self._timer = None
        try:
            if not self.widget.winfo_exists():
                return
            window = self._window = tk.Toplevel(self.widget)
            window.withdraw()
            window.overrideredirect(True)
            window.configure(bg=resolve_color(BORDER))
            ctk.CTkLabel(
                window, text=self.text, justify="left", fg_color=BG_PANEL, text_color=TEXT_MAIN, corner_radius=CORNER_SM,
                font=FONT_CAPTION, padx=10, pady=6,
            ).pack(padx=1, pady=1)
            window.update_idletasks()
            req_w, req_h = window.winfo_reqwidth(), window.winfo_reqheight()
            screen_w, screen_h = self.widget.winfo_screenwidth(), self.widget.winfo_screenheight()
            x = self.widget.winfo_rootx() + (self.widget.winfo_width() - req_w) // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            x = max(8, min(x, max(8, screen_w - req_w - 8)))
            if y + req_h > screen_h - 8:
                y = max(8, self.widget.winfo_rooty() - req_h - 4)
            window.geometry(f"+{x}+{y}")
            window.deiconify()
            window.attributes("-topmost", True)
        except tk.TclError:
            self.hide()

    def hide(self, _event=None) -> None:
        if self._timer is not None:
            try:
                self.widget.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        if self._window is not None:
            try:
                if self._window.winfo_exists():
                    self._window.destroy()
            except tk.TclError:
                pass
            self._window = None
