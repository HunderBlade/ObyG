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
from ObyG.ui.theme import BORDER, BTN_PRIMARY, resolve_color

SPLIT_SAVE_THRESHOLD = 0.001
SPLIT_GHOST_LINE_WIDTH_PX = 3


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
        self._split_drag_pending_ratio: float | None = None
        self._split_drag_geom: dict | None = None
        self._split_hovered = False
        self._split_ghost_visible = False
        self.split_ghost_line = None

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
        self.split_divider.bind("<FocusOut>", self._abort_split_drag, add="+")
        self.split_divider.bind("<Unmap>", self._abort_split_drag, add="+")

        self._apply_panel_split_layout()

    def _apply_panel_split_layout(self) -> None:
        is_edit = bool(getattr(self, "is_edit_mode", False))
        if not is_edit and getattr(self, "_split_drag_active", False):
            self._abort_split_drag()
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

    def _ensure_split_ghost_line(self):
        ghost = self.__dict__.get("split_ghost_line")
        if ghost is not None:
            if not isinstance(ghost, tk.Misc):
                return ghost
            try:
                if ghost.winfo_exists():
                    return ghost
            except tk.TclError:
                pass
        if not isinstance(self, tk.Misc):
            return None
        try:
            ghost = tk.Toplevel(self)
            ghost.withdraw()
            ghost.overrideredirect(True)
            for attr, val in (("-topmost", True), ("-alpha", 0.9), ("-disabled", True)):
                try:
                    ghost.attributes(attr, val)
                except tk.TclError:
                    pass
            ghost.configure(bg=resolve_color(BTN_PRIMARY))
            self.split_ghost_line = ghost
            self._split_ghost_visible = False
            return ghost
        except tk.TclError:
            return None

    def _capture_split_drag_geom(self) -> dict | None:
        panel_left = self.__dict__.get("panel_left")
        panel_right = self.__dict__.get("panel_right")
        divider = self.__dict__.get("split_divider")
        if panel_left is None or panel_right is None:
            return None
        try:
            left_rootx = panel_left.winfo_rootx()
            top_rooty = panel_left.winfo_rooty() if hasattr(panel_left, "winfo_rooty") else 0
            right_edge = panel_right.winfo_rootx() + panel_right.winfo_width()
            divider_w = divider.winfo_width() if divider is not None else SPLIT_DIVIDER_WIDTH_PX
            if divider_w <= 0:
                divider_w = SPLIT_DIVIDER_WIDTH_PX
            height = panel_left.winfo_height() if hasattr(panel_left, "winfo_height") else 0
        except (tk.TclError, AttributeError):
            return None
        available_width = right_edge - left_rootx - divider_w
        return {
            "left_rootx": left_rootx,
            "top_rooty": top_rooty,
            "height": height,
            "divider_w": divider_w,
            "available_width": available_width,
        }

    def _place_split_ghost_line(self, ratio: float, geom: dict) -> None:
        ghost = self._ensure_split_ghost_line()
        if ghost is None:
            return
        ghost_center_x = geom["left_rootx"] + ratio * geom["available_width"] + (geom["divider_w"] / 2.0)
        ghost_x = int(round(ghost_center_x - (SPLIT_GHOST_LINE_WIDTH_PX / 2.0)))
        ghost_y = int(round(geom["top_rooty"]))
        ghost_h = max(1, int(round(geom["height"])))
        try:
            ghost.geometry(f"{SPLIT_GHOST_LINE_WIDTH_PX}x{ghost_h}+{ghost_x}+{ghost_y}")
            if not self.__dict__.get("_split_ghost_visible"):
                ghost.deiconify()
                self._split_ghost_visible = True
        except (tk.TclError, AttributeError):
            pass

    def _hide_split_ghost_line(self) -> None:
        self._split_ghost_visible = False
        ghost = self.__dict__.get("split_ghost_line")
        if ghost is None:
            return
        try:
            ghost.withdraw()
        except (tk.TclError, AttributeError):
            pass

    def _abort_split_drag(self, _event=None) -> None:
        if not getattr(self, "_split_drag_active", False) and not getattr(self, "_split_ghost_visible", False):
            return
        self._split_drag_active = False
        self._split_hovered = False
        self._split_drag_geom = None
        self._split_drag_pending_ratio = None
        self._hide_split_ghost_line()
        self._sync_split_divider_visual()

    def _on_split_press(self, _event=None) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._split_drag_active = True
        self._split_drag_start_ratio = normalize_edit_split_ratio(
            getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        )
        self._split_drag_pending_ratio = self._split_drag_start_ratio
        geom = self._capture_split_drag_geom()
        self._split_drag_geom = geom
        ghost = self._ensure_split_ghost_line()
        if ghost is not None:
            try:
                ghost.configure(bg=resolve_color(BTN_PRIMARY))
            except (tk.TclError, AttributeError):
                pass
        if geom is not None:
            self._place_split_ghost_line(self._split_drag_start_ratio, geom)
        self._sync_split_divider_visual()

    def _on_split_motion(self, event) -> None:
        if not getattr(self, "is_edit_mode", False) or not getattr(
            self, "_split_drag_active", False
        ):
            return
        geom = self.__dict__.get("_split_drag_geom")
        if geom is None:
            geom = self._capture_split_drag_geom()
            self._split_drag_geom = geom
        if geom is None:
            return

        pointer_x = float(event.x_root) - geom["left_rootx"] - (geom["divider_w"] / 2.0)
        fallback_ratio = getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        new_ratio = compute_clamped_split_ratio(
            pointer_x=pointer_x,
            available_width=geom["available_width"],
            fallback_ratio=fallback_ratio,
        )
        pending = self.__dict__.get("_split_drag_pending_ratio")
        if pending is not None and abs(new_ratio - pending) < 0.0005:
            return
        self._split_drag_pending_ratio = new_ratio
        self._place_split_ghost_line(new_ratio, geom)

    def _on_split_release(self, _event=None) -> None:
        if not getattr(self, "_split_drag_active", False):
            return
        self._split_drag_active = False
        self._split_hovered = False
        self._hide_split_ghost_line()
        self._split_drag_geom = None
        pending = self.__dict__.get("_split_drag_pending_ratio")
        self._split_drag_pending_ratio = None
        start_ratio = getattr(self, "_split_drag_start_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        current_ratio = normalize_edit_split_ratio(
            getattr(self, "edit_split_ratio", DEFAULT_EDIT_SPLIT_RATIO)
        )
        target_ratio = normalize_edit_split_ratio(pending if pending is not None else current_ratio)
        if abs(target_ratio - current_ratio) >= 0.0005:
            self.edit_split_ratio = target_ratio
            self._apply_panel_split_layout()
        else:
            self._sync_split_divider_visual()
        if abs(target_ratio - start_ratio) >= SPLIT_SAVE_THRESHOLD:
            if hasattr(self, "save_settings"):
                self.save_settings()
