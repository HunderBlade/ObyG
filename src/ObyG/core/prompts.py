"""OCR prompt templates, safety settings, and JSON response parsing helpers."""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from ObyG.core.config import (
    PROMPT_MODE_MANGA_JP_SFX,
    PROMPT_MODE_MANGA_VI,
    normalize_box_2d,
    normalize_prompt_mode,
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


RUBY_PROMPT = r"""
FURIGANA: (this overrides the rule about excluding furigana for the "ruby" field) for every item also return "ruby": a list of {"base", "reading"} for each place where small furigana is printed beside characters of this block, in reading order. Inspect every kanji carefully and do not skip even a single small printed furigana.
- Add an entry only when small characters are actually printed next to the base (to the right in vertical text, above in horizontal text). Nothing printed there means no entry: never supply a reading from your own knowledge of the word, and never turn katakana into hiragana to fill one in.
- The base may be kanji, kana or Latin letters, and the printed reading may say anything (authors play with words): copy it exactly as printed, even if it differs from the normal reading.
- "base" is exactly the characters of "text" that the small characters stand beside, no more. When separate small readings sit beside separate characters, return one entry per character; a single reading spread across a whole word stays one entry.
Keep "text" and "columns" free of furigana. Use [] if the block has none.
"""


SOM_PROMPT = r"""
You get TWO images of the same manga page.
IMAGE 1 is the clean page: find and READ all text from this image.
IMAGE 2 is the same page where an automatic tool drew thin red rectangles with numbers ("marks") around candidate text columns / lines. The tool is imperfect: some marks sit on artwork (ignore them) and some text has no mark. The red numbers are NOT part of the page text.

TASK: extract 100% of readable story text of IMAGE 1 in strict Japanese manga reading order (panels Right-to-Left, Top-to-Bottom; inside a panel columns Right-to-Left).

TEXT BLOCKS & SPLITTING:
- 1 independent text block = 1 item; join its wrapped columns into one string, without line breaks.
- Make SEPARATE items for groups that are visually apart, even inside the same bubble: a short interjection set apart from the main sentence, a second cluster of columns separated by a clearly wider gap than between its own columns, another lobe of a joined/peanut bubble, handwritten side notes, or a clearly different letter size. Never merge two separate groups.
- Neighbouring columns with normal spacing are ONE sentence even if one starts a little higher or lower; never split them, and never split a single column.
- Every column of the page is written exactly once: never repeat a column in a second item.
- An author name is never part of a title: give them separate items.
- Small handwritten remarks beside characters (praise, comments, e.g. a teacher's "well done") and name labels in little boxes or under avatar icons ARE text: extract them with "sfx": false and "incidental": false.
- A column of dots (……) standing right beside a sentence belongs to that sentence: put the dots in "text" and list their mark.
- A separate gasp or cry in its own column beside a sentence (e.g. く……っ!!) is its own item: never drop it and never put its mark on the sentence.
- A pause of dots followed by a word in the same column (…………え？) is ONE item.
- A bubble holding only several columns of dots (…… …… ……) gives one item per dot column.

WHAT TO EXTRACT: dialogue, thoughts, narration, captions, handwritten side notes, titles, readable signs that matter to the story.
- Do not skip short reactions written outside any bubble (e.g. a lone gasp with dots and exclamation marks).
WHAT TO EXCLUDE: furigana, page numbers, watermarks, scanlation credits, stray numbers or scribbles that are only part of the artwork (e.g. scores on test papers, placeholder symbols such as ○× on drawn books), and sound effects / onomatopoeia / screams hand-drawn as large artwork outside speech bubbles.
Eyes, mouths, small chibi faces, speed lines and screentone are drawings, not characters: never turn them into text. If you cannot see actual letters, output nothing for that spot.
Preserve exact characters and punctuation, including a closing 、 or 。 at the foot of a column; do not translate or correct, and do not add words that are not printed.

FOR EACH ITEM return:
- "marks": numbers of ALL marks in IMAGE 2 that cover characters of this block (every column of it). Each mark belongs to at most one item. Use [] if no mark covers it. Never pick a mark just because it is nearby.
- "box_2d": [ymin, xmin, ymax, xmax] normalized 0-1000 enclosing the whole block.
- "text": the complete block as seen in IMAGE 1 (marks may cover only part of it).
- "columns": the same block column by column in reading order (rightmost first; for horizontal writing one entry per line). Each entry has that column's "text" and the "marks" lying on it ([] if none). The column texts joined together must equal "text".
- "sfx": true if this item is a sound effect, onomatopoeia or drawn scream lettered as artwork, otherwise false.
- "incidental": true if this is writing that merely belongs to a drawn object and a translator would skip it (answers, scores or names on test papers and notebooks, lettering on clothes, product labels, background scribbles). False for dialogue, thoughts, narration, handwritten author notes and titles. Clearly printed, readable book titles and building signs are NOT incidental.
Never join writing from two different objects into one item (e.g. lettering on a shirt next to a name).
Return ONLY the JSON array.
"""


SOM_PROMPT_SFX = r"""
You get TWO images of the same manga page.
IMAGE 1 is the clean page: find and READ all text from this image.
IMAGE 2 is the same page where an automatic tool drew thin red rectangles with numbers ("marks") around candidate text columns / lines. The tool is imperfect: some marks sit on artwork (ignore them) and some text has no mark. The red numbers are NOT part of the page text.

TASK: extract 100% of readable story text AND hand-drawn sound effects (SFX / onomatopoeia / drawn screams) of IMAGE 1 in strict Japanese manga reading order (panels Right-to-Left, Top-to-Bottom; inside a panel columns Right-to-Left).

TEXT BLOCKS & SPLITTING:
- 1 independent text block = 1 item; join its wrapped columns into one string, without line breaks.
- Make SEPARATE items for groups that are visually apart, even inside the same bubble: a short interjection set apart from the main sentence, a second cluster of columns separated by a clearly wider gap than between its own columns, another lobe of a joined/peanut bubble, handwritten side notes, or a clearly different letter size. Never merge two separate groups.
- Neighbouring columns with normal spacing are ONE sentence even if one starts a little higher or lower; never split them, and never split a single column.
- Every column of the page is written exactly once: never repeat a column in a second item.
- An author name is never part of a title: give them separate items.
- Small handwritten remarks beside characters (praise, comments, e.g. a teacher's "well done") and name labels in little boxes or under avatar icons ARE text: extract them with "sfx": false and "incidental": false.
- A column of dots (……) standing right beside a sentence belongs to that sentence: put the dots in "text" and list their mark.
- A separate gasp or cry in its own column beside a sentence (e.g. く……っ!!) is its own item: never drop it and never put its mark on the sentence.
- A pause of dots followed by a word in the same column (…………え？) is ONE item.
- A bubble holding only several columns of dots (…… …… ……) gives one item per dot column.
- Keep each sound effect / onomatopoeia / drawn scream as its own item in natural reading order within its panel ("sfx": true, "incidental": false); do NOT merge an SFX with a speech bubble, and do NOT add "[SFX]" to "text" or "columns" yourself.

WHAT TO EXTRACT: dialogue, thoughts, narration, captions, handwritten side notes, titles, readable signs that matter to the story, AND sound effects / onomatopoeia / screams hand-drawn as artwork.
- Do not skip short reactions written outside any bubble (e.g. a lone gasp with dots and exclamation marks).
WHAT TO EXCLUDE: furigana, page numbers, watermarks, scanlation credits, stray numbers or scribbles that are only part of the artwork (e.g. scores on test papers, placeholder symbols such as ○× on drawn books), and incidental lettering on props/clothes/background objects.
Eyes, mouths, small chibi faces, speed lines and screentone are drawings, not characters: never turn them into text. If you cannot see actual letters, output nothing for that spot.
Preserve exact characters and punctuation, including a closing 、 or 。 at the foot of a column; do not translate or correct, and do not add words that are not printed.

FOR EACH ITEM return:
- "marks": numbers of ALL marks in IMAGE 2 that cover characters of this block (every column of it). Each mark belongs to at most one item. Use [] if no mark covers it. Never pick a mark just because it is nearby.
- "box_2d": [ymin, xmin, ymax, xmax] normalized 0-1000 enclosing the whole block.
- "text": the complete block as seen in IMAGE 1 (marks may cover only part of it).
- "columns": the same block column by column in reading order (rightmost first; for horizontal writing one entry per line). Each entry has that column's "text" and the "marks" lying on it ([] if none). The column texts joined together must equal "text".
- "sfx": true if this item is a sound effect, onomatopoeia or drawn scream lettered as artwork, otherwise false.
- "incidental": true if this is writing that merely belongs to a drawn object and a translator would skip it (answers, scores or names on test papers and notebooks, lettering on clothes, product labels, background scribbles). False for dialogue, thoughts, narration, handwritten author notes, titles, and sound effects/onomatopoeia. Clearly printed, readable book titles and building signs are NOT incidental.
Never join writing from two different objects into one item (e.g. lettering on a shirt next to a name).
Return ONLY the JSON array.
"""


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


REGION_RUBY_PROMPT = r"""
FURIGANA (this overrides the rule about ignoring furigana): write a reading inline right after its characters as 漢字《かんじ》, only when small characters are actually printed next to them; never supply a reading from your own knowledge. Copy it exactly as printed, even when it sits on kana or differs from the normal reading. Separate readings beside separate characters get one entry per character (夏《な》葉《ば》).
"""


CROP_OCR_PROMPT = r"""
Task: Read the Japanese manga text inside each numbered box (1..N) shown in Image 2, using Image 1 (clean original page) to read every character and furigana clearly.
- IMPORTANT: The box numbers `1..N` in Image 2 are arbitrary detection IDs, NOT the reading order. NEVER blindly output `1, 2, 3, ...` in numerical ID order.
- Reorder the output JSON array in true Japanese manga reading flow: identify panels first (Right-to-Left, Top-to-Bottom); finish all boxes inside a panel (Right-to-Left, Top-to-Bottom) before moving to the next panel.
- Return one JSON object per numbered box: `{"id": <int>, "text": "<main text without furigana>", "ruby": [{"base": "...", "reading": "..."}], "is_sfx": false}`.
- Read vertical Japanese columns right-to-left, top-to-bottom within each box; join wrapped lines into a single string with no internal newlines.
- Preserve exact punctuation (`…`, `?`, `!`, dashes, quotes). Do not translate, merge separate boxes, or invent text.
- If a box contains only blank space, artwork, or unreadable noise, return `"text": ""`.
- FURIGANA: put small printed phonetic readings into `ruby` (`{"base": "漢字", "reading": "かんじ"}`) only when actually printed beside the characters in Image 1; never guess from memory. Keep `text` free of furigana.
"""


CROP_OCR_SFX_ADDON = r"""
- SFX: if a crop is a hand-drawn sound effect / onomatopoeia / scream, set `"is_sfx": true` and transcribe its exact kana/characters in `text` (without `[SFX]` prefix).
"""


CROP_OCR_NO_SFX_ADDON = r"""
- SFX EXCLUSION: ONLY skip hand-drawn artistic background sound effects / onomatopoeia (e.g. ザバァァァ, スパァァァン) by setting `"is_sfx": true` and `"text": ""`. NEVER skip spoken dialogue, shouts, or screams printed in standard manga typeface (e.g. ぶひイイイッ!!!) — always transcribe them normally with `"is_sfx": false`.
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


_LAZY_LOCK = threading.Lock()
_LAZY_EXPORTS = frozenset({
    "OcrBoxItem",
    "SomColumn",
    "SomOcrItem",
    "RubyPair",
    "SomRubyOcrItem",
    "MultiRegionCropEntry",
    "CropOcrItem",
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

        class SomColumn(BaseModel):
            """One column (or horizontal line) of a text block with the marks lying on it."""

            marks: list[int]
            text: str

        class SomOcrItem(BaseModel):
            """Set-of-Mark OCR item: marks, fallback box, text, the same text column by column, SFX flag."""

            marks: list[int]
            box_2d: list[int]
            text: str
            columns: list[SomColumn]
            sfx: bool
            incidental: bool

        class RubyPair(BaseModel):
            """One furigana annotation: the base characters and the small reading printed beside them."""

            base: str
            reading: str

        class SomRubyOcrItem(SomOcrItem):
            """Set-of-Mark item that also reports the furigana printed in the block."""

            ruby: list[RubyPair]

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

        safety_settings = [
            types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
            types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
        ]
        g["OcrBoxItem"] = OcrBoxItem
        g["SomColumn"] = SomColumn
        g["SomOcrItem"] = SomOcrItem
        g["RubyPair"] = RubyPair
        g["SomRubyOcrItem"] = SomRubyOcrItem
        g["MultiRegionCropEntry"] = MultiRegionCropEntry
        g["CropOcrItem"] = CropOcrItem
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
