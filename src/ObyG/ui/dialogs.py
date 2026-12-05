"""A small modal question whose buttons say what they do, instead of Yes / No / Cancel."""

from __future__ import annotations

from typing import Any, Sequence

import customtkinter as ctk

from ObyG.ui.theme import BG_PANEL, BTN_HOVER, BTN_IDLE, BTN_PRIMARY, BTN_PR_HOVER, CORNER, FONT_FAMILY_UI, TEXT_MAIN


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
