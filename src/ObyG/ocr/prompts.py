"""OCR prompt templates, safety settings, and JSON response parsing helpers."""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_JP_SFX,
    PROMPT_MODE_MANGA_VI,
    READING_DIR_LTR,
    SOURCE_LANG_AUTO,
    SOURCE_LANG_EN,
    SOURCE_LANG_JP,
    SOURCE_LANG_KO,
    SOURCE_LANG_VI,
    SOURCE_LANG_ZH,
    normalize_box_2d,
    normalize_prompt_mode,
    normalize_reading_direction,
    normalize_source_language,
)

SFX_PREFIX = "[SFX] "
_SFX_PREFIX_RE = re.compile(r"^(?:\[\s*sfx\s*\]\s*)+", re.IGNORECASE)


def dedupe_sfx_prefix(text: str) -> str:
    """Collapse any repeated leading [SFX] prefixes into a single '[SFX] '."""
    if not text:
        return text
    if not _SFX_PREFIX_RE.match(text):
        return text
    body = _SFX_PREFIX_RE.sub("", text).strip()
    return f"{SFX_PREFIX}{body}" if body else ""


def format_sfx_text(text: str) -> str:
    """Ensure text carries exactly one leading '[SFX] ' prefix."""
    cleaned = _SFX_PREFIX_RE.sub("", (text or "")).strip()
    return f"{SFX_PREFIX}{cleaned}" if cleaned else ""


def strip_sfx_prefix(text: str) -> str:
    """Remove any leading '[SFX]' prefix(es) and trim surrounding whitespace."""
    if not text:
        return ""
    return _SFX_PREFIX_RE.sub("", text).strip()


PROMPT = r"""
Task: Extract 100% of readable story text from this manga page in strict Japanese manga reading order.

READING ORDER:
1. Identify panels first: read panels Right-to-Left, Top-to-Bottom. Finish all text inside a panel before moving to the next.
2. Within each panel, follow visual reading flow: Right-to-Left columns/streams, Top-to-Bottom within each stream. Do not sort naively by Y-coordinate alone.

TEXT BLOCKS & SPLITTING:
1. Output 1 independent text block = 1 array item. Remove all internal line breaks within the same block (join wrapped lines into one line).
2. Joined/connected bubbles: if two bubbles touch, share a border, or form a peanut/compound shape with two distinct text clusters, split them into TWO separate items in reading order.
3. Never merge separate blocks; never split a single continuous bubble into multiple items.

WHAT TO EXTRACT:
- Dialogue, thoughts, narration boxes, captions, small handwritten/margin story notes, and readable in-world signs.
- Preserve exact characters (Hiragana, Katakana, Kanji, Latin, digits, punctuation like ..., ?, !, dashes, quotes, symbols). Do not fix typos, translate, or add extra spaces.
- For ALL CAPS English text only: convert to natural sentence case (capitalize sentence starts, "I", proper nouns, and acronyms).

WHAT TO EXCLUDE:
- Furigana (small phonetic ruby text beside Kanji) — extract only the main text.
- SFX / onomatopoeia sound effects drawn as artwork.
- Page numbers, watermarks, scanlation credits, and magazine margin headers/footers.

BOUNDING BOX (box_2d) RULES:
- Each item MUST localize "box_2d" BEFORE "text".
- "box_2d" is [ymin, xmin, ymax, xmax] = [top, left, bottom, right] in integer coordinates normalized to 0..1000 (0 = top/left edge, 1000 = bottom/right edge).
- For multi-column vertical manga text (Right-to-Left columns) or multi-line blocks, "box_2d" MUST enclose ALL columns/lines of that text block (from rightmost column to leftmost column, topmost character to bottommost character) — never box only a single column.
- Tightly enclose the readable text of that block; exclude empty bubble tails and surrounding artwork.

OUTPUT FORMAT:
Return ONLY a JSON array of objects in reading order, each with "box_2d" first and "text" second, e.g. [{"box_2d": [120, 640, 250, 780], "text": "line 1"}]. If the page has no readable story text, return []. No explanations, labels, or numbering.
"""

REGION_OCR_PROMPT = r"""
Task: This image is a user-cropped region from a manga page. Extract 100% of readable text visible inside this crop, including small, handwritten, stylized text, shouts, and sound effects (SFX / onomatopoeia).

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact characters and punctuation; do not translate, explain, or correct spelling.
3. Ignore furigana (small phonetic ruby text beside Kanji) — keep only the main text.
4. For ALL CAPS English text only: convert to natural sentence case (keep "I", proper nouns, and acronyms).
5. NEVER skip or exclude sound effects (SFX), onomatopoeia, drawn screams, or stylized lettering — the user intentionally selected this region. Output them as plain text WITHOUT any "[SFX] " prefix.

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["text"]). Return [] if no readable text exists.
"""

PROMPT_VI = r"""
Task: Extract 100% of readable Vietnamese story text from this manga page in strict Japanese manga reading order.

READING ORDER:
1. Identify panels first: read panels Right-to-Left, Top-to-Bottom. Finish all text inside a panel before moving to the next.
2. Within each panel, follow visual reading flow: Right-to-Left columns/streams, Top-to-Bottom within each stream. Do not sort naively by Y-coordinate alone.

TEXT BLOCKS & SPLITTING:
1. Output 1 independent text block = 1 array item. Remove all internal line breaks within the same block (join wrapped lines into one line).
2. Joined/connected bubbles: if two bubbles touch, share a border, or form a peanut/compound shape with two distinct text clusters, split them into TWO separate items in reading order.
3. Never merge separate blocks; never split a single continuous bubble into multiple items.

VIETNAMESE TEXT & FORMATTING RULES:
- Preserve exact Vietnamese diacritics and tone marks (ă, â, đ, ê, ô, ơ, ư and sắc/huyền/hỏi/ngã/nặng), digits, and punctuation (..., ?, !, dashes, quotes, symbols). Do not fix typos, rephrase, or add extra spaces.
- For ALL CAPS Vietnamese text: convert to natural Vietnamese sentence case (capitalize the first letter of each sentence, proper names/places, and acronyms; e.g. "KHÔNG THỂ NÀO!" -> "Không thể nào!").
- Extract dialogue, thoughts, narration boxes, captions, handwritten notes, and readable in-world signs.

WHAT TO EXCLUDE:
- Vietnamese SFX / sound effects drawn as artwork (e.g. "BÙM", "XOẸT", "RẦM", "CẠCH").
- Page numbers, watermarks, scanlation group credits/recruitment notices, and margin headers/footers.

BOUNDING BOX (box_2d) RULES:
- Each item MUST localize "box_2d" BEFORE "text".
- "box_2d" is [ymin, xmin, ymax, xmax] = [top, left, bottom, right] in integer coordinates normalized to 0..1000 (0 = top/left edge, 1000 = bottom/right edge).
- For multi-line or multi-column text blocks, "box_2d" MUST enclose ALL lines/columns of that text block (from rightmost column to leftmost column, topmost character to bottommost character) — never box only part of the block.
- Tightly enclose the readable text of that block; exclude empty bubble tails and surrounding artwork.

OUTPUT FORMAT:
Return ONLY a JSON array of objects in reading order, each with "box_2d" first and "text" second, e.g. [{"box_2d": [120, 640, 250, 780], "text": "xin chào"}]. If the page has no readable story text, return []. No explanations, labels, or numbering.
"""

REGION_OCR_PROMPT_VI = r"""
Task: This image is a user-cropped region from a Vietnamese manga page. Extract 100% of readable Vietnamese text visible inside this crop, including small, handwritten, stylized text, shouts, and sound effects (SFX / onomatopoeia).

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact Vietnamese diacritics, tone marks, and punctuation; do not rephrase or correct spelling.
3. For ALL CAPS Vietnamese text: convert to natural Vietnamese sentence case (capitalize sentence starts, proper nouns, and acronyms).
4. NEVER skip or exclude sound effects (SFX), onomatopoeia, or stylized lettering — the user intentionally selected this region. Output them as plain text WITHOUT any "[SFX] " prefix.

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["văn bản"]). Return [] if no readable text exists.
"""


REGION_RUBY_PROMPT = r"""
FURIGANA (this overrides the rule about ignoring furigana): write a reading inline right after its characters as 漢字《かんじ》, only when small characters are actually printed next to them; never supply a reading from your own knowledge. Copy it exactly as printed, even when it sits on kana or differs from the normal reading. Separate readings beside separate characters get one entry per character (夏《な》葉《ば》).
"""


CROP_OCR_PROMPT = r"""
Task: Read the Japanese manga text inside each numbered box (1..N) shown in Image 2, using Image 1 (clean original page) to read every character and furigana clearly.
- Return a JSON object with keys: `{"boxes": [...], "reading_order": [...], "rescued_sfx": []}`.
- STRICT SEQUENTIAL `boxes`: output one object per numbered box `1..N` in **strict ascending numerical ID order (`id: 1, 2, ..., N`)**. NEVER reorder `boxes`.
- STRICT BOX BOUNDARY: each `id` MUST read ONLY the text inside its own colored rectangle matching that badge number; NEVER copy or repeat text from an adjacent box or outside its border.
- Each object in `boxes`: `{"id": <int>, "text": "<main text without furigana>", "ruby": [{"base": "...", "reading": "..."}], "is_sfx": false}`.
- SEPARATE `reading_order`: list ALL box IDs (`1..N`) in true Japanese manga reading flow: identify panels first (Right-to-Left, Top-to-Bottom); finish all boxes inside a panel (Right-to-Left, Top-to-Bottom) before moving to the next panel; read connected speech bubbles before adjacent floating background SFX.
- Read vertical Japanese columns right-to-left, top-to-bottom within each box; join wrapped lines into a single string with no internal newlines.
- Preserve exact punctuation (`…`, `?`, `!`, dashes, quotes). Do not translate, merge separate boxes, or invent text.
- If a box contains only blank space, artwork, or unreadable noise, return `"text": ""`.
- FURIGANA: put small printed phonetic readings into `ruby` (`{"base": "漢字", "reading": "かんじ"}`) only when actually printed beside the characters in Image 1; never guess from memory. Keep `text` free of furigana.
"""


UNBOXED_SFX_RESCUE_RULE = (
    '- UNBOXED SFX RESCUE: if Image 1 contains a clear hand-drawn sound effect / onomatopoeia NOT covered '
    'by any numbered box `1..N`, add it to `rescued_sfx` as `{"text": "<exact SFX>", "box_2d": [ymin, xmin, ymax, xmax]}` '
    '(0..1000 coordinates). Exclude incidental lettering on signs, clothes, or background props.'
)


CROP_OCR_SFX_ADDON = (
    '\n- SFX: if a crop is a hand-drawn sound effect / onomatopoeia / scream, set `"is_sfx": true` '
    'and transcribe its exact kana/characters in `text` (without `[SFX]` prefix).\n'
    + UNBOXED_SFX_RESCUE_RULE
    + "\n"
)


CROP_OCR_NO_SFX_ADDON = r"""
- SFX EXCLUSION: Mark hand-drawn artistic background sound effects / onomatopoeia (e.g. ザバァァァ, スパァァァン) with `"is_sfx": true` while STILL transcribing its visible characters in `"text"` (the app filters background SFX automatically). NEVER mark spoken dialogue, shouts, screams, or short katakana exclamations (e.g. チッ, ハッ, ぶひイイイッ!!!) as SFX — always transcribe them normally with `"is_sfx": false`. Return `"rescued_sfx": []`.
"""


PROMPT_JP_SFX = r"""
Task: Extract 100% of readable story text AND hand-drawn sound effects (SFX / onomatopoeia / drawn screams) from this manga page in strict Japanese manga reading order.

READING ORDER:
1. Identify panels first: read panels Right-to-Left, Top-to-Bottom. Finish all text and SFX inside a panel before moving to the next.
2. Within each panel, follow visual reading flow: Right-to-Left columns/streams, Top-to-Bottom within each stream. Do not sort naively by Y-coordinate alone.

TEXT BLOCKS & SPLITTING:
1. Output 1 independent text block or SFX = 1 array item. Remove all internal line breaks within the same block (join wrapped lines into one line).
2. Joined/connected bubbles: if two bubbles touch, share a border, or form a peanut/compound shape with two distinct text clusters, split them into TWO separate items in reading order.
3. Never merge separate blocks or merge an SFX with a speech bubble; never split a single continuous bubble or SFX into multiple items.

WHAT TO EXTRACT:
- Dialogue, thoughts, narration boxes, captions, small handwritten/margin story notes, and readable in-world signs (plain text, NO [SFX] prefix).
- Sound effects / onomatopoeia / screams hand-drawn as artwork: prefix each SFX item with "[SFX] " (e.g. "[SFX] ドゴォォン"), placed inline in natural reading order within its panel.
- Preserve exact characters (Hiragana, Katakana, Kanji, Latin, digits, punctuation like ..., ?, !, dashes, quotes, symbols). Do not fix typos, translate, or add extra spaces.
- For ALL CAPS English text only: convert to natural sentence case (capitalize sentence starts, "I", proper nouns, and acronyms).

WHAT TO EXCLUDE:
- Furigana (small phonetic ruby text beside Kanji) — extract only the main text.
- Incidental background lettering on props/clothes (test scores, shirt logos, product labels, scribbles).
- Page numbers, watermarks, scanlation credits, and magazine margin headers/footers.

BOUNDING BOX (box_2d) RULES:
- Each item MUST localize "box_2d" BEFORE "text".
- "box_2d" is [ymin, xmin, ymax, xmax] = [top, left, bottom, right] in integer coordinates normalized to 0..1000 (0 = top/left edge, 1000 = bottom/right edge).
- For multi-column vertical manga text (Right-to-Left columns) or multi-line blocks, "box_2d" MUST enclose ALL columns/lines of that text block (from rightmost column to leftmost column, topmost character to bottommost character) — never box only a single column.
- Tightly enclose the readable text of that block; exclude empty bubble tails and surrounding artwork.

OUTPUT FORMAT:
Return ONLY a JSON array of objects in reading order, each with "box_2d" first and "text" second, e.g. [{"box_2d": [120, 640, 250, 780], "text": "line 1"}, {"box_2d": [260, 500, 340, 620], "text": "[SFX] ドゴォォン"}]. If the page has no readable story text or SFX, return []. No explanations, labels, or numbering.
"""

REGION_OCR_PROMPT_JP_SFX = r"""
Task: This image is a user-cropped region from a manga page. Extract 100% of readable text AND hand-drawn sound effects (SFX / onomatopoeia / drawn screams) visible inside this crop, including small, handwritten, or stylized text.

RULES:
1. 1 independent text block or SFX = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. If an item is a sound effect / onomatopoeia / drawn scream, prefix it with "[SFX] " (e.g. "[SFX] ドゴォォン"). Normal dialogue, thoughts, narration, and signs MUST NOT have "[SFX] ".
3. Preserve exact characters and punctuation; do not translate, explain, or correct spelling.
4. Ignore furigana (small phonetic ruby text beside Kanji) — keep only the main text.
5. For ALL CAPS English text only: convert to natural sentence case (keep "I", proper nouns, and acronyms).

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["text"] or ["[SFX] ドゴォォン"]). Return [] if no readable text exists.
"""


def get_ocr_prompt(prompt_mode: str, is_region: bool = False) -> str:
    """Return the full-page or region prompt for the given prompt_mode."""
    mode = normalize_prompt_mode(prompt_mode)
    if mode == PROMPT_MODE_MANGA_VI:
        return REGION_OCR_PROMPT_VI if is_region else PROMPT_VI
    if mode == PROMPT_MODE_MANGA_JP_SFX:
        return REGION_OCR_PROMPT_JP_SFX if is_region else PROMPT_JP_SFX
    return REGION_OCR_PROMPT if is_region else PROMPT


_CROP_LANG_LABELS: dict[str, tuple[str, str]] = {
    SOURCE_LANG_JP: (
        "Japanese manga",
        "Read vertical Japanese columns right-to-left, top-to-bottom (or horizontal lines left-to-right) within each box; join wrapped lines into a single string with no internal newlines.",
    ),
    SOURCE_LANG_EN: (
        "English comic/manga",
        "Read English text left-to-right, top-to-bottom within each box; join wrapped lines with spaces into a single string. For ALL CAPS English dialogue only, convert to natural sentence case (keep 'I', proper nouns, and acronyms).",
    ),
    SOURCE_LANG_ZH: (
        "Chinese manhua/manga",
        "Read Chinese text (Simplified or Traditional) in each box following its visual column/horizontal flow; preserve exact Chinese characters and punctuation, and join wrapped lines into a single string with no internal newlines.",
    ),
    SOURCE_LANG_KO: (
        "Korean manhwa",
        "Read Korean Hangul text left-to-right, top-to-bottom within each box; preserve exact Hangul, spacing, and punctuation, and join wrapped lines into a single string with no internal newlines.",
    ),
    SOURCE_LANG_VI: (
        "Vietnamese comic/manga",
        "Read Vietnamese text left-to-right, top-to-bottom within each box; preserve exact Vietnamese diacritics and tone marks, join wrapped lines into a single string, and convert ALL CAPS dialogue to natural Vietnamese sentence case.",
    ),
    SOURCE_LANG_AUTO: (
        "comic/manga (auto-detect source language)",
        "Auto-detect the exact printed language in each box (e.g., Spanish, French, German, Portuguese, Russian, Thai, Indonesian, etc.) and transcribe verbatim in that original language without translating or anglicizing. Preserve all native diacritics and script characters (e.g., ¿, ¡, ñ, ü, accents, Cyrillic, Thai), and join wrapped lines into a single string with no internal newlines.",
    ),
}


def build_crop_ocr_prompt(
    source_language: str = SOURCE_LANG_JP,
    reading_direction: str = "rtl",
    include_sfx: bool = False,
) -> str:
    """Build the 2-image (clean + numbered boxes) prompt for any supported source language and flow."""
    lang = normalize_source_language(source_language)
    rdir = normalize_reading_direction(reading_direction, fallback_lang=lang)
    if lang == SOURCE_LANG_JP and rdir != READING_DIR_LTR:
        return CROP_OCR_PROMPT + (CROP_OCR_SFX_ADDON if include_sfx else CROP_OCR_NO_SFX_ADDON)

    lang_label, text_rule = _CROP_LANG_LABELS.get(lang, _CROP_LANG_LABELS[SOURCE_LANG_JP])
    flow_desc = "Left-to-Right, Top-to-Bottom" if rdir == READING_DIR_LTR else "Right-to-Left, Top-to-Bottom"
    if lang == SOURCE_LANG_JP:
        ruby_rule = '- FURIGANA: put small printed phonetic readings into `ruby` (`{"base": "漢字", "reading": "かんじ"}`) only when actually printed beside the characters in Image 1; never guess from memory. Keep `text` free of furigana.'
    else:
        ruby_rule = '- Return `"ruby": []` for every item.'

    base = (
        f"Task: Read the {lang_label} text inside each numbered box (1..N) shown in Image 2, using Image 1 (clean original image) to read every character clearly.\n"
        '- Return a JSON object with keys: `{"boxes": [...], "reading_order": [...], "rescued_sfx": []}`.\n'
        "- STRICT SEQUENTIAL `boxes`: output one object per numbered box `1..N` in **strict ascending numerical ID order (`id: 1, 2, ..., N`)**. NEVER reorder `boxes`.\n"
        "- STRICT BOX BOUNDARY: each `id` MUST read ONLY the text inside its own colored rectangle matching that badge number; NEVER copy or repeat text from an adjacent box or outside its border.\n"
        '- Each object in `boxes`: `{"id": <int>, "text": "<transcribed text>", "ruby": [], "is_sfx": false}`.\n'
        f"- SEPARATE `reading_order`: list ALL box IDs (`1..N`) in true {flow_desc} comic reading flow: identify panels first ({flow_desc}); finish all boxes inside a panel ({flow_desc}) before moving to the next panel; read connected speech bubbles before adjacent floating background SFX.\n"
        f"- {text_rule}\n"
        "- Preserve exact punctuation (`…`, `?`, `!`, dashes, quotes). Do not translate, merge separate boxes, or invent text.\n"
        '- If a box contains only blank space, artwork, or unreadable noise, return `"text": ""`.\n'
        f"{ruby_rule}\n"
    )
    if include_sfx:
        addon = (
            '\n- SFX: if a crop is a hand-drawn sound effect / onomatopoeia / scream, set `"is_sfx": true` '
            'and transcribe its exact text in `text` (without `[SFX]` prefix).\n'
            + UNBOXED_SFX_RESCUE_RULE
        )
    else:
        addon = (
            '\n- SFX EXCLUSION: Mark hand-drawn artistic background sound effects / onomatopoeia '
            'with `"is_sfx": true` while STILL transcribing its visible characters in `"text"` '
            '(the app filters background SFX automatically). NEVER mark spoken dialogue, shouts, '
            'screams, or short katakana exclamations (e.g. チッ, ハッ) printed inside speech bubbles '
            'or standard comic typeface as SFX — always transcribe them normally with `"is_sfx": false`. '
            'Return `"rescued_sfx": []`.'
        )
    return base + addon


def build_isolated_crops_ocr_prompt(
    source_language: str = SOURCE_LANG_JP,
    reading_direction: str = "rtl",
    include_sfx: bool = False,
    box_count: int = 0,
    *,
    include_overview: bool = False,
) -> str:
    """Build the multi-part isolated-crops prompt (BOX 1..N, optionally with numbered OVERVIEW)."""
    lang = normalize_source_language(source_language)
    rdir = normalize_reading_direction(reading_direction, fallback_lang=lang)
    lang_label, text_rule = _CROP_LANG_LABELS.get(lang, _CROP_LANG_LABELS[SOURCE_LANG_JP])
    flow_desc = "Left-to-Right, Top-to-Bottom" if rdir == READING_DIR_LTR else "Right-to-Left, Top-to-Bottom"
    count_label = f"1..{box_count}" if box_count > 0 else "1..N"
    if lang == SOURCE_LANG_JP:
        ruby_rule = '- FURIGANA: put small printed phonetic readings into `ruby` (`{"base": "漢字", "reading": "かんじ"}`) only when actually printed beside the characters inside that box crop; never guess from memory. Keep `text` free of furigana.'
    else:
        ruby_rule = '- Return `"ruby": []` for every item.'

    if include_overview:
        task_header = (
            f"Task: You are given {lang_label} text boxes as separate cropped images labeled BOX 1 through BOX {box_count or 'N'}, "
            "followed by an OVERVIEW image (used only to rescue unboxed sound effects).\n"
        )
        isolation_rule = (
            "- STRICT ISOLATION: read each `id: k` **strictly from `BOX k`'s own cropped image**. "
            "NEVER merge text across boxes, repeat another box's text, or copy text from `OVERVIEW`.\n"
        )
    else:
        task_header = (
            f"Task: You are given {lang_label} text boxes as separate cropped images labeled BOX 1 through BOX {box_count or 'N'}.\n"
        )
        isolation_rule = (
            "- STRICT ISOLATION: read each `id: k` **strictly from `BOX k`'s own cropped image**. "
            "NEVER merge text across boxes or repeat another box's text.\n"
        )

    reading_order_rule = (
        f'- Return `"reading_order": [1, 2, ..., {box_count or "N"}]` in ascending order '
        "(page layout ordering is handled automatically).\n"
        if not include_overview
        else f"- SEPARATE `reading_order`: list ALL box IDs ({count_label}) in ascending order or {flow_desc} comic reading flow.\n"
    )

    base = (
        task_header
        + '- Return a JSON object with keys: `{"boxes": [...], "reading_order": [...], "rescued_sfx": []}`.\n'
        + f"- STRICT SEQUENTIAL `boxes`: output one object per cropped image ({count_label}) in **strict ascending numerical ID order (`id: 1, 2, ..., {box_count or 'N'}`)**. NEVER reorder `boxes`.\n"
        + isolation_rule
        + '- Each object in `boxes`: `{"id": <int>, "text": "<transcribed text>", "ruby": [], "is_sfx": false}`.\n'
        + reading_order_rule
        + f"- {text_rule}\n"
        + "- Preserve exact punctuation (`…`, `?`, `!`, dashes, quotes). Do not translate, merge separate boxes, or invent text.\n"
        + '- If a box crop contains only blank space, artwork, or unreadable noise, return `"text": ""`.\n'
        + f"{ruby_rule}\n"
    )
    if include_sfx:
        addon = (
            '\n- SFX: if a crop is a hand-drawn sound effect / onomatopoeia / scream, set `"is_sfx": true` '
            'and transcribe its exact text in `text` (without `[SFX]` prefix).\n'
            "- UNBOXED SFX RESCUE: if `OVERVIEW` contains a clear hand-drawn sound effect / onomatopoeia NOT covered "
            f'by any numbered box ({count_label}), add it to `rescued_sfx` as `{{"text": "<exact SFX>", "box_2d": [ymin, xmin, ymax, xmax]}}` '
            "(0..1000 coordinates). Exclude incidental lettering on signs, clothes, or background props.\n"
        )
    else:
        addon = (
            '\n- SFX EXCLUSION: Mark hand-drawn artistic background sound effects / onomatopoeia '
            'with `"is_sfx": true` while STILL transcribing its visible characters in `"text"` '
            '(the app filters background SFX automatically). NEVER mark spoken dialogue, shouts, '
            'screams, or short katakana exclamations (e.g. チッ, ハッ) printed inside speech bubbles '
            'or standard comic typeface as SFX — always transcribe them normally with `"is_sfx": false`. '
            'Return `"rescued_sfx": []`.'
        )
    return base + addon


def build_plain_ocr_prompt(
    source_language: str = SOURCE_LANG_JP,
    reading_direction: str = "rtl",
    include_sfx: bool = False,
    is_region: bool = False,
) -> str:
    """Build full-page or region fallback OCR prompt for any source language, reading flow, and SFX setting."""
    lang = normalize_source_language(source_language)
    rdir = normalize_reading_direction(reading_direction, fallback_lang=lang)

    if rdir != READING_DIR_LTR:
        if lang == SOURCE_LANG_JP:
            return get_ocr_prompt(PROMPT_MODE_MANGA_JP_SFX if include_sfx else "manga_jp_en", is_region=is_region)
        if lang == SOURCE_LANG_VI and not include_sfx:
            return get_ocr_prompt(PROMPT_MODE_MANGA_VI, is_region=is_region)

    lang_label, text_rule = _CROP_LANG_LABELS.get(lang, _CROP_LANG_LABELS[SOURCE_LANG_JP])
    flow_desc = "Left-to-Right, Top-to-Bottom" if rdir == READING_DIR_LTR else "Right-to-Left, Top-to-Bottom"
    sfx_rule = (
        '- Sound effects / onomatopoeia / screams hand-drawn as artwork: prefix each SFX item with "[SFX] " placed inline in reading order; exclude incidental lettering on signs, clothes, or background props.'
        if include_sfx
        else "- Exclude hand-drawn SFX / onomatopoeia artwork."
    )

    if is_region:
        region_sfx_rule = (
            '- Sound effects / onomatopoeia / screams hand-drawn as artwork: NEVER skip them; prefix each SFX item with "[SFX] " placed inline in reading order.'
            if include_sfx
            else '- NEVER skip or exclude sound effects (SFX), onomatopoeia, drawn screams, or stylized lettering — the user intentionally selected this region. Transcribe 100% of visible text as plain text WITHOUT any "[SFX] " prefix.'
        )
        return (
            f"Task: This image is a user-cropped region from a {lang_label} page. Extract 100% of readable text visible inside this crop, including small, handwritten, stylized text, and sound effects (SFX).\n\n"
            "RULES:\n"
            f"1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow {flow_desc} reading order if multiple blocks appear.\n"
            f"2. {text_rule}\n"
            "3. Do not translate, explain, or invent text.\n"
            f"4. {region_sfx_rule}\n\n"
            "OUTPUT FORMAT:\n"
            'Return ONLY a JSON array of strings (e.g. ["text"]). Return [] if no readable text exists.\n'
        )

    return (
        f"Task: Extract 100% of readable {lang_label} story text from this comic page in strict {flow_desc} reading order.\n\n"
        "READING ORDER:\n"
        f"1. Identify panels first: read panels {flow_desc}. Finish all text inside a panel before moving to the next.\n"
        f"2. Within each panel, follow {flow_desc} visual reading flow.\n\n"
        "TEXT BLOCKS & EXTRACTION:\n"
        "1. Output 1 independent text block = 1 array item. Split joined bubbles with distinct text clusters.\n"
        f"2. {text_rule}\n"
        f"3. {sfx_rule}\n"
        "4. Exclude page numbers, watermarks, scanlation credits, and margin headers/footers.\n\n"
        "BOUNDING BOX (box_2d) RULES:\n"
        '- Each item MUST localize "box_2d" BEFORE "text" as [ymin, xmin, ymax, xmax] normalized to 0..1000.\n'
        "- Tightly enclose all text of that block; exclude empty bubble tails and surrounding artwork.\n\n"
        "OUTPUT FORMAT:\n"
        'Return ONLY a JSON array of objects in reading order, e.g. [{"box_2d": [120, 200, 250, 420], "text": "line 1"}]. Return [] if no readable text exists.\n'
    )


_LAZY_LOCK = threading.Lock()
_LAZY_EXPORTS = frozenset({
    "OcrBoxItem",
    "RubyPair",
    "MultiRegionCropEntry",
    "CropOcrItem",
    "RescuedSfxItem",
    "CropOcrResponse",
    "SAFETY_SETTINGS",
})


def __getattr__(name: str) -> Any:
    if name not in _LAZY_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    g = globals()
    with _LAZY_LOCK:
        if name in g:
            return g[name]
        from google.genai import types
        from pydantic import BaseModel

        class OcrBoxItem(BaseModel):
            """Structured OCR item with normalized [ymin, xmin, ymax, xmax] box_2d (0..1000) before text."""

            box_2d: list[int]
            text: str

        class RubyPair(BaseModel):
            """One furigana annotation: the base characters and the small reading printed beside them."""

            base: str
            reading: str

        class MultiRegionCropEntry(BaseModel):
            """OCR result for one numbered crop region inside a multi-region request."""

            region_index: int
            texts: list[str]

        class CropOcrItem(BaseModel):
            """OCR result for a single numbered crop image produced by the local ONNX detector."""

            id: int
            text: str
            ruby: list[RubyPair] = []
            is_sfx: bool = False
            box_2d: list[int] | None = None

        class RescuedSfxItem(BaseModel):
            """Unboxed hand-drawn SFX rescued from the clean full-page image."""

            text: str
            box_2d: list[int]

        class CropOcrResponse(BaseModel):
            """Decoupled SoM OCR response: sequential 1..N boxes plus reading_order and rescued_sfx."""

            boxes: list[CropOcrItem]
            reading_order: list[int]
            rescued_sfx: list[RescuedSfxItem] = []

        safety_settings = [
            types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
        ]
        g["OcrBoxItem"] = OcrBoxItem
        g["RubyPair"] = RubyPair
        g["MultiRegionCropEntry"] = MultiRegionCropEntry
        g["CropOcrItem"] = CropOcrItem
        g["RescuedSfxItem"] = RescuedSfxItem
        g["CropOcrResponse"] = CropOcrResponse
        g["SAFETY_SETTINGS"] = safety_settings
        return g[name]


def _clean_ocr_text_value(raw_val: Any) -> str:
    """Clean a single OCR text string, returning empty string if blank or NUL-only."""
    if not isinstance(raw_val, str):
        return ""
    text = raw_val.replace("\r", "").replace("\n", "").strip()
    if not text or re.sub(r"(NUL|\s)+", "", text, flags=re.I) == "":
        return ""
    return dedupe_sfx_prefix(text)


def extract_all_texts(data):
    """Recursively extract non-empty text strings from parsed OCR JSON data."""
    results = []
    if isinstance(data, str):
        text = _clean_ocr_text_value(data)
        if text:
            results.append(text)
    elif isinstance(data, list):
        for item in data:
            results.extend(extract_all_texts(item))
    elif isinstance(data, dict):
        for k, v in data.items():
            if str(k).lower() not in ["panel", "panel_number", "id", "index", "box_2d"]:
                results.extend(extract_all_texts(v))
    return results


def parse_ocr_response_items(raw_text: str) -> tuple[list[dict[str, Any]], bool]:
    """Parse Gemini OCR JSON into (items, has_invalid_box) with text and optional box_2d."""
    cleaned = (raw_text or "").strip().replace("\x00", "")
    if not cleaned:
        return [], False
    try:
        data = json.loads(cleaned)
    except Exception:
        clean_json = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        data = json.loads(clean_json)

    items: list[dict[str, Any]] = []
    has_invalid_box = False

    if isinstance(data, list):
        for elem in data:
            if isinstance(elem, dict) and "text" in elem:
                text = _clean_ocr_text_value(elem.get("text"))
                if not text:
                    continue
                norm_box = normalize_box_2d(elem.get("box_2d"))
                if norm_box is None:
                    has_invalid_box = True
                items.append({"text": text, "box_2d": norm_box})
            elif isinstance(elem, str):
                text = _clean_ocr_text_value(elem)
                if not text:
                    continue
                has_invalid_box = True
                items.append({"text": text, "box_2d": None})
            else:
                extracted = extract_all_texts(elem)
                for text in extracted:
                    has_invalid_box = True
                    items.append({"text": text, "box_2d": None})
        return items, has_invalid_box

    for text in extract_all_texts(data):
        has_invalid_box = True
        items.append({"text": text, "box_2d": None})
    return items, has_invalid_box


def parse_ocr_response_texts(raw_text: str) -> list[str]:
    """Parse Gemini OCR JSON response (with fenced-JSON fallback) into clean text lines."""
    items, _ = parse_ocr_response_items(raw_text)
    return [item["text"] for item in items if item["text"]]


def _load_json_with_fence_fallback(raw_text: str) -> Any:
    cleaned = (raw_text or "").strip().replace("\x00", "")
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except Exception:
        clean_json = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        clean_json = re.sub(r"^```\s*|\s*```$", "", clean_json, flags=re.MULTILINE).strip()
        return json.loads(clean_json)


def build_multi_region_crop_prompt(base_region_prompt: str, region_count: int) -> str:
    """Wrap a region OCR prompt for N numbered cropped regions in one request."""
    return (
        f"You are given {region_count} cropped regions labeled REGION 1 through REGION {region_count}.\n"
        "Apply ALL rules below INDEPENDENTLY to each region in order.\n"
        "Return ONLY a JSON array of objects: "
        '[{"region_index": 1, "texts": [...]}, ...].\n'
        "Do NOT merge text across regions or omit any region (use \"texts\": [] if a region has no readable text).\n\n"
        + base_region_prompt.strip()
    )


def parse_multi_region_response(raw_text: str, region_count: int) -> dict[int, list[str]]:
    """Decode a multi-region JSON response into {0_based_region_index: [texts]}."""
    data = _load_json_with_fence_fallback(raw_text)
    if not isinstance(data, list):
        return {}
    parsed: dict[int, list[str]] = {}
    for elem in data:
        if not isinstance(elem, dict):
            continue
        raw_idx = elem.get("region_index")
        if raw_idx is None or isinstance(raw_idx, bool):
            continue
        try:
            region_idx = int(raw_idx) - 1
        except (TypeError, ValueError):
            continue
        if not (0 <= region_idx < region_count):
            continue
        raw_texts = elem.get("texts")
        if not isinstance(raw_texts, list):
            continue
        clean_lines = []
        for t in raw_texts:
            cleaned = _clean_ocr_text_value(t)
            if cleaned:
                clean_lines.append(cleaned)
        parsed[region_idx] = clean_lines
    return parsed
