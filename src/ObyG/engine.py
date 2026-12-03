from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Iterable

MIN_THREADS = 1
MAX_THREADS = 4
DEFAULT_THREADS = 2
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_THINKING = "high"
THINKING_OPTIONS = ("minimal", "low", "medium", "high", "xhigh")
THINKING_UNSUPPORTED_LABEL = "none"
EXCLUDED_MODEL_MARKERS = ("-tts", "-image", "embedding", "imagen", "veo")
API_PROVIDER_AI_STUDIO = "Google AI Studio"
API_PROVIDER_VERTEX_EXPRESS = "Vertex AI Express"
API_MODE_OPTIONS = (API_PROVIDER_AI_STUDIO, API_PROVIDER_VERTEX_EXPRESS)
DEFAULT_API_MODE = API_PROVIDER_AI_STUDIO
PROMPT_MODE_MANGA_JP_EN = "manga_jp_en"
PROMPT_MODE_MANGA_VI = "manga_vi"
DEFAULT_PROMPT_MODE = PROMPT_MODE_MANGA_JP_EN
PROMPT_MODE_LABELS = {
    PROMPT_MODE_MANGA_JP_EN: "Manga (JP / EN)",
    PROMPT_MODE_MANGA_VI: "Manga Tiếng Việt (VI)",
}
PROMPT_MODE_BY_LABEL = {label: key for key, label in PROMPT_MODE_LABELS.items()}
THREAD_OPTIONS = ("1", "2", "3", "4")
DEFAULT_REQUEST_DELAY_SEC = 5.0
DEFAULT_MAX_RETRY_DELAY_SEC = 30.0
SLEEP_SLICE_SEC = 0.25
MAX_RECOMMENDED_BATCH_SIZE = 200
MAX_LOG_LINES = 500
CHECKPOINT_FILENAME = ".ObyG_checkpoint.json"
CHECKPOINT_VERSION = 1
MOVE_UP_ICON = "↑"
MOVE_DOWN_ICON = "↓"
UNDO_ICON = "↶"
REDO_ICON = "↷"
MAX_EDIT_HISTORY_STEPS = 50
EDIT_TYPING_DEBOUNCE_MS = 500
DRAG_THRESHOLD_PX = 5
WESTERN_JOIN_PUNCT = frozenset({",", ".", "!", "?", ":", ";"})


class FatalOcrError(Exception):
    """Unrecoverable error that terminates the active OCR batch."""


@dataclass(frozen=True)
class ModelOption:
    """Selectable Gemini model metadata with thinking capability flag."""

    name: str
    supports_thinking: bool = True


DEFAULT_FALLBACK_MODELS: tuple[ModelOption, ...] = (
    ModelOption("gemini-3.5-flash-lite", True),
    ModelOption("gemini-3.1-flash-lite", True),
)


@dataclass(frozen=True)
class AppConfig:
    """Persisted user configuration stored locally in ObyG_Data/config.json."""

    api_key: str = ""
    thinking_level: str = DEFAULT_THINKING
    num_threads: int = DEFAULT_THREADS
    model: str = DEFAULT_MODEL
    api_mode: str = DEFAULT_API_MODE
    prompt_mode: str = DEFAULT_PROMPT_MODE


@dataclass(frozen=True)
class RuntimeBatchConfig:
    """Atomic configuration snapshot shared across all active OCR workers."""

    api_key: str
    model: str
    thinking_level: str
    num_threads: int
    supports_thinking: bool = True
    api_mode: str = DEFAULT_API_MODE
    prompt_mode: str = DEFAULT_PROMPT_MODE


@dataclass(frozen=True)
class PageTask:
    """Single image OCR unit queued for processing."""

    page_index: int
    image_path: Path
    filename: str


@dataclass(frozen=True)
class PageResult:
    """Completed OCR output for a single page."""

    page_index: int
    filename: str
    items: list[dict[str, Any]]
    attempts: int
    elapsed_sec: float


@dataclass(frozen=True)
class BatchCheckpoint:
    """Persisted per-folder progress checkpoint without secrets."""

    version: int = CHECKPOINT_VERSION
    pages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


@dataclass(frozen=True)
class ProgressSnapshot:
    """Real-time batch progress snapshot including session-based ETA."""

    completed_total: int
    total: int
    completed_in_session: int
    active_threads: int
    elapsed_sec: float
    eta_sec: float | None


def format_duration(seconds: float) -> str:
    """Format elapsed seconds as MMmSSs."""
    total_secs = max(0, int(seconds))
    mins = total_secs // 60
    secs = total_secs % 60
    return f"{mins:02d}m{secs:02d}s"


def normalize_thinking_level(value: Any) -> str:
    """Return a valid thinking level, mapping legacy 'none' to 'minimal'."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate == THINKING_UNSUPPORTED_LABEL:
            return "minimal"
        if candidate in THINKING_OPTIONS:
            return candidate
    return DEFAULT_THINKING


def build_thinking_config_kwargs(thinking_level: str, supports_thinking: bool) -> dict[str, Any]:
    """Build ThinkingConfig kwargs when the selected model supports thinking."""
    if not supports_thinking or thinking_level == THINKING_UNSUPPORTED_LABEL:
        return {}
    return {"thinking_level": normalize_thinking_level(thinking_level)}


def normalize_api_mode(value: Any) -> str:
    """Return a valid API mode, defaulting to Google AI Studio."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in ("vertex ai express", "vertex_express", "vertex", "vertexai"):
            return API_PROVIDER_VERTEX_EXPRESS
    return DEFAULT_API_MODE


def normalize_prompt_mode(value: Any) -> str:
    """Return a valid prompt mode key from either a key or display label."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate in PROMPT_MODE_BY_LABEL:
            return PROMPT_MODE_BY_LABEL[candidate]
        if candidate.lower() in (
            PROMPT_MODE_MANGA_VI,
            "vi",
            "vietnamese",
            "manga tiếng việt (vi)",
            "manga tieng viet (vi)",
        ):
            return PROMPT_MODE_MANGA_VI
    return DEFAULT_PROMPT_MODE


def normalize_num_threads(value: Any) -> int:
    """Return an integer thread count clamped to MIN_THREADS..MAX_THREADS."""
    if isinstance(value, bool):
        return DEFAULT_THREADS
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return DEFAULT_THREADS
    if MIN_THREADS <= parsed <= MAX_THREADS:
        return parsed
    return DEFAULT_THREADS


def _emit_error(on_error: Callable[[str], None] | None, message: str) -> None:
    if on_error is not None:
        on_error(message)


def load_config(
    config_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> AppConfig:
    """Load AppConfig from JSON, preserving backward compatibility with api_key-only files."""
    if not config_file.exists():
        return AppConfig()

    try:
        raw_text = config_file.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        _emit_error(on_error, f"⚠️ Không thể đọc cấu hình {config_file.name}: {exc}")
        return AppConfig()

    if not isinstance(data, dict):
        _emit_error(on_error, f"⚠️ Cấu hình {config_file.name} không đúng định dạng JSON object.")
        return AppConfig()

    raw_key = data.get("api_key", "")
    api_key = raw_key.strip() if isinstance(raw_key, str) else ""
    thinking_level = normalize_thinking_level(data.get("thinking_level"))
    num_threads = normalize_num_threads(data.get("num_threads"))
    raw_model = data.get("model", "")
    model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else DEFAULT_MODEL
    api_mode = normalize_api_mode(data.get("api_mode"))
    prompt_mode = normalize_prompt_mode(data.get("prompt_mode"))
    return AppConfig(
        api_key=api_key,
        thinking_level=thinking_level,
        num_threads=num_threads,
        model=model,
        api_mode=api_mode,
        prompt_mode=prompt_mode,
    )


def save_config(
    config_file: Path,
    config: AppConfig,
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """Persist AppConfig to JSON without exposing secrets in error messages."""
    clean_model = config.model.strip() if isinstance(config.model, str) and config.model.strip() else DEFAULT_MODEL
    payload = {
        "api_key": config.api_key.strip(),
        "api_mode": normalize_api_mode(config.api_mode),
        "prompt_mode": normalize_prompt_mode(config.prompt_mode),
        "model": clean_model,
        "thinking_level": normalize_thinking_level(config.thinking_level),
        "num_threads": normalize_num_threads(config.num_threads),
    }
    try:
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể lưu cấu hình {config_file.name}: {exc}")
        return False


def load_checkpoint(
    checkpoint_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> BatchCheckpoint:
    """Load BatchCheckpoint from JSON, reporting corrupt or incompatible files."""
    if not checkpoint_file.exists():
        return BatchCheckpoint()

    try:
        data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _emit_error(on_error, f"⚠️ Không thể đọc checkpoint {checkpoint_file.name}: {exc}")
        return BatchCheckpoint()

    if not isinstance(data, dict) or data.get("version") != CHECKPOINT_VERSION:
        _emit_error(on_error, f"⚠️ Checkpoint {checkpoint_file.name} không hợp lệ hoặc sai phiên bản.")
        return BatchCheckpoint()

    raw_pages = data.get("pages", {})
    if not isinstance(raw_pages, dict):
        _emit_error(on_error, f"⚠️ Dữ liệu trang trong {checkpoint_file.name} không hợp lệ.")
        return BatchCheckpoint()

    clean_pages: dict[str, list[dict[str, Any]]] = {}
    for filename, items in raw_pages.items():
        if isinstance(filename, str) and isinstance(items, list):
            clean_pages[filename] = items
    return BatchCheckpoint(version=CHECKPOINT_VERSION, pages=clean_pages)


def save_checkpoint(
    checkpoint_file: Path,
    pages: dict[str, list[dict[str, Any]]],
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """Atomically write checkpoint pages via temp file + os.replace."""
    payload = {
        "version": CHECKPOINT_VERSION,
        "pages": pages,
    }
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    try:
        checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_file, checkpoint_file)
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể lưu checkpoint {checkpoint_file.name}: {exc}")
        return False


def clear_checkpoint(
    checkpoint_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """Remove checkpoint file if present."""
    if not checkpoint_file.exists():
        return True
    try:
        checkpoint_file.unlink()
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể xóa checkpoint {checkpoint_file.name}: {exc}")
        return False


def estimate_remaining_seconds(
    completed_in_session: int,
    remaining_pages: int,
    elapsed_sec: float,
) -> float | None:
    """Estimate remaining seconds from current-session throughput."""
    if completed_in_session <= 0 or remaining_pages <= 0:
        return 0.0 if remaining_pages <= 0 and completed_in_session > 0 else None
    avg_per_page = max(0.0, elapsed_sec) / completed_in_session
    return avg_per_page * remaining_pages


def format_progress_status(
    completed: int,
    total: int,
    active_threads: int,
    eta_sec: float | None,
) -> str:
    """Format progress bar status label with percentage and ETA."""
    pct = int(round((completed / total) * 100)) if total > 0 else 100
    eta_str = format_duration(eta_sec) if eta_sec is not None else "--"
    return f"Processing {completed}/{total} ({active_threads} luồng) — {pct}% | ETA: {eta_str}"


def trim_log_lines(lines: list[str], max_lines: int = MAX_LOG_LINES) -> list[str]:
    """Keep at most the newest max_lines entries."""
    if max_lines <= 0:
        return []
    if len(lines) <= max_lines:
        return list(lines)
    return list(lines[-max_lines:])


def next_edit_item_id(items: list[dict[str, Any]]) -> int:
    """Return max existing edit item id + 1, or 1 when empty."""
    max_id = 0
    for item in items:
        try:
            max_id = max(max_id, int(item.get("id", 0)))
        except (TypeError, ValueError):
            continue
    return max_id + 1


def _copy_edit_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy edit items while preserving positive sticky integer ids."""
    copied: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        raw_id = item.get("id")
        try:
            item_id = int(raw_id)
            if item_id <= 0:
                item_id = idx + 1
        except (TypeError, ValueError):
            item_id = idx + 1
        copied.append({"id": item_id, "text": str(item.get("text", ""))})
    return copied


def renumber_edit_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return edit items with sequential 1-based id values."""
    return [{"id": idx + 1, "text": str(item.get("text", ""))} for idx, item in enumerate(items)]


def split_edit_item_at_cursor(
    items: list[dict[str, Any]],
    index: int,
    cursor_pos: int,
) -> tuple[list[dict[str, Any]], int]:
    """Split edit item at index around cursor_pos and return (updated_items, new_index)."""
    if index < 0 or index >= len(items):
        raise IndexError(f"Edit item index out of range: {index}")

    raw_text = str(items[index].get("text", ""))
    clamped = max(0, min(int(cursor_pos), len(raw_text)))
    before = raw_text[:clamped].rstrip()
    after = raw_text[clamped:].lstrip()

    updated = _copy_edit_items(items)
    new_id = next_edit_item_id(updated)
    updated[index]["text"] = before
    updated.insert(index + 1, {"id": new_id, "text": after})
    return updated, index + 1


def normalize_pasted_single_line(text: str) -> str:
    """Collapse CR/LF line breaks in pasted text into spaces for single-line edit rows."""
    return re.sub(r"[\r\n]+", " ", text)


def move_edit_item(
    items: list[dict[str, Any]],
    index: int,
    direction: int,
) -> tuple[list[dict[str, Any]], int]:
    """Move an edit item up (-1) or down (+1) by one slot while preserving sticky ids."""
    if direction not in (-1, 1):
        raise ValueError(f"direction must be -1 or 1, got {direction}")

    updated = _copy_edit_items(items)
    target = index + direction
    if not (0 <= index < len(updated)) or not (0 <= target < len(updated)):
        return updated, index

    updated[index], updated[target] = updated[target], updated[index]
    return updated, target


def reorder_edit_item(
    items: list[dict[str, Any]],
    from_index: int,
    to_index: int,
) -> tuple[list[dict[str, Any]], int]:
    """Move an edit item from from_index to to_index while preserving sticky ids."""
    updated = _copy_edit_items(items)
    if not updated or not (0 <= from_index < len(updated)):
        return updated, from_index

    clamped_to = max(0, min(to_index, len(updated) - 1))
    if from_index == clamped_to:
        return updated, from_index

    moved = updated.pop(from_index)
    updated.insert(clamped_to, moved)
    return updated, clamped_to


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
    """Merge items[target_index + 1] into items[target_index] while preserving sticky ids."""
    if target_index < 0 or target_index + 1 >= len(items):
        raise IndexError(f"Merge target index out of range: {target_index}")

    updated = _copy_edit_items(items)
    merged_text, cursor_pos = smart_join_texts(
        updated[target_index]["text"],
        updated[target_index + 1]["text"],
    )
    updated[target_index]["text"] = merged_text
    updated.pop(target_index + 1)
    return updated, target_index, cursor_pos


@dataclass(frozen=True)
class EditSnapshot:
    """Immutable per-page editor state snapshot for Undo/Redo."""

    items: tuple[tuple[int, str], ...]
    selected_row: int = -1
    cursor_pos: int = 0

    @classmethod
    def from_items(
        cls,
        items: list[dict[str, Any]],
        selected_row: int = -1,
        cursor_pos: int = 0,
    ) -> "EditSnapshot":
        normalized = _copy_edit_items(items)
        if not normalized:
            return cls(items=(), selected_row=-1, cursor_pos=0)
        clamped_row = max(0, min(int(selected_row), len(normalized) - 1)) if selected_row >= 0 else -1
        if clamped_row >= 0:
            max_cursor = len(normalized[clamped_row]["text"])
            clamped_cursor = max(0, min(int(cursor_pos), max_cursor))
        else:
            clamped_cursor = 0
        frozen_items = tuple((item["id"], item["text"]) for item in normalized)
        return cls(items=frozen_items, selected_row=clamped_row, cursor_pos=clamped_cursor)

    def to_items(self) -> list[dict[str, Any]]:
        return [{"id": item_id, "text": text} for item_id, text in self.items]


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


def format_page_export_lines(items: list[dict[str, Any]]) -> list[str]:
    """Return non-empty trimmed text lines for final chapter_ocr.txt export."""
    lines: list[str] = []
    for item in items:
        clean_line = str(item.get("text", "")).strip()
        if clean_line:
            lines.append(clean_line)
    return lines


def append_edit_items(
    items: list[dict[str, Any]],
    new_texts: Iterable[str],
) -> tuple[list[dict[str, Any]], int]:
    """Append non-empty text lines with sticky max(id)+1 ids and return (updated, first_new_idx)."""
    clean_lines = [str(t).strip() for t in new_texts if str(t).strip()]
    base = _copy_edit_items(items)
    if not clean_lines:
        return base, -1
    first_new_idx = len(base)
    next_id = next_edit_item_id(base)
    for offset, line in enumerate(clean_lines):
        base.append({"id": next_id + offset, "text": line})
    return base, first_new_idx


def map_canvas_rect_to_image_box(
    canvas_rect: tuple[float, float, float, float],
    img_offset: tuple[float, float],
    displayed_size: tuple[int, int],
    orig_size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """Map canvas rectangle to clamped full-resolution pixel box (or None if < 4px)."""
    disp_w, disp_h = displayed_size
    orig_w, orig_h = orig_size
    if disp_w <= 0 or disp_h <= 0 or orig_w <= 0 or orig_h <= 0:
        return None

    x1, y1, x2, y2 = canvas_rect
    left = min(float(x1), float(x2)) - float(img_offset[0])
    right = max(float(x1), float(x2)) - float(img_offset[0])
    top = min(float(y1), float(y2)) - float(img_offset[1])
    bottom = max(float(y1), float(y2)) - float(img_offset[1])

    left = max(0.0, min(left, float(disp_w)))
    right = max(0.0, min(right, float(disp_w)))
    top = max(0.0, min(top, float(disp_h)))
    bottom = max(0.0, min(bottom, float(disp_h)))

    scale_x = float(orig_w) / float(disp_w)
    scale_y = float(orig_h) / float(disp_h)
    img_left = max(0, min(orig_w, int(round(left * scale_x))))
    img_right = max(0, min(orig_w, int(round(right * scale_x))))
    img_top = max(0, min(orig_h, int(round(top * scale_y))))
    img_bottom = max(0, min(orig_h, int(round(bottom * scale_y))))

    if (img_right - img_left) < 4 or (img_bottom - img_top) < 4:
        return None
    return (img_left, img_top, img_right, img_bottom)


def prepare_cropped_image_bytes(
    image_path: Path,
    crop_box: tuple[int, int, int, int],
) -> tuple[bytes, str]:
    """Crop image at full original resolution without downscaling and encode as PNG bytes."""
    from PIL import Image, ImageOps

    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        orig_w, orig_h = img.size
        left = max(0, min(int(crop_box[0]), orig_w))
        top = max(0, min(int(crop_box[1]), orig_h))
        right = max(0, min(int(crop_box[2]), orig_w))
        bottom = max(0, min(int(crop_box[3]), orig_h))
        if right <= left or bottom <= top:
            raise ValueError(f"Invalid crop box {crop_box} for image size {(orig_w, orig_h)}")
        cropped = img.crop((left, top, right, bottom))
        if cropped.mode not in ("RGB", "RGBA", "L"):
            cropped = cropped.convert("RGB")
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        return buf.getvalue(), "image/png"


def build_default_export_path(image_files: list[Path]) -> Path:
    """Return default <folder_name>.txt inside the chapter folder (fallback chapter_ocr.txt)."""
    if not image_files:
        return Path("chapter_ocr.txt")
    parent = Path(image_files[0]).parent
    folder_name = parent.name.strip()
    if folder_name:
        return parent / f"{folder_name}.txt"
    return parent / "chapter_ocr.txt"


def format_chapter_export_text(
    image_files: list[Path],
    ocr_results: dict[int, list[dict[str, Any]]],
) -> str:
    """Format full chapter export text with 2 blank lines (\\n\\n\\n) separating pages."""
    if not image_files:
        return ""
    blocks: list[str] = []
    for i, img_path in enumerate(image_files):
        filename = Path(img_path).name
        lines = format_page_export_lines(ocr_results.get(i, []))
        if lines:
            blocks.append(f"/{filename}\n" + "\n".join(lines))
        else:
            blocks.append(f"/{filename}")
    return "\n\n\n".join(blocks) + "\n"


def build_checkpoint_path(checkpoints_dir: Path, chapter_dir: Path) -> Path:
    """Build project-scoped checkpoint path <slug>_<hash8>.json from chapter_dir."""
    resolved = os.path.normcase(str(Path(chapter_dir).resolve()))
    hash8 = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:8]
    raw_name = Path(chapter_dir).name.strip()
    slug = re.sub(r'[<>:"/\\|?*\s]+', "_", raw_name).strip("._")[:40]
    if not slug:
        slug = "root"
    return Path(checkpoints_dir) / f"{slug}_{hash8}.json"


def filter_and_sort_models(raw_models: Iterable[Any]) -> list[ModelOption]:
    """Filter Gemini generateContent models suitable for OCR and sort with defaults first."""
    seen: dict[str, ModelOption] = {}
    for item in raw_models:
        raw_name = str(getattr(item, "name", "") or "").strip()
        clean_name = raw_name[7:] if raw_name.startswith("models/") else raw_name
        if not clean_name.startswith("gemini-"):
            continue
        lower_name = clean_name.lower()
        if any(marker in lower_name for marker in EXCLUDED_MODEL_MARKERS):
            continue
        actions = getattr(item, "supported_actions", None) or ()
        if "generateContent" not in actions:
            continue
        if clean_name not in seen:
            seen[clean_name] = ModelOption(
                name=clean_name,
                supports_thinking=bool(getattr(item, "thinking", False)),
            )

    priority_names = [m.name for m in DEFAULT_FALLBACK_MODELS]
    prioritized = [seen[name] for name in priority_names if name in seen]
    others = sorted(
        (opt for name, opt in seen.items() if name not in priority_names),
        key=lambda opt: opt.name,
        reverse=True,
    )
    return prioritized + others


def detect_api_provider(api_key: str) -> str:
    """Detect whether api_key belongs to Vertex AI Express ('AQ.') or Google AI Studio."""
    return API_PROVIDER_VERTEX_EXPRESS if is_vertex_express_key(api_key) else API_PROVIDER_AI_STUDIO


def create_genai_client(
    api_key: str,
    api_mode: str = DEFAULT_API_MODE,
    genai_module: Any = None,
) -> Any:
    """Create a google.genai Client routed by explicit api_mode (defaulting to Google AI Studio)."""
    clean_key = api_key.strip() if isinstance(api_key, str) else ""
    if not clean_key:
        raise ValueError("API key must not be empty.")
    if genai_module is None:
        from google import genai as genai_module
    if normalize_api_mode(api_mode) == API_PROVIDER_VERTEX_EXPRESS:
        return genai_module.Client(vertexai=True, api_key=clean_key)
    return genai_module.Client(api_key=clean_key)


def fetch_available_models(
    api_key: str,
    client_factory: Callable[[str], Any] | None = None,
    api_mode: str = DEFAULT_API_MODE,
) -> list[ModelOption]:
    """Fetch and filter available Gemini models for Google AI Studio or Vertex AI Express."""
    clean_key = api_key.strip() if isinstance(api_key, str) else ""
    if not clean_key:
        raise ValueError("API key must not be empty.")

    if client_factory is not None:
        client = client_factory(clean_key)
    else:
        client = create_genai_client(clean_key, api_mode=api_mode)

    return filter_and_sort_models(client.models.list())


_FATAL_STATUS_CODES = {400, 401, 403, 404}
_FATAL_ERROR_MARKERS = (
    "API_KEY_INVALID",
    "PERMISSION_DENIED",
    "UNAUTHENTICATED",
    "NOT_FOUND",
    "INVALID_ARGUMENT",
)


def is_vertex_express_key(api_key: str) -> bool:
    """Return True when the API key uses the Vertex AI Express 'AQ.' prefix."""
    return isinstance(api_key, str) and api_key.strip().startswith("AQ.")


def is_fatal_api_error(exc: Exception) -> bool:
    """Classify permanent auth/config/model API errors as fatal (non-retryable)."""
    for attr in ("code", "status_code"):
        status = getattr(exc, attr, None)
        if isinstance(status, int) and status in _FATAL_STATUS_CODES:
            return True

    upper_msg = str(exc).upper()
    if any(marker in upper_msg for marker in _FATAL_ERROR_MARKERS):
        return True
    return any(re.search(rf"\b{code}\b", upper_msg) for code in _FATAL_STATUS_CODES)


def _sanitize_error_message(exc: Exception, api_key: str) -> str:
    """Redact API key from exception text and keep first line concise."""
    first_line = str(exc).split("\n")[0]
    if api_key:
        first_line = first_line.replace(api_key, "***")
    return first_line[:220]


class OcrBatchRunner:
    """Dynamic multi-threaded batch OCR coordinator with strict page-order output."""

    def __init__(
        self,
        image_files: list[Path],
        output_file: Path,
        initial_config: RuntimeBatchConfig,
        ocr_page_fn: Callable[[Path, RuntimeBatchConfig], list[dict[str, Any]]],
        on_log: Callable[[str], None] | None = None,
        on_progress: Callable[[int, int, int], None] | None = None,
        on_progress_snapshot: Callable[[ProgressSnapshot], None] | None = None,
        on_page_started: Callable[[PageTask], None] | None = None,
        on_page_completed: Callable[[PageResult], None] | None = None,
        on_complete: Callable[[dict[int, PageResult]], None] | None = None,
        on_fatal_error: Callable[[Exception], None] | None = None,
        checkpoint_file: Path | None = None,
        initial_completed_pages: dict[str, list[dict[str, Any]]] | None = None,
        request_delay: float = DEFAULT_REQUEST_DELAY_SEC,
        max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SEC,
        sleep_slice: float = SLEEP_SLICE_SEC,
        clear_on_complete: bool = True,
    ) -> None:
        self._image_files = list(image_files)
        self._output_file = Path(output_file)
        self._config = self._validate_config(initial_config)
        self._ocr_page_fn = ocr_page_fn
        self._on_log = on_log
        self._on_progress = on_progress
        self._on_progress_snapshot = on_progress_snapshot
        self._on_page_started = on_page_started
        self._on_page_completed = on_page_completed
        self._on_complete = on_complete
        self._on_fatal_error = on_fatal_error
        self._checkpoint_file = Path(checkpoint_file) if checkpoint_file is not None else None
        self._initial_completed_pages = dict(initial_completed_pages or {})
        self._request_delay = max(0.0, float(request_delay))
        self._max_retry_delay = max(0.1, float(max_retry_delay))
        self._sleep_slice = max(0.005, float(sleep_slice))
        self._clear_on_complete = bool(clear_on_complete)

        self._lock = threading.Lock()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._done_event = threading.Event()

        self._pending: deque[PageTask] = deque()
        self._total = len(self._image_files)
        self._results: dict[int, PageResult] = {}
        self._next_flush_index = 0
        self._completed_count = 0
        self._completed_in_session = 0
        self._in_flight_count = 0
        self._live_workers = 0
        self._desired_workers = 0
        self._batch_start_time = 0.0
        self._fatal_error: Exception | None = None
        self._finished_notified = False
        self._threads: list[threading.Thread] = []

    @staticmethod
    def _validate_config(cfg: RuntimeBatchConfig) -> RuntimeBatchConfig:
        clean_key = cfg.api_key.strip()
        if not clean_key:
            raise ValueError("API key must not be empty.")
        clean_model = cfg.model.strip() or DEFAULT_MODEL
        threads = normalize_num_threads(cfg.num_threads)
        supports_thinking = bool(cfg.supports_thinking)
        raw_thinking = str(cfg.thinking_level).strip().lower() if isinstance(cfg.thinking_level, str) else ""
        thinking = (
            THINKING_UNSUPPORTED_LABEL
            if (not supports_thinking or raw_thinking == THINKING_UNSUPPORTED_LABEL)
            else normalize_thinking_level(cfg.thinking_level)
        )
        return RuntimeBatchConfig(
            api_key=clean_key,
            model=clean_model,
            thinking_level=thinking,
            num_threads=threads,
            supports_thinking=supports_thinking,
            api_mode=normalize_api_mode(cfg.api_mode),
        )

    def _log(self, msg: str) -> None:
        if self._on_log is not None:
            self._on_log(msg)

    def _spawn_worker(self) -> None:
        self._live_workers += 1
        worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._threads.append(worker)
        worker.start()

    def start(self) -> None:
        """Start the batch run, pre-populating any resumed checkpoint pages."""
        self._batch_start_time = time.time()
        if self._output_file.exists():
            self._output_file.unlink()

        if self._total == 0:
            self._done_event.set()
            if self._on_complete is not None:
                self._on_complete({})
            return

        restored_results: list[PageResult] = []
        with self._lock:
            for i, path in enumerate(self._image_files):
                if path.name in self._initial_completed_pages:
                    res = PageResult(
                        page_index=i,
                        filename=path.name,
                        items=self._initial_completed_pages[path.name],
                        attempts=0,
                        elapsed_sec=0.0,
                    )
                    self._results[i] = res
                    self._completed_count += 1
                    restored_results.append(res)
                else:
                    self._pending.append(PageTask(page_index=i, image_path=path, filename=path.name))

            self._flush_contiguous_locked()
            completed_now = self._completed_count
            pending_count = len(self._pending)

        for res in restored_results:
            if self._on_page_completed is not None:
                self._on_page_completed(res)

        if completed_now > 0:
            active_now = min(self._config.num_threads, pending_count) if pending_count > 0 else 0
            if self._on_progress is not None:
                self._on_progress(completed_now, self._total, active_now)
            if self._on_progress_snapshot is not None:
                self._on_progress_snapshot(
                    ProgressSnapshot(
                        completed_total=completed_now,
                        total=self._total,
                        completed_in_session=0,
                        active_threads=active_now,
                        elapsed_sec=0.0,
                        eta_sec=0.0 if pending_count == 0 else None,
                    )
                )

        if pending_count == 0:
            if self._checkpoint_file is not None and self._clear_on_complete:
                clear_checkpoint(self._checkpoint_file, on_error=self._log)
            self._done_event.set()
            if self._on_complete is not None:
                self._on_complete(dict(self._results))
            return

        with self._lock:
            target = min(self._config.num_threads, pending_count)
            self._desired_workers = target
            for _ in range(target):
                self._spawn_worker()

    def pause(self) -> None:
        """Pause all workers before next page, during request_delay, and during retry sleeps."""
        self._pause_event.clear()

    def resume(self, new_config: RuntimeBatchConfig) -> None:
        """Apply updated config and resume all workers, scaling worker count dynamically."""
        validated = self._validate_config(new_config)
        with self._lock:
            self._config = validated
            remaining_work = len(self._pending) + self._in_flight_count
            if remaining_work > 0 and self._fatal_error is None:
                self._desired_workers = min(validated.num_threads, remaining_work)
                while self._live_workers < self._desired_workers:
                    self._spawn_worker()
            else:
                self._desired_workers = 0
        self._pause_event.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until all pages finish or a fatal error terminates the batch."""
        return self._done_event.wait(timeout=timeout)

    def _interruptible_sleep(self, duration: float) -> None:
        """Sleep in short slices while honoring pause state and fatal abort."""
        slept = 0.0
        while slept < duration:
            with self._lock:
                if self._fatal_error is not None:
                    return
            self._pause_event.wait()
            with self._lock:
                if self._fatal_error is not None:
                    return
            step = min(self._sleep_slice, duration - slept)
            time.sleep(step)
            slept += step

    def _flush_contiguous_locked(self) -> None:
        """Append contiguous completed pages starting at _next_flush_index (caller holds _lock)."""
        while self._next_flush_index in self._results:
            res = self._results[self._next_flush_index]
            plain_text = "\n".join(item["text"] for item in res.items)
            with open(self._output_file, "a", encoding="utf-8") as out:
                out.write(f"/{res.filename}\n{plain_text}\n\n")
            self._next_flush_index += 1

    def _abort_fatal(self, exc: Exception) -> None:
        notify_cb = None
        with self._lock:
            if self._fatal_error is None:
                self._fatal_error = exc
                self._pending.clear()
                self._desired_workers = 0
                notify_cb = self._on_fatal_error
        self._pause_event.set()
        self._log(f"\nFATAL ERROR: {exc}")
        if notify_cb is not None:
            notify_cb(exc)
        self._done_event.set()

    def _worker_loop(self) -> None:
        try:
            while True:
                self._pause_event.wait()

                with self._lock:
                    if self._fatal_error is not None:
                        return
                    if self._live_workers > self._desired_workers:
                        return
                    if not self._pending:
                        return
                    task = self._pending.popleft()
                    self._in_flight_count += 1
                    cfg_snapshot = self._config

                if self._on_page_started is not None:
                    self._on_page_started(task)

                start_elapsed = time.time() - self._batch_start_time
                self._log(
                    f"[{task.page_index + 1:03d}/{self._total:03d} | {format_duration(start_elapsed)}] "
                    f"⏳ Đang thực hiện OCR ảnh {task.filename}..."
                )

                attempt = 0
                items: list[dict[str, Any]] = []
                while True:
                    self._pause_event.wait()
                    with self._lock:
                        if self._fatal_error is not None:
                            return
                        cfg_snapshot = self._config

                    try:
                        items = self._ocr_page_fn(task.image_path, cfg_snapshot)
                        break
                    except FatalOcrError:
                        raise
                    except Exception as exc:
                        attempt += 1
                        wait_time = min(2 ** attempt, self._max_retry_delay)
                        current_elapsed = time.time() - self._batch_start_time
                        err_msg = _sanitize_error_message(exc, cfg_snapshot.api_key)
                        self._log(
                            f"[{task.page_index + 1:03d}/{self._total:03d} | {format_duration(current_elapsed)}] "
                            f"⚠️ Gặp lỗi OCR ảnh {task.filename}! Đang retry lại (lần {attempt}) sau {wait_time}s... [{err_msg}]"
                        )
                        self._interruptible_sleep(wait_time)

                end_elapsed = time.time() - self._batch_start_time
                result = PageResult(
                    page_index=task.page_index,
                    filename=task.filename,
                    items=items,
                    attempts=attempt,
                    elapsed_sec=end_elapsed,
                )

                complete_cb = None
                results_snapshot: dict[int, PageResult] | None = None
                is_batch_done = False
                completed_now = 0
                active_now = 0
                has_more_pending = False

                with self._lock:
                    self._in_flight_count -= 1
                    if self._fatal_error is not None:
                        return
                    self._results[task.page_index] = result
                    self._flush_contiguous_locked()
                    self._completed_count += 1
                    self._completed_in_session += 1
                    completed_now = self._completed_count
                    session_done = self._completed_in_session
                    has_more_pending = len(self._pending) > 0
                    active_now = min(self._desired_workers, self._live_workers)
                    if self._checkpoint_file is not None:
                        cp_pages = {res.filename: res.items for res in self._results.values()}
                        save_checkpoint(self._checkpoint_file, cp_pages, on_error=self._log)
                    if self._completed_count == self._total and not self._finished_notified:
                        self._finished_notified = True
                        is_batch_done = True
                        complete_cb = self._on_complete
                        results_snapshot = dict(self._results)

                if self._on_page_completed is not None:
                    self._on_page_completed(result)
                if self._on_progress is not None:
                    self._on_progress(completed_now, self._total, active_now)
                if self._on_progress_snapshot is not None:
                    eta_sec = estimate_remaining_seconds(
                        completed_in_session=session_done,
                        remaining_pages=self._total - completed_now,
                        elapsed_sec=end_elapsed,
                    )
                    self._on_progress_snapshot(
                        ProgressSnapshot(
                            completed_total=completed_now,
                            total=self._total,
                            completed_in_session=session_done,
                            active_threads=active_now,
                            elapsed_sec=end_elapsed,
                            eta_sec=eta_sec,
                        )
                    )

                plain_text = "\n".join(item["text"] for item in items)
                retry_note = f" (sau {attempt} lần retry)" if attempt > 0 else ""
                no_text_note = " [Trang không có chữ]" if not plain_text.strip() else ""
                self._log(
                    f"[{task.page_index + 1:03d}/{self._total:03d} | {format_duration(end_elapsed)}] "
                    f"✓ Đã hoàn tất OCR ảnh {task.filename}{retry_note}{no_text_note}\n"
                    + ("-" * 60)
                )

                if is_batch_done:
                    if self._checkpoint_file is not None and self._clear_on_complete:
                        clear_checkpoint(self._checkpoint_file, on_error=self._log)
                    if complete_cb is not None and results_snapshot is not None:
                        complete_cb(results_snapshot)
                    self._done_event.set()
                    return

                if has_more_pending and self._request_delay > 0:
                    self._interruptible_sleep(self._request_delay)

        except Exception as exc:
            self._abort_fatal(exc)
        finally:
            with self._lock:
                self._live_workers = max(0, self._live_workers - 1)
                if self._in_flight_count > 0 and self._fatal_error is not None:
                    self._in_flight_count = max(0, self._in_flight_count - 1)
