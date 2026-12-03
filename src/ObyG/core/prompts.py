"""OCR prompt templates, safety settings, and JSON response parsing helpers."""

from __future__ import annotations

import json
import re

from google.genai import types

from ObyG.core.config import PROMPT_MODE_MANGA_VI, normalize_prompt_mode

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

OUTPUT FORMAT:
Return ONLY a JSON array of strings in reading order (e.g. ["line 1", "line 2"]). If the page has no readable story text, return []. No explanations, labels, or numbering.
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

OUTPUT FORMAT:
Return ONLY a JSON array of strings in reading order (e.g. ["xin chào", "tạm biệt"]). If the page has no readable story text, return []. No explanations, labels, or numbering.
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


def extract_all_texts(data):
    """Recursively extract non-empty text strings from parsed OCR JSON data."""
    results = []
    if isinstance(data, str):
        text = data.replace("\r", "").replace("\n", "").strip()
        if text and re.sub(r"(NUL|\s)+", "", text, flags=re.I) != "":
            results.append(text)
    elif isinstance(data, list):
        for item in data:
            results.extend(extract_all_texts(item))
    elif isinstance(data, dict):
        for k, v in data.items():
            if str(k).lower() not in ["panel", "panel_number", "id", "index"]:
                results.extend(extract_all_texts(v))
    return results


def parse_ocr_response_texts(raw_text: str) -> list[str]:
    """Parse Gemini OCR JSON response (with fenced-JSON fallback) into clean text lines."""
    cleaned = (raw_text or "").strip().replace("\x00", "")
    if not cleaned:
        return []
    try:
        data = json.loads(cleaned)
    except Exception:
        clean_json = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        data = json.loads(clean_json)
    return [line.strip() for line in extract_all_texts(data) if line.strip()]
