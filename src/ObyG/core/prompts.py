"""OCR prompt templates, safety settings, and JSON response parsing helpers."""

from __future__ import annotations

import json
import re
from typing import Any

from google.genai import types
from pydantic import BaseModel

from ObyG.core.config import PROMPT_MODE_MANGA_VI, normalize_prompt_mode


class OcrBoxItem(BaseModel):
    """Structured OCR item with normalized [ymin, xmin, ymax, xmax] box_2d (0..1000) before text."""

    box_2d: list[int]
    text: str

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
Task: This image is a user-cropped region from a manga page. Extract 100% of readable text visible inside this crop, including small, handwritten, or stylized text.

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact characters and punctuation; do not translate, explain, or correct spelling.
3. Ignore furigana (small phonetic ruby text beside Kanji) — keep only the main text.
4. For ALL CAPS English text only: convert to natural sentence case (keep "I", proper nouns, and acronyms).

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
Task: This image is a user-cropped region from a Vietnamese manga page. Extract 100% of readable Vietnamese text visible inside this crop, including small, handwritten, or stylized text.

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact Vietnamese diacritics, tone marks, and punctuation; do not rephrase or correct spelling.
3. For ALL CAPS Vietnamese text: convert to natural Vietnamese sentence case (capitalize sentence starts, proper nouns, and acronyms).

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["văn bản"]). Return [] if no readable text exists.
"""


def get_ocr_prompt(prompt_mode: str, is_region: bool = False) -> str:
    """Return the full-page or region prompt for the given prompt_mode."""
    mode = normalize_prompt_mode(prompt_mode)
    if mode == PROMPT_MODE_MANGA_VI:
        return REGION_OCR_PROMPT_VI if is_region else PROMPT_VI
    return REGION_OCR_PROMPT if is_region else PROMPT


SAFETY_SETTINGS = [
    types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
]


def normalize_box_2d(raw_box: Any) -> list[int] | None:
    """Normalize and validate [ymin, xmin, ymax, xmax] into clamped 0..1000 ints, or None."""
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
        return None
    coords: list[int] = []
    for val in raw_box:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        clamped = max(0, min(1000, int(round(float(val)))))
        coords.append(clamped)
    ymin, xmin, ymax, xmax = coords
    if ymin >= ymax or xmin >= xmax:
        return None
    return [ymin, xmin, ymax, xmax]


def _clean_ocr_text_value(raw_val: Any) -> str:
    """Clean a single OCR text string, returning empty string if blank or NUL-only."""
    if not isinstance(raw_val, str):
        return ""
    text = raw_val.replace("\r", "").replace("\n", "").strip()
    if not text or re.sub(r"(NUL|\s)+", "", text, flags=re.I) == "":
        return ""
    return text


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
