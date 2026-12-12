"""Configuration, checkpoint persistence, and normalization helpers for ObyG."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable, Iterable

MIN_THREADS = 1
MAX_THREADS = 8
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
PROMPT_MODE_MANGA_JP_SFX = "manga_jp_sfx"
PROMPT_MODE_MANGA_VI = "manga_vi"
DEFAULT_PROMPT_MODE = PROMPT_MODE_MANGA_JP_EN
PROMPT_MODE_LABELS = {
    PROMPT_MODE_MANGA_JP_EN: "Manga (JP / EN)",
    PROMPT_MODE_MANGA_JP_SFX: "Manga (JP + SFX)",
    PROMPT_MODE_MANGA_VI: "Manga Tiếng Việt (VI)",
}
PROMPT_MODE_BY_LABEL = {label: key for key, label in PROMPT_MODE_LABELS.items()}
THEME_DARK = "dark"
THEME_LIGHT = "light"
DEFAULT_THEME = THEME_DARK
EDITOR_TEXT_SIZE_SMALL = "small"
EDITOR_TEXT_SIZE_MEDIUM = "medium"
EDITOR_TEXT_SIZE_LARGE = "large"
EDITOR_TEXT_SIZES = (
    EDITOR_TEXT_SIZE_SMALL,
    EDITOR_TEXT_SIZE_MEDIUM,
    EDITOR_TEXT_SIZE_LARGE,
)
DEFAULT_EDITOR_TEXT_SIZE = EDITOR_TEXT_SIZE_MEDIUM
EDITOR_TEXT_SIZE_LABELS = {
    EDITOR_TEXT_SIZE_SMALL: "Nhỏ",
    EDITOR_TEXT_SIZE_MEDIUM: "Vừa",
    EDITOR_TEXT_SIZE_LARGE: "Lớn",
}
EDITOR_TEXT_SIZE_BY_LABEL = {label: key for key, label in EDITOR_TEXT_SIZE_LABELS.items()}
MIN_EDITOR_FONT_PX = 10
MAX_EDITOR_FONT_PX = 32
DEFAULT_EDITOR_FONT_PX = 14
LEGACY_EDITOR_FONT_PX_MAP = {
    EDITOR_TEXT_SIZE_SMALL: 12,
    EDITOR_TEXT_SIZE_MEDIUM: 14,
    EDITOR_TEXT_SIZE_LARGE: 16,
}
TRANSLATION_VIEW_TOGGLE = "toggle"
TRANSLATION_VIEW_SPLIT3 = "split3"
TRANSLATION_VIEW_INTERLEAVED = "interleaved"
TRANSLATION_VIEW_MODES = (
    TRANSLATION_VIEW_TOGGLE,
    TRANSLATION_VIEW_SPLIT3,
    TRANSLATION_VIEW_INTERLEAVED,
)
DEFAULT_TRANSLATION_VIEW_MODE = TRANSLATION_VIEW_TOGGLE
EXPORT_BILINGUAL_SEPARATE = "separate"
EXPORT_BILINGUAL_INTERLEAVED = "interleaved"
EXPORT_BILINGUAL_ALL = "all"
EXPORT_BILINGUAL_MODES = (
    EXPORT_BILINGUAL_SEPARATE,
    EXPORT_BILINGUAL_INTERLEAVED,
    EXPORT_BILINGUAL_ALL,
)
DEFAULT_BILINGUAL_EXPORT_MODE = EXPORT_BILINGUAL_ALL
DEFAULT_EXPORT_JP_PREFIX = "// "
DEFAULT_EXPORT_VI_PREFIX = ""
DEFAULT_EXPORT_PAIR_SEPARATOR = "blank"
TRANSLATION_VIEW_LABELS = {
    TRANSLATION_VIEW_TOGGLE: "Đổi JP/VI",
    TRANSLATION_VIEW_SPLIT3: "3 cột",
    TRANSLATION_VIEW_INTERLEAVED: "So le",
}
TRANSLATION_VIEW_BY_LABEL = {label: key for key, label in TRANSLATION_VIEW_LABELS.items()}
TRANSLATION_MODE_AFTER = "after"
TRANSLATION_MODE_BEFORE = "before"
TRANSLATION_MODES = (
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
)
DEFAULT_TRANSLATION_MODE = TRANSLATION_MODE_AFTER
TRANSLATION_MODE_LABELS = {
    TRANSLATION_MODE_AFTER: "Dịch sau",
    TRANSLATION_MODE_BEFORE: "Dịch trước",
}
TRANSLATION_MODE_BY_LABEL = {label: key for key, label in TRANSLATION_MODE_LABELS.items()}
HONORIFICS_DROP = "drop"
HONORIFICS_KEEP = "keep"
HONORIFICS_MODES = (HONORIFICS_DROP, HONORIFICS_KEEP)
DEFAULT_HONORIFICS_MODE = HONORIFICS_DROP
HONORIFICS_LABELS = {
    HONORIFICS_DROP: "Bỏ hậu tố (Việt hóa)",
    HONORIFICS_KEEP: "Giữ hậu tố (-san, -kun...)",
}
HONORIFICS_BY_LABEL = {label: key for key, label in HONORIFICS_LABELS.items()}
THREAD_OPTIONS = tuple(str(n) for n in range(MIN_THREADS, MAX_THREADS + 1))
DEFAULT_REQUEST_DELAY_SEC = 5.0
DEFAULT_MAX_RETRY_DELAY_SEC = 30.0
MAX_PAGE_RETRIES = 10  # after this many failed retries a page is skipped and reported
MAX_CONSECUTIVE_SKIPS = 3
SLEEP_SLICE_SEC = 0.25
MAX_RECOMMENDED_BATCH_SIZE = 200
MAX_LOG_LINES = 500
CHECKPOINT_VERSION = 1
MAX_503_RETRIES = 5
DEFAULT_RATE_PAUSE_SEC = 60.0
RATE_WINDOW_SEC = 60.0
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3

MIN_EDIT_SPLIT_RATIO = 0.25
MAX_EDIT_SPLIT_RATIO = 0.75
DEFAULT_EDIT_SPLIT_RATIO = 0.54
MIN_EDIT_PANE_WIDTH_PX = 320
SETUP_LEFT_WEIGHT = 54
SETUP_RIGHT_WEIGHT = 46
SETUP_MIN_PANE_WIDTH_PX = 520
SPLIT_WEIGHT_SCALE = 1000
SPLIT_DIVIDER_WIDTH_PX = 16

DATA_DIR_ENV_VAR = "OBYG_DATA_DIR"


def resolve_data_dir(
    is_frozen: bool | None = None,
    local_appdata: str | None = None,
) -> Path:
    """Return $OBYG_DATA_DIR if set, else %LOCALAPPDATA%\\ObyG\\ObyG_Data when frozen (.exe), else cwd/ObyG_Data."""
    override = os.environ.get(DATA_DIR_ENV_VAR, "").strip()
    if override:
        return Path(override)
    frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else bool(is_frozen)
    if frozen:
        base_local = local_appdata or os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base_local) / "ObyG" / "ObyG_Data"
    return Path(os.getcwd()) / "ObyG_Data"


BASE_DIR = resolve_data_dir()
CONFIG_FILE = BASE_DIR / "config.json"
CHECKPOINTS_DIR = BASE_DIR / "checkpoints"
LOGS_DIR = BASE_DIR / "logs"


@dataclass(frozen=True)
class AppConfig:
    """Persisted user configuration stored locally in ObyG_Data/config.json."""

    api_key: str = ""
    thinking_level: str = DEFAULT_THINKING
    num_threads: int = DEFAULT_THREADS
    model: str = DEFAULT_MODEL
    api_mode: str = DEFAULT_API_MODE
    prompt_mode: str = DEFAULT_PROMPT_MODE
    export_furigana: bool = False
    theme: str = DEFAULT_THEME
    translation_view_mode: str = DEFAULT_TRANSLATION_VIEW_MODE
    translation_mode: str = DEFAULT_TRANSLATION_MODE
    translation_honorifics: str = DEFAULT_HONORIFICS_MODE
    translation_context_enabled: bool = False
    translation_context_text: str = ""
    rpm_overrides: dict[str, int] = field(default_factory=dict)
    edit_split_ratio: float = DEFAULT_EDIT_SPLIT_RATIO
    ocr_api_keys: tuple[str, ...] = ()
    editor_text_size: str = DEFAULT_EDITOR_TEXT_SIZE
    editor_font_px: int = DEFAULT_EDITOR_FONT_PX
    bilingual_export_mode: str = DEFAULT_BILINGUAL_EXPORT_MODE
    export_jp_prefix: str = DEFAULT_EXPORT_JP_PREFIX
    export_vi_prefix: str = DEFAULT_EXPORT_VI_PREFIX
    export_pair_separator: str = DEFAULT_EXPORT_PAIR_SEPARATOR
    export_include_line_numbers: bool = False
    check_update: bool = True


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
    ocr_api_keys: tuple[str, ...] = ()

    @property
    def all_ocr_keys(self) -> tuple[str, ...]:
        """Return ordered unique OCR keys starting with primary api_key."""
        return build_ocr_key_pool(self.api_key, self.ocr_api_keys)


@dataclass(frozen=True)
class BatchCheckpoint:
    """Persisted per-folder progress checkpoint without secrets."""

    version: int = CHECKPOINT_VERSION
    pages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    source_dir: str = ""
    chapter_name: str = ""
    exported_paths: tuple[str, ...] = ()
    updated_at: str = field(default="", compare=False)
    has_translation: bool = False


@dataclass(frozen=True)
class CheckpointSummary:
    """Lightweight metadata entry for listing locally saved chapter checkpoints."""

    checkpoint_file: Path
    chapter_name: str
    source_dir: str
    page_count: int
    updated_at: str
    has_translation: bool
    exported_paths: tuple[str, ...] = ()


def normalize_thinking_level(value: Any) -> str:
    """Return a valid thinking level, mapping legacy 'none' to 'minimal'."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate == THINKING_UNSUPPORTED_LABEL:
            return "minimal"
        if candidate in THINKING_OPTIONS:
            return candidate
    return DEFAULT_THINKING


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
        lowered = candidate.lower()
        if lowered in (
            PROMPT_MODE_MANGA_JP_SFX,
            "jp_sfx",
            "jp+sfx",
            "manga (jp + sfx)",
            "manga jp + sfx",
        ):
            return PROMPT_MODE_MANGA_JP_SFX
        if lowered in (
            PROMPT_MODE_MANGA_VI,
            "vi",
            "vietnamese",
            "manga tiếng việt (vi)",
            "manga tieng viet (vi)",
        ):
            return PROMPT_MODE_MANGA_VI
    return DEFAULT_PROMPT_MODE


def is_sfx_prompt_mode(value: Any) -> bool:
    """Return True when value resolves to the Manga (JP + SFX) prompt mode."""
    return normalize_prompt_mode(value) == PROMPT_MODE_MANGA_JP_SFX


def normalize_theme(value: Any) -> str:
    """Return a valid theme mode ('dark' or 'light'), defaulting to 'dark'."""
    if isinstance(value, str) and value.strip().lower() == THEME_LIGHT:
        return THEME_LIGHT
    return DEFAULT_THEME


def normalize_editor_text_size(value: Any) -> str:
    """Return a valid editor text size key ('small', 'medium', 'large'), defaulting to 'medium'."""
    if isinstance(value, str):
        raw = value.strip()
        lowered = raw.lower()
        if lowered in EDITOR_TEXT_SIZES:
            return lowered
        for label, key in EDITOR_TEXT_SIZE_BY_LABEL.items():
            if lowered == label.lower():
                return key
    return DEFAULT_EDITOR_TEXT_SIZE


def normalize_editor_font_px(value: Any, fallback_text_size: str | None = None) -> int:
    """Return an integer editor font size in [10, 32], migrating legacy size keys when unset."""
    if value is not None and not isinstance(value, bool):
        try:
            parsed = int(round(float(value)))
            return max(MIN_EDITOR_FONT_PX, min(MAX_EDITOR_FONT_PX, parsed))
        except (TypeError, ValueError):
            pass
    if fallback_text_size is not None:
        return LEGACY_EDITOR_FONT_PX_MAP[normalize_editor_text_size(fallback_text_size)]
    return DEFAULT_EDITOR_FONT_PX


def normalize_translation_view_mode(value: Any) -> str:
    """Return a valid translation view mode key from a key or display label."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate in TRANSLATION_VIEW_MODES:
            return candidate
        if candidate in TRANSLATION_VIEW_BY_LABEL:
            return TRANSLATION_VIEW_BY_LABEL[candidate]
        lowered = candidate.lower()
        if lowered in TRANSLATION_VIEW_MODES:
            return lowered
    return DEFAULT_TRANSLATION_VIEW_MODE


def normalize_bilingual_export_mode(value: Any) -> str:
    """Return a valid bilingual export mode ('separate', 'interleaved', 'all')."""
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in EXPORT_BILINGUAL_MODES:
            return lowered
    return DEFAULT_BILINGUAL_EXPORT_MODE


def normalize_translation_mode(value: Any) -> str:
    """Return a valid translation mode key ('after', 'before') from a key or display label."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate in TRANSLATION_MODES:
            return candidate
        if candidate in TRANSLATION_MODE_BY_LABEL:
            return TRANSLATION_MODE_BY_LABEL[candidate]
        lowered = candidate.lower()
        if lowered in TRANSLATION_MODES:
            return lowered
    return DEFAULT_TRANSLATION_MODE


def normalize_honorifics_mode(value: Any) -> str:
    """Return a valid honorifics mode ('drop' or 'keep') from a key or display label."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate in HONORIFICS_MODES:
            return candidate
        if candidate in HONORIFICS_BY_LABEL:
            return HONORIFICS_BY_LABEL[candidate]
        lowered = candidate.lower()
        if lowered in HONORIFICS_MODES:
            return lowered
        if lowered in ("giữ hậu tố", "giữ hậu tố (-san, -kun...)"):
            return HONORIFICS_KEEP
        if lowered in ("bỏ hậu tố", "bỏ hậu tố (việt hóa)"):
            return HONORIFICS_DROP
    return DEFAULT_HONORIFICS_MODE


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


def normalize_ocr_api_keys(raw: Any, primary_key: str = "") -> tuple[str, ...]:
    """Normalize extra OCR API keys: trim, drop blanks, deduplicate, and exclude primary_key."""
    if isinstance(raw, str):
        items: Iterable[Any] = raw.splitlines()
    elif isinstance(raw, (list, tuple)):
        items = raw
    else:
        return ()

    primary = primary_key.strip() if isinstance(primary_key, str) else ""
    seen: set[str] = {primary} if primary else set()
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        key = item.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        cleaned.append(key)
    return tuple(cleaned)


def build_ocr_key_pool(primary_key: str, extra_keys: Iterable[str] = ()) -> tuple[str, ...]:
    """Build ordered unique OCR API key tuple starting with primary_key."""
    primary = primary_key.strip() if isinstance(primary_key, str) else ""
    extras = normalize_ocr_api_keys(list(extra_keys), primary_key=primary)
    return (primary, *extras) if primary else extras


def mask_api_key(key: str, index: int | None = None) -> str:
    """Return a masked display label such as 'Key #2 (...a1b2)' without exposing secrets."""
    clean = key.strip() if isinstance(key, str) else ""
    suffix = f"...{clean[-4:]}" if len(clean) >= 4 else "***"
    if index is not None:
        return f"Key #{index} ({suffix})"
    return f"Key ({suffix})"


def normalize_edit_split_ratio(value: Any) -> float:
    """Return a finite Edit-mode left-pane split ratio clamped to [0.25, 0.75]."""
    if isinstance(value, bool) or value is None:
        return DEFAULT_EDIT_SPLIT_RATIO
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return DEFAULT_EDIT_SPLIT_RATIO
    if not math.isfinite(parsed):
        return DEFAULT_EDIT_SPLIT_RATIO
    if parsed < MIN_EDIT_SPLIT_RATIO:
        return MIN_EDIT_SPLIT_RATIO
    if parsed > MAX_EDIT_SPLIT_RATIO:
        return MAX_EDIT_SPLIT_RATIO
    return round(parsed, 4)


def normalize_box_2d(raw_box: Any) -> list[int] | None:
    """Normalize and validate [ymin, xmin, ymax, xmax] into clamped 0..1000 ints, or None."""
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
        return None
    coords: list[int] = []
    for val in raw_box:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        coords.append(max(0, min(1000, int(round(float(val))))))
    ymin, xmin, ymax, xmax = coords
    if ymin >= ymax or xmin >= xmax:
        return None
    return [ymin, xmin, ymax, xmax]


def _emit_error(on_error: Callable[[str], None] | None, message: str) -> None:
    if on_error is not None:
        on_error(message)


def clean_rpm_overrides(raw: Any) -> dict[str, int]:
    """Keep only model -> positive int RPM entries (invalid values are dropped)."""
    if not isinstance(raw, dict):
        return {}
    return {
        k.strip(): v
        for k, v in raw.items()
        if isinstance(k, str) and k.strip() and isinstance(v, int) and not isinstance(v, bool) and v > 0
    }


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
        export_furigana=data.get("export_furigana") is True,
        theme=normalize_theme(data.get("theme")),
        translation_view_mode=normalize_translation_view_mode(data.get("translation_view_mode")),
        translation_mode=normalize_translation_mode(data.get("translation_mode")),
        translation_honorifics=normalize_honorifics_mode(data.get("translation_honorifics")),
        translation_context_enabled=data.get("translation_context_enabled") is True,
        translation_context_text=data.get("translation_context_text") if isinstance(data.get("translation_context_text"), str) else "",
        rpm_overrides=clean_rpm_overrides(data.get("rpm_overrides")),
        edit_split_ratio=normalize_edit_split_ratio(data.get("edit_split_ratio")),
        ocr_api_keys=normalize_ocr_api_keys(data.get("ocr_api_keys"), primary_key=api_key),
        editor_text_size=(legacy_size := normalize_editor_text_size(data.get("editor_text_size"))),
        editor_font_px=normalize_editor_font_px(
            data.get("editor_font_px"),
            fallback_text_size=legacy_size,
        ),
        bilingual_export_mode=normalize_bilingual_export_mode(data.get("bilingual_export_mode")),
        export_jp_prefix=data.get("export_jp_prefix") if isinstance(data.get("export_jp_prefix"), str) else DEFAULT_EXPORT_JP_PREFIX,
        export_vi_prefix=data.get("export_vi_prefix") if isinstance(data.get("export_vi_prefix"), str) else DEFAULT_EXPORT_VI_PREFIX,
        export_pair_separator=data.get("export_pair_separator") if isinstance(data.get("export_pair_separator"), str) else DEFAULT_EXPORT_PAIR_SEPARATOR,
        export_include_line_numbers=data.get("export_include_line_numbers") is True,
        check_update=data.get("check_update") is not False,
    )


# ---------------------------------------------------------------------------
# Config patch: the single place that merges a partial update into AppConfig.
# ---------------------------------------------------------------------------

# Patch keys that differ from the AppConfig field name (wire name -> field name).
CONFIG_PATCH_ALIASES: dict[str, str] = {
    "honorifics_mode": "translation_honorifics",
}


def _keep_text(value: Any, current: str) -> str:
    return current if value is None else str(value)


# field name -> coercer(value, current_config). Every AppConfig field except the
# coupled api_key/ocr_api_keys pair must have an entry (enforced by tests).
_PATCH_COERCERS: dict[str, Callable[[Any, "AppConfig"], Any]] = {
    "model": lambda v, c: str(v or c.model).strip(),
    "thinking_level": lambda v, c: str(v or c.thinking_level).strip(),
    "num_threads": lambda v, c: normalize_num_threads(v),
    "api_mode": lambda v, c: normalize_api_mode(v),
    "prompt_mode": lambda v, c: normalize_prompt_mode(v),
    "export_furigana": lambda v, c: bool(v),
    "theme": lambda v, c: normalize_theme(v),
    "translation_view_mode": lambda v, c: normalize_translation_view_mode(v),
    "translation_mode": lambda v, c: normalize_translation_mode(v),
    "translation_honorifics": lambda v, c: normalize_honorifics_mode(v),
    "translation_context_enabled": lambda v, c: bool(v),
    "translation_context_text": lambda v, c: str(v or ""),
    "rpm_overrides": lambda v, c: clean_rpm_overrides(v),
    "edit_split_ratio": lambda v, c: normalize_edit_split_ratio(v),
    "editor_text_size": lambda v, c: normalize_editor_text_size(v),
    "editor_font_px": lambda v, c: normalize_editor_font_px(v),
    "bilingual_export_mode": lambda v, c: normalize_bilingual_export_mode(v),
    "export_jp_prefix": lambda v, c: _keep_text(v, c.export_jp_prefix),
    "export_vi_prefix": lambda v, c: _keep_text(v, c.export_vi_prefix),
    "export_pair_separator": lambda v, c: _keep_text(v, c.export_pair_separator),
    "export_include_line_numbers": lambda v, c: bool(v),
    "check_update": lambda v, c: bool(v),
}


def apply_config_patch(config: AppConfig, patch: dict[str, Any]) -> AppConfig:
    """Return a new AppConfig with ``patch`` merged in.

    Keys absent from the patch keep their current value. Invalid values fall back to
    a valid value (current or default) without raising. Unknown keys are ignored.
    ``honorifics_mode`` is accepted as an alias of ``translation_honorifics``.
    """
    normalized: dict[str, Any] = {}
    for key, value in patch.items():
        normalized[CONFIG_PATCH_ALIASES.get(key, key)] = value

    changes: dict[str, Any] = {}
    for name, coerce in _PATCH_COERCERS.items():
        if name in normalized:
            changes[name] = coerce(normalized[name], config)

    if "api_key" in normalized or "ocr_api_keys" in normalized:
        raw_primary = normalized.get("api_key", config.api_key)
        raw_keys = normalized.get("ocr_api_keys")
        keys = normalize_ocr_api_keys(raw_keys if raw_keys is not None else config.ocr_api_keys, raw_primary)
        changes["api_key"] = str(raw_primary or "").strip() or (keys[0] if keys else "")
        changes["ocr_api_keys"] = tuple(keys)

    return replace(config, **changes)


def write_text_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically write text to path via a sibling .tmp file and os.replace."""
    target = Path(path)
    tmp_file = target.with_name(f"{target.name}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_file.write_text(text, encoding=encoding)
        os.replace(tmp_file, target)
    except OSError:
        try:
            tmp_file.unlink(missing_ok=True)
        except OSError:
            pass
        raise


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
        "export_furigana": bool(config.export_furigana),
        "theme": normalize_theme(config.theme),
        "translation_view_mode": normalize_translation_view_mode(config.translation_view_mode),
        "translation_mode": normalize_translation_mode(config.translation_mode),
        "translation_honorifics": normalize_honorifics_mode(config.translation_honorifics),
        "translation_context_enabled": bool(config.translation_context_enabled),
        "translation_context_text": config.translation_context_text if isinstance(config.translation_context_text, str) else "",
        "rpm_overrides": clean_rpm_overrides(config.rpm_overrides),
        "edit_split_ratio": normalize_edit_split_ratio(config.edit_split_ratio),
        "ocr_api_keys": list(normalize_ocr_api_keys(config.ocr_api_keys, primary_key=config.api_key)),
        "editor_text_size": normalize_editor_text_size(config.editor_text_size),
        "editor_font_px": normalize_editor_font_px(config.editor_font_px),
        "bilingual_export_mode": normalize_bilingual_export_mode(config.bilingual_export_mode),
        "export_jp_prefix": config.export_jp_prefix if isinstance(config.export_jp_prefix, str) else DEFAULT_EXPORT_JP_PREFIX,
        "export_vi_prefix": config.export_vi_prefix if isinstance(config.export_vi_prefix, str) else DEFAULT_EXPORT_VI_PREFIX,
        "export_pair_separator": config.export_pair_separator if isinstance(config.export_pair_separator, str) else DEFAULT_EXPORT_PAIR_SEPARATOR,
        "export_include_line_numbers": bool(config.export_include_line_numbers),
        "check_update": bool(config.check_update),
    }
    try:
        write_text_atomic(config_file, json.dumps(payload, indent=2))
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
        if not (isinstance(filename, str) and isinstance(items, list)):
            continue
        clean_items: list[dict[str, Any]] = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            try:
                item_id = int(raw_id) if raw_id is not None and not isinstance(raw_id, bool) else idx + 1
                if item_id <= 0:
                    item_id = idx + 1
            except (TypeError, ValueError):
                item_id = idx + 1
            clean_item: dict[str, Any] = {"id": item_id, "text": str(item.get("text", ""))}
            raw_vi = item.get("vi_text")
            if isinstance(raw_vi, str) and raw_vi != "":
                clean_item["vi_text"] = raw_vi
            norm_box = normalize_box_2d(item.get("box_2d"))
            if norm_box is not None:
                clean_item["box_2d"] = norm_box
            clean_items.append(clean_item)
        clean_pages[filename] = clean_items

    raw_meta = data.get("meta")
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    source_dir = meta.get("source_dir", "")
    source_dir = source_dir.strip() if isinstance(source_dir, str) else ""
    chapter_name = meta.get("chapter_name", "")
    chapter_name = chapter_name.strip() if isinstance(chapter_name, str) else ""
    if not chapter_name and source_dir:
        chapter_name = Path(source_dir).name
    raw_exported = meta.get("exported_paths", ())
    exported_paths = (
        tuple(p.strip() for p in raw_exported if isinstance(p, str) and p.strip())
        if isinstance(raw_exported, (list, tuple))
        else ()
    )
    updated_at = meta.get("updated_at", "")
    updated_at = updated_at.strip() if isinstance(updated_at, str) else ""
    has_translation = meta.get("has_translation") is True or any(
        bool(item.get("vi_text"))
        for items in clean_pages.values()
        for item in items
    )
    return BatchCheckpoint(
        version=CHECKPOINT_VERSION,
        pages=clean_pages,
        source_dir=source_dir,
        chapter_name=chapter_name,
        exported_paths=exported_paths,
        updated_at=updated_at,
        has_translation=has_translation,
    )


def _normalize_match_path(path_value: str | Path) -> str:
    try:
        resolved = str(Path(path_value).resolve())
    except OSError:
        resolved = os.path.abspath(str(path_value))
    return os.path.normcase(os.path.normpath(resolved))


_checkpoint_meta_lock = threading.Lock()
_checkpoint_meta_cache: dict[Path, tuple[int, int, dict[str, Any]]] = {}


def _checkpoint_cache_key(checkpoint_file: Path) -> Path:
    try:
        return checkpoint_file.resolve()
    except OSError:
        return checkpoint_file


def _cache_checkpoint_meta(checkpoint_file: Path, meta: dict[str, Any]) -> None:
    key = _checkpoint_cache_key(checkpoint_file)
    try:
        st = checkpoint_file.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return
    with _checkpoint_meta_lock:
        _checkpoint_meta_cache[key] = (sig[0], sig[1], dict(meta))


def _get_cached_checkpoint_meta(checkpoint_file: Path) -> dict[str, Any] | None:
    key = _checkpoint_cache_key(checkpoint_file)
    try:
        st = checkpoint_file.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        with _checkpoint_meta_lock:
            _checkpoint_meta_cache.pop(key, None)
        return None
    with _checkpoint_meta_lock:
        hit = _checkpoint_meta_cache.get(key)
        if hit is None:
            return None
        if (hit[0], hit[1]) != sig:
            _checkpoint_meta_cache.pop(key, None)
            return None
        return dict(hit[2])


def _invalidate_checkpoint_meta(checkpoint_file: Path) -> None:
    key = _checkpoint_cache_key(checkpoint_file)
    with _checkpoint_meta_lock:
        _checkpoint_meta_cache.pop(key, None)


def save_checkpoint(
    checkpoint_file: Path,
    pages: dict[str, list[dict[str, Any]]],
    on_error: Callable[[str], None] | None = None,
    *,
    source_dir: str | Path | None = None,
    chapter_name: str | None = None,
    exported_paths: Iterable[str | Path] | None = None,
    updated_at: str | None = None,
) -> bool:
    """Atomically write checkpoint pages + metadata via temp file + os.replace."""
    existing_meta: dict[str, Any] = {}
    need_existing_meta = (
        source_dir is None
        or not isinstance(chapter_name, str)
        or not chapter_name.strip()
        or exported_paths is None
    )
    if need_existing_meta:
        cached_meta = _get_cached_checkpoint_meta(checkpoint_file)
        if cached_meta is not None:
            existing_meta = cached_meta
        elif checkpoint_file.exists():
            try:
                prev_data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
                if isinstance(prev_data, dict) and isinstance(prev_data.get("meta"), dict):
                    existing_meta = prev_data["meta"]
            except (OSError, json.JSONDecodeError):
                existing_meta = {}

    eff_source_dir = (
        str(source_dir).strip()
        if source_dir is not None and str(source_dir).strip()
        else str(existing_meta.get("source_dir", "") or "").strip()
    )
    eff_chapter = (
        chapter_name.strip()
        if isinstance(chapter_name, str) and chapter_name.strip()
        else str(existing_meta.get("chapter_name", "") or "").strip()
    )
    if not eff_chapter and eff_source_dir:
        eff_chapter = Path(eff_source_dir).name

    if exported_paths is not None:
        eff_exported = [str(p).strip() for p in exported_paths if str(p).strip()]
    else:
        raw_prev_exp = existing_meta.get("exported_paths", [])
        eff_exported = [p.strip() for p in raw_prev_exp if isinstance(p, str) and p.strip()] if isinstance(raw_prev_exp, list) else []

    eff_updated_at = (
        updated_at.strip()
        if isinstance(updated_at, str) and updated_at.strip()
        else datetime.now().isoformat(timespec="seconds")
    )
    has_trans = any(
        isinstance(item, dict) and isinstance(item.get("vi_text"), str) and item.get("vi_text", "").strip() != ""
        for items in pages.values()
        if isinstance(items, list)
        for item in items
    )

    payload = {
        "version": CHECKPOINT_VERSION,
        "pages": pages,
        "meta": {
            "source_dir": eff_source_dir,
            "chapter_name": eff_chapter,
            "exported_paths": eff_exported,
            "updated_at": eff_updated_at,
            "has_translation": has_trans,
        },
    }
    try:
        write_text_atomic(checkpoint_file, json.dumps(payload, ensure_ascii=False))
        _cache_checkpoint_meta(checkpoint_file, payload["meta"])
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể lưu checkpoint {checkpoint_file.name}: {exc}")
        return False


def load_checkpoint_summary(checkpoint_file: Path) -> CheckpointSummary | None:
    """Fast metadata-only summary reader that skips per-item OCR validation."""
    cp_file = Path(checkpoint_file)
    if not cp_file.exists():
        return None
    try:
        data = json.loads(cp_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != CHECKPOINT_VERSION:
        return None
    raw_pages = data.get("pages", {})
    if not isinstance(raw_pages, dict) or not raw_pages:
        return None
    page_count = sum(1 for v in raw_pages.values() if isinstance(v, list))
    if page_count == 0:
        return None
    meta = data.get("meta", {}) if isinstance(data.get("meta"), dict) else {}
    _cache_checkpoint_meta(cp_file, meta)
    source_dir = str(meta.get("source_dir", "") or "").strip()
    chapter_name = str(meta.get("chapter_name", "") or "").strip()
    raw_exp = meta.get("exported_paths", [])
    exported_paths = [p.strip() for p in raw_exp if isinstance(p, str) and p.strip()] if isinstance(raw_exp, list) else []
    updated_at = str(meta.get("updated_at", "") or "").strip()
    if not updated_at:
        try:
            mtime = cp_file.stat().st_mtime
        except OSError:
            mtime = 0.0
        updated_at = datetime.fromtimestamp(mtime).isoformat(timespec="seconds") if mtime > 0 else ""
    has_translation = meta.get("has_translation")
    if not isinstance(has_translation, bool):
        has_translation = any(
            isinstance(item, dict) and isinstance(item.get("vi_text"), str) and item.get("vi_text", "").strip() != ""
            for items in raw_pages.values()
            if isinstance(items, list)
            for item in items
        )
    name = chapter_name or (Path(source_dir).name if source_dir else cp_file.stem)
    return CheckpointSummary(
        checkpoint_file=cp_file,
        chapter_name=name,
        source_dir=source_dir,
        page_count=page_count,
        updated_at=updated_at,
        has_translation=bool(has_translation),
        exported_paths=exported_paths,
    )


def list_saved_checkpoints(checkpoints_dir: Path) -> list[CheckpointSummary]:
    """List locally saved checkpoints sorted newest-first."""
    root = Path(checkpoints_dir)
    if not root.exists():
        return []
    entries: list[tuple[float, str, CheckpointSummary]] = []
    for cp_file in root.glob("*.json"):
        summary = load_checkpoint_summary(cp_file)
        if summary is None:
            continue
        try:
            mtime = cp_file.stat().st_mtime
        except OSError:
            mtime = 0.0
        entries.append((mtime, summary.updated_at, summary))
    entries.sort(key=lambda row: (row[1], row[0]), reverse=True)
    return [row[2] for row in entries]


def find_checkpoint_by_exported_path(
    checkpoints_dir: Path,
    exported_txt_path: str | Path,
) -> Path | None:
    """Find the local checkpoint whose exported_paths matches exported_txt_path."""
    target_norm = _normalize_match_path(exported_txt_path)
    for summary in list_saved_checkpoints(checkpoints_dir):
        for exp in summary.exported_paths:
            if _normalize_match_path(exp) == target_norm:
                return summary.checkpoint_file
    return None


def clear_all_checkpoints(
    checkpoints_dir: Path,
    on_error: Callable[[str], None] | None = None,
) -> int:
    """Delete all *.json checkpoint files in checkpoints_dir and return count removed."""
    root = Path(checkpoints_dir)
    if not root.exists():
        return 0
    removed = 0
    for cp_file in list(root.glob("*.json")):
        if clear_checkpoint(cp_file, on_error=on_error):
            removed += 1
    return removed


def clear_checkpoint(
    checkpoint_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """Remove checkpoint file if present."""
    _invalidate_checkpoint_meta(checkpoint_file)
    if not checkpoint_file.exists():
        return True
    try:
        checkpoint_file.unlink()
        _invalidate_checkpoint_meta(checkpoint_file)
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể xóa checkpoint {checkpoint_file.name}: {exc}")
        return False


def build_checkpoint_path(checkpoints_dir: Path, chapter_dir: Path) -> Path:
    """Build project-scoped checkpoint path <slug>_<hash8>.json from chapter_dir."""
    try:
        resolved = str(Path(chapter_dir).resolve())
    except OSError:
        resolved = os.path.abspath(str(chapter_dir))
    normalized = os.path.normcase(resolved)
    hash8 = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    raw_name = Path(chapter_dir).name.strip()
    slug = re.sub(r'[<>:"/\\|?*\s]+', "_", raw_name).strip("._")[:40]
    if not slug:
        slug = "root"
    return Path(checkpoints_dir) / f"{slug}_{hash8}.json"
