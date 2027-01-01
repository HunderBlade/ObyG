"""Whole-chapter Japanese-to-Vietnamese manga translation via Gemini structured JSON."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import threading
import time
from typing import Any, Callable, Sequence

from ObyG.infra.agy_cli import (
    AGY_MAX_PROMPT_CHARS,
    AgyCliCancelledError,
    AgyCliError,
    DEFAULT_AGY_MODEL,
    run_agy_prompt,
)
from ObyG.infra.api_errors import ApiErrorKind, PER_KEY_FATAL_KINDS, RATE_LIMIT_KINDS, classify_api_error
from ObyG.workspace.config import (
    DEFAULT_HONORIFICS_MODE,
    DEFAULT_RATE_PAUSE_SEC,
    DEFAULT_TARGET_LANGUAGE,
    DEFAULT_TRANSLATION_PROVIDER,
    HONORIFICS_KEEP,
    SOURCE_LANG_AUTO,
    SOURCE_LANG_EN,
    SOURCE_LANG_JP,
    SOURCE_LANG_KO,
    SOURCE_LANG_VI,
    SOURCE_LANG_ZH,
    TARGET_LANG_EN,
    TRANSLATION_PROVIDER_AGY_CLI,
    normalize_honorifics_mode,
    normalize_source_language,
    normalize_target_language,
    normalize_translation_provider,
)
from ObyG.infra.error_log import log_api_error
from ObyG.infra.gemini_client import (
    _sanitize_error_message,
    build_thinking_config_kwargs,
    format_friendly_api_error,
    is_fatal_api_error,
)
from ObyG.infra.key_pool import AllKeysExhaustedError, ApiKeyPool
from ObyG.ocr.prompts import dedupe_sfx_prefix, format_sfx_text

TRANSLATION_CHUNK_MAX_PAGES = 20
TRANSLATION_CONTEXT_TAIL_LINES = 15

GLOBAL_CONTEXT_SUMMARY_PROMPT = r"""Bạn là biên tập viên manga chuyên nghiệp. Hãy đọc toàn bộ nội dung tiếng Nhật của tập/chương dưới đây và tóm tắt ngắn gọn bằng tiếng Việt (tối đa ~400 từ) để làm kim chỉ nam cho người dịch:
1. Bối cảnh & mạch truyện chính từ đầu đến cuối.
2. Danh sách nhân vật xuất hiện, giới tính/vai trò và quy tắc xưng hô nhất quán giữa các nhân vật.
3. Thuật ngữ riêng, tên địa danh/kỹ năng và giọng văn chủ đạo.
Chỉ trả về văn bản tóm tắt thuần, không dùng JSON."""


_SOURCE_LANG_TRANSLATION_META: dict[str, tuple[str, str]] = {
    SOURCE_LANG_JP: ("tiếng Nhật", "manga"),
    SOURCE_LANG_EN: ("tiếng Anh", "comic/manga"),
    SOURCE_LANG_ZH: ("tiếng Trung", "manhua"),
    SOURCE_LANG_KO: ("tiếng Hàn", "manhwa"),
    SOURCE_LANG_VI: ("tiếng Việt", "truyện tranh"),
    SOURCE_LANG_AUTO: ("ngôn ngữ gốc trên ảnh", "truyện tranh"),
}

_SOURCE_LANG_EN_META: dict[str, tuple[str, str]] = {
    SOURCE_LANG_JP: ("Japanese", "manga"),
    SOURCE_LANG_EN: ("English", "comic/manga"),
    SOURCE_LANG_ZH: ("Chinese", "manhua"),
    SOURCE_LANG_KO: ("Korean", "manhwa"),
    SOURCE_LANG_VI: ("Vietnamese", "comic"),
    SOURCE_LANG_AUTO: ("the detected source language", "comic"),
}


def _build_en_translation_system_prompt(
    lang: str,
    mode: str,
    custom_context: str,
    global_brief: str,
) -> str:
    lang_en, comic_kind = _SOURCE_LANG_EN_META.get(lang, ("Japanese", "manga"))
    ruby_clause = (
        "4. If the text contains furigana notation like `漢字《かんじ》`, understand the base word and translate into natural English (do not leave Japanese characters or 《》 marks unless a proper noun requires romanization).\n"
        if lang == SOURCE_LANG_JP
        else "4. Preserve meaning, nuance, and character/place proper nouns naturally in English.\n"
    )
    parts = [
        f"You are a professional {comic_kind} translator, translating from {lang_en} into natural, expressive, comic-appropriate English.\n\n"
        "MANDATORY RULES:\n"
        "1. READ ALL LINES FIRST: Read through all provided pages/lines (and any reference context) from start to finish to grasp the plot, character relationships, tone, and register before translating.\n"
        "2. Keep plot continuity, character voice, and consistent pronouns/addressing across pages.\n"
        "3. EXACT 1-TO-1 MAPPING per page and line:\n"
        "   - Each input page has `page_index` and a `lines` list of N lines.\n"
        "   - Output MUST return the exact same `page_index` and a `lines` list of EXACTLY N English strings in the exact same order.\n"
        "   - NEVER merge 2 lines into 1, NEVER split 1 line into 2, NEVER omit or add lines.\n"
        f"{ruby_clause}"
        "5. Keep short exclamations, ellipses `...`, or cries concise and natural for speech bubbles.\n"
        "6. END PUNCTUATION & LINKED LINES: Use standard English punctuation (`.`, `,`, `?`, `!`, `...`, `?!`, `!?`, `:`, `;`, quotes). NEVER add or keep trailing or mid-sentence `~`, `~~`, `〜`, `--`, `—`, or `——` (keep single hyphens `-` in compound words or honorifics like `Tanaka-san`): drop voice-elongation `~`/`~~`/`〜` and use fitting standard punctuation, and replace cut-off `--`/`—` with `...`. Every complete dialogue or narration sentence MUST end with a period `.` if it does not already end with `?`, `!`, `...`, `…`, `?!`, or `!?`. IMPORTANT EXCEPTION: when consecutive lines form a single linked/continuing sentence, do NOT add a trailing period `.` to the non-final continuing line (leave it open or use `,` / `...` if grammatically appropriate); place the closing punctuation only on the final line of that sentence. Do NOT add trailing periods to `[SFX] ...` lines, standalone proper nouns, signs, or short titles.\n"
        "7. If an input line starts with `[SFX] `, translate it into a natural English sound effect and KEEP the `[SFX] ` prefix at the start. Do not add `[SFX] ` to lines without it.\n"
        '8. Return ONLY valid JSON matching `{"pages": [{"page_index": <int>, "lines": [<str>, ...]}]}` with no extra prose.'
    ]
    if lang == SOURCE_LANG_JP:
        if mode == HONORIFICS_KEEP:
            parts.append(
                "JAPANESE HONORIFICS RULE: KEEP Japanese honorific suffixes attached to names "
                "(-san, -kun, -chan, -sama, -sensei, -senpai, -kouhai...) in romanized form (e.g., Tanaka-san, Sato-kun)."
            )
        else:
            parts.append(
                "JAPANESE HONORIFICS RULE: DROP Japanese honorific suffixes (-san, -kun, -chan, -sama, -sensei, -senpai...) "
                "and localize naturally into English (e.g., Mr., Miss, senior, teacher, or plain name depending on relationship)."
            )
    elif lang == SOURCE_LANG_KO:
        if mode == HONORIFICS_KEEP:
            parts.append(
                "KOREAN HONORIFICS RULE: KEEP familiar Korean honorifics (-nim, oppa, hyung, unnie, noona, sunbae, ahjussi...) "
                "in romanized form where appropriate."
            )
        else:
            parts.append(
                "KOREAN HONORIFICS RULE: Localize Korean honorifics (-nim, oppa, hyung, unnie, noona, sunbae...) "
                "into natural English forms of address matching character relationships."
            )
    elif lang == SOURCE_LANG_ZH:
        parts.append(
            "CHINESE ADDRESSING RULE: Choose natural, consistent English addressing matching the setting (modern vs historical/xianxia)."
        )
    elif lang == SOURCE_LANG_AUTO:
        parts.append(
            "AUTO-DETECTED SOURCE RULE: Accurately detect the source language of each line, preserve register/politeness, and translate naturally into English."
        )
    else:
        parts.append(
            "SOURCE ADDRESSING RULE: Translate dialogue naturally matching character relationships and comic pacing."
        )
    if custom_context.strip():
        parts.append("USER-PROVIDED CONTEXT (follow character names, terms, and tone):\n" + custom_context.strip())
    if global_brief.strip():
        parts.append("FULL-FILE CONTEXT SUMMARY:\n" + global_brief.strip())
    return "\n\n".join(parts)


def build_translation_system_prompt(
    honorifics_mode: str = DEFAULT_HONORIFICS_MODE,
    custom_context: str = "",
    global_brief: str = "",
    source_language: str = SOURCE_LANG_JP,
    target_language: str = DEFAULT_TARGET_LANGUAGE,
) -> str:
    """Build the system instruction for comic translation adapted to source/target language & honorifics."""
    lang = normalize_source_language(source_language)
    target = normalize_target_language(target_language)
    mode = normalize_honorifics_mode(honorifics_mode)
    if target == TARGET_LANG_EN:
        return _build_en_translation_system_prompt(lang, mode, custom_context, global_brief)
    lang_vi, comic_kind = _SOURCE_LANG_TRANSLATION_META.get(lang, ("tiếng Nhật", "manga"))
    ruby_clause = (
        "4. Nếu văn bản có chứa ký hiệu furigana dạng `漢字《かんじ》`, hãy hiểu nghĩa từ gốc và dịch sang tiếng Việt tự nhiên (không giữ lại chữ Nhật hay dấu 《》 trừ tên riêng phiên âm khi cần).\n"
        if lang == SOURCE_LANG_JP
        else "4. Giữ nguyên nghĩa, sắc thái và tên riêng nhân vật/địa danh phù hợp văn phong tiếng Việt.\n"
    )
    intro = (
        f"Bạn là dịch giả {comic_kind} chuyên nghiệp, dịch từ {lang_vi} sang tiếng Việt tự nhiên, giàu cảm xúc và đúng ngữ cảnh truyện tranh.\n\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. ĐỌC HIỂU TOÀN BỘ TRƯỚC KHI DỊCH: Đọc lướt toàn bộ các trang/dòng được cung cấp (cùng tài liệu tham chiếu/ngữ cảnh nếu có) từ đầu đến cuối để nắm rõ cốt truyện, mối quan hệ nhân vật, cách xưng hô và giọng điệu trước khi bắt đầu dịch bất kỳ dòng nào.\n"
        "2. Giữ nguyên mạch truyện, cách xưng hô (tôi/tao/cậu/anh/em/ngài/hắn...) và giọng điệu nhân vật xuyên suốt các trang.\n"
        "3. Ánh xạ CHÍNH XÁC 1-1 theo từng trang và từng dòng:\n"
        "   - Mỗi trang trong đầu vào có `page_index` và danh sách `lines` gồm N dòng.\n"
        "   - Đầu ra PHẢI trả về đúng `page_index` đó và danh sách `lines` có ĐÚNG N chuỗi tiếng Việt tương ứng 1-1 theo đúng thứ tự.\n"
        "   - Tuyệt đối KHÔNG gộp 2 dòng thành 1, KHÔNG tách 1 dòng thành 2, KHÔNG bỏ sót hoặc thêm dòng mới.\n"
        f"{ruby_clause}"
        "5. Với câu cảm thán ngắn, dấu ba chấm `……`, hoặc tiếng kêu, hãy dịch tự nhiên, gọn gàng phù hợp bong bóng thoại truyện tranh.\n"
        "6. DẤU CÂU TIẾNG VIỆT & LIÊN KẾT CÂU: Chỉ sử dụng các dấu câu chuẩn của văn bản tiếng Việt (`.`, `,`, `?`, `!`, `...`, `?!`, `!?`, `:`, `;`, ngoặc kép). Tuyệt đối KHÔNG thêm hay giữ lại các ký hiệu `~`, `~~`, `〜`, `--`, `—`, `——` ở cuối câu hay giữa câu (vẫn giữ gạch nối đơn `-` cho từ ghép hoặc hậu tố tên như `Tanaka-san`): bỏ dấu kéo dài giọng `~`/`~~`/`〜` và đặt dấu câu tiếng Việt phù hợp sắc thái; đổi dấu ngắt lời `--`/`—` thành `...`. Mọi câu lời thoại hoặc tường thuật đã kết thúc trọn vẹn PHẢI có dấu chấm `.` ở cuối nếu chưa có `?`, `!`, `...`, `…`, `?!`, `!?`. NGOẠI LỆ QUAN TRỌNG: khi 2 hay nhiều dòng thoại liên tiếp liên kết thành cùng một câu (dòng trước chưa hết câu, nối tiếp sang dòng sau), KHÔNG thêm dấu chấm `.` ở cuối dòng đang nối (để trống cuối dòng, hoặc dùng `,` / `...` nếu đúng ngữ pháp tiếng Việt), chỉ đặt dấu kết câu ở dòng cuối cùng của câu đó. KHÔNG tự thêm dấu chấm vào cuối dòng `[SFX] ...`, tên riêng đứng một mình, biển hiệu hoặc tiêu đề ngắn.\n"
        "7. Nếu dòng đầu vào bắt đầu bằng tiền tố `[SFX] ` (âm thanh/từ tượng thanh), hãy dịch sang từ tượng thanh tiếng Việt tự nhiên và BẮT BUỘC giữ nguyên tiền tố `[SFX] ` ở đầu dòng. Không tự thêm `[SFX] ` cho các dòng không có tiền tố này.\n"
        '8. Trả về ĐÚNG định dạng JSON theo schema `{"pages": [{"page_index": <int>, "lines": [<str>, ...]}]}` và không thêm giải thích ngoài JSON.'
    )
    parts = [intro]
    mode = normalize_honorifics_mode(honorifics_mode)
    if lang == SOURCE_LANG_JP:
        if mode == HONORIFICS_KEEP:
            parts.append(
                "QUY TẮC HẬU TỐ TIẾNG NHẬT: GIỮ NGUYÊN hậu tố kính ngữ/xưng hô tiếng Nhật gắn sau tên nhân vật "
                "(-san, -kun, -chan, -sama, -sensei, -senpai, -kouhai...) dưới dạng La-tinh (ví dụ: Tanaka-san, Sato-kun)."
            )
        else:
            parts.append(
                "QUY TẮC HẬU TỐ TIẾNG NHẬT: BỎ các hậu tố tiếng Nhật (-san, -kun, -chan, -sama, -sensei, -senpai...) "
                "và Việt hóa tự nhiên theo ngữ cảnh/quan hệ nhân vật (anh, chị, cậu, bạn, thầy, cô, ngài...)."
            )
    elif lang == SOURCE_LANG_KO:
        if mode == HONORIFICS_KEEP:
            parts.append(
                "QUY TẮC KÍNH NGỮ TIẾNG HÀN: GIỮ NGUYÊN các kính ngữ/xưng hô quen thuộc (-nim, oppa, hyung, unnie, noona, sunbae, ahjussi...) "
                "dưới dạng phiên âm La-tinh phù hợp bối cảnh."
            )
        else:
            parts.append(
                "QUY TẮC KÍNH NGỮ TIẾNG HÀN: Việt hóa tự nhiên các kính ngữ Hàn (-nim, oppa, hyung, unnie, noona, sunbae...) "
                "sang đại từ tiếng Việt chuẩn ngữ cảnh (anh, chị, tiền bối, ngài, chú...)."
            )
    elif lang == SOURCE_LANG_ZH:
        parts.append(
            "QUY TẮC XƯNG HÔ TIẾNG TRUNG: Chọn đại từ xưng hô tiếng Việt tự nhiên và nhất quán theo bối cảnh truyện "
            "(hiện đại: tôi/cậu/anh/em; cổ trang/tu tiên: ta/ngươi/huynh/đệ/tiền bối/vãn bối...)."
        )
    elif lang == SOURCE_LANG_AUTO:
        parts.append(
            "QUY TẮC NGÔN NGỮ NGUỒN TỰ NHẬN DIỆN: Tự nhận diện chính xác ngôn ngữ gốc trong từng dòng thoại (Tây Ban Nha, Pháp, Đức, Bồ Đào Nha, Nga, Thái...), "
            "giữ sắc thái đặc trưng (ví dụ mức độ thân mật/lịch sự như tú/usted, tu/vous) và chuyển ngữ sang tiếng Việt tự nhiên, nhất quán theo bối cảnh truyện."
        )
    else:
        parts.append(
            "QUY TẮC XƯNG HÔ TIẾNG ANH: Chuyển ngữ lời thoại tự nhiên theo quan hệ nhân vật và văn phong truyện tranh tiếng Việt."
        )
    cleaned_custom = (custom_context or "").strip()
    if cleaned_custom:
        parts.append(
            "CONTEXT BỔ SUNG DO NGƯỜI DÙNG CUNG CẤP (ưu tiên tuân thủ tên nhân vật, xưng hô, thuật ngữ và giọng văn):\n"
            + cleaned_custom
        )
    cleaned_brief = (global_brief or "").strip()
    if cleaned_brief:
        parts.append(
            "TÓM TẮT NGỮ CẢNH TOÀN BỘ FILE (đã đọc hết từ đầu đến cuối để thống nhất mạch truyện & xưng hô):\n"
            + cleaned_brief
        )
    return "\n\n".join(parts)


_LAZY_TRANSLATOR_LOCK = threading.Lock()
_LAZY_TRANSLATOR_EXPORTS = frozenset({"TranslatedPagePayload", "TranslationBatchResponse"})


def __getattr__(name: str) -> Any:
    if name not in _LAZY_TRANSLATOR_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    g = globals()
    with _LAZY_TRANSLATOR_LOCK:
        if name in g:
            return g[name]
        from pydantic import BaseModel

        class TranslatedPagePayload(BaseModel):
            """One translated page returned by Gemini."""

            page_index: int
            lines: list[str]

        class TranslationBatchResponse(BaseModel):
            """Structured batch translation payload returned by Gemini."""

            pages: list[TranslatedPagePayload]

        g["TranslatedPagePayload"] = TranslatedPagePayload
        g["TranslationBatchResponse"] = TranslationBatchResponse
        return g[name]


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
_LEADING_DASH_RUN_RE = re.compile(r"^\s*(?:--+|—+|―+)\s*")
_DASH_BEFORE_PUNCT_RE = re.compile(r"\s*(?:--+|—+|―+)\s*([?!.,;:])")
_TRAILING_DASH_RUN_RE = re.compile(r"\s*(?:--+|—+|―+)\s*$")
_MID_DASH_RUN_RE = re.compile(r"\s*(?:--+|—+|―+)\s*")
_LONG_ELLIPSIS_RE = re.compile(r"\.{4,}")
_MIXED_ELLIPSIS_RE = re.compile(r"…+\.+|\.+…+")
_TRAILING_TILDE_RE = re.compile(r"\s*[~〜～]+\s*$")
_TILDE_BEFORE_PUNCT_RE = re.compile(r"\s*[~〜～]+\s*([?!.,;:])")
_TILDE_RE = re.compile(r"[~〜～]+")
_MULTI_SPACE_RE = re.compile(r" {2,}")


def _sanitize_translation_punctuation(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    s = _LEADING_DASH_RUN_RE.sub("...", s)
    s = _DASH_BEFORE_PUNCT_RE.sub(r"...\1", s)
    s = _TRAILING_DASH_RUN_RE.sub("...", s)
    s = _MID_DASH_RUN_RE.sub("... ", s)
    s = _LONG_ELLIPSIS_RE.sub("...", s)
    s = _MIXED_ELLIPSIS_RE.sub("...", s)
    s = _TRAILING_TILDE_RE.sub("", s)
    s = _TILDE_BEFORE_PUNCT_RE.sub(r"\1", s)
    s = _TILDE_RE.sub("", s)
    return _MULTI_SPACE_RE.sub(" ", s).strip()


def _preserve_sfx_prefixes(
    jp_items: list[dict[str, Any]],
    vi_lines: list[str],
) -> list[str]:
    """Ensure translated lines mirror '[SFX] ' prefix presence on non-empty lines."""
    result: list[str] = []
    for item, line in zip(jp_items, vi_lines):
        src_text = str(item.get("text", ""))
        cleaned = _sanitize_translation_punctuation(dedupe_sfx_prefix(line))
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


_TRANSLATION_BATCH_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "page_index": {"type": "integer"},
                    "lines": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["page_index", "lines"],
            },
        },
    },
    "required": ["pages"],
}


def _build_global_brief_inputs(
    ocr_results: dict[int, list[dict[str, Any]]],
    all_pages: list[int],
    custom_context: str = "",
    source_language: str = SOURCE_LANG_JP,
    target_language: str = DEFAULT_TARGET_LANGUAGE,
) -> tuple[str, str]:
    lang = normalize_source_language(source_language)
    target = normalize_target_language(target_language)
    if target == TARGET_LANG_EN:
        lang_en, comic_kind = _SOURCE_LANG_EN_META.get(lang, ("Japanese", "manga"))
        summary_prompt = (
            f"You are a professional {comic_kind} editor. Read all {lang_en} lines below and summarize concisely in English (max ~400 words) for the translator:\n"
            "1. Main plot and setting.\n"
            "2. Characters, roles/genders, and consistent addressing rules.\n"
            "3. Special terms, place/skill names, and overall tone.\n"
            "Return plain text summary only, no JSON."
        )
    else:
        lang_vi, comic_kind = _SOURCE_LANG_TRANSLATION_META.get(lang, ("tiếng Nhật", "manga"))
        summary_prompt = GLOBAL_CONTEXT_SUMMARY_PROMPT.replace("manga", comic_kind).replace("tiếng Nhật", lang_vi)
    pages_dump = [
        {
            "page_index": p,
            "lines": [str(item.get("text", "")) for item in ocr_results.get(p, [])],
        }
        for p in all_pages
    ]
    prompt_parts: list[str] = []
    if custom_context.strip():
        prompt_parts.append("CONTEXT DO NGƯỜI DÙNG CUNG CẤP:\n" + custom_context.strip())
    prompt_parts.append("TOÀN BỘ NỘI DUNG FILE:\n" + json.dumps({"pages": pages_dump}, ensure_ascii=False))
    return summary_prompt, "\n\n".join(prompt_parts)


def _summarize_full_chapter_context(
    client: Any,
    model: str,
    thinking_level: str,
    supports_thinking: bool,
    ocr_results: dict[int, list[dict[str, Any]]],
    all_pages: list[int],
    custom_context: str = "",
    source_language: str = SOURCE_LANG_JP,
    target_language: str = DEFAULT_TARGET_LANGUAGE,
) -> str:
    """Read all pages in the file once and produce a concise global context brief."""
    summary_prompt, contents = _build_global_brief_inputs(
        ocr_results=ocr_results,
        all_pages=all_pages,
        custom_context=custom_context,
        source_language=source_language,
        target_language=target_language,
    )
    from google.genai import types
    from ObyG.ocr.prompts import SAFETY_SETTINGS

    config_kwargs: dict[str, Any] = {
        "system_instruction": summary_prompt,
        "safety_settings": SAFETY_SETTINGS,
    }
    thinking_kwargs = build_thinking_config_kwargs(thinking_level, supports_thinking)
    if thinking_kwargs:
        config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
    response = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(**config_kwargs),
    )
    return (getattr(response, "text", None) or "").strip()


def _translate_chapter_via_agy_cli(
    *,
    model: str,
    ocr_results: dict[int, list[dict[str, Any]]],
    chunks: list[list[int]],
    cancel_event: threading.Event | None,
    on_chunk_progress: Callable[[int, int], None] | None,
    honorifics_mode: str,
    custom_context: str,
    enable_global_brief: bool,
    on_status: Callable[[str], None] | None,
    on_log: Callable[[str], None] | None,
    source_language: str,
    target_language: str,
    initial_context_tail: Sequence[tuple[str, str]] | None,
    ui_language: str,
) -> TranslationResult:
    eff_model = (model or "").strip() or DEFAULT_AGY_MODEL
    translations: dict[int, list[str]] = {}
    completed_pages: set[int] = set()
    failed_pages: set[int] = set()
    mismatched_pages: dict[int, tuple[int, int]] = {}
    context_tail: list[tuple[str, str]] = (
        list(initial_context_tail)[-TRANSLATION_CONTEXT_TAIL_LINES:]
        if initial_context_tail
        else []
    )
    total_chunks = len(chunks)
    global_brief = ""

    def _split_batches(pages: list[int], system_instruction: str, ctx_tail: list[tuple[str, str]]) -> list[list[int]]:
        payload = _build_chunk_prompt_payload(ocr_results, pages, ctx_tail)
        if len(system_instruction) + len(payload) + 4 <= AGY_MAX_PROMPT_CHARS or len(pages) <= 1:
            return [pages]
        mid = len(pages) // 2
        return (
            _split_batches(pages[:mid], system_instruction, ctx_tail)
            + _split_batches(pages[mid:], system_instruction, ctx_tail)
        )

    if enable_global_brief and total_chunks > 1:
        if cancel_event is not None and cancel_event.is_set():
            for remaining in chunks:
                failed_pages.update(remaining)
            return TranslationResult(
                translations=translations,
                completed_pages=completed_pages,
                failed_pages=failed_pages,
                mismatched_pages=mismatched_pages,
                cancelled=True,
            )
        if on_status is not None:
            on_status(
                "Reading full chapter to build context..."
                if ui_language == "en"
                else "Đang đọc toàn bộ file để tổng hợp ngữ cảnh..."
            )
        all_non_empty = [p for ch in chunks for p in ch]
        summary_prompt, brief_body = _build_global_brief_inputs(
            ocr_results=ocr_results,
            all_pages=all_non_empty,
            custom_context=custom_context,
            source_language=source_language,
            target_language=target_language,
        )
        max_body = max(1000, AGY_MAX_PROMPT_CHARS - len(summary_prompt) - 4)
        if len(brief_body) > max_body:
            brief_body = brief_body[:max_body]
        try:
            brief_res = run_agy_prompt(
                prompt=f"{summary_prompt}\n\n{brief_body}",
                model=eff_model,
                json_schema=None,
                cancel_event=cancel_event,
                on_log=on_log,
            )
            global_brief = str(brief_res.get("response") or "").strip()
        except AgyCliCancelledError:
            for remaining in chunks:
                failed_pages.update(remaining)
            return TranslationResult(
                translations=translations,
                completed_pages=completed_pages,
                failed_pages=failed_pages,
                mismatched_pages=mismatched_pages,
                cancelled=True,
            )
        except AgyCliError:
            global_brief = ""

    system_instruction = build_translation_system_prompt(
        honorifics_mode=honorifics_mode,
        custom_context=custom_context,
        global_brief=global_brief,
        source_language=source_language,
        target_language=target_language,
    )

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

        sub_batches = _split_batches(chunk_pages, system_instruction, context_tail)
        for batch_offset, batch_pages in enumerate(sub_batches):
            if cancel_event is not None and cancel_event.is_set():
                for pending in sub_batches[batch_offset:]:
                    failed_pages.update(pending)
                for remaining in chunks[chunk_idx + 1 :]:
                    failed_pages.update(remaining)
                return TranslationResult(
                    translations=translations,
                    completed_pages=completed_pages,
                    failed_pages=failed_pages,
                    mismatched_pages=mismatched_pages,
                    cancelled=True,
                )
            payload_text = _build_chunk_prompt_payload(ocr_results, batch_pages, context_tail)
            full_prompt = f"{system_instruction}\n\n{payload_text}"
            try:
                agy_res = run_agy_prompt(
                    prompt=full_prompt,
                    model=eff_model,
                    json_schema=_TRANSLATION_BATCH_JSON_SCHEMA,
                    cancel_event=cancel_event,
                    on_log=on_log,
                )
                structured = agy_res.get("structured_output")
                raw_text = (
                    json.dumps(structured, ensure_ascii=False)
                    if isinstance(structured, (dict, list))
                    else str(agy_res.get("response") or "")
                )
                parsed_pages = parse_translation_response(raw_text)
            except AgyCliCancelledError:
                for pending in sub_batches[batch_offset:]:
                    failed_pages.update(pending)
                for remaining in chunks[chunk_idx + 1 :]:
                    failed_pages.update(remaining)
                return TranslationResult(
                    translations=translations,
                    completed_pages=completed_pages,
                    failed_pages=failed_pages,
                    mismatched_pages=mismatched_pages,
                    cancelled=True,
                )
            except Exception as exc:
                for pending in sub_batches[batch_offset:]:
                    failed_pages.update(pending)
                for remaining in chunks[chunk_idx + 1 :]:
                    failed_pages.update(remaining)
                return TranslationResult(
                    translations=translations,
                    completed_pages=completed_pages,
                    failed_pages=failed_pages,
                    mismatched_pages=mismatched_pages,
                    cancelled=bool(cancel_event is not None and cancel_event.is_set()),
                    error_message=str(exc) or "Antigravity CLI translation error",
                )

            new_tail_pairs: list[tuple[str, str]] = []
            for p in batch_pages:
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

    return TranslationResult(
        translations=translations,
        completed_pages=completed_pages,
        failed_pages=failed_pages,
        mismatched_pages=mismatched_pages,
    )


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
    honorifics_mode: str = DEFAULT_HONORIFICS_MODE,
    custom_context: str = "",
    enable_global_brief: bool = False,
    on_status: Callable[[str], None] | None = None,
    key_pool: ApiKeyPool | None = None,
    client_factory: Callable[[str], Any] | None = None,
    on_key_disabled: Callable[[str, str, str | None], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    max_retries: int = 3,
    source_language: str = SOURCE_LANG_JP,
    target_language: str = DEFAULT_TARGET_LANGUAGE,
    initial_context_tail: Sequence[tuple[str, str]] | None = None,
    ui_language: str = "vi",
    translation_provider: str = DEFAULT_TRANSLATION_PROVIDER,
) -> TranslationResult:
    """Translate target pages sequentially in <=40-page chunks with rolling context and cancel support."""
    chunks = build_translation_chunks(ocr_results, target_pages=target_pages)
    if not chunks:
        return TranslationResult()

    if normalize_translation_provider(translation_provider) == TRANSLATION_PROVIDER_AGY_CLI:
        return _translate_chapter_via_agy_cli(
            model=model,
            ocr_results=ocr_results,
            chunks=chunks,
            cancel_event=cancel_event,
            on_chunk_progress=on_chunk_progress,
            honorifics_mode=honorifics_mode,
            custom_context=custom_context,
            enable_global_brief=enable_global_brief,
            on_status=on_status,
            on_log=on_log,
            source_language=source_language,
            target_language=target_language,
            initial_context_tail=initial_context_tail,
            ui_language=ui_language,
        )

    translations: dict[int, list[str]] = {}
    completed_pages: set[int] = set()
    failed_pages: set[int] = set()
    mismatched_pages: dict[int, tuple[int, int]] = {}
    context_tail: list[tuple[str, str]] = (
        list(initial_context_tail)[-TRANSLATION_CONTEXT_TAIL_LINES:]
        if initial_context_tail
        else []
    )
    total_chunks = len(chunks)
    global_brief = ""
    clients_by_key: dict[str, Any] = {}
    redact_keys: tuple[str, ...] | str = key_pool.all_keys() if key_pool is not None else api_key

    def _wait_interruptible(seconds: float) -> bool:
        remaining = max(0.0, float(seconds))
        while remaining > 0.0:
            if cancel_event is not None and cancel_event.is_set():
                return False
            step = min(0.25, remaining)
            if cancel_event is not None:
                if cancel_event.wait(step):
                    return False
            else:
                time.sleep(step)
            remaining -= step
        return not (cancel_event is not None and cancel_event.is_set())

    def _call_with_failover(call_fn: Callable[[Any], Any], page_label: str) -> Any:
        if key_pool is None:
            return call_fn(client)

        attempt = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Translation cancelled")
            try:
                slot = key_pool.acquire(model, _wait_interruptible)
            except AllKeysExhaustedError:
                raise
            if slot is None:
                raise RuntimeError("Translation cancelled")

            active_client = clients_by_key.get(slot.key)
            if active_client is None:
                if client_factory is None:
                    raise ValueError("client_factory is required when key_pool is provided.")
                active_client = client_factory(slot.key)
                clients_by_key[slot.key] = active_client

            try:
                return call_fn(active_client)
            except Exception as exc:
                classified = classify_api_error(exc, redact_keys)
                log_api_error(classified, model=model, page=page_label, api_key=redact_keys)

                err_msg = classified.message(ui_language)
                if classified.kind in PER_KEY_FATAL_KINDS:
                    newly_disabled, remaining = key_pool.disable_key(slot.key, err_msg)
                    if newly_disabled and on_log is not None:
                        if ui_language == "en":
                            on_log(
                                f"🔑 Translate ({page_label}): {slot.label} failed ({err_msg}) — "
                                + (f"switching key ({remaining} left)" if remaining > 0 else "no keys left")
                            )
                        else:
                            on_log(
                                f"🔑 Dịch ({page_label}): {slot.label} gặp lỗi ({err_msg}) — "
                                + (f"chuyển sang key khác (còn {remaining} key)" if remaining > 0 else "hết key khả dụng")
                            )
                    if newly_disabled and remaining > 0 and on_key_disabled is not None:
                        try:
                            on_key_disabled(slot.key, err_msg, key_pool.first_enabled_key())
                        except Exception:
                            pass
                    if remaining == 0:
                        raise
                    continue

                if classified.kind in RATE_LIMIT_KINDS:
                    wait_sec = classified.retry_after_sec or DEFAULT_RATE_PAUSE_SEC
                    first_ep = key_pool.pause_key(slot.key, wait_sec)
                    if first_ep and on_log is not None:
                        if key_pool.enabled_count() > 1:
                            if ui_language == "en":
                                on_log(f"⏸️ Translate ({page_label}): {slot.label} hit 429 — switching key")
                            else:
                                on_log(f"⏸️ Dịch ({page_label}): {slot.label} bị 429 — chuyển sang key khác")
                        else:
                            if ui_language == "en":
                                on_log(f"⏸️ Translate ({page_label}): {err_msg} — waiting {wait_sec:.0f}s")
                            else:
                                on_log(f"⏸️ Dịch ({page_label}): {err_msg} — chờ {wait_sec:.0f}s")
                    if attempt < max_retries + 2:
                        attempt += 1
                        continue
                    raise

                if classified.kind in (ApiErrorKind.SERVER_OVERLOAD, ApiErrorKind.NETWORK) and attempt < max_retries:
                    attempt += 1
                    wait_sec = min(15.0, float(2 ** attempt))
                    if on_log is not None:
                        if ui_language == "en":
                            on_log(f"⚠️ Translate ({page_label}) transient error ({err_msg}) — retrying in {int(wait_sec)}s")
                        else:
                            on_log(f"⚠️ Dịch ({page_label}) lỗi tạm thời ({err_msg}) — thử lại sau {int(wait_sec)}s")
                    if not _wait_interruptible(wait_sec):
                        raise RuntimeError("Translation cancelled")
                    continue

                raise

    try:
        if enable_global_brief and total_chunks > 1:
            if cancel_event is not None and cancel_event.is_set():
                for remaining in chunks:
                    failed_pages.update(remaining)
                return TranslationResult(
                    translations=translations,
                    completed_pages=completed_pages,
                    failed_pages=failed_pages,
                    mismatched_pages=mismatched_pages,
                    cancelled=True,
                )
            if on_status is not None:
                on_status(
                    "Reading full chapter to build context..."
                    if ui_language == "en"
                    else "Đang đọc toàn bộ file để tổng hợp ngữ cảnh..."
                )
            all_non_empty = [p for ch in chunks for p in ch]
            try:
                global_brief = _call_with_failover(
                    lambda c: _summarize_full_chapter_context(
                        client=c,
                        model=model,
                        thinking_level=thinking_level,
                        supports_thinking=supports_thinking,
                        ocr_results=ocr_results,
                        all_pages=all_non_empty,
                        custom_context=custom_context,
                        source_language=source_language,
                        target_language=target_language,
                    ),
                    "translate-global-brief",
                )
            except Exception as exc:
                if cancel_event is not None and cancel_event.is_set():
                    for remaining in chunks:
                        failed_pages.update(remaining)
                    return TranslationResult(
                        translations=translations,
                        completed_pages=completed_pages,
                        failed_pages=failed_pages,
                        mismatched_pages=mismatched_pages,
                        cancelled=True,
                    )
                if key_pool is None:
                    classified = classify_api_error(exc, redact_keys)
                    log_api_error(classified, model=model, page="translate-global-brief", api_key=redact_keys)
                if is_fatal_api_error(exc) or isinstance(exc, AllKeysExhaustedError):
                    for remaining in chunks:
                        failed_pages.update(remaining)
                    return TranslationResult(
                        translations=translations,
                        completed_pages=completed_pages,
                        failed_pages=failed_pages,
                        mismatched_pages=mismatched_pages,
                        cancelled=bool(cancel_event is not None and cancel_event.is_set()),
                        error_message=format_friendly_api_error(exc, redact_keys, ui_language=ui_language),
                    )
                global_brief = ""

        system_instruction = build_translation_system_prompt(
            honorifics_mode=honorifics_mode,
            custom_context=custom_context,
            global_brief=global_brief,
            source_language=source_language,
            target_language=target_language,
        )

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
                from google.genai import types
                from ObyG.ocr.prompts import SAFETY_SETTINGS

                schema = globals().get("TranslationBatchResponse") or __getattr__("TranslationBatchResponse")
                config_kwargs: dict[str, Any] = {
                    "system_instruction": system_instruction,
                    "response_mime_type": "application/json",
                    "response_schema": schema,
                    "safety_settings": SAFETY_SETTINGS,
                }
                thinking_kwargs = build_thinking_config_kwargs(thinking_level, supports_thinking)
                if thinking_kwargs:
                    config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
                response = _call_with_failover(
                    lambda c: c.models.generate_content(
                        model=model,
                        contents=payload_text,
                        config=types.GenerateContentConfig(**config_kwargs),
                    ),
                    f"translate-chunk-{chunk_idx + 1}",
                )
                raw_text = getattr(response, "text", None) or ""
                parsed_pages = parse_translation_response(raw_text)
            except Exception as exc:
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
                if key_pool is None:
                    classified = classify_api_error(exc, redact_keys)
                    log_api_error(classified, model=model, page=f"translate-chunk-{chunk_idx + 1}", api_key=redact_keys)
                for remaining in chunks[chunk_idx:]:
                    failed_pages.update(remaining)
                if is_fatal_api_error(exc) or isinstance(exc, AllKeysExhaustedError):
                    friendly = format_friendly_api_error(exc, redact_keys, ui_language=ui_language)
                else:
                    friendly = _sanitize_error_message(exc, redact_keys) or "Translation error"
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
    finally:
        for c in clients_by_key.values():
            if hasattr(c, "close"):
                try:
                    c.close()
                except Exception:
                    pass
