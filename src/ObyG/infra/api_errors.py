"""Classify Gemini API failures into actionable kinds (rate limit vs overload vs key errors)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Iterable

MIN_RETRY_AFTER_SEC = 5.0
MAX_RETRY_AFTER_SEC = 300.0
MAX_DETAIL_CHARS = 300


class ApiErrorKind(str, Enum):
    """Normalized API failure category."""

    RATE_LIMIT_RPM = "RATE_LIMIT_RPM"
    QUOTA_TPM = "QUOTA_TPM"
    QUOTA_DAILY = "QUOTA_DAILY"
    SERVER_OVERLOAD = "SERVER_OVERLOAD"
    KEY_INVALID = "KEY_INVALID"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    BAD_REQUEST = "BAD_REQUEST"
    NETWORK = "NETWORK"
    UNKNOWN = "UNKNOWN"


FATAL_KINDS = frozenset(
    {
        ApiErrorKind.QUOTA_DAILY,
        ApiErrorKind.KEY_INVALID,
        ApiErrorKind.MODEL_NOT_FOUND,
        ApiErrorKind.BAD_REQUEST,
    }
)
PER_KEY_FATAL_KINDS = frozenset({ApiErrorKind.KEY_INVALID, ApiErrorKind.QUOTA_DAILY})
RATE_LIMIT_KINDS = frozenset({ApiErrorKind.RATE_LIMIT_RPM, ApiErrorKind.QUOTA_TPM})

_STATUS_RE = re.compile(
    r"(?:^|\b(?:http(?:/\d(?:\.\d)?)?|status(?:_code)?|code|error)[\s:=(\['\"]+)\b([1-5]\d\d)\b",
    re.IGNORECASE,
)
_RETRY_AFTER_RE = re.compile(
    r"retry(?:\s*delay|delay|_delay)?[^0-9]{1,12}(\d+(?:\.\d+)?)\s*s\b",
    re.IGNORECASE,
)
_KEY_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z_\-]{20,}"),
)

_MESSAGES_VI = {
    ApiErrorKind.RATE_LIMIT_RPM: "429 Vượt giới hạn tốc độ / hạn mức (Rate limit)",
    ApiErrorKind.QUOTA_TPM: "429 Vượt giới hạn token mỗi phút (TPM)",
    ApiErrorKind.QUOTA_DAILY: "429 Hết quota ngày (RPD) của model — hãy chạy tiếp vào ngày mai hoặc đổi model/API Key",
    ApiErrorKind.SERVER_OVERLOAD: "503 Máy chủ Gemini đang quá tải tạm thời",
    ApiErrorKind.KEY_INVALID: "401/403 API Key không hợp lệ hoặc bị từ chối quyền",
    ApiErrorKind.MODEL_NOT_FOUND: "404 Model không tồn tại hoặc không khả dụng",
    ApiErrorKind.BAD_REQUEST: "400 Yêu cầu không hợp lệ (kiểm tra Model / Thinking Level / Chế độ API)",
    ApiErrorKind.NETWORK: "Lỗi kết nối mạng / Timeout",
}

_MESSAGES_EN = {
    ApiErrorKind.RATE_LIMIT_RPM: "429 Rate limit / quota exceeded",
    ApiErrorKind.QUOTA_TPM: "429 Tokens-per-minute (TPM) limit exceeded",
    ApiErrorKind.QUOTA_DAILY: "429 Daily quota (RPD) exhausted — resume tomorrow or switch model/API Key",
    ApiErrorKind.SERVER_OVERLOAD: "503 Gemini server temporarily overloaded",
    ApiErrorKind.KEY_INVALID: "401/403 Invalid API Key or permission denied",
    ApiErrorKind.MODEL_NOT_FOUND: "404 Model not found or unavailable",
    ApiErrorKind.BAD_REQUEST: "400 Bad request (check Model / Thinking Level / API Mode)",
    ApiErrorKind.NETWORK: "Network connection error / Timeout",
}


@dataclass(frozen=True)
class ClassifiedError:
    """Result of classifying one API exception; text fields never contain the API key."""

    kind: ApiErrorKind
    status: int | None
    retry_after_sec: float | None
    message_vi: str
    detail: str
    message_en: str = ""

    def message(self, ui_language: str = "vi") -> str:
        """Return localized message for the given UI language."""
        if ui_language == "en":
            return self.message_en or self.message_vi
        return self.message_vi

    @property
    def is_fatal(self) -> bool:
        return self.kind in FATAL_KINDS

    @property
    def is_rate_limit(self) -> bool:
        return self.kind in RATE_LIMIT_KINDS


def redact_secrets(text: str, api_key: str | Iterable[str] = "") -> str:
    """Mask one or more configured keys and any Google-style key found in text."""
    clean = text
    if isinstance(api_key, str):
        keys: Iterable[str] = (api_key,) if api_key else ()
    else:
        keys = api_key or ()
    for key in keys:
        if isinstance(key, str) and key:
            clean = clean.replace(key, "***")
    for pattern in _KEY_PATTERNS:
        clean = pattern.sub("***", clean)
    return clean


def _status_of(exc: Exception | str, text: str) -> int | None:
    for attr in ("code", "status_code"):
        status = getattr(exc, attr, None)
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
            return status
    match = _STATUS_RE.search(text)
    return int(match.group(1)) if match else None


def _retry_after_of(text: str) -> float | None:
    match = _RETRY_AFTER_RE.search(text)
    if not match:
        return None
    value = float(match.group(1))
    return min(MAX_RETRY_AFTER_SEC, max(MIN_RETRY_AFTER_SEC, value))


def _kind_of(status: int | None, text: str) -> ApiErrorKind:
    upper = text.upper()
    compact = re.sub(r"[\s_\-]+", "", upper)
    rate_markers = "RESOURCE_EXHAUSTED" in upper or "RATE LIMIT" in upper or "QUOTA" in upper
    if status == 429 or (status is None and rate_markers):
        if "PERDAY" in compact or "REQUESTSPERDAY" in compact:
            return ApiErrorKind.QUOTA_DAILY
        if "TOKEN" in compact and "PERMINUTE" in compact:
            return ApiErrorKind.QUOTA_TPM
        return ApiErrorKind.RATE_LIMIT_RPM
    if status == 503 or (
        status is None
        and ("UNAVAILABLE" in upper or "HIGH DEMAND" in upper or "OVERLOADED" in upper)
    ):
        return ApiErrorKind.SERVER_OVERLOAD
    if (
        status in (401, 403)
        or "API_KEY_INVALID" in upper
        or "PERMISSION_DENIED" in upper
        or "UNAUTHENTICATED" in upper
    ):
        return ApiErrorKind.KEY_INVALID
    if status == 404 or "NOT_FOUND" in upper:
        return ApiErrorKind.MODEL_NOT_FOUND
    if status == 400 or "INVALID_ARGUMENT" in upper:
        return ApiErrorKind.BAD_REQUEST
    if status == 504 or "DEADLINE_EXCEEDED" in upper:
        return ApiErrorKind.NETWORK
    lower = text.lower()
    if any(w in lower for w in ("timeout", "timed out", "connection", "ssl", "network", "getaddrinfo")):
        return ApiErrorKind.NETWORK
    return ApiErrorKind.UNKNOWN


def classify_api_error(exc: Exception | str, api_key: str | Iterable[str] = "") -> ClassifiedError:
    """Classify an API exception by HTTP status first, then by message content."""
    raw = str(exc)
    safe = redact_secrets(raw, api_key)
    status = _status_of(exc, safe)
    kind = _kind_of(status, safe)
    first_line = safe.split("\n")[0][:220].strip()
    message = _MESSAGES_VI.get(kind)
    message_en = _MESSAGES_EN.get(kind)
    if message is None:
        match = re.search(r"['\"]message['\"]\s*:\s*['\"]([^'\"]+)['\"]", first_line)
        parsed = match.group(1).strip()[:180] if match else first_line
        message = parsed or "Lỗi không xác định"
        message_en = parsed or "Unknown error"
    detail = " ".join(safe.split())[:MAX_DETAIL_CHARS]
    return ClassifiedError(
        kind=kind,
        status=status,
        retry_after_sec=_retry_after_of(safe),
        message_vi=message,
        detail=detail,
        message_en=message_en or message,
    )
