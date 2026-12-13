"""Pure Post-OCR editor state, Undo/Redo, smart merge, and reorder helpers."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable

from ObyG.workspace.config import normalize_box_2d

MOVE_UP_ICON = "↑"
MOVE_DOWN_ICON = "↓"
UNDO_ICON = "↶"
REDO_ICON = "↷"
MAX_EDIT_HISTORY_STEPS = 50
EDIT_TYPING_DEBOUNCE_MS = 500
DRAG_THRESHOLD_PX = 5
WESTERN_JOIN_PUNCT = frozenset({",", ".", "!", "?", ":", ";"})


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


def split_edit_item_at_cursor(
    items: list[dict[str, Any]],
    index: int,
    cursor_pos: int,
    field: str = "text",
) -> tuple[list[dict[str, Any]], int]:
    """Split edit item at index around cursor_pos on field ('text' or 'vi_text')."""
    if index < 0 or index >= len(items):
        raise IndexError(f"Edit item index out of range: {index}")
    if field not in ("text", "vi_text"):
        raise ValueError(f"field must be 'text' or 'vi_text', got {field!r}")

    raw_text = str(items[index].get(field, ""))
    clamped = max(0, min(int(cursor_pos), len(raw_text)))
    before = raw_text[:clamped].rstrip()
    after = raw_text[clamped:].lstrip()

    updated = renumber_edit_items(items)
    if before:
        updated[index][field] = before
    elif field == "vi_text":
        updated[index].pop("vi_text", None)
    else:
        updated[index]["text"] = ""

    new_item: dict[str, Any] = {"id": 0, "text": after if field == "text" else ""}
    if field == "vi_text" and after:
        new_item["vi_text"] = after
    updated.insert(index + 1, new_item)
    return renumber_edit_items(updated), index + 1


def normalize_pasted_single_line(text: str) -> str:
    """Collapse CR/LF line breaks in pasted text into spaces for single-line edit rows."""
    return re.sub(r"[\r\n]+", " ", text)


def move_edit_item(
    items: list[dict[str, Any]],
    index: int,
    direction: int,
) -> tuple[list[dict[str, Any]], int]:
    """Move an edit item up (-1) or down (+1) by one slot."""
    if direction not in (-1, 1):
        raise ValueError(f"direction must be -1 or 1, got {direction}")

    updated = renumber_edit_items(items)
    target = index + direction
    if not (0 <= index < len(updated)) or not (0 <= target < len(updated)):
        return updated, index

    updated[index], updated[target] = updated[target], updated[index]
    return renumber_edit_items(updated), target


def reorder_edit_item(
    items: list[dict[str, Any]],
    from_index: int,
    to_index: int,
) -> tuple[list[dict[str, Any]], int]:
    """Move an edit item from from_index to to_index."""
    updated = renumber_edit_items(items)
    if not updated or not (0 <= from_index < len(updated)):
        return updated, from_index

    clamped_to = max(0, min(to_index, len(updated) - 1))
    if from_index == clamped_to:
        return updated, from_index

    moved = updated.pop(from_index)
    updated.insert(clamped_to, moved)
    return renumber_edit_items(updated), clamped_to


def compute_drop_slot_from_y(pointer_y: float, row_bounds: list[tuple[float, float]]) -> int:
    """Return insertion slot 0..N based on pointer_y and cached (top_y, height) row bounds."""
    row_count = len(row_bounds)
    if row_count < 2:
        return -1
    for idx, (top_y, height) in enumerate(row_bounds):
        midpoint = top_y + max(1.0, height) / 2.0
        if pointer_y < midpoint:
            return idx
    return row_count


def map_drop_slot_to_target_index(from_index: int, slot_index: int, row_count: int) -> int:
    """Map an insertion slot 0..N to the final 0-based row index after removing from_index."""
    if row_count < 2 or not (0 <= from_index < row_count) or not (0 <= slot_index <= row_count):
        return from_index
    if slot_index == from_index or slot_index == from_index + 1:
        return from_index
    if slot_index < from_index:
        return slot_index
    return slot_index - 1


def _clean_selected_indices(selected_indices: Iterable[int], row_count: int) -> list[int]:
    return sorted({int(i) for i in selected_indices if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < row_count})


def is_multi_drop_noop(selected_indices: Iterable[int], slot_index: int, row_count: int) -> bool:
    """Return True when dropping selected_indices at slot_index would produce no order change."""
    selected = _clean_selected_indices(selected_indices, row_count)
    if not selected or row_count < 2 or not (0 <= slot_index <= row_count):
        return True
    is_contiguous = (selected[-1] - selected[0] + 1) == len(selected)
    return is_contiguous and (selected[0] <= slot_index <= selected[-1] + 1)


def reorder_edit_items(
    items: list[dict[str, Any]],
    selected_indices: Iterable[int],
    slot_index: int,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Move all selected_indices as a contiguous block to insertion slot_index, preserving relative order."""
    updated = renumber_edit_items(items)
    row_count = len(updated)
    selected = _clean_selected_indices(selected_indices, row_count)
    if not selected or is_multi_drop_noop(selected, slot_index, row_count):
        return updated, selected

    selected_set = set(selected)
    moving = [updated[i] for i in selected]
    remaining = [item for idx, item in enumerate(updated) if idx not in selected_set]
    insert_pos = slot_index - sum(1 for i in selected if i < slot_index)
    insert_pos = max(0, min(insert_pos, len(remaining)))
    result = remaining[:insert_pos] + moving + remaining[insert_pos:]
    new_indices = list(range(insert_pos, insert_pos + len(moving)))
    return renumber_edit_items(result), new_indices


def move_edit_items(
    items: list[dict[str, Any]],
    selected_indices: Iterable[int],
    direction: int,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Shift selected_indices up (-1) or down (+1) by one slot while preserving relative order."""
    if direction not in (-1, 1):
        raise ValueError(f"direction must be -1 or 1, got {direction}")
    updated = renumber_edit_items(items)
    row_count = len(updated)
    selected = _clean_selected_indices(selected_indices, row_count)
    if not selected:
        return updated, []

    positions = set(selected)
    ordered = selected if direction == -1 else list(reversed(selected))
    for idx in ordered:
        target = idx + direction
        if 0 <= target < row_count and target not in positions:
            updated[idx], updated[target] = updated[target], updated[idx]
            positions.remove(idx)
            positions.add(target)
    return renumber_edit_items(updated), sorted(positions)


def delete_edit_items(
    items: list[dict[str, Any]],
    selected_indices: Iterable[int],
) -> tuple[list[dict[str, Any]], int]:
    """Delete all selected_indices and return (renumbered_items, next_selected_index)."""
    updated = renumber_edit_items(items)
    row_count = len(updated)
    selected = _clean_selected_indices(selected_indices, row_count)
    if not selected:
        return updated, (0 if updated else -1)
    selected_set = set(selected)
    remaining = [item for idx, item in enumerate(updated) if idx not in selected_set]
    renumbered = renumber_edit_items(remaining)
    if not renumbered:
        return renumbered, -1
    next_idx = min(selected[0], len(renumbered) - 1)
    return renumbered, next_idx


def _is_cjk_or_cjk_punct(ch: str) -> bool:
    """Return True if ch is a CJK character, Kana, Hangul, or CJK/fullwidth punctuation."""
    if not ch:
        return False
    code = ord(ch)
    return (
        0x3000 <= code <= 0x303F  # CJK Symbols and Punctuation
        or 0x3040 <= code <= 0x309F  # Hiragana
        or 0x30A0 <= code <= 0x30FF  # Katakana
        or 0x31F0 <= code <= 0x31FF  # Katakana Phonetic Extensions
        or 0x3400 <= code <= 0x4DBF  # CJK Unified Ideographs Extension A
        or 0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0xF900 <= code <= 0xFAFF  # CJK Compatibility Ideographs
        or 0xFF01 <= code <= 0xFF60  # Fullwidth ASCII variants
        or 0xFF65 <= code <= 0xFF9F  # Halfwidth Katakana
        or 0xFFE0 <= code <= 0xFFE6  # Fullwidth symbol variants
        or 0x1100 <= code <= 0x11FF  # Hangul Jamo
        or 0x3130 <= code <= 0x318F  # Hangul Compatibility Jamo
        or 0xAC00 <= code <= 0xD7AF  # Hangul Syllables
    )


def _is_latin_or_digit(ch: str) -> bool:
    """Return True if ch is a non-CJK alphanumeric character."""
    return bool(ch) and ch.isalnum() and not _is_cjk_or_cjk_punct(ch)


def smart_join_texts(upper: str, lower: str) -> tuple[str, int]:
    """Join two adjacent lines with context-aware spacing and return (merged, cursor_pos)."""
    if not upper:
        return lower, 0
    if not lower:
        return upper, len(upper)

    last_ch = upper[-1]
    first_ch = lower[0]

    if (
        last_ch.isspace()
        or first_ch.isspace()
        or _is_cjk_or_cjk_punct(last_ch)
        or _is_cjk_or_cjk_punct(first_ch)
    ):
        return upper + lower, len(upper)

    if (_is_latin_or_digit(last_ch) or last_ch in WESTERN_JOIN_PUNCT) and _is_latin_or_digit(first_ch):
        return f"{upper} {lower}", len(upper) + 1

    return upper + lower, len(upper)


def merge_edit_items(
    items: list[dict[str, Any]],
    target_index: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """Merge items[target_index + 1] into items[target_index] for both text and vi_text."""
    if target_index < 0 or target_index + 1 >= len(items):
        raise IndexError(f"Merge target index out of range: {target_index}")

    updated = renumber_edit_items(items)
    merged_text, cursor_pos = smart_join_texts(
        updated[target_index]["text"],
        updated[target_index + 1]["text"],
    )
    updated[target_index]["text"] = merged_text
    merged_vi, _ = smart_join_texts(
        str(updated[target_index].get("vi_text", "")),
        str(updated[target_index + 1].get("vi_text", "")),
    )
    if merged_vi:
        updated[target_index]["vi_text"] = merged_vi
    else:
        updated[target_index].pop("vi_text", None)
    updated.pop(target_index + 1)
    return renumber_edit_items(updated), target_index, cursor_pos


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


def get_default_selected_row(row_count: int) -> int:
    """Return the default 0-based selected row index for the edit table, or -1 if empty."""
    return 0 if row_count > 0 else -1


def compute_next_selected_row(current_index: int, row_count: int, delta: int) -> int:
    """Compute the next clamped 0-based row index for keyboard navigation without wrapping."""
    if row_count <= 0:
        return -1
    if current_index < 0 or current_index >= row_count:
        return 0 if delta >= 0 else row_count - 1
    return max(0, min(row_count - 1, current_index + delta))


def append_edit_items(
    items: list[dict[str, Any]],
    new_texts: Iterable[str],
    box_2d: Any = None,
) -> tuple[list[dict[str, Any]], int]:
    """Append non-empty text lines with optional box_2d."""
    clean_lines = [str(t).strip() for t in new_texts if str(t).strip()]
    base = renumber_edit_items(items)
    if not clean_lines:
        return base, -1
    first_new_idx = len(base)
    norm_box = normalize_box_2d(box_2d)
    for line in clean_lines:
        base.append(_make_edit_item(len(base) + 1, line, norm_box))
    return base, first_new_idx
