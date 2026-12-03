"""Gemini API client factory, model filtering, thinking config, and error classification."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Iterable

from ObyG.core.config import (
    API_PROVIDER_AI_STUDIO,
    API_PROVIDER_VERTEX_EXPRESS,
    DEFAULT_API_MODE,
    EXCLUDED_MODEL_MARKERS,
    THINKING_UNSUPPORTED_LABEL,
    normalize_api_mode,
    normalize_thinking_level,
)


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


def build_thinking_config_kwargs(thinking_level: str, supports_thinking: bool) -> dict[str, Any]:
    """Build ThinkingConfig kwargs when the selected model supports thinking."""
    if not supports_thinking or thinking_level == THINKING_UNSUPPORTED_LABEL:
        return {}
    return {"thinking_level": normalize_thinking_level(thinking_level)}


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


def _sanitize_error_message(exc: Exception | str, api_key: str) -> str:
    """Redact API key from exception text and keep first line concise."""
    first_line = str(exc).split("\n")[0]
    if api_key:
        first_line = first_line.replace(api_key, "***")
    return first_line[:220]


def format_friendly_api_error(exc: Exception | str, api_key: str = "") -> str:
    """Format API or network exceptions into concise, redacted Vietnamese messages."""
    sanitized = _sanitize_error_message(exc, api_key).strip()
    lower = sanitized.lower()

    if "503" in lower or "unavailable" in lower or "high demand" in lower or "overloaded" in lower:
        return "503 Máy chủ Gemini đang quá tải tạm thời"
    if "429" in lower or "resource_exhausted" in lower or "rate limit" in lower or "quota" in lower:
        return "429 Vượt giới hạn tốc độ / hạn mức (Rate limit)"
    if (
        "401" in lower
        or "403" in lower
        or "api_key_invalid" in lower
        or "permission_denied" in lower
        or "unauthenticated" in lower
    ):
        return "401/403 API Key không hợp lệ hoặc bị từ chối quyền"
    if "404" in lower or "not_found" in lower:
        return "404 Model không tồn tại hoặc không khả dụng"
    if "400" in lower or "invalid_argument" in lower:
        return "400 Yêu cầu không hợp lệ (kiểm tra Model / Thinking Level / Chế độ API)"
    if (
        "timeout" in lower
        or "timed out" in lower
        or "connection" in lower
        or "ssl" in lower
        or "network" in lower
        or "getaddrinfo" in lower
    ):
        return "Lỗi kết nối mạng / Timeout"

    match = re.search(r"['\"]message['\"]\s*:\s*['\"]([^'\"]+)['\"]", sanitized)
    if match:
        return match.group(1).strip()[:180]
    return sanitized or "Lỗi không xác định"
