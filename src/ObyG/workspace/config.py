"""Configuration and normalization helpers for ObyG."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Iterable, Mapping
import uuid

MIN_THREADS = 1
MAX_THREADS = 16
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
TRANSLATION_PROVIDER_DEFAULT = "default"
TRANSLATION_PROVIDER_AGY_CLI = "agy_cli"
TRANSLATION_PROVIDERS = (TRANSLATION_PROVIDER_DEFAULT, TRANSLATION_PROVIDER_AGY_CLI)
DEFAULT_TRANSLATION_PROVIDER = TRANSLATION_PROVIDER_DEFAULT
DEFAULT_AGY_TRANSLATION_MODEL = "gemini-helium-high"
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

SOURCE_LANG_JP = "jp"
SOURCE_LANG_EN = "en"
SOURCE_LANG_ZH = "zh"
SOURCE_LANG_KO = "ko"
SOURCE_LANG_VI = "vi"
SOURCE_LANG_AUTO = "auto"
SOURCE_LANGUAGES = (
    SOURCE_LANG_JP,
    SOURCE_LANG_EN,
    SOURCE_LANG_ZH,
    SOURCE_LANG_KO,
    SOURCE_LANG_VI,
    SOURCE_LANG_AUTO,
)
DEFAULT_SOURCE_LANGUAGE = SOURCE_LANG_JP

READING_DIR_RTL = "rtl"
READING_DIR_LTR = "ltr"
READING_DIRECTIONS = (READING_DIR_RTL, READING_DIR_LTR)
DEFAULT_READING_DIRECTION = READING_DIR_RTL

DEFAULT_READING_DIR_BY_LANG: dict[str, str] = {
    SOURCE_LANG_JP: READING_DIR_RTL,
    SOURCE_LANG_EN: READING_DIR_RTL,
    SOURCE_LANG_ZH: READING_DIR_LTR,
    SOURCE_LANG_KO: READING_DIR_LTR,
    SOURCE_LANG_VI: READING_DIR_RTL,
    SOURCE_LANG_AUTO: READING_DIR_LTR,
}

EXPORT_SOURCE_SUFFIX_BY_LANG: dict[str, str] = {
    SOURCE_LANG_JP: "_jap",
    SOURCE_LANG_EN: "_en",
    SOURCE_LANG_ZH: "_zh",
    SOURCE_LANG_KO: "_ko",
    SOURCE_LANG_VI: "_vi",
    SOURCE_LANG_AUTO: "_src",
}

UI_LANG_VI = "vi"
UI_LANG_EN = "en"
UI_LANGUAGES = (UI_LANG_VI, UI_LANG_EN)
DEFAULT_UI_LANGUAGE = UI_LANG_VI

TARGET_LANG_VI = "vi"
TARGET_LANG_EN = "en"
TARGET_LANGUAGES = (TARGET_LANG_VI, TARGET_LANG_EN)
DEFAULT_TARGET_LANGUAGE = TARGET_LANG_VI
EXPORT_TARGET_SUFFIX_BY_LANG: dict[str, str] = {
    TARGET_LANG_VI: "_vi",
    TARGET_LANG_EN: "_en",
}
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
DEFAULT_REQUEST_DELAY_SEC = 0.5
DEFAULT_VERTEX_REQUEST_DELAY_SEC = 0.0
DEFAULT_MAX_RETRY_DELAY_SEC = 30.0
MAX_PAGE_RETRIES = 10  # after this many failed retries a page is skipped and reported
MAX_CONSECUTIVE_SKIPS = 3
SLEEP_SLICE_SEC = 0.25
MAX_RECOMMENDED_BATCH_SIZE = 200
MAX_LOG_LINES = 500
CHECKPOINT_VERSION = 1
CHECKPOINT_STORAGE_APP = "app"
CHECKPOINT_STORAGE_OCR_FOLDER = "ocr_folder"
CHECKPOINT_STORAGE_MODES = (CHECKPOINT_STORAGE_APP, CHECKPOINT_STORAGE_OCR_FOLDER)
DEFAULT_CHECKPOINT_STORAGE_MODE = CHECKPOINT_STORAGE_APP
FOLDER_CHECKPOINT_FILENAME = "obyg_checkpoint.json"
MAX_503_RETRIES = 5
DEFAULT_RATE_PAUSE_SEC = 60.0
RATE_WINDOW_SEC = 60.0
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3

MIN_EDIT_SPLIT_RATIO = 0.25
MAX_EDIT_SPLIT_RATIO = 0.75
DEFAULT_EDIT_SPLIT_RATIO = 0.54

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
    translation_provider: str = DEFAULT_TRANSLATION_PROVIDER
    translation_model: str = ""
    agy_translation_model: str = DEFAULT_AGY_TRANSLATION_MODEL
    translation_thinking_level: str = ""
    api_mode: str = DEFAULT_API_MODE
    prompt_mode: str = DEFAULT_PROMPT_MODE
    source_language: str = DEFAULT_SOURCE_LANGUAGE
    reading_direction: str = DEFAULT_READING_DIRECTION
    include_sfx: bool = False
    export_furigana: bool = False
    theme: str = DEFAULT_THEME
    ui_language: str = DEFAULT_UI_LANGUAGE
    target_language: str = DEFAULT_TARGET_LANGUAGE
    translation_view_mode: str = DEFAULT_TRANSLATION_VIEW_MODE
    translation_mode: str = DEFAULT_TRANSLATION_MODE
    translation_honorifics: str = DEFAULT_HONORIFICS_MODE
    translation_context_enabled: bool = False
    translation_context_text: str = ""
    rpm_overrides: dict[str, int] = field(default_factory=dict)
    request_delay_sec: float | None = None
    edit_split_ratio: float = DEFAULT_EDIT_SPLIT_RATIO
    ocr_api_keys: tuple[str, ...] = ()
    editor_text_size: str = DEFAULT_EDITOR_TEXT_SIZE
    editor_font_px: int = DEFAULT_EDITOR_FONT_PX
    bilingual_export_mode: str = DEFAULT_BILINGUAL_EXPORT_MODE
    export_include_source: bool = True
    export_include_vi: bool = True
    export_include_bilingual: bool = True
    export_jp_prefix: str = DEFAULT_EXPORT_JP_PREFIX
    export_vi_prefix: str = DEFAULT_EXPORT_VI_PREFIX
    export_pair_separator: str = DEFAULT_EXPORT_PAIR_SEPARATOR
    export_include_line_numbers: bool = False
    open_folder_on_close: bool = False
    check_update: bool = True
    checkpoint_storage_mode: str = DEFAULT_CHECKPOINT_STORAGE_MODE

    def __post_init__(self) -> None:
        if (
            self.source_language == DEFAULT_SOURCE_LANGUAGE
            and not self.include_sfx
            and self.prompt_mode != DEFAULT_PROMPT_MODE
        ):
            lang_d, dir_d, sfx_d = derive_axes_from_prompt_mode(self.prompt_mode)
            object.__setattr__(self, "source_language", lang_d)
            object.__setattr__(self, "reading_direction", dir_d)
            object.__setattr__(self, "include_sfx", sfx_d)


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
    source_language: str = DEFAULT_SOURCE_LANGUAGE
    reading_direction: str = DEFAULT_READING_DIRECTION
    include_sfx: bool = False
    ocr_api_keys: tuple[str, ...] = ()

    @property
    def all_ocr_keys(self) -> tuple[str, ...]:
        """Return ordered unique OCR keys starting with primary api_key."""
        return build_ocr_key_pool(self.api_key, self.ocr_api_keys)


def normalize_thinking_level(value: Any) -> str:
    """Return a valid thinking level, mapping legacy 'none'/'off' to 'minimal'."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in (THINKING_UNSUPPORTED_LABEL, "off"):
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


def normalize_translation_provider(value: Any) -> str:
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in (TRANSLATION_PROVIDER_AGY_CLI, "agy", "antigravity", "antigravity cli"):
            return TRANSLATION_PROVIDER_AGY_CLI
    return DEFAULT_TRANSLATION_PROVIDER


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


_SOURCE_LANG_ALIASES: dict[str, str] = {
    "jp": SOURCE_LANG_JP,
    "ja": SOURCE_LANG_JP,
    "japanese": SOURCE_LANG_JP,
    "nhật": SOURCE_LANG_JP,
    "en": SOURCE_LANG_EN,
    "eng": SOURCE_LANG_EN,
    "english": SOURCE_LANG_EN,
    "anh": SOURCE_LANG_EN,
    "zh": SOURCE_LANG_ZH,
    "cn": SOURCE_LANG_ZH,
    "chinese": SOURCE_LANG_ZH,
    "trung": SOURCE_LANG_ZH,
    "ko": SOURCE_LANG_KO,
    "kr": SOURCE_LANG_KO,
    "korean": SOURCE_LANG_KO,
    "hàn": SOURCE_LANG_KO,
    "vi": SOURCE_LANG_VI,
    "vn": SOURCE_LANG_VI,
    "vietnamese": SOURCE_LANG_VI,
    "việt": SOURCE_LANG_VI,
    "auto": SOURCE_LANG_AUTO,
    "other": SOURCE_LANG_AUTO,
    "khác": SOURCE_LANG_AUTO,
    "tự động": SOURCE_LANG_AUTO,
    "multilingual": SOURCE_LANG_AUTO,
}


def normalize_source_language(value: Any) -> str:
    """Return a valid source language code ('jp', 'en', 'zh', 'ko', 'vi')."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in _SOURCE_LANG_ALIASES:
            return _SOURCE_LANG_ALIASES[candidate]
    return DEFAULT_SOURCE_LANGUAGE


def normalize_reading_direction(
    value: Any,
    fallback_lang: str = DEFAULT_SOURCE_LANGUAGE,
) -> str:
    """Return 'rtl' or 'ltr', defaulting according to fallback_lang when unset."""
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in (READING_DIR_RTL, "right_to_left", "right-to-left"):
            return READING_DIR_RTL
        if candidate in (READING_DIR_LTR, "left_to_right", "left-to-right"):
            return READING_DIR_LTR
    return DEFAULT_READING_DIR_BY_LANG.get(
        normalize_source_language(fallback_lang),
        DEFAULT_READING_DIRECTION,
    )


def derive_legacy_prompt_mode(source_language: str, include_sfx: bool) -> str:
    """Map orthogonal (source_language, include_sfx) back to a legacy prompt_mode string."""
    lang = normalize_source_language(source_language)
    if lang == SOURCE_LANG_VI:
        return PROMPT_MODE_MANGA_VI
    return PROMPT_MODE_MANGA_JP_SFX if include_sfx else PROMPT_MODE_MANGA_JP_EN


def derive_axes_from_prompt_mode(prompt_mode: Any) -> tuple[str, str, bool]:
    """Derive (source_language, reading_direction, include_sfx) from legacy prompt_mode."""
    mode = normalize_prompt_mode(prompt_mode)
    if mode == PROMPT_MODE_MANGA_VI:
        return (SOURCE_LANG_VI, DEFAULT_READING_DIR_BY_LANG[SOURCE_LANG_VI], False)
    if mode == PROMPT_MODE_MANGA_JP_SFX:
        return (SOURCE_LANG_JP, DEFAULT_READING_DIR_BY_LANG[SOURCE_LANG_JP], True)
    return (SOURCE_LANG_JP, DEFAULT_READING_DIR_BY_LANG[SOURCE_LANG_JP], False)


def normalize_theme(value: Any) -> str:
    """Return a valid theme mode ('dark' or 'light'), defaulting to 'dark'."""
    if isinstance(value, str) and value.strip().lower() == THEME_LIGHT:
        return THEME_LIGHT
    return DEFAULT_THEME


def normalize_optional_model(value: Any) -> str:
    """Return stripped optional model name, or '' meaning follow OCR model."""
    return value.strip() if isinstance(value, str) else ""


def normalize_optional_thinking_level(value: Any) -> str:
    """Return '' to follow OCR thinking level, or a normalized explicit thinking level."""
    if value is None:
        return ""
    if isinstance(value, str) and not value.strip():
        return ""
    return normalize_thinking_level(value)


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


def _normalize_choice(
    value: Any,
    valid: Iterable[str],
    default: str,
    aliases: Mapping[str, str] | None = None,
) -> str:
    """Normalize a string config enum by exact key/alias then case-insensitive match."""
    if not isinstance(value, str):
        return default
    candidate = value.strip()
    valid_set = set(valid)
    if candidate in valid_set:
        return candidate
    if aliases and candidate in aliases:
        return aliases[candidate]
    lowered = candidate.lower()
    if lowered in valid_set:
        return lowered
    if aliases:
        for k, v in aliases.items():
            if k.lower() == lowered:
                return v
    return default


def normalize_translation_view_mode(value: Any) -> str:
    """Return a valid translation view mode key from a key or display label."""
    return _normalize_choice(
        value,
        TRANSLATION_VIEW_MODES,
        DEFAULT_TRANSLATION_VIEW_MODE,
        TRANSLATION_VIEW_BY_LABEL,
    )


def normalize_ui_language(value: Any) -> str:
    """Return a valid UI language key ('vi' or 'en')."""
    if isinstance(value, str):
        low = value.strip().lower()
        if low in UI_LANGUAGES:
            return low
    return DEFAULT_UI_LANGUAGE


def normalize_target_language(value: Any) -> str:
    """Return a valid translation target language key ('vi' or 'en')."""
    if isinstance(value, str):
        low = value.strip().lower()
        if low in TARGET_LANGUAGES:
            return low
    return DEFAULT_TARGET_LANGUAGE


def normalize_bilingual_export_mode(value: Any) -> str:
    """Return a valid bilingual export mode ('separate', 'interleaved', 'all')."""
    return _normalize_choice(value, EXPORT_BILINGUAL_MODES, DEFAULT_BILINGUAL_EXPORT_MODE)


def derive_export_flags_from_bilingual_mode(mode: str) -> tuple[bool, bool, bool]:
    """Return (include_source, include_vi, include_bilingual) for a legacy bilingual_export_mode."""
    norm = normalize_bilingual_export_mode(mode)
    if norm == EXPORT_BILINGUAL_SEPARATE:
        return (True, True, False)
    if norm == EXPORT_BILINGUAL_INTERLEAVED:
        return (False, False, True)
    return (True, True, True)


def normalize_translation_mode(value: Any) -> str:
    """Return a valid translation mode key ('after', 'before') from a key or display label."""
    return _normalize_choice(
        value,
        TRANSLATION_MODES,
        DEFAULT_TRANSLATION_MODE,
        TRANSLATION_MODE_BY_LABEL,
    )


_HONORIFICS_ALIASES: dict[str, str] = {
    **HONORIFICS_BY_LABEL,
    "giữ hậu tố": HONORIFICS_KEEP,
    "giữ hậu tố (-san, -kun...)": HONORIFICS_KEEP,
    "bỏ hậu tố": HONORIFICS_DROP,
    "bỏ hậu tố (việt hóa)": HONORIFICS_DROP,
}


def normalize_honorifics_mode(value: Any) -> str:
    """Return a valid honorifics mode ('drop' or 'keep') from a key or display label."""
    return _normalize_choice(
        value,
        HONORIFICS_MODES,
        DEFAULT_HONORIFICS_MODE,
        _HONORIFICS_ALIASES,
    )


def normalize_checkpoint_storage_mode(value: Any) -> str:
    """Return 'app' or 'ocr_folder', falling back to DEFAULT_CHECKPOINT_STORAGE_MODE."""
    return _normalize_choice(value, CHECKPOINT_STORAGE_MODES, DEFAULT_CHECKPOINT_STORAGE_MODE)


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
    """Keep only model (or '*') -> non-negative int RPM entries (0 disables proactive limit)."""
    if not isinstance(raw, dict):
        return {}
    return {
        k.strip(): v
        for k, v in raw.items()
        if isinstance(k, str) and k.strip() and isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }


def default_request_delay_for_api_mode(api_mode: str) -> float:
    """Return default inter-request delay in seconds for the given API provider."""
    if normalize_api_mode(api_mode) == API_PROVIDER_VERTEX_EXPRESS:
        return DEFAULT_VERTEX_REQUEST_DELAY_SEC
    return DEFAULT_REQUEST_DELAY_SEC


def normalize_request_delay_sec(raw: Any) -> float | None:
    """Return finite non-negative delay override in seconds, or None to use provider default."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        parsed = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed < 0.0:
        return None
    return parsed


def resolve_request_delay_sec(api_mode: str, override: Any = None) -> float:
    """Return explicit delay override when valid, otherwise provider default."""
    normalized = normalize_request_delay_sec(override)
    if normalized is not None:
        return normalized
    return default_request_delay_for_api_mode(api_mode)


def _xor_keystream(payload: bytes, salt: bytes) -> bytes:
    if not payload:
        return b""
    seed = f"{os.name}:{sys.platform}:{os.environ.get('USER', os.environ.get('USERNAME', 'obyg'))}"
    mask = hashlib.pbkdf2_hmac("sha256", seed.encode("utf-8"), salt, 100_000, dklen=len(payload))
    return bytes(a ^ b for a, b in zip(payload, mask))


def _dpapi_protect(raw: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = (ctypes.c_byte * len(raw)).from_buffer_copy(raw)
        in_blob = _DATA_BLOB(len(raw), buf)
        out_blob = _DATA_BLOB()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x01
        if not crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)):
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None


def _dpapi_unprotect(cipher: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = (ctypes.c_byte * len(cipher)).from_buffer_copy(cipher)
        in_blob = _DATA_BLOB(len(cipher), buf)
        out_blob = _DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)):
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None


def _encrypt_secret(secret: str) -> str:
    """Encrypt an API key for local persistence (DPAPI on Windows, salted stream cipher fallback)."""
    cleaned = secret.strip() if isinstance(secret, str) else ""
    if not cleaned:
        return ""
    raw = cleaned.encode("utf-8")
    protected = _dpapi_protect(raw)
    if protected is not None:
        return "dpapi:" + base64.b64encode(protected).decode("ascii")
    if sys.platform == "win32":
        from ObyG.infra.error_log import log_event

        log_event("dpapi_protect_fallback", reason="falling back to enc1 obfuscation")
    salt = os.urandom(16)
    masked = _xor_keystream(raw, salt)
    return "enc1:" + base64.b64encode(salt + masked).decode("ascii")


def _decrypt_secret(stored: str) -> str:
    """Decrypt a persisted API key; accepts legacy unprefixed plaintext for backward compatibility."""
    if not isinstance(stored, str):
        return ""
    val = stored.strip()
    if not val:
        return ""
    if val.startswith("dpapi:"):
        try:
            cipher = base64.b64decode(val[6:].encode("ascii"), validate=True)
            plain = _dpapi_unprotect(cipher)
            return plain.decode("utf-8").strip() if plain is not None else ""
        except Exception:
            return ""
    if val.startswith("enc1:"):
        try:
            blob = base64.b64decode(val[5:].encode("ascii"), validate=True)
            if len(blob) < 16:
                return ""
            salt, masked = blob[:16], blob[16:]
            plain = _xor_keystream(masked, salt)
            return plain.decode("utf-8").strip()
        except Exception:
            return ""
    return val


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
    api_key = _decrypt_secret(raw_key) if isinstance(raw_key, str) else ""
    thinking_level = normalize_thinking_level(data.get("thinking_level"))
    num_threads = normalize_num_threads(data.get("num_threads"))
    raw_model = data.get("model", "")
    model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else DEFAULT_MODEL
    translation_provider = normalize_translation_provider(data.get("translation_provider"))
    translation_model = normalize_optional_model(data.get("translation_model"))
    raw_agy_model = data.get("agy_translation_model", "")
    agy_translation_model = (
        raw_agy_model.strip()
        if isinstance(raw_agy_model, str) and raw_agy_model.strip()
        else DEFAULT_AGY_TRANSLATION_MODEL
    )
    translation_thinking_level = normalize_optional_thinking_level(data.get("translation_thinking_level"))
    api_mode = normalize_api_mode(data.get("api_mode"))
    prompt_mode = normalize_prompt_mode(data.get("prompt_mode"))
    if "source_language" in data:
        source_language = normalize_source_language(data.get("source_language"))
        reading_direction = normalize_reading_direction(
            data.get("reading_direction"),
            fallback_lang=source_language,
        )
        include_sfx = (
            data.get("include_sfx") is True
            if "include_sfx" in data
            else (prompt_mode == PROMPT_MODE_MANGA_JP_SFX)
        )
        prompt_mode = derive_legacy_prompt_mode(source_language, include_sfx)
    else:
        source_language, default_dir, include_sfx = derive_axes_from_prompt_mode(prompt_mode)
        reading_direction = (
            normalize_reading_direction(data.get("reading_direction"), fallback_lang=source_language)
            if "reading_direction" in data
            else default_dir
        )
    bilingual_mode = normalize_bilingual_export_mode(data.get("bilingual_export_mode"))
    def_src, def_vi, def_bi = derive_export_flags_from_bilingual_mode(bilingual_mode)
    exp_src = data.get("export_include_source") if isinstance(data.get("export_include_source"), bool) else def_src
    exp_vi = data.get("export_include_vi") if isinstance(data.get("export_include_vi"), bool) else def_vi
    exp_bi = data.get("export_include_bilingual") if isinstance(data.get("export_include_bilingual"), bool) else def_bi
    if not (exp_src or exp_vi or exp_bi):
        exp_src, exp_vi, exp_bi = True, True, True
    return AppConfig(
        api_key=api_key,
        thinking_level=thinking_level,
        num_threads=num_threads,
        model=model,
        translation_provider=translation_provider,
        translation_model=translation_model,
        agy_translation_model=agy_translation_model,
        translation_thinking_level=translation_thinking_level,
        api_mode=api_mode,
        prompt_mode=prompt_mode,
        source_language=source_language,
        reading_direction=reading_direction,
        include_sfx=include_sfx,
        export_furigana=data.get("export_furigana") is True,
        theme=normalize_theme(data.get("theme")),
        ui_language=normalize_ui_language(data.get("ui_language")),
        target_language=normalize_target_language(data.get("target_language")),
        translation_view_mode=normalize_translation_view_mode(data.get("translation_view_mode")),
        translation_mode=normalize_translation_mode(data.get("translation_mode")),
        translation_honorifics=normalize_honorifics_mode(data.get("translation_honorifics")),
        translation_context_enabled=data.get("translation_context_enabled") is True,
        translation_context_text=data.get("translation_context_text") if isinstance(data.get("translation_context_text"), str) else "",
        rpm_overrides=clean_rpm_overrides(data.get("rpm_overrides")),
        request_delay_sec=normalize_request_delay_sec(data.get("request_delay_sec")),
        edit_split_ratio=normalize_edit_split_ratio(data.get("edit_split_ratio")),
        ocr_api_keys=normalize_ocr_api_keys(
            [
                _decrypt_secret(k) if isinstance(k, str) else k
                for k in (data.get("ocr_api_keys") or [])
            ]
            if isinstance(data.get("ocr_api_keys"), list)
            else data.get("ocr_api_keys"),
            primary_key=api_key,
        ),
        editor_text_size=(legacy_size := normalize_editor_text_size(data.get("editor_text_size"))),
        editor_font_px=normalize_editor_font_px(
            data.get("editor_font_px"),
            fallback_text_size=legacy_size,
        ),
        bilingual_export_mode=bilingual_mode,
        export_include_source=exp_src,
        export_include_vi=exp_vi,
        export_include_bilingual=exp_bi,
        export_jp_prefix=data.get("export_jp_prefix") if isinstance(data.get("export_jp_prefix"), str) else DEFAULT_EXPORT_JP_PREFIX,
        export_vi_prefix=data.get("export_vi_prefix") if isinstance(data.get("export_vi_prefix"), str) else DEFAULT_EXPORT_VI_PREFIX,
        export_pair_separator=data.get("export_pair_separator") if isinstance(data.get("export_pair_separator"), str) else DEFAULT_EXPORT_PAIR_SEPARATOR,
        export_include_line_numbers=data.get("export_include_line_numbers") is True,
        open_folder_on_close=data.get("open_folder_on_close") is True,
        check_update=data.get("check_update") is not False,
        checkpoint_storage_mode=normalize_checkpoint_storage_mode(data.get("checkpoint_storage_mode")),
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
    "model": lambda v, c: (str(v).strip() or c.model) if v is not None else c.model,
    "thinking_level": lambda v, c: normalize_thinking_level(v) if isinstance(v, str) and v.strip() else c.thinking_level,
    "translation_provider": lambda v, c: normalize_translation_provider(v),
    "translation_model": lambda v, c: normalize_optional_model(v),
    "agy_translation_model": lambda v, c: (
        (str(v).strip() or DEFAULT_AGY_TRANSLATION_MODEL) if v is not None else c.agy_translation_model
    ),
    "translation_thinking_level": lambda v, c: normalize_optional_thinking_level(v),
    "num_threads": lambda v, c: normalize_num_threads(v),
    "api_mode": lambda v, c: normalize_api_mode(v),
    "prompt_mode": lambda v, c: normalize_prompt_mode(v),
    "source_language": lambda v, c: normalize_source_language(v),
    "reading_direction": lambda v, c: normalize_reading_direction(v, fallback_lang=c.source_language),
    "include_sfx": lambda v, c: bool(v),
    "export_furigana": lambda v, c: bool(v),
    "theme": lambda v, c: normalize_theme(v),
    "ui_language": lambda v, c: normalize_ui_language(v),
    "target_language": lambda v, c: normalize_target_language(v),
    "translation_view_mode": lambda v, c: normalize_translation_view_mode(v),
    "translation_mode": lambda v, c: normalize_translation_mode(v),
    "translation_honorifics": lambda v, c: normalize_honorifics_mode(v),
    "translation_context_enabled": lambda v, c: bool(v),
    "translation_context_text": lambda v, c: str(v or ""),
    "rpm_overrides": lambda v, c: clean_rpm_overrides(v),
    "request_delay_sec": lambda v, c: normalize_request_delay_sec(v),
    "edit_split_ratio": lambda v, c: normalize_edit_split_ratio(v),
    "editor_text_size": lambda v, c: normalize_editor_text_size(v),
    "editor_font_px": lambda v, c: normalize_editor_font_px(v),
    "bilingual_export_mode": lambda v, c: normalize_bilingual_export_mode(v),
    "export_include_source": lambda v, c: bool(v),
    "export_include_vi": lambda v, c: bool(v),
    "export_include_bilingual": lambda v, c: bool(v),
    "export_jp_prefix": lambda v, c: _keep_text(v, c.export_jp_prefix),
    "export_vi_prefix": lambda v, c: _keep_text(v, c.export_vi_prefix),
    "export_pair_separator": lambda v, c: _keep_text(v, c.export_pair_separator),
    "export_include_line_numbers": lambda v, c: bool(v),
    "open_folder_on_close": lambda v, c: bool(v),
    "check_update": lambda v, c: bool(v),
    "checkpoint_storage_mode": lambda v, c: normalize_checkpoint_storage_mode(v),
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

    if "source_language" in changes:
        if "reading_direction" in normalized:
            changes["reading_direction"] = normalize_reading_direction(
                normalized["reading_direction"],
                fallback_lang=changes["source_language"],
            )
        else:
            changes["reading_direction"] = DEFAULT_READING_DIR_BY_LANG[changes["source_language"]]

    if ("source_language" in changes or "include_sfx" in changes) and "prompt_mode" not in normalized:
        eff_lang = changes.get("source_language", config.source_language)
        eff_sfx = changes.get("include_sfx", config.include_sfx)
        changes["prompt_mode"] = derive_legacy_prompt_mode(eff_lang, eff_sfx)
    elif (
        "prompt_mode" in changes
        and "source_language" not in normalized
        and "include_sfx" not in normalized
    ):
        lang_d, dir_d, sfx_d = derive_axes_from_prompt_mode(changes["prompt_mode"])
        changes["source_language"] = lang_d
        changes["include_sfx"] = sfx_d
        if "reading_direction" not in normalized:
            changes["reading_direction"] = dir_d

    if "api_key" in normalized or "ocr_api_keys" in normalized:
        raw_primary = normalized.get("api_key", config.api_key)
        raw_keys = normalized.get("ocr_api_keys")
        source_keys = raw_keys if raw_keys is not None else config.ocr_api_keys
        eff_primary = str(raw_primary or "").strip()
        if not eff_primary:
            deduped = normalize_ocr_api_keys(source_keys, "")
            eff_primary = deduped[0] if deduped else ""
        changes["api_key"] = eff_primary
        changes["ocr_api_keys"] = normalize_ocr_api_keys(source_keys, eff_primary)

    if "bilingual_export_mode" in changes and not any(
        k in normalized for k in ("export_include_source", "export_include_vi", "export_include_bilingual")
    ):
        d_src, d_vi, d_bi = derive_export_flags_from_bilingual_mode(changes["bilingual_export_mode"])
        changes["export_include_source"] = d_src
        changes["export_include_vi"] = d_vi
        changes["export_include_bilingual"] = d_bi
    elif any(k in changes for k in ("export_include_source", "export_include_vi", "export_include_bilingual")):
        eff_src = changes.get("export_include_source", config.export_include_source)
        eff_vi = changes.get("export_include_vi", config.export_include_vi)
        eff_bi = changes.get("export_include_bilingual", config.export_include_bilingual)
        if not (eff_src or eff_vi or eff_bi):
            changes["export_include_source"] = True

    return replace(config, **changes)


_ATOMIC_WRITE_LOCK = threading.Lock()


def write_text_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically write text to path via a unique per-write .tmp file and serialized os.replace."""
    target = Path(path)
    tmp_file = target.with_name(
        f"{target.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}.tmp"
    )
    with _ATOMIC_WRITE_LOCK:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp_file, "w", encoding=encoding) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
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
    eff_source_lang = normalize_source_language(config.source_language)
    eff_reading_dir = normalize_reading_direction(config.reading_direction, fallback_lang=eff_source_lang)
    eff_include_sfx = bool(config.include_sfx)
    payload = {
        "api_key": _encrypt_secret(config.api_key),
        "api_mode": normalize_api_mode(config.api_mode),
        "prompt_mode": derive_legacy_prompt_mode(eff_source_lang, eff_include_sfx),
        "source_language": eff_source_lang,
        "reading_direction": eff_reading_dir,
        "include_sfx": eff_include_sfx,
        "model": clean_model,
        "thinking_level": normalize_thinking_level(config.thinking_level),
        "translation_provider": normalize_translation_provider(config.translation_provider),
        "translation_model": normalize_optional_model(config.translation_model),
        "agy_translation_model": (
            config.agy_translation_model.strip()
            if isinstance(config.agy_translation_model, str) and config.agy_translation_model.strip()
            else DEFAULT_AGY_TRANSLATION_MODEL
        ),
        "translation_thinking_level": normalize_optional_thinking_level(config.translation_thinking_level),
        "num_threads": normalize_num_threads(config.num_threads),
        "export_furigana": bool(config.export_furigana),
        "theme": normalize_theme(config.theme),
        "ui_language": normalize_ui_language(config.ui_language),
        "target_language": normalize_target_language(config.target_language),
        "translation_view_mode": normalize_translation_view_mode(config.translation_view_mode),
        "translation_mode": normalize_translation_mode(config.translation_mode),
        "translation_honorifics": normalize_honorifics_mode(config.translation_honorifics),
        "translation_context_enabled": bool(config.translation_context_enabled),
        "translation_context_text": config.translation_context_text if isinstance(config.translation_context_text, str) else "",
        "rpm_overrides": clean_rpm_overrides(config.rpm_overrides),
        "request_delay_sec": normalize_request_delay_sec(config.request_delay_sec),
        "edit_split_ratio": normalize_edit_split_ratio(config.edit_split_ratio),
        "ocr_api_keys": [
            _encrypt_secret(k)
            for k in normalize_ocr_api_keys(config.ocr_api_keys, primary_key=config.api_key)
        ],
        "editor_text_size": normalize_editor_text_size(config.editor_text_size),
        "editor_font_px": normalize_editor_font_px(config.editor_font_px),
        "bilingual_export_mode": normalize_bilingual_export_mode(config.bilingual_export_mode),
        "export_include_source": bool(config.export_include_source),
        "export_include_vi": bool(config.export_include_vi),
        "export_include_bilingual": bool(config.export_include_bilingual),
        "export_jp_prefix": config.export_jp_prefix if isinstance(config.export_jp_prefix, str) else DEFAULT_EXPORT_JP_PREFIX,
        "export_vi_prefix": config.export_vi_prefix if isinstance(config.export_vi_prefix, str) else DEFAULT_EXPORT_VI_PREFIX,
        "export_pair_separator": config.export_pair_separator if isinstance(config.export_pair_separator, str) else DEFAULT_EXPORT_PAIR_SEPARATOR,
        "export_include_line_numbers": bool(config.export_include_line_numbers),
        "open_folder_on_close": bool(config.open_folder_on_close),
        "check_update": bool(config.check_update),
        "checkpoint_storage_mode": normalize_checkpoint_storage_mode(config.checkpoint_storage_mode),
    }
    try:
        write_text_atomic(config_file, json.dumps(payload, indent=2))
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể lưu cấu hình {config_file.name}: {exc}")
        return False

