"""Draggable split-pane divider mixin and pure ratio/weight helpers for Edit Mode."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from ObyG.core.config import (
    DEFAULT_EDIT_SPLIT_RATIO,
    MAX_EDIT_SPLIT_RATIO,
    MIN_EDIT_PANE_WIDTH_PX,
    MIN_EDIT_SPLIT_RATIO,
    SETUP_LEFT_WEIGHT,
    SETUP_MIN_PANE_WIDTH_PX,
    SETUP_RIGHT_WEIGHT,
    SPLIT_DIVIDER_WIDTH_PX,
    SPLIT_WEIGHT_SCALE,
    normalize_edit_split_ratio,
)
from ObyG.ui.theme import BORDER, BTN_PRIMARY

SPLIT_SAVE_THRESHOLD = 0.001


def compute_clamped_split_ratio(
    pointer_x: float,
    available_width: float,
    min_ratio: float = MIN_EDIT_SPLIT_RATIO,
    max_ratio: float = MAX_EDIT_SPLIT_RATIO,
    min_pane_px: int = MIN_EDIT_PANE_WIDTH_PX,
    fallback_ratio: float = DEFAULT_EDIT_SPLIT_RATIO,
) -> float:
    """Compute a left-pane split ratio clamped by [min_ratio, max_ratio] and min_pane_px."""
    if available_width <= 0:
        return normalize_edit_split_ratio(fallback_ratio)

    if available_width <= 2 * min_pane_px:
        return 0.5

    px_min_ratio = min_pane_px / available_width
    px_max_ratio = 1.0 - px_min_ratio
    low = max(min_ratio, px_min_ratio)
    high = min(max_ratio, px_max_ratio)
    if low >= high:
        return round((low + high) / 2.0, 4)

    raw_ratio = pointer_x / available_width
    clamped = max(low, min(high, raw_ratio))
    return round(clamped, 4)


def ratio_to_grid_weights(
    ratio: float,
    scale: int = SPLIT_WEIGHT_SCALE,
) -> tuple[int, int]:
    """Convert a normalized split ratio into integer grid weights summing to scale."""
    normalized = normalize_edit_split_ratio(ratio)
    left_weight = max(1, min(scale - 1, int(round(normalized * scale))))
    right_weight = scale - left_weight
    return left_weight, right_weight


class SplitPaneMixin:
    """Mixin managing the 3-column panel split, Edit-mode drag handle, and live resize."""

    def setup_split_divider(self) -> None:
        self._split_drag_active = False
        self._split_drag_start_ratio = normalize_edit_split_ratio(
            getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        )
        self._split_hovered = False

        self.split_divider = ctk.CTkFrame(
            self,
            width=SPLIT_DIVIDER_WIDTH_PX,
            fg_color="transparent",
            corner_radius=0,
        )
        self.split_divider.grid(row=0, column=1, pady=16, sticky="ns")
        self.split_divider.grid_propagate(False)

        self.split_grip = ctk.CTkFrame(
            self.split_divider,
            width=4,
            height=56,
            corner_radius=2,
            fg_color=BORDER,
        )

        for widget in (self.split_divider, self.split_grip):
            widget.bind("<Enter>", self._on_split_enter)
            widget.bind("<Leave>", self._on_split_leave)
            widget.bind("<ButtonPress-1>", self._on_split_press)
            widget.bind("<B1-Motion>", self._on_split_motion)
            widget.bind("<ButtonRelease-1>", self._on_split_release)

        self._apply_panel_split_layout()

    def _apply_panel_split_layout(self) -> None:
        is_edit = bool(getattr(self, "is_edit_mode", False))
        if hasattr(self, "grid_columnconfigure"):
            try:
                self.grid_columnconfigure(
                    1,
                    weight=0,
                    minsize=SPLIT_DIVIDER_WIDTH_PX,
                    uniform="",
                )
                if is_edit:
                    ratio = normalize_edit_split_ratio(
                        getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
                    )
                    self.edit_split_ratio = ratio
                    left_w, right_w = ratio_to_grid_weights(ratio)
                    self.grid_columnconfigure(
                        0,
                        weight=left_w,
                        minsize=MIN_EDIT_PANE_WIDTH_PX,
                        uniform="panels",
                    )
                    self.grid_columnconfigure(
                        2,
                        weight=right_w,
                        minsize=MIN_EDIT_PANE_WIDTH_PX,
                        uniform="panels",
                    )
                else:
                    self.grid_columnconfigure(
                        0,
                        weight=SETUP_LEFT_WEIGHT,
                        minsize=SETUP_MIN_PANE_WIDTH_PX,
                        uniform="panels",
                    )
                    self.grid_columnconfigure(
                        2,
                        weight=SETUP_RIGHT_WEIGHT,
                        minsize=SETUP_MIN_PANE_WIDTH_PX,
                        uniform="panels",
                    )
            except (tk.TclError, AttributeError):
                pass
        self._sync_split_divider_visual()

    def _sync_split_divider_visual(self) -> None:
        divider = self.__dict__.get("split_divider")
        grip = self.__dict__.get("split_grip")
        if divider is None or grip is None:
            return
        is_edit = bool(getattr(self, "is_edit_mode", False))
        active = bool(
            is_edit
            and (
                getattr(self, "_split_hovered", False)
                or getattr(self, "_split_drag_active", False)
            )
        )
        cursor = "sb_h_double_arrow" if is_edit else ""
        grip_color = BTN_PRIMARY if active else BORDER
        try:
            divider.configure(cursor=cursor)
            grip.configure(cursor=cursor, fg_color=grip_color)
            if is_edit:
                grip.place(relx=0.5, rely=0.5, anchor="center")
            else:
                grip.place_forget()
        except (tk.TclError, AttributeError):
            pass

    def _on_split_enter(self, _event=None) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._split_hovered = True
        self._sync_split_divider_visual()

    def _on_split_leave(self, _event=None) -> None:
        if getattr(self, "_split_drag_active", False):
            return
        self._split_hovered = False
        self._sync_split_divider_visual()

    def _on_split_press(self, _event=None) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._split_drag_active = True
        self._split_drag_start_ratio = normalize_edit_split_ratio(
            getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        )
        self._sync_split_divider_visual()

    def _on_split_motion(self, event) -> None:
        if not getattr(self, "is_edit_mode", False) or not getattr(
            self, "_split_drag_active", False
        ):
            return
        panel_left = self.__dict__.get("panel_left")
        panel_right = self.__dict__.get("panel_right")
        divider = self.__dict__.get("split_divider")
        if panel_left is None or panel_right is None:
            return
        try:
            left_x = panel_left.winfo_rootx()
            right_edge = panel_right.winfo_rootx() + panel_right.winfo_width()
            divider_w = divider.winfo_width() if divider is not None else SPLIT_DIVIDER_WIDTH_PX
            if divider_w <= 0:
                divider_w = SPLIT_DIVIDER_WIDTH_PX
        except (tk.TclError, AttributeError):
            return

        available_width = right_edge - left_x - divider_w
        pointer_x = float(event.x_root) - left_x - (divider_w / 2.0)
        new_ratio = compute_clamped_split_ratio(
            pointer_x=pointer_x,
            available_width=available_width,
            fallback_ratio=getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO),
        )
        if abs(new_ratio - getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)) < 0.0005:
            return
        self.edit_split_ratio = new_ratio
        self._apply_panel_split_layout()

    def _on_split_release(self, _event=None) -> None:
        if not getattr(self, "_split_drag_active", False):
            return
        self._split_drag_active = False
        self._sync_split_divider_visual()
        start_ratio = getattr(self, "_split_drag_start_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        current_ratio = normalize_edit_split_ratio(
            getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        )
        if abs(current_ratio - start_ratio) >= SPLIT_SAVE_THRESHOLD:
            if hasattr(self, "save_settings"):
                self.save_settings()
