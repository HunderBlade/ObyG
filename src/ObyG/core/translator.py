"""Whole-chapter Japanese-to-Vietnamese manga translation via Gemini structured JSON."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import threading
from typing import Any, Callable, Sequence

from google.genai import types
from pydantic import BaseModel

from ObyG.core.api_errors import classify_api_error
from ObyG.core.error_log import log_api_error
from ObyG.core.gemini_client import (
    _sanitize_error_message,
    build_thinking_config_kwargs,
    format_friendly_api_error,
    is_fatal_api_error,
)
from ObyG.core.prompts import SAFETY_SETTINGS, dedupe_sfx_prefix, format_sfx_text

TRANSLATION_CHUNK_MAX_PAGES = 40
TRANSLATION_CONTEXT_TAIL_LINES = 15

MANGA_TRANSLATION_PROMPT = r"""Bạn là dịch giả manga chuyên nghiệp, dịch từ tiếng Nhật sang tiếng Việt tự nhiên, giàu cảm xúc và đúng ngữ cảnh truyện tranh.

QUY TẮC BẮT BUỘC:
1. Giữ nguyên mạch truyện, cách xưng hô (tôi/tao/cậu/anh/em/ngài/hắn...) và giọng điệu nhân vật xuyên suốt các trang.
2. Ánh xạ CHÍNH XÁC 1-1 theo từng trang và từng dòng:
   - Mỗi trang trong đầu vào có `page_index` và danh sách `lines` gồm N dòng.
   - Đầu ra PHẢI trả về đúng `page_index` đó và danh sách `lines` có ĐÚNG N chuỗi tiếng Việt tương ứng 1-1 theo đúng thứ tự.
   - Tuyệt đối KHÔNG gộp 2 dòng thành 1, KHÔNG tách 1 dòng thành 2, KHÔNG bỏ sót hoặc thêm dòng mới.
3. Nếu văn bản có chứa ký hiệu furigana dạng `漢字《かんじ》`, hãy hiểu nghĩa từ gốc và dịch sang tiếng Việt tự nhiên (không giữ lại chữ Nhật hay dấu 《》 trừ tên riêng phiên âm khi cần).
4. Với câu cảm thán ngắn, dấu ba chấm `……`, hoặc tiếng kêu, hãy dịch tự nhiên, gọn gàng phù hợp bong bóng thoại manga.
5. Nếu dòng đầu vào bắt đầu bằng tiền tố `[SFX] ` (âm thanh/từ tượng thanh), hãy dịch sang từ tượng thanh tiếng Việt tự nhiên và BẮT BUỘC giữ nguyên tiền tố `[SFX] ` ở đầu dòng (ví dụ: `[SFX] ドゴォォン` -> `[SFX] RẦM`). Không tự thêm `[SFX] ` cho các dòng không có tiền tố này.
6. Trả về ĐÚNG định dạng JSON theo schema `{"pages": [{"page_index": <int>, "lines": [<str>, ...]}]}` và không thêm giải thích ngoài JSON.
"""


class TranslatedPagePayload(BaseModel):
    """One translated page returned by Gemini."""

    page_index: int
    lines: list[str]


class TranslationBatchResponse(BaseModel):
    """Structured batch translation payload returned by Gemini."""

    pages: list[TranslatedPagePayload]


@dataclass(frozen=True)
class TranslationResult:
    """Outcome of a chapter or partial-page translation job."""

    translations: dict[int, list[str]] = field(default_factory=dict)
    completed_pages: set[int] = field(default_factory=set)
    failed_pages: set[int] = field(default_factory=set)
    mismatched_pages: dict[int, tuple[int, int]] = field(default_factory=dict)
    cancelled: bool = False
    error_message: str | None = None


def build_translation_chunks(
    ocr_results: dict[int, list[dict[str, Any]]],
    target_pages: Sequence[int] | None = None,
    max_pages: int = TRANSLATION_CHUNK_MAX_PAGES,
) -> list[list[int]]:
    """Partition non-empty Japanese pages into sequential chunks of at most max_pages."""
    if max_pages < 1:
        raise ValueError(f"max_pages must be >= 1, got {max_pages}")
    candidates = sorted(set(target_pages)) if target_pages is not None else sorted(ocr_results.keys())
    non_empty_pages = [
        p
        for p in candidates
        if any(str(item.get("text", "")).strip() for item in ocr_results.get(p, []))
    ]
    return [
        non_empty_pages[i : i + max_pages]
        for i in range(0, len(non_empty_pages), max_pages)
    ]


def parse_translation_response(raw_text: str) -> dict[int, list[str]]:
    """Parse Gemini translation JSON (with fenced-JSON fallback) into {page_index: lines}."""
    cleaned = (raw_text or "").strip().replace("\x00", "")
    if not cleaned:
        raise ValueError("Empty translation response")

    try:
        data = json.loads(cleaned)
    except Exception:
        clean_json = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        clean_json = re.sub(r"^```\s*|\s*```$", "", clean_json, flags=re.MULTILINE).strip()
        data = json.loads(clean_json)

    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        raw_pages = data["pages"]
    elif isinstance(data, list):
        raw_pages = data
    else:
        raise ValueError("Translation response JSON must contain a 'pages' list")

    parsed: dict[int, list[str]] = {}
    for entry in raw_pages:
        if not isinstance(entry, dict):
            continue
        raw_idx = entry.get("page_index")
        if raw_idx is None or isinstance(raw_idx, bool):
            continue
        try:
            page_idx = int(raw_idx)
        except (TypeError, ValueError):
            continue
        raw_lines = entry.get("lines")
        if not isinstance(raw_lines, list):
            continue
        parsed[page_idx] = [str(line).replace("\r", "").replace("\n", " ").strip() for line in raw_lines]

    if not parsed:
        raise ValueError("No valid translated pages found in response")
    return parsed


_SFX_LEADING_RE = re.compile(r"^\s*\[\s*sfx\s*\]", re.IGNORECASE)


def _preserve_sfx_prefixes(
    jp_items: list[dict[str, Any]],
    vi_lines: list[str],
) -> list[str]:
    """Ensure translated lines mirror '[SFX] ' prefix presence on non-empty lines."""
    result: list[str] = []
    for item, line in zip(jp_items, vi_lines):
        src_text = str(item.get("text", ""))
        cleaned = dedupe_sfx_prefix(line)
        if cleaned and _SFX_LEADING_RE.match(src_text):
            result.append(format_sfx_text(cleaned))
        else:
            result.append(cleaned)
    return result


def reconcile_page_translations(
    jp_items: list[dict[str, Any]],
    vi_lines: list[str],
) -> tuple[list[str], bool]:
    """Align vi_lines 1-1 with jp_items length, returning (aligned_lines, is_exact_match)."""
    expected = len(jp_items)
    actual = len(vi_lines)
    if expected == 0:
        return [], actual == 0
    if actual == expected:
        return _preserve_sfx_prefixes(jp_items, list(vi_lines)), True
    if actual < expected:
        padded = list(vi_lines) + [""] * (expected - actual)
        return _preserve_sfx_prefixes(jp_items, padded), False
    return _preserve_sfx_prefixes(jp_items, list(vi_lines[:expected])), False


def _build_chunk_prompt_payload(
    ocr_results: dict[int, list[dict[str, Any]]],
    chunk_pages: list[int],
    context_tail: list[tuple[str, str]],
) -> str:
    """Build the user prompt payload for a translation chunk."""
    pages_payload = [
        {
            "page_index": p,
            "lines": [str(item.get("text", "")) for item in ocr_results.get(p, [])],
        }
        for p in chunk_pages
    ]
    parts: list[str] = []
    if context_tail:
        ctx_lines = [f"- JP: {jp}  =>  VI: {vi}" for jp, vi in context_tail]
        parts.append(
            "NGỮ CẢNH CÁC CÂU THOẠI TRƯỚC ĐÓ (chỉ tham khảo mạch truyện & xưng hô, KHÔNG dịch lại phần này):\n"
            + "\n".join(ctx_lines)
        )
    parts.append(
        "DỮ LIỆU CẦN DỊCH (trả về JSON đúng `page_index` và đúng số lượng `lines` cho từng trang):\n"
        + json.dumps({"pages": pages_payload}, ensure_ascii=False)
    )
    return "\n\n".join(parts)


def translate_chapter(
    client: Any,
    model: str,
    thinking_level: str,
    supports_thinking: bool,
    ocr_results: dict[int, list[dict[str, Any]]],
    target_pages: Sequence[int] | None = None,
    cancel_event: threading.Event | None = None,
    on_chunk_progress: Callable[[int, int], None] | None = None,
    api_key: str = "",
) -> TranslationResult:
    """Translate target pages sequentially in <=40-page chunks with rolling context and cancel support."""
    chunks = build_translation_chunks(ocr_results, target_pages=target_pages)
    if not chunks:
        return TranslationResult()

    translations: dict[int, list[str]] = {}
    completed_pages: set[int] = set()
    failed_pages: set[int] = set()
    mismatched_pages: dict[int, tuple[int, int]] = {}
    context_tail: list[tuple[str, str]] = []
    total_chunks = len(chunks)

    for chunk_idx, chunk_pages in enumerate(chunks):
        if cancel_event is not None and cancel_event.is_set():
            for remaining in chunks[chunk_idx:]:
                failed_pages.update(remaining)
            return TranslationResult(
                translations=translations,
                completed_pages=completed_pages,
                failed_pages=failed_pages,
                mismatched_pages=mismatched_pages,
                cancelled=True,
            )

        if on_chunk_progress is not None:
            on_chunk_progress(chunk_idx + 1, total_chunks)

        payload_text = _build_chunk_prompt_payload(ocr_results, chunk_pages, context_tail)
        try:
            config_kwargs: dict[str, Any] = {
                "system_instruction": MANGA_TRANSLATION_PROMPT,
                "response_mime_type": "application/json",
                "response_schema": TranslationBatchResponse,
                "safety_settings": SAFETY_SETTINGS,
            }
            thinking_kwargs = build_thinking_config_kwargs(thinking_level, supports_thinking)
            if thinking_kwargs:
                config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
            response = client.models.generate_content(
                model=model,
                contents=payload_text,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            raw_text = getattr(response, "text", None) or ""
            parsed_pages = parse_translation_response(raw_text)
        except Exception as exc:
            classified = classify_api_error(exc, api_key)
            log_api_error(classified, model=model, page=f"translate-chunk-{chunk_idx + 1}", api_key=api_key)
            for remaining in chunks[chunk_idx:]:
                failed_pages.update(remaining)
            if is_fatal_api_error(exc):
                friendly = format_friendly_api_error(exc, api_key)
            else:
                friendly = _sanitize_error_message(exc, api_key) or str(exc)
            return TranslationResult(
                translations=translations,
                completed_pages=completed_pages,
                failed_pages=failed_pages,
                mismatched_pages=mismatched_pages,
                cancelled=bool(cancel_event is not None and cancel_event.is_set()),
                error_message=friendly,
            )

        new_tail_pairs: list[tuple[str, str]] = []
        for p in chunk_pages:
            jp_items = ocr_results.get(p, [])
            if p not in parsed_pages:
                failed_pages.add(p)
                continue
            raw_vi_lines = parsed_pages[p]
            aligned, exact = reconcile_page_translations(jp_items, raw_vi_lines)
            translations[p] = aligned
            completed_pages.add(p)
            if not exact:
                mismatched_pages[p] = (len(jp_items), len(raw_vi_lines))
            for jp_item, vi_line in zip(jp_items, aligned):
                jp_txt = str(jp_item.get("text", "")).strip()
                if jp_txt and vi_line.strip():
                    new_tail_pairs.append((jp_txt, vi_line.strip()))

        if new_tail_pairs:
            context_tail = (context_tail + new_tail_pairs)[-TRANSLATION_CONTEXT_TAIL_LINES:]

        if cancel_event is not None and cancel_event.is_set():
            for remaining in chunks[chunk_idx + 1 :]:
                failed_pages.update(remaining)
            return TranslationResult(
                translations=translations,
                completed_pages=completed_pages,
                failed_pages=failed_pages,
                mismatched_pages=mismatched_pages,
                cancelled=True,
            )

    return TranslationResult(
        translations=translations,
        completed_pages=completed_pages,
        failed_pages=failed_pages,
        mismatched_pages=mismatched_pages,
    )
