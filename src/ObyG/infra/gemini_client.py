"""Gemini API client factory, model filtering, thinking config, and error classification."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Iterable

from ObyG.infra.api_errors import classify_api_error, redact_secrets
from ObyG.workspace.config import (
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
    ModelOption("gemini-2.5-flash", True),
    ModelOption("gemini-2.5-pro", True),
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


DEFAULT_GENAI_TIMEOUT_MS = 90_000


def create_genai_client(
    api_key: str,
    api_mode: str = DEFAULT_API_MODE,
    genai_module: Any = None,
    timeout_ms: int | None = DEFAULT_GENAI_TIMEOUT_MS,
) -> Any:
    """Create a google.genai Client routed by explicit api_mode (defaulting to Google AI Studio)."""
    clean_key = api_key.strip() if isinstance(api_key, str) else ""
    if not clean_key:
        raise ValueError("API key must not be empty.")
    if genai_module is None:
        from google import genai as genai_module
    kwargs: dict[str, Any] = {"api_key": clean_key}
    if timeout_ms and timeout_ms > 0:
        types_mod = getattr(genai_module, "types", None)
        http_opts_cls = getattr(types_mod, "HttpOptions", None) if types_mod is not None else None
        if http_opts_cls is not None:
            kwargs["http_options"] = http_opts_cls(timeout=int(timeout_ms))
    if normalize_api_mode(api_mode) == API_PROVIDER_VERTEX_EXPRESS:
        kwargs["vertexai"] = True
    return genai_module.Client(**kwargs)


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

    try:
        return filter_and_sort_models(client.models.list())
    finally:
        if hasattr(client, "close"):
            client.close()


def probe_api_key(
    api_key: str,
    api_mode: str = DEFAULT_API_MODE,
    client_factory: Callable[[str], Any] | None = None,
) -> None:
    """Verify an API key with a lightweight metadata call (no generation quota consumed)."""
    clean_key = api_key.strip() if isinstance(api_key, str) else ""
    if not clean_key:
        raise ValueError("API key must not be empty.")

    if client_factory is not None:
        client = client_factory(clean_key)
    else:
        client = create_genai_client(clean_key, api_mode=api_mode)

    try:
        next(iter(client.models.list()), None)
    finally:
        if hasattr(client, "close"):
            client.close()


_FATAL_STATUS_CODES = {400, 401, 403, 404}
_FATAL_ERROR_MARKERS = (
    "API_KEY_INVALID",
    "PERMISSION_DENIED",
    "UNAUTHENTICATED",
    "NOT_FOUND",
    "INVALID_ARGUMENT",
)
_FATAL_HTTP_STATUS_RE = re.compile(
    r"(?:^|(?:HTTP(?:/\d(?:\.\d)?)?|STATUS(?:_CODE)?|CODE|ERROR)[\s:=(\['\"]+)\b(400|401|403|404)\b"
)


def is_fatal_api_error(exc: Exception) -> bool:
    """Classify permanent auth/config/model/daily-quota API errors as fatal (non-retryable)."""
    return classify_api_error(exc).is_fatal


def _sanitize_error_message(exc: Exception | str, api_key: str | Iterable[str]) -> str:
    """Redact API key(s) from exception text and keep first line concise."""
    first_line = redact_secrets(str(exc), api_key).split("\n")[0]
    return first_line[:220]


def format_friendly_api_error(
    exc: Exception | str,
    api_key: str | Iterable[str] = "",
    ui_language: str = "vi",
) -> str:
    """Format API or network exceptions into concise, redacted localized messages."""
    return classify_api_error(exc, api_key).message(ui_language)
