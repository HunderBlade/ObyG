"""Pure Post-OCR editor state and bounded per-page Undo/Redo history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ObyG.workspace.config import normalize_box_2d

MAX_EDIT_HISTORY_STEPS = 50


def _make_edit_item(
    item_id: int,
    text: str,
    box_2d: Any = None,
    vi_text: Any = "",
) -> dict[str, Any]:
    """Build an EditItem dict, omitting box_2d when None and vi_text when empty."""
    item: dict[str, Any] = {"id": item_id, "text": text}
    norm_box = normalize_box_2d(box_2d)
    if norm_box is not None:
        item["box_2d"] = norm_box
    vi_str = str(vi_text) if vi_text is not None else ""
    if vi_str:
        item["vi_text"] = vi_str
    return item


def renumber_edit_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy the items with id = position in the table (1-based), preserving box_2d and vi_text."""
    return [
        _make_edit_item(
            idx + 1,
            str(item.get("text", "")),
            item.get("box_2d"),
            item.get("vi_text", ""),
        )
        for idx, item in enumerate(items)
    ]


@dataclass(frozen=True)
class EditSnapshot:
    """Immutable per-page editor state snapshot for Undo/Redo."""

    items: tuple[tuple[int, str, tuple[int, int, int, int] | None, str], ...]
    selected_row: int = -1
    cursor_pos: int = 0
    selected_field: str = "text"

    @classmethod
    def from_items(
        cls,
        items: list[dict[str, Any]],
        selected_row: int = -1,
        cursor_pos: int = 0,
        selected_field: str = "text",
    ) -> "EditSnapshot":
        field_key = "vi_text" if selected_field == "vi_text" else "text"
        normalized = renumber_edit_items(items)
        if not normalized:
            return cls(items=(), selected_row=-1, cursor_pos=0, selected_field=field_key)
        clamped_row = max(0, min(int(selected_row), len(normalized) - 1)) if selected_row >= 0 else -1
        if clamped_row >= 0:
            max_cursor = len(str(normalized[clamped_row].get(field_key, "")))
            clamped_cursor = max(0, min(int(cursor_pos), max_cursor))
        else:
            clamped_cursor = 0
        frozen_items = tuple(
            (
                item["id"],
                item["text"],
                tuple(item["box_2d"]) if "box_2d" in item else None,
                str(item.get("vi_text", "")),
            )
            for item in normalized
        )
        return cls(items=frozen_items, selected_row=clamped_row, cursor_pos=clamped_cursor, selected_field=field_key)

    def to_items(self) -> list[dict[str, Any]]:
        return [
            _make_edit_item(entry[0], entry[1], entry[2], entry[3] if len(entry) > 3 else "")
            for entry in self.items
        ]


class EditPageHistory:
    """Bounded per-page Undo/Redo stack."""

    def __init__(self, max_steps: int = MAX_EDIT_HISTORY_STEPS) -> None:
        if max_steps < 1:
            raise ValueError(f"max_steps must be >= 1, got {max_steps}")
        self.max_steps = max_steps
        self._undo_stack: list[EditSnapshot] = []
        self._redo_stack: list[EditSnapshot] = []
        self._current: EditSnapshot | None = None

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    @property
    def current(self) -> EditSnapshot | None:
        return self._current

    def reset(self, snapshot: EditSnapshot) -> None:
        self._current = snapshot
        self._undo_stack.clear()
        self._redo_stack.clear()

    def push(self, snapshot: EditSnapshot) -> bool:
        if self._current is None:
            self._current = snapshot
            return True
        if snapshot.items == self._current.items:
            self._current = snapshot
            return False
        self._undo_stack.append(self._current)
        while len(self._undo_stack) > self.max_steps:
            self._undo_stack.pop(0)
        self._current = snapshot
        self._redo_stack.clear()
        return True

    def undo(self) -> EditSnapshot | None:
        if not self._undo_stack:
            return None
        if self._current is not None:
            self._redo_stack.append(self._current)
        self._current = self._undo_stack.pop()
        return self._current

    def redo(self) -> EditSnapshot | None:
        if not self._redo_stack:
            return None
        if self._current is not None:
            self._undo_stack.append(self._current)
        self._current = self._redo_stack.pop()
        return self._current
