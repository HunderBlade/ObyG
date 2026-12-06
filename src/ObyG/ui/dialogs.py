"""Shared modal dialogs and hover tooltips."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Sequence

import customtkinter as ctk

from ObyG.ui.theme import BG_PANEL, BORDER, BTN_HOVER, BTN_IDLE, BTN_PRIMARY, BTN_PR_HOVER, CORNER, FONT_FAMILY_UI, TEXT_MAIN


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
                 font=(FONT_FAMILY_UI, 13)).pack(padx=24, pady=(20, 16), anchor="w")
    row = ctk.CTkFrame(window, fg_color="transparent")
    row.pack(padx=18, pady=(0, 18), anchor="e")
    for position, (label, value) in enumerate(choices):
        first = position == 0
        ctk.CTkButton(
            row, text=label, height=32, corner_radius=CORNER, text_color=TEXT_MAIN, font=(FONT_FAMILY_UI, 12),
            fg_color=BTN_PRIMARY if first else BTN_IDLE, hover_color=BTN_PR_HOVER if first else BTN_HOVER,
            command=lambda v=value: choose(v),
        ).pack(side="left", padx=6)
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
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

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
            window.configure(bg=BORDER)
            ctk.CTkLabel(
                window, text=self.text, justify="left", fg_color=BG_PANEL, text_color=TEXT_MAIN, corner_radius=0,
                font=(FONT_FAMILY_UI, 11), padx=10, pady=6,
            ).pack(padx=1, pady=1)
            window.update_idletasks()
            x = self.widget.winfo_rootx() + (self.widget.winfo_width() - window.winfo_reqwidth()) // 2
            window.geometry(f"+{max(0, x)}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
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
